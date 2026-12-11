"""Consultas locais do painel de cobertura e leitores, sem escrita ou rede."""
from collections import Counter, defaultdict
import datetime as dt
from functools import lru_cache
import json
from pathlib import Path
from urllib.parse import urlsplit

from . import atualizacoes, caminhos, cobertura_sql, db, fontes_auxiliares, governanca
from .domains import UFS
from .identidade import VisaoCanonica, aliases_ponto_sql
from .projecoes_consulta import atualizar as atualizar_projecoes

NOMES = dict(UFS, AP="Amapá", CE="Ceará", ES="Espírito Santo", GO="Goiás",
             MA="Maranhão", PA="Pará", PB="Paraíba", PR="Paraná", PI="Piauí",
             RO="Rondônia", SP="São Paulo")
ESFERAS = ("federal", "estadual", "municipal", "nao_classificado")
REGRA = ("Contamos pontos de fiscalização únicos publicados, incluindo inativos. "
         "Faixas e equipamentos no mesmo ponto não multiplicam a contagem. "
         "Pontos com apenas radares portáteis ficam fora da contagem. "
         "Removidos e desabilitados não entram. A esfera segue o órgão fiscalizador "
         "ou a fonte oficial do cadastro, nunca o tipo da rodovia. Inmetro é "
         "verificação metrológica e não define esfera. Distritais entram em estaduais. "
         "Esferas conflitantes ou sem comprovação ficam sem classificação. "
         "Zero significa ausência de cadastro nesta base, não ausência de radares no estado.")


_CONTADORES = dict.fromkeys(("total", *ESFERAS, "municipios_com_pontos",
                           "coordenadas_oficiais", "coordenadas_inferidas", "sem_coordenadas"), 0)


def _sql_base(conn, hoje, uf=None, *, cache=False):
    from coletor.fontes.inmetro import ColetorINMETRO

    visao = VisaoCanonica(conn)
    aliases, params_alias = aliases_ponto_sql(conn, visao)
    inmetro = ColetorINMETRO.FONTE["organizacao"]
    parametros = list(params_alias)
    if cache:
        sql = cobertura_sql.CACHE_UF.format(aliases=aliases, fontes=cobertura_sql.FONTES)
    else:
        clausulas, params = governanca.clausulas_consulta(conn)
        parametros.extend(params)
        sql = cobertura_sql.BASE.format(aliases=aliases, fontes=cobertura_sql.FONTES,
            visibilidade="WHERE " + " AND ".join(clausulas) if clausulas else "",
            filtro_uf="WHERE t.uf=?" if uf else "")
    return sql, [*parametros, *([uf] if uf else []), inmetro, hoje, hoje, inmetro]


def _resumo(conn, hoje, *, materializado=False):
    sql, params = (cobertura_sql.CACHE_CONTAGEM, ()) if materializado else _sql_base(conn, hoje)
    por_uf = {r["uf"]: {k: r[k] for k in _CONTADORES}
              for r in conn.execute(sql + cobertura_sql.CONTAGEM, params)}
    estados = [{"numero": i, "uf": sigla, "nome": NOMES[sigla],
                **por_uf.get(sigla, _CONTADORES)} for i, (sigla, _) in enumerate(UFS, 1)]
    return {"estados": estados, "sem_uf": por_uf.get(None, _CONTADORES),
            "totais": {k: sum(r[k] for r in por_uf.values()) for k in _CONTADORES}}


def _detalhe(conn, uf, limite, depois, hoje, snapshot_id=None):
    sql, params = _sql_base(conn, hoje, uf, cache=snapshot_id is not None)
    postgres = db.e_postgres(conn)
    obj = "json_build_object" if postgres else "json_object"
    validacao = ""
    params.extend((depois, db.limite_sql(conn, limite + 1 if limite else 0)))
    confirmado = snapshot_id is None
    if not confirmado:
        validacao = "UNION ALL SELECT '6', 0, '', NULL FROM COBERTURA_RESUMO WHERE snapshot_id=?"
        params.append(snapshot_id)
    consulta = cobertura_sql.DETALHE.format(obj=obj, campos_fonte=cobertura_sql.CAMPOS_FONTE,
        fonte=f"{obj}({cobertura_sql.CAMPOS_FONTE})", collation='"C"' if postgres else "BINARY",
        validacao=validacao)
    pontos, municipios, orgaos, fontes = {}, [], [], []
    for row in conn.execute(sql + consulta, params):
        tipo = row["tipo"]
        if tipo == "6":
            confirmado = True
            continue
        dados = row["dados"]
        if isinstance(dados, str):
            dados = json.loads(dados)
        if tipo == "0":
            pontos[row["id"]] = dict(dados, organizacoes=[], fontes=[])
        elif tipo == "1":
            pontos[row["id"]]["organizacoes"].append(dados["nome"])
        elif tipo == "2":
            pontos[row["id"]]["fontes"].append(dados)
        else:
            {"3": municipios, "4": orgaos, "5": fontes}[tipo].append(dados)
    if not confirmado:
        return None
    pagina = list(pontos.values())[:limite or None]
    return dict(municipios=municipios, organizacoes=orgaos, fontes=atualizacoes.limpar(fontes),
                pontos=atualizacoes.limpar(pagina),
                proximo_depois=int(pagina[-1]["id"][2:]) if limite and len(pontos) > limite else None)


def atualizar_resumo(conn, snapshot_id):
    atualizar_projecoes(conn)
    hoje = dt.datetime.now(dt.timezone.utc).isoformat()
    if db.preparar_resumo_cobertura(conn):
        sql, params = _sql_base(conn, hoje)
        db.gravar_pontos_cobertura(conn, sql, params)
        db.gravar_resumo_cobertura(conn, snapshot_id, _resumo(conn, hoje, materializado=True), hoje)



def aquecer_resumo(conn):
    """Prepara a projeção após a instalação ou a invalidação entre snapshots."""
    hoje = dt.datetime.now(dt.timezone.utc).isoformat()
    with db.operacao_atomica(conn):
        if db.ler_resumo_cobertura(conn, hoje) is None:
            snapshot_id = db.ultimo_snapshot_cobertura(conn)
            if snapshot_id is not None:
                atualizar_resumo(conn, snapshot_id)
                return
        atualizar_projecoes(conn)


def cobertura(conn, uf=None, limite=100, depois=0):
    if uf is not None and uf not in NOMES:
        raise ValueError("UF desconhecida")
    hoje = dt.datetime.now(dt.timezone.utc).isoformat()
    cache = db.ler_resumo_cobertura(conn, hoje)
    resumo = cache[1] if cache else None
    detalhe = _detalhe(conn, uf, limite, depois, hoje, cache[0] if cache else None) if uf else None
    if resumo is None or (uf and detalhe is None):
        resumo = _resumo(conn, hoje)
        if uf and detalhe is None:
            detalhe = _detalhe(conn, uf, limite, depois, hoje)
    resultado = {"gerado_em": atualizacoes.agora(), "criterio": REGRA,
                 "totais": resumo["totais"], "sem_uf": resumo["sem_uf"]}
    if uf is None:
        return dict(resultado, estados=resumo["estados"])
    estado = next(e for e in resumo["estados"] if e["uf"] == uf)
    return dict(resultado, estado=estado, **detalhe)


@lru_cache(maxsize=1)
def _catalogo_localidades():
    """Jurisdicao declarada dos conectores; independe de haver leitura ou GPS."""
    raiz = Path(caminhos.ROOT)
    catalogo = json.loads((raiz / 'coletor/catalogo_ufs.json').read_text(encoding='utf-8'))
    municipios = {m['codigo_ibge']: m for m in json.loads(
        (raiz / 'config/municipios_ibge.json').read_text(encoding='utf-8'))['municipios']}
    locais = {}
    for estado in catalogo['ufs']:
        for lista in ('fontes_estaduais', 'modulos_municipais'):
            for fonte in estado[lista]:
                codigo = fonte.get('municipio_ibge')
                municipio = municipios.get(codigo) if codigo else None
                if codigo and (not municipio or municipio['uf_sigla'] != estado['uf']):
                    raise ValueError('Municipio do catalogo incoerente com a UF: ' + fonte['modulo'])
                locais[fonte['modulo']] = dict(uf=estado['uf'], nome_uf=NOMES[estado['uf']],
                    municipio_ibge=codigo, municipio=municipio['nome'] if municipio else None,
                    origem='catalogo_fonte')
    return locais


def _localidades_fontes(conn):
    """LEFT JOIN conserva abrangencias parciais; UF municipal vem do municipio."""
    locais = defaultdict(list)
    hoje = dt.datetime.now(dt.timezone.utc).date().isoformat()
    for row in conn.execute('''
        SELECT c.fonte_id, c.tipo_abrangencia, c.confirmada, c.municipio_id,
               COALESCE(m.uf_sigla,c.uf_sigla) AS uf, m.nome AS municipio
        FROM COBERTURA_FONTE c LEFT JOIN MUNICIPIO m ON m.codigo_ibge=c.municipio_id
        WHERE (c.vigencia_inicio IS NULL OR c.vigencia_inicio<=?)
          AND (c.vigencia_fim IS NULL OR c.vigencia_fim>=?)
        ORDER BY c.id
    ''', (hoje, hoje)):
        local = dict(uf=row['uf'], nome_uf=NOMES.get(row['uf']),
            municipio_ibge=row['municipio_id'], municipio=row['municipio'],
            tipo_abrangencia=row['tipo_abrangencia'], confirmada=bool(row['confirmada']),
            origem='abrangencia_cadastrada')
        if local not in locais[row['fonte_id']]:
            locais[row['fonte_id']].append(local)
    return locais


def coletores(conn, agenda=None, *, diagnostico=True):
    from coletor.agenda import AGENDA_PADRAO, carregar_agenda
    erro_agenda = None
    if agenda is None:
        try:
            agenda = carregar_agenda()
        except (OSError, ValueError) as exc:
            erro_agenda = atualizacoes.limpar(str(exc))
            agenda = {}
    itens = {(v["conector"].FONTE["nome"], v["conector"].RECURSO["nome"]): (k, v)
             for k, v in agenda.items() if v.get("conector")}
    recursos = [dict(r) for r in conn.execute("""
        SELECT rf.id, rf.nome AS recurso, rf.url_recurso, rf.ativo,
               rf.status_integracao, rf.periodicidade_segundos,
               f.id AS fonte_id, f.nome AS fonte, f.esfera, f.situacao, f.url_institucional,
               nf.codigo AS natureza,
               ult.execucao_id AS ultima_id,
               (SELECT e.id FROM EXECUCAO_COLETA e WHERE e.recurso_id=rf.id
                  AND e.status IN ('ok','sem_mudanca') ORDER BY e.id DESC LIMIT 1) AS sucesso_id,
               (SELECT e.id FROM EXECUCAO_COLETA e WHERE e.recurso_id=rf.id
                  AND e.status IN ('documentado','sem_mudanca') AND e.linhas_validas>0
                ORDER BY e.id DESC LIMIT 1) AS sucesso_documental_id
        FROM RECURSO_FONTE rf
        LEFT JOIN FONTE f ON f.id=rf.fonte_id
        LEFT JOIN NATUREZA_FONTE nf ON nf.id=f.natureza_id
        LEFT JOIN ULTIMA_EXECUCAO_RECURSO ult ON ult.recurso_id=rf.id
        ORDER BY rf.id
    """)]
    if not diagnostico:
        recursos = [r for r in recursos if r["natureza"] == "oficial"]
        itens = {k: v for k, v in itens.items() if v[1]["conector"].FONTE.get("natureza") == "oficial"}
    execucoes = {e["id"]: e for e in db.consultar_ids(
        conn, "SELECT * FROM EXECUCAO_COLETA WHERE id IN ({ids})",
        {r[k] for r in recursos for k in ("ultima_id", "sucesso_id", "sucesso_documental_id")
         if r[k] is not None})}
    erros = defaultdict(list)
    if diagnostico:
        for e in db.consultar_ids(conn, """
                SELECT execucao_id, codigo_erro, descricao, severidade, registrado_em
                FROM ERRO_VALIDACAO WHERE execucao_id IN ({ids}) ORDER BY id
            """, {r["ultima_id"] for r in recursos if r["ultima_id"] is not None}):
            erros[e["execucao_id"]].append({k: e[k] for k in ("codigo_erro", "descricao", "severidade", "registrado_em")})
    diario, erro_relatorio = {}, None
    try:
        diario = json.loads(Path(caminhos.status_atualizacoes()).read_text(encoding="utf-8")).get("fontes", {})
        if not isinstance(diario, dict):
            raise ValueError("Formato de relatorio de leituras invalido")
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError) as exc:
        diario, erro_relatorio = {}, atualizacoes.limpar(str(exc))
    vistos = set()
    leitores = []
    fontes_cadastradas = {f['nome']: f['id'] for f in conn.execute('SELECT id,nome FROM FONTE')}
    for r in recursos:
        chave, item = itens.get((r["fonte"], r["recurso"]), (None, {}))
        if chave:
            vistos.add(chave)
        r.pop("natureza")
        ultima = r.pop("ultima_id")
        sucesso = r.pop("sucesso_id")
        sucesso_documental = r.pop("sucesso_documental_id")
        modo = _modo_coleta(item, execucoes.get(sucesso_documental))
        leitores.append(_leitor(r, chave, item, diario.get(str(r["id"])), execucoes.get(ultima),
                               execucoes.get(sucesso_documental if modo == "documental" else sucesso),
                               erros[ultima]))
    for (fonte, recurso), (chave, item) in itens.items():
        if chave in vistos:
            continue
        cls = item["conector"]
        leitores.append(_leitor(dict(id=None, fonte_id=fontes_cadastradas.get(fonte), fonte=fonte, recurso=recurso,
            esfera=cls.FONTE.get("esfera"), situacao=cls.FONTE.get("situacao", "ativa"),
            ativo=True, status_integracao=cls.RECURSO.get("status_integracao"),
            url_recurso=cls.RECURSO.get("url_recurso"),
            url_institucional=cls.FONTE.get("url_institucional"),
            periodicidade_segundos=cls.RECURSO.get("periodicidade_segundos")), chave, item, None))
    # Nomes/codigos sao metadados de jurisdicao, nao uma inferencia da rodovia
    # ou dos radares recebidos. Tambem funcionam para fontes nunca coletadas.
    erro_localidades = None
    try:
        catalogo = _catalogo_localidades()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Falta de metadado territorial nao pode ocultar o historico do leitor.
        catalogo = {}
        erro_localidades = atualizacoes.limpar(str(exc))
    por_nome = defaultdict(list)
    for chave, item in {**AGENDA_PADRAO, **agenda}.items():
        cls = item.get('conector')
        if cls and chave in catalogo and catalogo[chave] not in por_nome[cls.FONTE['nome']]:
            por_nome[cls.FONTE['nome']].append(catalogo[chave])
    cadastrados = _localidades_fontes(conn)
    for leitor in leitores:
        leitor['localidades'] = cadastrados.get(leitor['fonte_id']) or por_nome.get(leitor['fonte'], [])
    leitores.sort(key=lambda r: (r["fonte"] or "", r["recurso"] or ""))
    resultado = {"gerado_em": atualizacoes.agora(), "total": len(leitores),
                 "resumo": dict(Counter(r["estado"] for r in leitores)),
                 "fontes_auxiliares": fontes_auxiliares.status(),
                 "estados": [{"uf": uf, "nome": NOMES[uf]} for uf, _ in UFS]}
    if diagnostico:
        return dict(resultado, erro_agenda=erro_agenda, erro_relatorio=erro_relatorio,
                    erro_localidades=erro_localidades, coletores=atualizacoes.limpar(leitores))

    # Somente as URLs publicadas com o conector. A agenda pode ser sobreposta
    # no servidor e o diário contém URLs efetivamente consultadas e seus erros.
    publicacoes = {}
    for item in AGENDA_PADRAO.values():
        cls = item["conector"]
        if cls.FONTE.get("natureza") == "oficial":
            publicacoes[(cls.FONTE["nome"], cls.RECURSO["nome"])] = (
                _url_publicada(cls.FONTE.get("url_institucional")),
                _url_publicada(cls.RECURSO.get("url_recurso")))
    resultado["coletores"] = [_leitor_publico(r, publicacoes.get((r["fonte"], r["recurso"]), (None, None)))
                             for r in leitores]
    return atualizacoes.limpar(resultado)


def _url_publicada(valor):
    if not valor:
        return None
    url = urlsplit(valor)
    if url.scheme in ("http", "https") and url.hostname and url.username is None and url.password is None:
        return valor
    return None


def _leitor_publico(leitor, urls):
    campos = ("id", "fonte_id", "fonte", "recurso", "esfera", "agendado", "ativo",
              "tipo_coleta", "intervalo_s", "estado", "leitura_atrasada", "status_integracao")
    copia = {chave: leitor[chave] for chave in campos}
    copia["localidades"] = [{k: local.get(k) for k in ("uf", "nome_uf", "municipio_ibge", "municipio")}
                           for local in leitor["localidades"]]
    copia["url_institucional"], copia["url_recurso"] = urls
    copia["atencao"] = bool(leitor["erro_relatorio_coleta"])
    ultima = leitor["ultima_tentativa"]
    campos_ultima = ("iniciada_em", "terminada_em", "http_status", "tentativas", "linhas_recebidas",
                     "linhas_validas", "linhas_rejeitadas", "registros_criados", "registros_alterados")
    copia["ultima_tentativa"] = {k: ultima[k] for k in campos_ultima} if ultima else None
    sucesso = leitor["ultimo_sucesso"]
    copia["ultimo_sucesso"] = {"terminada_em": sucesso["terminada_em"]} if sucesso else None
    return copia


def _modo_coleta(item, execucao):
    classe = item.get("conector")
    if classe is None and execucao and execucao["status"] == "documentado":
        return "documental"
    return getattr(classe, "MODO_COLETA", "cadastro")


def _leitor(r, chave, item, diario, ultima=None, sucesso=None, erros=()):
    classe = item.get("conector")
    modo = _modo_coleta(item, sucesso)
    ativo = bool(r["ativo"]) and r["situacao"] == "ativa" and item.get("ativo", True)
    estado = ultima["status"] if ultima else "nunca_coletado"
    diario = diario if isinstance(diario, dict) and ultima and diario.get("execucao_id") == ultima["id"] else {}
    if diario.get("estado") == "interrompido":
        estado = "interrompido"
    origem = diario.get("origem")
    url_lida = origem if isinstance(origem, str) and origem.startswith(("https://", "http://")) else None
    intervalo = item.get("intervalo_s", r["periodicidade_segundos"])
    atraso = None
    if ativo and ultima and estado in ("ok", "sem_mudanca", "documentado") and intervalo:
        try:
            ts = dt.datetime.fromisoformat(ultima["iniciada_em"].replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=dt.timezone.utc)
            # Um tick por minuto e tolerancia de 5 minutos antes de sinalizar.
            atraso = dt.datetime.now(dt.timezone.utc) > ts + dt.timedelta(seconds=intervalo + 300)
        except (ValueError, TypeError):
            pass
    return dict(r, conector=chave, agendado=chave is not None, ativo=ativo,
                tipo_coleta=modo, descricao_coleta=getattr(classe, "DESCRICAO_COLETA", None),
                intervalo_s=intervalo, estado=estado, leitura_atrasada=atraso,
                ultima_tentativa=dict(ultima) if ultima else None,
                ultimo_sucesso=dict(sucesso) if sucesso else None,
                url_configurada=item.get("url_direta") or r["url_recurso"],
                url_ultima_tentativa=url_lida, erro_relatorio_coleta=diario.get("erro"), erros=list(erros))
