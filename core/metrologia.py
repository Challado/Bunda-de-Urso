"""Juncao cadastral de verificacoes oficiais entre observacoes do instrumento.

Nao funde pontos nem reescreve instalacoes: a serie publicada, o municipio e
o tipo delimitam a juncao. Fabricante/modelo conhecidos e decisoes explicitas
de separacao continuam prevalecendo sobre coincidencias de serie.
"""
from collections import defaultdict
import re

from . import db
from .dedup import normalizar_serie, normalizar_texto, serie_generica


_RELACIONADOS_SQL = """
SELECT DISTINCT origem.id AS origem_id, e.id, p.id AS ponto_id, e.modelo_id, vm.registro_fonte_id,
       mo.nome_modelo AS modelo_origem, fo.nome AS fabricante_origem,
       me.nome_modelo AS modelo, fe.nome AS fabricante
FROM EQUIPAMENTO origem
JOIN EQUIPAMENTO e ON UPPER(TRIM(e.numero_serie)) = UPPER(TRIM(origem.numero_serie))
                  AND e.tipo_radar_id = origem.tipo_radar_id AND e.id <> origem.id
JOIN INSTALACAO io ON io.equipamento_id = origem.id
JOIN PONTO_FISCALIZACAO po ON po.id = io.ponto_id
JOIN INSTALACAO i ON i.equipamento_id = e.id
JOIN PONTO_FISCALIZACAO p ON p.id = i.ponto_id AND p.municipio_id = po.municipio_id
JOIN VINCULO_REGISTRO_EQUIPAMENTO vo ON vo.equipamento_id = origem.id AND vo.decisao_id IS NULL
JOIN REGISTRO_FONTE_DETALHE ro ON ro.id = vo.registro_id
JOIN ARTEFATO_COLETA ao ON ao.id = ro.artefato_id
JOIN RECURSO_FONTE rfo ON rfo.id = ao.recurso_id
JOIN FONTE f_o ON f_o.id = rfo.fonte_id
JOIN NATUREZA_FONTE no ON no.id = f_o.natureza_id AND no.codigo = 'oficial'
JOIN VERIFICACAO_METROLOGICA vm ON vm.equipamento_id = e.id
JOIN REGISTRO_FONTE_DETALHE r ON r.id = vm.registro_fonte_id
JOIN ARTEFATO_COLETA a ON a.id = r.artefato_id
JOIN RECURSO_FONTE rf ON rf.id = a.recurso_id
JOIN FONTE f ON f.id = rf.fonte_id AND f.id <> f_o.id
JOIN NATUREZA_FONTE n ON n.id = f.natureza_id AND n.codigo = 'oficial'
LEFT JOIN MODELO_EQUIPAMENTO mo ON mo.id = origem.modelo_id
LEFT JOIN ORGANIZACAO fo ON fo.id = mo.fabricante_id
LEFT JOIN MODELO_EQUIPAMENTO me ON me.id = e.modelo_id
LEFT JOIN ORGANIZACAO fe ON fe.id = me.fabricante_id
WHERE origem.id IN ({ids})
"""


def _numeros_inmetro(conn, ids):
    """Números oficiais por instrumento, inclusive os publicados no ponto."""
    rows = db.consultar_ids(conn, """
        WITH alvos AS MATERIALIZED (SELECT id FROM EQUIPAMENTO WHERE id IN ({ids})),
        vinculos AS (
            SELECT v.equipamento_id, v.identificador_id FROM IDENTIFICADOR_EQUIPAMENTO v
            JOIN alvos a ON a.id=v.equipamento_id
            UNION
            SELECT i.equipamento_id, ip.identificador_id FROM INSTALACAO i
            JOIN alvos a ON a.id=i.equipamento_id
            JOIN IDENTIFICADOR_PONTO ip ON ip.ponto_id=i.ponto_id
        )
        SELECT v.equipamento_id, ie.valor FROM vinculos v
        JOIN IDENTIFICADOR_EXTERNO ie ON ie.id=v.identificador_id
        JOIN TIPO_IDENTIFICADOR ti ON ti.id=ie.tipo_identificador_id AND ti.codigo='numero_inmetro'
        JOIN FONTE f ON f.id=ie.fonte_id
        JOIN NATUREZA_FONTE n ON n.id=f.natureza_id AND n.codigo='oficial'
    """, ids)
    numeros = {eid: set() for eid in ids}
    for eid, valor in rows:
        texto = str(valor or '').strip()
        if re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', texto):
            numero = texto.replace('.', '').lstrip('0')
            if numero:
                numeros[eid].add(numero)
    return numeros


def numeros_inmetro(conn, eid):
    return _numeros_inmetro(conn, (eid,))[eid]


def _modelos_sem_conflito(rows):
    modelos, fabricantes = set(), set()
    for row in rows:
        for chave, conjunto in (("modelo", modelos), ("modelo_origem", modelos),
                                ("fabricante", fabricantes), ("fabricante_origem", fabricantes)):
            valor = normalizar_texto(row[chave])
            if valor and valor != "DESCONHECIDO":
                conjunto.add(valor)
    return len(modelos) <= 1 and len(fabricantes) <= 1


def equipamentos_relacionados_em_lote(conn, series, visao):
    """Para cada instrumento, encontre os registros metrológicos compatíveis."""
    from . import governanca

    series = {eid: normalizar_serie(serie) for eid, serie in series.items()}
    series = {eid: serie for eid, serie in series.items()
              if serie and serie not in ("0", "DESCONHECIDO", "NAOINFORMADO")}
    numeros = _numeros_inmetro(conn, series)
    alvos = {eid for eid, serie in series.items() if not serie_generica(serie)
             or (serie.isdigit() and len(numeros[eid]) == 1)}
    if not alvos:
        return {}
    clausulas, params = governanca.clausulas_consulta(conn)
    sql = _RELACIONADOS_SQL + (" AND " + " AND ".join(clausulas) if clausulas else "")
    candidatos = defaultdict(list)
    for row in db.consultar_ids(conn, sql + " ORDER BY origem.id, e.id, p.id", alvos, params):
        candidatos[row["origem_id"]].append(row)
    candidatos = {eid: rows for eid, rows in candidatos.items() if _modelos_sem_conflito(rows)}
    destinos = {row["id"] for rows in candidatos.values() for row in rows}
    numeros.update(_numeros_inmetro(conn, destinos - numeros.keys()))
    visao.precarregar("equipamento", destinos)
    visao.precarregar_separacoes("equipamento", candidatos)

    resultado = {}
    for eid, rows in candidatos.items():
        origem_inmetro = numeros[eid]
        curta = series[eid].isdigit() and len(series[eid]) <= 4
        membros = set(visao.membros("equipamento", eid))
        relacionados = {}
        for row in rows:
            outro = row["id"]
            destino_inmetro = numeros[outro]
            # Serie curta so sustenta a juncao com corroboracao do numero oficial.
            if (len(origem_inmetro) > 1 or len(destino_inmetro) > 1
                    or (origem_inmetro and destino_inmetro and origem_inmetro != destino_inmetro)
                    or (curta and (len(origem_inmetro) != 1 or origem_inmetro != destino_inmetro))):
                continue
            if outro not in membros and not visao.separados("equipamento", eid, outro):
                relacionados.setdefault(outro, set()).add(row["registro_fonte_id"])
        if relacionados:
            resultado[eid] = relacionados
    return resultado


def equipamentos_relacionados(conn, eid, visao):
    serie = db.scalar(conn, "SELECT numero_serie FROM EQUIPAMENTO WHERE id=?", (eid,))
    return equipamentos_relacionados_em_lote(conn, {eid: serie}, visao).get(eid, {})


def _sentidos_por_ponto(conn, ids):
    sentidos = defaultdict(set)
    for pid, codigo in db.consultar_ids(conn, """
        SELECT f.ponto_id, s.codigo FROM FAIXA_FISCALIZACAO f
        JOIN SENTIDO s ON s.id=f.sentido_id
        WHERE f.ponto_id IN ({ids}) AND s.codigo IN ('crescente','decrescente')
    """, ids):
        sentidos[pid].add(codigo)
    return sentidos


def _velocidades(conn, pid):
    return {r[0] for r in conn.execute("SELECT l.velocidade_kmh FROM LIMITE_VELOCIDADE l "
        "LEFT JOIN FAIXA_FISCALIZACAO f ON f.id=l.faixa_id WHERE l.ponto_id=? OR f.ponto_id=?", (pid,pid))}


def correspondencias_por_local(conn, pid, visao):
    """Sugestao cadastral explicita; nao afirma identidade fisica nem move FKs.

    Exige marco e sentido exatos e usa a velocidade nominal como indício cadastral.
    Mais de um instrumento compativel permanece ambiguo; nenhuma serie e copiada.
    """
    from . import governanca
    from .equipamentos import modelos_por_id, modelos_publicados_compativeis, serie_valida
    from .identidade import objeto
    res = {'estado':'dados_insuficientes', 'criterio':'municipio_rodovia_km_sentido_velocidade',
           'candidatos':[], 'registros_relacionados':[], 'divergencias':[]}
    origem = db.query_one(conn, 'SELECT * FROM PONTO_FISCALIZACAO WHERE id=?', (pid,))
    if origem is None or any(origem[c] is None for c in ('municipio_id','via_id','km')):
        return res
    oficial = db.scalar(conn, """SELECT 1 FROM VINCULO_REGISTRO_PONTO vp
        JOIN REGISTRO_FONTE_DETALHE r ON r.id=vp.registro_id JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id JOIN FONTE f ON f.id=rf.fonte_id
        JOIN NATUREZA_FONTE n ON n.id=f.natureza_id AND n.codigo='oficial'
        WHERE vp.ponto_id=? AND vp.decisao_id IS NULL LIMIT 1""", (pid,))
    if not oficial:
        return res
    originais = db.query_all(conn, 'SELECT DISTINCT e.* FROM EQUIPAMENTO e JOIN INSTALACAO i ON i.equipamento_id=e.id WHERE i.ponto_id=?', (pid,))
    if not originais or any(serie_valida(e['numero_serie']) for e in originais):
        res['estado'] = 'identificacao_disponivel'
        return res
    sentidos, velocidades = _sentidos_por_ponto(conn, [pid])[pid], _velocidades(conn,pid)
    if len(sentidos)!=1 or len(velocidades)!=1:
        return res
    clausulas, params = governanca.clausulas_consulta(conn)
    sql = """SELECT DISTINCT p.id AS ponto_id,e.id AS equipamento_id,e.numero_serie,e.modelo_id,e.tipo_radar_id,r.id AS registro_id
        FROM PONTO_FISCALIZACAO p JOIN INSTALACAO i ON i.ponto_id=p.id
        JOIN EQUIPAMENTO e ON e.id=i.equipamento_id
        JOIN VINCULO_REGISTRO_EQUIPAMENTO ve ON ve.equipamento_id=e.id AND ve.decisao_id IS NULL
        JOIN REGISTRO_FONTE_DETALHE r ON r.id=ve.registro_id JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id JOIN FONTE f ON f.id=rf.fonte_id
        JOIN NATUREZA_FONTE n ON n.id=f.natureza_id AND n.codigo='oficial'
        WHERE p.municipio_id=? AND p.via_id=? AND p.km=? AND p.id<>? AND f.nome LIKE 'INMETRO%'
          AND EXISTS (SELECT 1 FROM VELOCIDADE_NOMINAL_INSTRUMENTO v
                      WHERE v.registro_id=r.id AND v.velocidade_kmh=?)
        """ + (' AND '+' AND '.join(clausulas) if clausulas else '')
    rows = db.query_all(conn,sql,[origem['municipio_id'],origem['via_id'],origem['km'],pid,next(iter(velocidades))]+params)
    sentidos_candidatos = _sentidos_por_ponto(conn, (row["ponto_id"] for row in rows))
    visao.precarregar("ponto", (row["ponto_id"] for row in rows))
    visao.precarregar("equipamento", [r["equipamento_id"] for r in rows] + [r["id"] for r in originais])
    if rows:
        visao.precarregar_separacoes("ponto", [pid])
        visao.precarregar_separacoes("equipamento", [r["id"] for r in originais])
    modelos = modelos_por_id(conn, {r["modelo_id"] for r in [*rows, *originais]} - {None}) if rows else {}
    candidatos = {}
    desconhecido = db.domain_id(conn,'TIPO_RADAR','desconhecido',criar=False)
    for row in rows:
        eid, outro = visao.canonico('equipamento',row['equipamento_id']),row['ponto_id']
        if (not serie_valida(row['numero_serie']) or sentidos_candidatos[outro]!=sentidos
                or visao.separados('ponto',pid,outro)
                or any(visao.separados('equipamento',e['id'],eid)
                       or (e['tipo_radar_id']!=desconhecido and e['tipo_radar_id']!=row['tipo_radar_id'])
                       or not modelos_publicados_compativeis(modelos.get(e['modelo_id']), modelos.get(row['modelo_id'])) for e in originais)):
            continue
        c = candidatos.setdefault(eid, {'equipamento_id':'E-%d'%eid,'ponto_id':'P-%d'%outro,
                    'numero_serie':row['numero_serie'],'registros_origem':[],'identidade_fisica_confirmada':False})
        if row['registro_id'] not in c['registros_origem']:
            c['registros_origem'].append(row['registro_id'])
    res['candidatos'] = list(candidatos.values())
    res['estado'] = 'compativel' if len(candidatos)==1 else 'ambigua' if candidatos else 'nao_relacionado'
    res['registros_relacionados'] = sorted({r for c in candidatos.values() for r in c['registros_origem']})
    if len(candidatos)!=1:
        return res
    # Outra publicacao oficial com a mesma serie declarada no mesmo marco pode
    # contradizer o estado operacional; nao substituir a fonte do ponto.
    c = next(iter(candidatos.values()))
    estado = db.scalar(conn,'SELECT codigo FROM SITUACAO_OPERACIONAL WHERE id=?',(origem['situacao_operacional_id'],))
    sql = """SELECT DISTINCT p.id AS ponto_id,p.situacao_operacional_id,r.id,pf.payload_original,f.nome
        FROM PONTO_FISCALIZACAO p JOIN VINCULO_REGISTRO_PONTO vp ON vp.ponto_id=p.id AND vp.decisao_id IS NULL
        JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
        JOIN PAYLOAD_FONTE pf ON pf.hash_registro=r.hash_registro
        JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id JOIN FONTE f ON f.id=rf.fonte_id
        JOIN NATUREZA_FONTE n ON n.id=f.natureza_id AND n.codigo='oficial'
        WHERE p.municipio_id=? AND p.via_id=? AND p.km=? AND p.id<>? AND pf.serie_cadastral=?
        """ + (' AND '+' AND '.join(clausulas) if clausulas else '')
    serie = c['numero_serie'].strip().upper()
    divergencias = db.query_all(conn, sql, [origem['municipio_id'], origem['via_id'], origem['km'], pid, serie] + params)
    sentidos_divergencias = _sentidos_por_ponto(conn, (row['ponto_id'] for row in divergencias))
    estados = dict(db.consultar_ids(conn, "SELECT id, codigo FROM SITUACAO_OPERACIONAL WHERE id IN ({ids})",
                                    {row['situacao_operacional_id'] for row in divergencias} - {None}))
    for row in divergencias:
        if sentidos_divergencias[row['ponto_id']] != sentidos:
            continue
        res['registros_relacionados'].append(row['id'])
        outro_estado = estados.get(row['situacao_operacional_id'])
        if estado not in (None,'desconhecido') and outro_estado not in (None,'desconhecido',estado):
            bruto = objeto(row['payload_original'])
            res['divergencias'].append({'campo':'situacao_operacional','valor_principal':estado,
                'valor_correspondente':outro_estado,'valor_publicado':bruto.get('ESTADO') or bruto.get('situacao'),
                'ponto_origem_id':'P-%d'%row['ponto_id'],'registro_id':row['id'],'fonte':row['nome']})
    res['registros_relacionados'] = sorted(set(res['registros_relacionados']))
    return res
