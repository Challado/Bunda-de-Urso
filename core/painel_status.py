"""Consultas locais do painel de cobertura e leitores, sem escrita ou rede."""
from collections import Counter, defaultdict
import datetime as dt
from functools import lru_cache
import json
from pathlib import Path
from urllib.parse import urlsplit

from .leitura_sql import Leitura
from . import atualizacoes, caminhos, cobertura_sql, db, fontes_auxiliares, governanca
from .domains import UFS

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


def _sql_base(conn, hoje, uf=None):
    from .consultas import _visibilidade
    clausulas = _visibilidade(db.publicacao(conn))
    sql = cobertura_sql.BASE.format(aliases="SELECT * FROM aliases_nacionais", fontes=cobertura_sql.FONTES,
        visibilidade="WHERE " + " AND ".join(clausulas) if clausulas else "",
        filtro_uf="WHERE t.uf=?" if uf else "")
    inmetro = cobertura_sql.INMETRO
    return sql, [*([uf] if uf else []), inmetro, hoje, hoje, inmetro]


def _resumo(rows):
    por_uf = {r["uf"]: {k: r[k] for k in _CONTADORES} for r in rows}
    estados = [{"numero": i, "uf": sigla, "nome": NOMES[sigla],
                **por_uf.get(sigla, _CONTADORES)} for i, (sigla, _) in enumerate(UFS, 1)]
    return {"estados": estados, "sem_uf": por_uf.get(None, _CONTADORES),
            "totais": {k: sum(r[k] for r in por_uf.values()) for k in _CONTADORES}}


def _cobertura_nacional(q, hoje):
    if q.postgres:
        q.definir("vigencia", cobertura_sql.PUBLICACAO_VIGENTE.strip() + " AS ok")
        # Se a publicação venceu, apure o país uma única vez. A publicação
        # válida já tem índices para recortar a UF sem copiar todas as colunas.
        q.definir("ao_vivo", "SELECT * FROM COBERTURA_PONTO_ATUAL WHERE NOT (SELECT ok FROM vigencia)")
        return cobertura_sql.PUBLICADOS + " UNION ALL SELECT * FROM ao_vivo"
    q.definir("aliases_nacionais", cobertura_sql.ALIASES)
    sql, params = _sql_base(q.conn, hoje)
    q.definir("nacional", sql + " SELECT * FROM pontos", params)
    return "SELECT * FROM nacional"


def _membros_estado_postgres():
    from .identidade_sql import mapa_recortado
    sementes = "SELECT id FROM pontos WHERE NOT (SELECT ok FROM vigencia)"
    mapa = mapa_recortado("ponto", sementes, postgres=True)
    return f"""
        SELECT m.id AS ponto_id,m.canonico_id FROM COBERTURA_PONTO_PUBLICADA m
        JOIN pontos p ON p.id=m.canonico_id WHERE (SELECT ok FROM vigencia)
        UNION ALL SELECT id,id FROM pontos WHERE NOT (SELECT ok FROM vigencia)
        UNION ALL SELECT entidade_id,canonico_id FROM ({mapa}) a
        WHERE entidade_id<>canonico_id AND canonico_id IN (SELECT id FROM pontos)
    """


def _detalhe(rows):
    pontos, municipios, orgaos, fontes = {}, [], [], []
    proximo = None
    campos = (*cobertura_sql.CAMPOS_PONTO.split(), "esfera", "classificacao")
    for row in rows:
        tipo, pid, nome = row["tipo"], row["id"], row["nome_ordem"]
        if tipo == "0":
            pontos[pid] = {"id": f"P-{pid}", **{k: row[k] for k in campos},
                           "organizacoes": [], "fontes": []}
        elif tipo == "1":
            pontos[pid]["organizacoes"].append(nome)
        elif tipo in ("2", "5"):
            fonte = {"id": row["fonte_id"], "nome": nome, "esfera": row["esfera"],
                     "url_institucional": row["url_institucional"], "natureza": row["natureza"],
                     "organizacao": row["organizacao"]}
            if tipo == "2":
                pontos[pid]["fontes"].append(fonte)
            else:
                fontes.append(dict(fonte, pontos=row["quantidade"]))
        elif tipo == "6":
            proximo = pid
        else:
            {"3": municipios, "4": orgaos}[tipo].append({"nome": nome, "pontos": row["quantidade"]})
    return dict(municipios=municipios, organizacoes=orgaos, fontes=atualizacoes.limpar(fontes),
                pontos=atualizacoes.limpar(list(pontos.values())), proximo_depois=proximo)


def cobertura(conn, uf=None, limite=100, depois=0):
    if uf is not None and uf not in NOMES:
        raise ValueError("UF desconhecida")
    hoje = dt.datetime.now(dt.timezone.utc).isoformat()
    q = Leitura(conn)
    nacional = _cobertura_nacional(q, hoje)
    q.incluir("resumo", f"WITH pontos AS ({nacional})" + cobertura_sql.CONTAGEM,
              "uf " + " ".join(_CONTADORES))
    if uf:
        if q.postgres:
            q.definir("pontos", f"SELECT * FROM ({nacional}) pais WHERE uf=?", [uf])
            q.definir("membros_alvo", _membros_estado_postgres())
            inmetro = cobertura_sql.INMETRO
            detalhe, params = "WITH " + cobertura_sql.FONTES, [inmetro, hoje, hoje, inmetro]
        else:
            # A expansão sintática de nacional em cada uso de fontes torna
            # a preparação cara no SQLite mesmo com a base vazia. Compartilhe
            # os aliases e restrinja a UF antes de compor as evidências.
            detalhe, params = _sql_base(conn, hoje, uf)
        consulta = cobertura_sql.DETALHE.format(
            sem_ponto=", ".join("NULL" for _ in cobertura_sql.CAMPOS_PONTO.split()),
            limite=" LIMIT ?" if limite else "", collation='"C"' if q.postgres else "BINARY")
        pagina = [depois, limite] if limite else [depois]
        q.incluir("detalhe", detalhe + consulta, cobertura_sql.CAMPOS_DETALHE, [*params, *pagina])
    linhas = q.executar()
    resumo = _resumo(linhas["resumo"])
    resultado = {"gerado_em": atualizacoes.agora(), "criterio": REGRA,
                 "totais": resumo["totais"], "sem_uf": resumo["sem_uf"]}
    if uf is None:
        return dict(resultado, estados=resumo["estados"])
    estado = next(e for e in resumo["estados"] if e["uf"] == uf)
    return dict(resultado, estado=estado, **_detalhe(linhas["detalhe"]))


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


def _localidades_fontes(rows):
    """LEFT JOIN conserva abrangencias parciais; UF municipal vem do municipio."""
    locais = defaultdict(list)
    for row in rows:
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
    nacionais = {(item["conector"].FONTE["nome"], item["conector"].RECURSO["nome"]): item["conector"]
                 for item in AGENDA_PADRAO.values() if getattr(item["conector"], "AUXILIAR_NACIONAL", False)}
    q = Leitura(conn)
    filtro, params = "", []
    if not diagnostico:
        pares = ["(f.nome=? AND rf.nome=?)" for _ in nacionais]
        filtro = " WHERE " + " OR ".join(["nf.codigo='oficial'", *pares])
        params = [valor for par in nacionais for valor in par]
        itens = {k: v for k, v in itens.items()
                 if k in nacionais or v[1]["conector"].FONTE.get("natureza") == "oficial"}
    q.definir("recursos", """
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
    """ + filtro, params)
    q.incluir("recursos", "SELECT * FROM recursos ORDER BY id",
              "id recurso url_recurso ativo status_integracao periodicidade_segundos fonte_id fonte esfera "
              "situacao url_institucional natureza ultima_id sucesso_id sucesso_documental_id")
    q.incluir("execucoes", """SELECT * FROM EXECUCAO_COLETA WHERE id IN (
        SELECT ultima_id FROM recursos UNION SELECT sucesso_id FROM recursos
        UNION SELECT sucesso_documental_id FROM recursos)""",
        "id recurso_id iniciada_em terminada_em status http_status tentativas linhas_recebidas "
        "linhas_validas linhas_rejeitadas registros_criados registros_alterados erro_codigo erro_detalhe")
    q.incluir("fontes", "SELECT id,nome FROM FONTE", "id nome")
    hoje = dt.datetime.now(dt.timezone.utc).date().isoformat()
    q.incluir("locais", '''
        SELECT c.fonte_id, c.tipo_abrangencia, c.confirmada, c.municipio_id,
               COALESCE(m.uf_sigla,c.uf_sigla) AS uf, m.nome AS municipio
        FROM COBERTURA_FONTE c LEFT JOIN MUNICIPIO m ON m.codigo_ibge=c.municipio_id
        WHERE (c.vigencia_inicio IS NULL OR c.vigencia_inicio<=?)
          AND (c.vigencia_fim IS NULL OR c.vigencia_fim>=?)
        ORDER BY c.id
    ''', 'fonte_id tipo_abrangencia confirmada municipio_id uf municipio', [hoje, hoje])
    if diagnostico:
        q.incluir("erros", """SELECT execucao_id, codigo_erro, descricao, severidade, registrado_em
            FROM ERRO_VALIDACAO WHERE execucao_id IN (SELECT ultima_id FROM recursos) ORDER BY id""",
            "execucao_id codigo_erro descricao severidade registrado_em")
    linhas = q.executar()
    recursos = linhas["recursos"]
    execucoes = {e["id"]: e for e in linhas["execucoes"]}
    erros = defaultdict(list)
    for erro in linhas["erros"]:
        erros[erro.pop("execucao_id")].append(erro)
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
    fontes_cadastradas = {f['nome']: f['id'] for f in linhas['fontes']}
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
    cadastrados = _localidades_fontes(linhas["locais"])
    for leitor in leitores:
        leitor['localidades'] = cadastrados.get(leitor['fonte_id']) or por_nome.get(leitor['fonte'], [])
    leitores.sort(key=lambda r: (r["fonte"] or "", r["recurso"] or ""))
    auxiliares = fontes_auxiliares.status()
    for leitor in leitores:
        cls = nacionais.get((leitor["fonte"], leitor["recurso"]))
        if cls:
            urls = (cls.FONTE["url_institucional"], cls.RECURSO["url_recurso"])
            auxiliares.append(dict(nome=leitor["fonte"], nacional=_leitor_publico(leitor, urls),
                                   secundaria=cls.SECUNDARIO, ufs=[],
                                   intervalo_segundos=leitor["intervalo_s"]))
    if not diagnostico:
        leitores = [r for r in leitores if (r["fonte"], r["recurso"]) not in nacionais]
    resultado = {"gerado_em": atualizacoes.agora(), "total": len(leitores),
                 "resumo": dict(Counter(_situacao_no_resumo(r) for r in leitores)),
                 "fontes_auxiliares": auxiliares,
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


def _situacao_no_resumo(leitor):
    """Grupo do leitor na contagem; a lista conserva todos, com o último estado.

    Um recurso desativado ou fora da agenda automática não está falhando: o
    último erro ou a ausência de leitura é histórico, não uma pendência.
    """
    if not leitor["ativo"]:
        return "desativado"
    if not leitor["agendado"]:
        return "fora_da_agenda"
    return leitor["estado"]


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
    copia["atencao"] = bool(leitor["erro_relatorio_coleta"]) or leitor["leitura_atrasada"] is True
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
