"""Identidade de recoletas e recuperação conservadora de repetições históricas."""
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone

from . import db, decisoes_identidade, dedup, identidade

VERSAO = 'recoleta-exata-1'
VERSAO_LOCAL_INMETRO = 'recoleta-local-inmetro-1'


def hash_artefato_envio(registros, *, ordenar=False):
    bruto = json.dumps(registros, ensure_ascii=False, separators=(",", ":"), sort_keys=ordenar)
    return hashlib.sha256(bruto.encode("utf-8")).hexdigest()


def reenvio_legado(conn, fonte, recurso, digest, total):
    """Recupera o mesmo cadastro quando o bruto antigo ainda continha contato."""
    return db.scalar(conn, """
        SELECT a.id FROM ARTEFATO_COLETA_DETALHE a
        JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
        JOIN FONTE f ON f.id=rf.fonte_id
        JOIN REGISTRO_FONTE r ON r.artefato_id=a.id
        JOIN VINCULO_REGISTRO_PONTO vp ON vp.registro_id=r.id AND vp.decisao_id IS NULL
        WHERE f.nome=? AND rf.nome=? AND a.hash_sha256=?
        GROUP BY a.id HAVING COUNT(DISTINCT r.id)=?
    """, (fonte, recurso, digest, total))


def chave(nome, raw, d, *, legado=False):
    """Chave da mesma observação, independente de certificado ou concessionária."""
    if nome.startswith('INMETRO / PSIE'):
        serie = dedup.normalizar_serie(d.get('numero_serie'))
        local = dedup.normalizar_texto(raw.get('LocalVerificacao'))
        municipio = dedup.normalizar_texto(d.get('municipio_nome'))
        if not serie or dedup.serie_generica(serie) or not local or not municipio or not d.get('uf'):
            return None
        campos = (_identidade_local_inmetro(d, serie) if not legado else None)
        campos = campos or [raw.get('SiglaUf') if legado else d['uf'], municipio, local, serie]
    elif nome == 'MapaRadar':
        if raw.get('id_maparadar') is None:
            return None
        campos = [str(raw['id_maparadar'])]
    elif nome == 'ANTT - Dados dos radares em rodovias concedidas':
        obrigatorios = ('uf', 'municipio_nome', 'via_codigo', 'km', 'latitude', 'longitude', 'sentido_original')
        if any(d.get(k) in (None, '') for k in obrigatorios):
            return None
        campos = [d.get(k) for k in (*obrigatorios, 'tipo_pista')]
    else:
        return None
    texto = json.dumps(campos, ensure_ascii=False, separators=(',', ':'), default=str)
    return hashlib.sha256(texto.encode()).hexdigest()


def _identidade_local_inmetro(dados, serie):
    numero = (dados.get('identificador') or '').strip()
    if not serie or dedup.serie_generica(serie) or not numero.isascii() or not numero.isdigit() or len(numero) < 5:
        return None
    if not dados.get('municipio_ibge') or not dados.get('via_codigo') or dados.get('km') is None:
        return None
    return ['local-inmetro', numero, serie, dados['municipio_ibge'], dados['via_codigo'], dados['km']]


def tem_identidade_local_inmetro(nome, dados):
    return nome.startswith('INMETRO / PSIE') and bool(
        _identidade_local_inmetro(dados, dedup.normalizar_serie(dados.get('numero_serie'))))


def referencias_ingestao(conn, fonte_id, valores):
    from coletor.fontes.normalizacao import Municipios
    from .leitura_sql import Leitura
    q = Leitura(conn)
    identidade.VisaoCanonica.incluir(q)
    Municipios.incluir(q)
    from .domains import DOMINIOS
    q.incluir("dominios", " UNION ALL ".join(
        f"SELECT '{tabela}' AS tabela,codigo,id FROM {tabela}" for tabela in DOMINIOS
    ), "tabela codigo id")
    q.incluir("natureza", """SELECT n.codigo FROM FONTE f JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
              WHERE f.id=?""", "codigo", [fonte_id])
    if valores:
        q.definir("chaves", *db.entrada_ids(conn, valores))
        q.incluir("identidades", """SELECT chave,ponto_id FROM IDENTIDADE_COLETA_PONTO
                  WHERE fonte_id=? AND chave IN (SELECT id FROM chaves)""", "chave ponto_id", [fonte_id])
    dados = q.executar()
    return {"visao": identidade.VisaoCanonica(conn, linhas=dados), "municipios": Municipios(dados),
            "dominios": {(r["tabela"], r["codigo"]): r["id"] for r in dados["dominios"]},
            "natureza": dados["natureza"][0]["codigo"] if dados["natureza"] else None,
            "pontos": {r["chave"]: r["ponto_id"] for r in dados["identidades"]}}


def ponto(referencias, valor):
    pontos = referencias["pontos"]
    if valor in pontos and pontos[valor] is None:
        raise ValueError('Identidade de recoleta exige revisão dos pontos já cadastrados.')
    return referencias["visao"].canonico("ponto", pontos.get(valor))


def vincular(conn, chave_fonte, pid):
    fonte_id, valor = chave_fonte
    conn.execute('INSERT INTO IDENTIDADE_COLETA_PONTO (fonte_id,chave,ponto_id) VALUES (?,?,?) '
                 'ON CONFLICT(fonte_id,chave) DO NOTHING', (fonte_id, valor, pid))


def _lote(conn, tabela, colunas, linhas, conflito='', retorno=''):
    """Agrupa escritas para evitar uma viagem ao PostgreSQL por registro."""
    resultados = []
    for inicio in range(0, len(linhas), 100):
        lote = linhas[inicio:inicio + 100]
        sql = tabela + ' (' + ','.join(colunas) + ') VALUES '
        sql += ','.join('(' + ','.join('?' for _ in colunas) + ')' for _ in lote)
        cur = conn.execute('INSERT INTO ' + sql + conflito + retorno, [v for linha in lote for v in linha])
        if retorno:
            resultados.extend(cur.fetchall())
    return resultados


CAMPOS_HISTORICO = ('uf','municipio_nome','municipio_ibge','via_codigo','km','latitude','longitude',
                    'tipo_pista','situacao','tipo_radar','numero_serie','modelo','fabricante',
                    'velocidade_leves','velocidade_pesados','sentido','sentido_original','observacoes')
MOTIVO_HISTORICO = 'Atualização pela coleta'


def snapshot(dados):
    return {k: dados.get(k) for k in CAMPOS_HISTORICO}


def _ultimos_historicos(conn, fonte, pontos):
    linhas = db.consultar_ids(conn, """
        SELECT ponto_id,campos_json FROM (
            SELECT ponto_id,campos_json,ROW_NUMBER() OVER (
                PARTITION BY ponto_id ORDER BY id DESC) AS ordem
            FROM RADAR_ALTERACAO
            WHERE ponto_id IN ({ids}) AND quem_rotulo=? AND motivo=?
        ) ultimos WHERE ordem=1
    """, pontos, (fonte, MOTIVO_HISTORICO))
    return {r["ponto_id"]: json.loads(r["campos_json"]).get("depois") for r in linhas}


def registrar_atualizacoes(conn, fonte, eventos):
    """Preserve também as mudanças sucessivas da mesma chave dentro do lote."""
    if not eventos or not db.publicacao(conn):
        return
    ultimos = _ultimos_historicos(conn, fonte, {pid for pid, _, _ in eventos})
    alteracoes = []
    for pid, registro_id, depois in eventos:
        antes = ultimos.get(pid)
        if antes == depois:
            continue
        campos = {"antes": antes, "depois": depois, "registro_fonte_id": registro_id}
        alteracoes.append((pid, fonte, datetime.now(timezone.utc).isoformat(),
                           "editado" if antes else "criado", MOTIVO_HISTORICO,
                           json.dumps(campos, ensure_ascii=False, default=str)))
        ultimos[pid] = depois
    _lote(conn, "RADAR_ALTERACAO", ("ponto_id", "quem_rotulo", "quando", "tipo",
                                    "motivo", "campos_json"), alteracoes)


_SITIOS = """SELECT i.equipamento_id, p.id, p.municipio_id,p.via_id,p.km,
            MIN(v.registro_id) AS registro_id
        FROM INSTALACAO i JOIN PONTO_FISCALIZACAO p ON p.id=i.ponto_id
        JOIN EQUIPAMENTO e ON e.id=i.equipamento_id
        JOIN TIPO_RADAR t ON t.id=e.tipo_radar_id
        JOIN VINCULO_REGISTRO_PONTO v ON v.ponto_id=p.id AND v.decisao_id IS NULL
        JOIN REGISTRO_FONTE r ON r.id=v.registro_id
        JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
        JOIN FONTE f ON f.id=rf.fonte_id
        JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
        WHERE p.municipio_id IS NOT NULL AND p.via_id IS NOT NULL AND p.km IS NOT NULL
          AND n.codigo='oficial' AND t.codigo NOT IN ('portatil','movel')
        GROUP BY i.equipamento_id,p.id,p.municipio_id,p.via_id,p.km"""


def _grupos_mesmo_equipamento(linhas):
    # Um instrumento já reconhecido nas duas fontes e no mesmo local
    # também comprova a identidade do ponto cadastral/metrológico.
    sitios = defaultdict(dict)
    for r in linhas:
        k = tuple(str(r[x]) for x in ('equipamento_id','municipio_id','via_id','km'))
        sitios[k][r['id']] = r['registro_id']
    return {(None, json.dumps(k)): v for k, v in sitios.items() if len(v) > 1}


def _filtrar_locais_incompativeis(linhas, visao, grupos, locais):
    campos = {r["id"]: (r["municipio_id"], r["codigo"], float(r["km"]) if r["km"] is not None else None)
              for r in linhas}
    bloqueadas = []
    for grupo, membros in list(grupos.items()):
        _, _, ibge, via, km = locais[grupo]
        esperados = (ibge, via, km)
        ids = {pid for original in membros for pid in visao.membros('ponto', original)}
        if any(atual is not None and atual != esperado
               for pid in ids for atual, esperado in zip(campos[pid], esperados)):
            del grupos[grupo]
            bloqueadas.append((*grupo, None))
    return bloqueadas


def _completar_local(conn, membros, local):
    from coletor.fontes.normalizacao import obter_via, resolver_uf_municipio

    uf, municipio, ibge, via, km = local
    _, municipio_id = resolver_uf_municipio(conn, uf, municipio, ibge)
    via_id = obter_via(conn, via)
    ids = sorted(membros)
    for inicio in range(0, len(ids), 500):
        lote = ids[inicio:inicio + 500]
        marcadores = ','.join('?' for _ in lote)
        conn.execute('UPDATE PONTO_FISCALIZACAO SET municipio_id=COALESCE(municipio_id,?), '
                     'via_id=COALESCE(via_id,?), km=COALESCE(km,?) '
                     f'WHERE id IN ({marcadores}) AND (municipio_id IS NULL OR via_id IS NULL OR km IS NULL)',
                     (municipio_id, via_id, km, *lote))


def _ler_recuperacao(conn, coletores, somente_local):
    from .leitura_sql import Leitura
    q = Leitura(conn)
    identidade.VisaoCanonica.incluir(q)
    marcadores = ','.join('?' for _ in coletores)
    q.incluir("origens", f'''
            SELECT r.id, r.payload_original, vp.ponto_id, f.id AS fonte_id, f.nome, a.baixado_em
            FROM REGISTRO_FONTE_DETALHE r
            JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
            JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
            JOIN FONTE f ON f.id=rf.fonte_id
            JOIN VINCULO_REGISTRO_PONTO vp ON vp.registro_id=r.id AND vp.decisao_id IS NULL
            WHERE f.nome IN ({marcadores}) AND r.status_validacao='ok'
            ORDER BY r.id
        ''', "id payload_original ponto_id fonte_id nome baixado_em", tuple(coletores))
    if somente_local:
        q.incluir("locais", """SELECT p.id,p.municipio_id,v.codigo,p.km FROM PONTO_FISCALIZACAO p
                  LEFT JOIN VIA v ON v.id=p.via_id""", "id municipio_id codigo km")
    else:
        q.incluir("sitios", _SITIOS, "equipamento_id id municipio_id via_id km registro_id")
    q.incluir("coordenadas", """SELECT p.id,g.latitude,g.longitude FROM PONTO_FISCALIZACAO p
              JOIN POSICAO_GEOGRAFICA g ON g.id=p.posicao_id""", "id latitude longitude")
    q.incluir("humanos", """SELECT c.registro_a_id,c.registro_b_id
              FROM DECISAO_DUPLICIDADE d JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
              WHERE d.revertida_em IS NULL""", "registro_a_id registro_b_id")
    q.incluir("instrumentos", """SELECT v.registro_id,e.id,e.numero_serie,e.modelo_id,e.tipo_radar_id
              FROM VINCULO_REGISTRO_EQUIPAMENTO v JOIN EQUIPAMENTO e ON e.id=v.equipamento_id
              WHERE v.decisao_id IS NULL""", "registro_id id numero_serie modelo_id tipo_radar_id")
    return q.executar()


def recuperar(conn, *, somente_local_inmetro=False):
    """Consolida somente provas exatas, em transação, mantendo os IDs de origem."""
    versao = VERSAO_LOCAL_INMETRO if somente_local_inmetro else VERSAO
    if db.scalar(conn, 'SELECT 1 FROM REGRA_DEDUPLICACAO WHERE versao=?', (versao,)):
        return {'pontos': 0, 'trechos': 0, 'ja_aplicado': True}
    from coletor.fontes.antt import ColetorANTT
    from coletor.fontes.inmetro import ColetorINMETRO
    classes = (ColetorINMETRO,) if somente_local_inmetro else (ColetorANTT, ColetorINMETRO)
    coletores = {c.FONTE['nome']: c(conn=conn) for c in classes}
    with db.transacao(conn):
        # Mesma trava da ingestão, inclusive em sincronizações manuais concorrentes.
        if db.e_postgres(conn):
            conn.execute("SELECT pg_advisory_xact_lock(1919247471, id::integer) FROM FONTE ORDER BY id")
            if db.scalar(conn, 'SELECT 1 FROM REGRA_DEDUPLICACAO WHERE versao=?', (versao,)):
                return {'pontos': 0, 'trechos': 0, 'ja_aplicado': True}
        dados = _ler_recuperacao(conn, coletores, somente_local_inmetro)
        visao = identidade.VisaoCanonica(conn, linhas=dados)
        grupos = defaultdict(dict)
        historico = []
        locais = {}
        for r in dados["origens"]:
            raw = json.loads(r['payload_original'])
            d = coletores[r['nome']].normalizar(0, raw)
            if not d:
                continue
            if somente_local_inmetro and not tem_identidade_local_inmetro(r['nome'], d):
                continue
            if not somente_local_inmetro:
                historico.append((r['ponto_id'],r['nome'],r['id'],r['baixado_em'],snapshot(d)))
            valor = chave(r['nome'], raw, d, legado=not somente_local_inmetro)
            if valor:
                grupo = (r['fonte_id'], valor)
                grupos[grupo].setdefault(r['ponto_id'], r['id'])
                if somente_local_inmetro:
                    locais[grupo] = (d['uf'], d['municipio_nome'], d['municipio_ibge'], d['via_codigo'], d['km'])
        regra = dedup.registrar_regra(conn, versao=versao, descricao=(
            'Identidade Inmetro com município IBGE, rodovia e km confirmados pelo endereço'
            if somente_local_inmetro else 'Mesma fonte, instrumento/local ou observação ANTT exata'))
        agora = datetime.now(timezone.utc).isoformat()
        bloqueadas = []
        if not somente_local_inmetro:
            grupos.update(_grupos_mesmo_equipamento(dados["sitios"]))
        else:
            bloqueadas = _filtrar_locais_incompativeis(dados["locais"], visao, grupos, locais)
        coordenadas = {r["id"]: (r["latitude"], r["longitude"]) for r in dados["coordenadas"]}
        humanos = {(r["registro_a_id"], r["registro_b_id"]) for r in dados["humanos"]}
        instrumentos = defaultdict(dict)
        for r in dados["instrumentos"]:
            instrumentos[r["registro_id"]][r["id"]] = (
                dedup.normalizar_serie(r["numero_serie"]), r["modelo_id"], r["tipo_radar_id"])
        propostas = {}
        for (fid, valor), membros in grupos.items():
            ids = sorted(membros)
            if len({coordenadas[p] for p in ids if p in coordenadas}) > 1:
                continue
            if any(visao.separados('ponto', a, b) for a in ids for b in ids if a < b):
                continue
            raiz = ids[0]
            for pid in ids[1:]:
                if visao.canonico('ponto', raiz) == visao.canonico('ponto', pid):
                    continue
                a, b = sorted((membros[raiz], membros[pid]))
                # Decisões humanas de qualquer regra prevalecem sobre a recuperação.
                if (a,b) in humanos:
                    continue
                obs = {'escopo': 'ponto', 'aplicada_em': agora,
                       'entidades': {'ponto': {str(membros[raiz]): [raiz], str(membros[pid]): [pid]}}}
                ea, eb = instrumentos[a], instrumentos[b]
                if len(ea) == len(eb) == 1:
                    ia, ib = next(iter(ea)), next(iter(eb))
                    if (ea[ia] == eb[ib] and ea[ia][0] and not dedup.serie_generica(ea[ia][0])
                            and not visao.separados('equipamento', ia, ib)):
                        obs['escopo'] = 'ambos'
                        obs['entidades']['equipamento'] = {str(a): [ia], str(b): [ib]}
                propostas.setdefault((a,b), (valor, fid, obs))
        candidatos = [(a,b,regra,1,'pendente',agora,
                       json.dumps({'regra':versao,'chave':valor,'fonte_id':fid}))
                      for (a,b),(valor,fid,obs) in propostas.items()]
        criados = _lote(conn, 'CANDIDATO_DUPLICIDADE',
                       ('registro_a_id','registro_b_id','regra_id','score','estado','gerado_em','evidencias_resumo'),
                       candidatos, retorno=' RETURNING id,registro_a_id,registro_b_id')
        decisoes = [(r[0],'unificar',versao,
                     'Identidade e local exatos na recoleta ou instrumento já reconhecido no mesmo local.',
                     agora,propostas[(r[1],r[2])][2]['escopo'],json.dumps(propostas[(r[1],r[2])][2])) for r in criados]
        gravadas = _lote(conn, 'DECISAO_DUPLICIDADE',
                         ('candidato_id','decisao','ator','fundamentacao','decidida_em','escopo','observacoes'),
                         decisoes, retorno=' RETURNING id,candidato_id')
        pares = {r[0]: (r[1], r[2]) for r in criados}
        decisoes_identidade.registrar_entidades(conn, [
            (did, propostas[pares[cid]][2]['entidades']) for did, cid in gravadas])
        decisoes_identidade.registrar_aplicacoes(conn, [(did, agora, versao) for did, _ in gravadas])
        visao_final = identidade.VisaoCanonica(conn)
        # Todos os vínculos originais ficam intactos. A projeção canônica
        # usa as decisões e os membros completos de cada grupo.
        for tipo, (tabela, coluna) in identidade.TIPOS.items():
            vinculos = []
            for decisao in visao_final.decisoes:
                for rid, ids in decisao['entidades'].get(tipo,{}).items():
                    vinculos.extend((int(rid),visao_final.canonico(tipo,pid),decisao['id']) for pid in ids)
            _lote(conn,tabela,('registro_id',coluna,'decisao_id'),vinculos,
                  conflito=' ON CONFLICT DO NOTHING')
        chaves = bloqueadas
        for (fid, valor), membros in grupos.items():
            canonicos = {visao_final.canonico('ponto', pid) for pid in membros}
            if fid is not None:
                canonico = next(iter(canonicos)) if len(canonicos) == 1 else None
                chaves.append((fid, valor, canonico))
                if somente_local_inmetro and canonico is not None:
                    _completar_local(conn, membros, locais[(fid, valor)])
        _lote(conn,'IDENTIDADE_COLETA_PONTO',('fonte_id','chave','ponto_id'),chaves,
              conflito=' ON CONFLICT DO NOTHING')
        anteriores = {}
        eventos = []
        for pid, fonte, rid, quando, dados in historico:
            pid = visao_final.canonico('ponto',pid)
            k = (pid,fonte)
            antes = anteriores.get(k)
            if antes == dados:
                continue
            campos = json.dumps({'antes':antes,'depois':dados,'registro_fonte_id':rid},
                                ensure_ascii=False, default=str)
            eventos.append((pid,fonte,quando,'editado' if antes else 'criado',MOTIVO_HISTORICO,campos))
            anteriores[k] = dados
        _lote(conn,'RADAR_ALTERACAO',('ponto_id','quem_rotulo','quando','tipo','motivo','campos_json'),eventos)
        quantidade = len(criados)
        trechos = 0 if somente_local_inmetro else recuperar_trechos(conn)
    return {'pontos': quantidade, 'trechos': trechos, 'ja_aplicado': False}


def recuperar_trechos(conn):
    grupos = defaultdict(list)
    for r in conn.execute('''SELECT t.*, rf.fonte_id FROM TRECHO_ELEGIVEL t
        JOIN REGISTRO_FONTE r ON r.id=t.registro_fonte_id
        JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
        WHERE t.uf_sigla IS NOT NULL AND t.km_inicio IS NOT NULL AND t.km_fim IS NOT NULL
        AND NOT EXISTS(SELECT 1 FROM TRECHO_VERTICE v WHERE v.trecho_id=t.id)
        ORDER BY t.id'''):
        k = tuple(r[x] for x in ('fonte_id','via_id','uf_sigla','km_inicio','km_fim',
                                 'sentido_id','criterio_inclusao','vigencia_inicio','vigencia_fim','situacao'))
        grupos[k].append((r['id'], r['registro_fonte_id']))
    total = 0
    for membros in grupos.values():
        for tid, rid in membros:
            conn.execute('INSERT OR IGNORE INTO VINCULO_REGISTRO_TRECHO(registro_id,trecho_id) VALUES (?,?)',
                         (rid, membros[0][0]))
            total += tid != membros[0][0]
    return total
