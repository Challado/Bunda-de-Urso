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
SELECT DISTINCT par.origem_id, par.destino_id AS id, p.id AS ponto_id, par.modelo_id, par.registro_fonte_id,
       mo.nome_modelo AS modelo_origem, fo.nome AS fabricante_origem,
       me.nome_modelo AS modelo, fe.nome AS fabricante
FROM pares_serie par
{juncao} INSTALACAO io ON io.equipamento_id=par.origem_id
{juncao} PONTO_FISCALIZACAO po ON po.id = io.ponto_id
{juncao} INSTALACAO i ON i.equipamento_id=par.destino_id
{juncao} PONTO_FISCALIZACAO p ON p.id = i.ponto_id AND p.municipio_id = po.municipio_id
{juncao} VINCULO_REGISTRO_EQUIPAMENTO vo ON vo.equipamento_id=par.origem_id AND vo.decisao_id IS NULL
{juncao} REGISTRO_FONTE ro ON ro.id = vo.registro_id
{juncao} ARTEFATO_COLETA ao ON ao.id = ro.artefato_id
{juncao} RECURSO_FONTE rfo ON rfo.id = ao.recurso_id
{juncao} FONTE f_o ON f_o.id = rfo.fonte_id
{juncao} NATUREZA_FONTE no ON no.id = f_o.natureza_id AND no.codigo = 'oficial'
{juncao} REGISTRO_FONTE r ON r.id=par.registro_fonte_id
{juncao} ARTEFATO_COLETA a ON a.id = r.artefato_id
{juncao} RECURSO_FONTE rf ON rf.id = a.recurso_id
{juncao} FONTE f ON f.id = rf.fonte_id AND f.id <> f_o.id
{juncao} NATUREZA_FONTE n ON n.id = f.natureza_id AND n.codigo = 'oficial'
LEFT JOIN MODELO_EQUIPAMENTO mo ON mo.id=par.modelo_origem_id
LEFT JOIN ORGANIZACAO fo ON fo.id = mo.fabricante_id
LEFT JOIN MODELO_EQUIPAMENTO me ON me.id=par.modelo_id
LEFT JOIN ORGANIZACAO fe ON fe.id = me.fabricante_id
"""


_NUMEROS_SQL = """
        WITH alvos_numero AS MATERIALIZED (SELECT id FROM EQUIPAMENTO WHERE id IN ({ids})),
        vinculos AS (
            SELECT v.equipamento_id, v.identificador_id FROM IDENTIFICADOR_EQUIPAMENTO v
            JOIN alvos_numero a ON a.id=v.equipamento_id
            UNION
            SELECT i.equipamento_id, ip.identificador_id FROM INSTALACAO i
            JOIN alvos_numero a ON a.id=i.equipamento_id
            JOIN IDENTIFICADOR_PONTO ip ON ip.ponto_id=i.ponto_id
        )
        SELECT v.equipamento_id, ie.valor FROM vinculos v
        JOIN IDENTIFICADOR_EXTERNO ie ON ie.id=v.identificador_id
        JOIN TIPO_IDENTIFICADOR ti ON ti.id=ie.tipo_identificador_id AND ti.codigo='numero_inmetro'
        JOIN FONTE f ON f.id=ie.fonte_id
        JOIN NATUREZA_FONTE n ON n.id=f.natureza_id AND n.codigo='oficial'
    """


def _numeros_inmetro(conn, ids):
    return _numeros(ids, db.consultar_ids(conn, _NUMEROS_SQL, ids))


def _numeros(ids, rows):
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


def incluir_relacoes(q, ids, cond):
    # A página é o lado externo. Evite juntar todo o cadastro consigo
    # mesmo (inclusive as séries vazias) antes de olhar os instrumentos.
    mesma_serie = """UPPER(TRIM(e.numero_serie))=UPPER(TRIM(origem.numero_serie))
        AND e.tipo_radar_id=origem.tipo_radar_id AND e.id<>origem.id"""
    candidatos = f"""
        SELECT e.id,e.modelo_id,vm.registro_fonte_id
        FROM EQUIPAMENTO e JOIN VERIFICACAO_METROLOGICA vm ON vm.equipamento_id=e.id
        WHERE {mesma_serie}
    """
    if q.postgres:
        pares = f"JOIN LATERAL ({candidatos} OFFSET 0) dest ON true"
    else:
        # CROSS JOIN fixa a ordem no SQLite. Com ANALYZE ele pode começar
        # pelos artefatos e percorrer registros mesmo com a página vazia.
        pares = f"""
            CROSS JOIN EQUIPAMENTO e ON {mesma_serie}
            CROSS JOIN VERIFICACAO_METROLOGICA vm ON vm.equipamento_id=e.id
        """
    destino = ("dest.id AS destino_id,dest.modelo_id,dest.registro_fonte_id" if q.postgres
               else "e.id AS destino_id,e.modelo_id,vm.registro_fonte_id")
    q.definir("pares_serie", f"""
        SELECT origem.id AS origem_id,origem.modelo_id AS modelo_origem_id,{destino}
        FROM ({ids}) alvo JOIN EQUIPAMENTO origem ON origem.id=alvo.id
        {pares}
        WHERE TRIM(origem.numero_serie)<>''
    """)
    q.definir("relacionados", _RELACIONADOS_SQL.format(juncao="JOIN" if q.postgres else "CROSS JOIN")
              + (" WHERE " + " AND ".join(cond) if cond else ""))
    q.incluir("rel", "SELECT * FROM relacionados ORDER BY origem_id,id,ponto_id",
              "origem_id id ponto_id modelo_id registro_fonte_id modelo_origem fabricante_origem modelo fabricante")
    q.definir("examinados", ids + " UNION SELECT id FROM relacionados")
    todos = "SELECT id FROM examinados"
    q.incluir("num", _NUMEROS_SQL.format(ids=todos), "equipamento_id valor")
    return todos


def relacoes(linhas, visao, series=None):
    from .leitura_sql import agrupar

    if series is None:
        series = {e["equipamento_id"]: e["numero_serie"] for e in linhas["eq"]}
    destinos = {r["id"] for r in linhas["rel"]}
    numeros = _numeros(destinos | series.keys(),
                       ((r["equipamento_id"], r["valor"]) for r in linhas["num"]))
    series = _series(series)
    return _relacionar(series, numeros, agrupar(linhas["rel"], "origem_id"), visao)


def equipamentos_relacionados_em_lote(conn, series, visao):
    return _consultar_relacoes(conn, series, series)


def _consultar_relacoes(conn, ids, series=None):
    from . import consultas
    from .leitura_sql import Leitura

    q = Leitura(conn)
    publicacao = db.publicacao(conn)
    q.definir("entrada", *db.entrada_ids(conn, ids))
    if series is None:
        q.incluir("eq", "SELECT id AS equipamento_id,numero_serie FROM EQUIPAMENTO WHERE id IN (SELECT id FROM entrada)",
                  "equipamento_id numero_serie")
    todos = incluir_relacoes(q, "SELECT id FROM entrada", consultas._visibilidade(publicacao))
    consultas._incluir_mapa(q, "equipamento", todos)
    linhas = q.executar()
    return relacoes(linhas, consultas._Identidades(linhas), series)


def _series(series):
    series = {eid: normalizar_serie(serie) for eid, serie in series.items()}
    series = {eid: serie for eid, serie in series.items()
              if serie and serie not in ("0", "DESCONHECIDO", "NAOINFORMADO")}
    return series


def _alvos(series, numeros):
    return {eid for eid, serie in series.items() if not serie_generica(serie)
             or (serie.isdigit() and len(numeros[eid]) == 1)}


def _relacionar(series, numeros, candidatos, visao):
    alvos = _alvos(series, numeros)
    candidatos = {eid: rows for eid, rows in candidatos.items() if eid in alvos and _modelos_sem_conflito(rows)}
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
    return _consultar_relacoes(conn, (eid,)).get(eid, {})


def incluir_correspondencias(q, pid, clausulas):
    """Restrinja as evidências ao mesmo marco e à velocidade publicada."""
    cond = (" AND " + " AND ".join(clausulas)) if clausulas else ""
    q.definir("origem", """
        SELECT p.id,p.municipio_id,p.via_id,p.km,s.codigo AS situacao
        FROM PONTO_FISCALIZACAO p LEFT JOIN SITUACAO_OPERACIONAL s ON s.id=p.situacao_operacional_id
        WHERE p.id=? AND p.municipio_id IS NOT NULL AND p.via_id IS NOT NULL AND p.km IS NOT NULL
          AND EXISTS (SELECT 1 FROM VINCULO_REGISTRO_PONTO v
                      JOIN REGISTRO_FONTE_OFICIAL o ON o.registro_id=v.registro_id
                      WHERE v.ponto_id=p.id AND v.decisao_id IS NULL)
    """, [pid])
    q.incluir("origem", "SELECT id,situacao FROM origem", "id situacao")
    # No SQLite a origem tem no máximo uma linha. Fixe esse lado externo
    # para buscar instalações, marcos e registros pelos respectivos índices.
    juncao = "JOIN" if q.postgres else "CROSS JOIN"
    q.definir("originais", f"""
        SELECT DISTINCT e.id,e.numero_serie,e.tipo_radar_id,e.modelo_id
        FROM origem o {juncao} INSTALACAO i ON i.ponto_id=o.id {juncao} EQUIPAMENTO e ON e.id=i.equipamento_id
    """)
    q.incluir("originais", "SELECT * FROM originais", "id numero_serie tipo_radar_id modelo_id")
    if q.postgres:
        velocidades = """
            SELECT DISTINCT l.velocidade_kmh FROM LIMITE_VELOCIDADE l
            LEFT JOIN FAIXA_FISCALIZACAO f ON f.id=l.faixa_id
            JOIN origem o ON o.id=COALESCE(l.ponto_id,f.ponto_id)
        """
    else:
        velocidades = """
            SELECT l.velocidade_kmh FROM origem o CROSS JOIN LIMITE_VELOCIDADE l ON l.ponto_id=o.id
            UNION
            SELECT l.velocidade_kmh FROM origem o CROSS JOIN FAIXA_FISCALIZACAO f ON f.ponto_id=o.id
            CROSS JOIN LIMITE_VELOCIDADE l ON l.faixa_id=f.id WHERE l.ponto_id IS NULL
        """
    q.definir("velocidades", velocidades)
    q.incluir("velocidades", "SELECT * FROM velocidades", "velocidade_kmh")
    q.definir("marcos", f"""
        SELECT p.id,s.codigo AS situacao FROM origem o
        {juncao} PONTO_FISCALIZACAO p ON p.municipio_id=o.municipio_id
            AND p.via_id=o.via_id AND p.km=o.km AND p.id<>o.id
        LEFT JOIN SITUACAO_OPERACIONAL s ON s.id=p.situacao_operacional_id WHERE 1=1
    """ + cond)
    q.definir("locais", f"""
        SELECT DISTINCT p.id AS ponto_id,e.id AS equipamento_id,e.numero_serie,e.modelo_id,
               e.tipo_radar_id,r.id AS registro_id
        FROM marcos p {juncao} INSTALACAO i ON i.ponto_id=p.id
        {juncao} EQUIPAMENTO e ON e.id=i.equipamento_id
        {juncao} VINCULO_REGISTRO_EQUIPAMENTO ve ON ve.equipamento_id=e.id AND ve.decisao_id IS NULL
        {juncao} REGISTRO_FONTE r ON r.id=ve.registro_id {juncao} ARTEFATO_COLETA a ON a.id=r.artefato_id
        {juncao} RECURSO_FONTE rf ON rf.id=a.recurso_id {juncao} FONTE f ON f.id=rf.fonte_id
        {juncao} REGISTRO_FONTE_OFICIAL ofi ON ofi.registro_id=r.id
        WHERE f.nome LIKE 'INMETRO%' AND (SELECT count(*) FROM velocidades)=1
          AND EXISTS (SELECT 1 FROM VELOCIDADE_NOMINAL_INSTRUMENTO v
                      {juncao} velocidades l ON l.velocidade_kmh=v.velocidade_kmh WHERE v.registro_id=r.id)
    """)
    q.incluir("locais", "SELECT * FROM locais ORDER BY ponto_id,equipamento_id,registro_id",
              "ponto_id equipamento_id numero_serie modelo_id tipo_radar_id registro_id")
    q.definir("outras", f"""
        SELECT DISTINCT p.id AS ponto_id,p.situacao,r.id,pf.payload_original,f.nome,pf.serie_cadastral
        FROM marcos p {juncao} VINCULO_REGISTRO_PONTO vp ON vp.ponto_id=p.id AND vp.decisao_id IS NULL
        {juncao} REGISTRO_FONTE r ON r.id=vp.registro_id
        {juncao} PAYLOAD_FONTE pf ON pf.hash_registro=r.hash_registro
        {juncao} ARTEFATO_COLETA a ON a.id=r.artefato_id
        {juncao} RECURSO_FONTE rf ON rf.id=a.recurso_id {juncao} FONTE f ON f.id=rf.fonte_id
        {juncao} REGISTRO_FONTE_OFICIAL ofi ON ofi.registro_id=r.id
        WHERE pf.serie_cadastral IN (SELECT upper(trim(numero_serie)) FROM locais)
    """)
    q.incluir("outras", "SELECT * FROM outras ORDER BY id", "ponto_id situacao id payload_original nome serie_cadastral")
    q.incluir("sentidos", """
        SELECT f.ponto_id, s.codigo FROM FAIXA_FISCALIZACAO f JOIN SENTIDO s ON s.id=f.sentido_id
        WHERE f.ponto_id IN (SELECT id FROM origem UNION SELECT id FROM marcos)
          AND s.codigo IN ('crescente','decrescente')""", "ponto_id codigo")
    q.incluir("modelos", """
        SELECT m.id,m.nome_modelo,o.nome AS fabricante,m.tecnologia_id,m.registro_aprovacao_inmetro,
               m.portaria_aprovacao_modelo FROM MODELO_EQUIPAMENTO m
        LEFT JOIN ORGANIZACAO o ON o.id=m.fabricante_id
        WHERE m.id IN (SELECT modelo_id FROM originais UNION SELECT modelo_id FROM locais)
    """, "id nome_modelo fabricante tecnologia_id registro_aprovacao_inmetro portaria_aprovacao_modelo")
    q.incluir("desconhecido", "SELECT id FROM TIPO_RADAR WHERE codigo='desconhecido'", "id")


def correspondencias_por_local(linhas, pid, visao):
    from .equipamentos import modelos_publicados_compativeis, serie_valida
    from .identidade import objeto
    res = {'estado':'dados_insuficientes', 'criterio':'municipio_rodovia_km_sentido_velocidade',
           'candidatos':[], 'registros_relacionados':[], 'divergencias':[]}
    if not linhas["origem"]:
        return res
    originais = linhas["originais"]
    if not originais or any(serie_valida(e['numero_serie']) for e in originais):
        res['estado'] = 'identificacao_disponivel'
        return res
    sentidos_candidatos = defaultdict(set)
    for r in linhas["sentidos"]:
        sentidos_candidatos[r["ponto_id"]].add(r["codigo"])
    sentidos = sentidos_candidatos[pid]
    if len(sentidos)!=1 or len(linhas["velocidades"])!=1:
        return res
    modelos = {r["id"]: r for r in linhas["modelos"]}
    desconhecido = next((r["id"] for r in linhas["desconhecido"]), None)
    candidatos = {}
    for row in linhas["locais"]:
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
    estado = linhas["origem"][0]["situacao"]
    serie = c['numero_serie'].strip().upper()
    for row in linhas["outras"]:
        if row["serie_cadastral"] != serie or sentidos_candidatos[row["ponto_id"]] != sentidos:
            continue
        res['registros_relacionados'].append(row['id'])
        outro_estado = row['situacao']
        if estado not in (None,'desconhecido') and outro_estado not in (None,'desconhecido',estado):
            bruto = objeto(row['payload_original'])
            res['divergencias'].append({'campo':'situacao_operacional','valor_principal':estado,
                'valor_correspondente':outro_estado,'valor_publicado':bruto.get('ESTADO') or bruto.get('situacao'),
                'ponto_origem_id':'P-%d'%row['ponto_id'],'registro_id':row['id'],'fonte':row['nome']})
    res['registros_relacionados'] = sorted(set(res['registros_relacionados']))
    return res
