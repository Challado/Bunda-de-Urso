# -*- coding: utf-8 -*-
"""Consultas read-only sobre o banco local (spec 9, 11, 14).

Duas fases: bounding box em SQL + Haversine na aplicacao (sem PostGIS).
LIMIT so depois do calculo de distancia (spec 9.4).
Enriquecimentos usam LEFT JOIN: dado complementar ausente nao elimina o principal.
"""
import datetime
import json
import sqlite3
from collections import defaultdict

from . import db as dbmod
from . import geo
from . import georesolver
from .identidade_leitura import IdentidadeSQL
from .identidade_sql import componentes
from .cobertura_sql import uf_sem_municipio

_UF_PUBLICADA_PONTO = """
    SELECT COALESCE(pf.uf_publicada_sigla, recurso.uf_publicacao_sigla)
    FROM VINCULO_REGISTRO_PONTO vp
    JOIN REGISTRO_FONTE rf ON rf.id=vp.registro_id
    JOIN PAYLOAD_FONTE pf ON pf.hash_registro=rf.hash_registro
    JOIN ARTEFATO_COLETA a ON a.id=rf.artefato_id
    JOIN RECURSO_FONTE recurso ON recurso.id=a.recurso_id
    WHERE vp.ponto_id=p.id AND vp.decisao_id IS NULL
      AND (pf.uf_publicada_sigla IS NOT NULL OR recurso.uf_publicacao_sigla IS NOT NULL)
    ORDER BY CASE WHEN pf.uf_publicada_sigla IS NOT NULL THEN 0 ELSE 1 END, rf.id LIMIT 1
"""
_UF_PONTO = "COALESCE(m.uf_sigla, (" + _UF_PUBLICADA_PONTO + "))"

_PONTO_SQL = f"""
SELECT p.id AS ponto_id, p.km AS km, p.tipo_pista AS tipo_pista,
       p.observacoes AS observacoes, p.inicio_operacao AS inicio_operacao,
       p.data_inativacao AS data_inativacao,
       pos.id AS posicao_id, pos.latitude AS latitude,
       pos.longitude AS longitude, pos.precisao_metros AS precisao_metros,
       pos.metodo_obtencao AS metodo_obtencao, pos.registro_fonte_id AS registro_posicao,
       qp.codigo AS qualidade,
       p.municipio_id AS codigo_ibge, m.nome AS municipio,
       {_UF_PONTO} AS uf,
       v.codigo AS via_codigo, v.nome AS via_nome, tv.codigo AS via_tipo,
       so.codigo AS situacao_operacional,
       en.id AS endereco_id, en.logradouro, en.numero AS endereco_numero,
       en.bairro, en.complemento, en.cep, en.ponto_referencia
FROM PONTO_FISCALIZACAO p
LEFT JOIN ENDERECO en ON en.id = p.endereco_id
LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id = p.posicao_id
LEFT JOIN QUALIDADE_POSICAO qp ON qp.id = pos.qualidade_posicao_id
LEFT JOIN MUNICIPIO m ON m.codigo_ibge = p.municipio_id
LEFT JOIN VIA v ON v.id = p.via_id
LEFT JOIN TIPO_VIA tv ON tv.id = v.tipo_via_id
LEFT JOIN SITUACAO_OPERACIONAL so ON so.id = p.situacao_operacional_id
"""


def _agrupar_ids(conn, sql, ids, coluna):
    grupos = defaultdict(list)
    for row in dbmod.consultar_ids(conn, sql, ids):
        grupos[row[coluna]].append(row)
    return grupos


def _bbox_clause(lat_min, lat_max, lon_min, lon_max, cruza):
    if cruza:
        lon_min_n = geo.normaliza_longitude(lon_min)
        lon_max_n = geo.normaliza_longitude(lon_max)
        return ("pos.latitude BETWEEN ? AND ? AND "
                "(pos.longitude >= ? OR pos.longitude <= ?)",
                [lat_min, lat_max, lon_min_n, lon_max_n])
    return ("pos.latitude BETWEEN ? AND ? AND pos.longitude BETWEEN ? AND ?",
            [lat_min, lat_max, lon_min, lon_max])


def _governanca_dos_pontos(conn, ids):
    """Campos de governanca do ponto (ou {} se a base ainda nao os tem)."""
    try:
        return {r["id"]: r for r in dbmod.consultar_ids(
            conn, "SELECT id, procedencia, verificacao_status, removido_em, "
            "motivo_remocao FROM PONTO_FISCALIZACAO WHERE id IN ({ids})", ids)}
    except sqlite3.OperationalError:
        return {}


def _filtros_extra(filtros, conn=None):
    clauses = []
    params = []
    if filtros.get("uf"):
        clauses.append(_UF_PONTO + " = ?")
        params.append(filtros["uf"].upper())
    if filtros.get("municipio_ibge"):
        clauses.append("p.municipio_id = ?")
        params.append(filtros["municipio_ibge"])
    if filtros.get("rodovia"):
        clauses.append("v.codigo = ?")
        params.append(filtros["rodovia"])
    if not filtros.get("incluir_inativos", False):
        clauses.append("(so.codigo IS NULL OR so.codigo <> 'inativo')")
    if filtros.get("registro_id"):
        clauses.append(
            "p.id IN (SELECT ponto_id FROM VINCULO_REGISTRO_PONTO WHERE registro_id = ?)")
        params.append(filtros["registro_id"])
    if filtros.get("tipo_radar"):
        clauses.append(
            "p.id IN (SELECT i.ponto_id FROM INSTALACAO i "
            "JOIN EQUIPAMENTO e ON e.id=i.equipamento_id "
            "JOIN TIPO_RADAR tr ON tr.id=e.tipo_radar_id WHERE tr.codigo = ?)")
        params.append(filtros["tipo_radar"])
    if filtros.get("sentido"):
        clauses.append(
            "p.id IN (SELECT f.ponto_id FROM FAIXA_FISCALIZACAO f "
            "JOIN SENTIDO s ON s.id=f.sentido_id WHERE s.codigo = ?)")
        params.append(filtros["sentido"])
    if filtros.get("modalidade"):
        clauses.append(
            "p.id IN (SELECT r.ponto_id FROM REGIME_FISCALIZACAO r "
            "JOIN MODALIDADE_FISCALIZACAO mf ON mf.id=r.modalidade_id "
            "WHERE mf.codigo = ?)")
        params.append(filtros["modalidade"])
    # GOVERNANCA: esconde removidos (tombstone) e desabilitados e, quando ha
    # uma decisao explicita de moderacao, pode preferir o colaborativo.
    # Proximidade sozinha nunca oculta o oficial. Bases antigas sao suportadas.
    if conn is not None:
        ##-- BUNDITA DE URSO #{8} -- Erro de governanca nao pode desativar silenciosamente os filtros de remocao. ##
        from . import governanca as _gov
        gclauses, gparams = _gov.clausulas_consulta(conn)
        clauses.extend(gclauses)
        params.extend(gparams)
    return clauses, params


def _pontos_inferidos_dentro(conn, lat, lon, raio, extra, params):
    """Pontos SEM posicao que ganham coordenada INFERIDA via (via, km).

    Le os pontos sem POSICAO_GEOGRAFICA mas com via + km, resolve o km pelo
    referenciamento linear (``core.georesolver``) e filtra por Haversine. So
    entram os que resolvem de forma inequivoca (``status == 'ok'``);
    ``ambiguo``/``fora_de_faixa``/``sem_calibracao`` NAO entram (nada e
    inventado). A coordenada sai marcada ``qualidade='inferida'`` /
    ``metodo_obtencao='linear_km'``.

    Devolve lista de ``(distancia_m, row)`` no mesmo formato de ``_PONTO_SQL``.
    """
    calibracao = georesolver.calibracao()
    vias_calibradas = [via for via, ancoras in calibracao.items() if len(ancoras) >= 2]
    if not vias_calibradas:
        return []
    sql = ("SELECT p.id AS ponto_id, v.codigo AS via_codigo, p.km AS km "
           "FROM PONTO_FISCALIZACAO p JOIN VIA v ON v.id=p.via_id "
           "LEFT JOIN SITUACAO_OPERACIONAL so ON so.id=p.situacao_operacional_id "
           "LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id "
           "WHERE v.codigo IN ({ids}) AND p.posicao_id IS NULL AND p.km IS NOT NULL")
    if extra:
        sql += " AND " + " AND ".join(extra)
    dentro = {}
    for c in dbmod.consultar_ids(conn, sql, vias_calibradas, params):
        try:
            res = georesolver.resolver(c["via_codigo"], c["km"],
                                       calibracao=calibracao)
        except (ValueError, TypeError):
            continue
        if res.get("status") != georesolver.STATUS_OK:
            continue                      # nao resolvido: nao entra
        rlat, rlon = res.get("lat"), res.get("lon")
        if rlat is None or rlon is None:
            continue
        dist = geo.haversine_m(lat, lon, rlat, rlon)
        if dist <= raio:
            dentro[c["ponto_id"]] = (dist, rlat, rlon)
    if not dentro:
        return []
    sql = _PONTO_SQL + " WHERE p.id IN ({ids})"
    if extra:
        sql += " AND " + " AND ".join(extra)
    saida = []
    for row in dbmod.consultar_ids(conn, sql, dentro, params):
        dist, rlat, rlon = dentro[row["ponto_id"]]
        d = dict(row)
        d["latitude"] = rlat
        d["longitude"] = rlon
        d["precisao_metros"] = None
        d["qualidade"] = georesolver.QUALIDADE_INFERIDA
        d["metodo_obtencao"] = georesolver.METODO
        d["posicao_id"] = None
        saida.append((dist, d))
    return saida


##-- BUNDITA DE URSO #{1} -- Consultas ignoravam a unificacao e contavam entidades duplicadas. ##
def buscar_pontos(conn, lat, lon, raio, filtros=None, limite=100, cursor=None):
    """Retorna (records, meta) com pontos dentro do raio, ordenados por
    distancia. `meta` traz total_pontos/total_equipamentos/proximo_cursor."""
    filtros = filtros or {}
    bb = geo.bounding_box(lat, lon, raio)
    bbox_sql, bbox_params = _bbox_clause(
        bb["lat_min"], bb["lat_max"], bb["lon_min"], bb["lon_max"],
        bb["cruza_antimeridiano"])
    extra, extra_params = _filtros_extra(filtros, conn)
    where = bbox_sql if not extra else bbox_sql + " AND " + " AND ".join(extra)
    sql = _PONTO_SQL + " WHERE " + where
    rows = dbmod.query_all(conn, sql, bbox_params + extra_params)

    visao = IdentidadeSQL(conn)
    inferidos = _pontos_inferidos_dentro(conn, lat, lon, raio, extra, extra_params)
    candidatos = rows + [r for _, r in inferidos]
    contexto = _contexto_canonico(conn, candidatos, visao)
    dentro = []
    encontrados = set()
    for r in candidatos:
        r = _linha_canonica(conn, r, visao, contexto)
        if r is None or r["ponto_id"] in encontrados:
            continue
        if r["latitude"] is None or r["longitude"] is None:
            continue
        dist = geo.haversine_m(lat, lon, r["latitude"], r["longitude"])
        if dist <= raio:
            dentro.append((dist, r))
            encontrados.add(r["ponto_id"])
    dentro.sort(key=lambda t: (t[0], t[1]["ponto_id"]))

    pontual = filtros.get("fiscalizacao_pontual")
    if pontual is not None:
        # A modalidade de qualquer membro vale para seu grupo canônico.
        membros = {pid for _, r in dentro for pid in visao.membros("ponto", r["ponto_id"])}
        operador = "=" if pontual else "<>"
        elegiveis = {visao.canonico("ponto", row[0]) for row in dbmod.consultar_ids(
            conn, "SELECT DISTINCT r.ponto_id FROM REGIME_FISCALIZACAO r "
            "JOIN MODALIDADE_FISCALIZACAO m ON m.id=r.modalidade_id "
            "WHERE r.ponto_id IN ({ids}) AND m.codigo <> 'desconhecida' "
            f"AND m.codigo {operador} 'pontual'", membros)}
        dentro = [(dist, r) for dist, r in dentro
                  if visao.canonico("ponto", r["ponto_id"]) in elegiveis]
    total = len(dentro)
    offset = max(0, _offset_cursor(cursor))
    recorte = dentro[offset:offset + limite if limite else None]
    records = _montar_pontos(conn, [(r, round(dist, 3)) for dist, r in recorte],
                            filtros.get("incluir_operacoes", True), visao)
    # Contagem de instrumentos de todo o resultado, inclusive aliases.
    pontos = {pid for _, r in dentro for pid in visao.membros("ponto", r["ponto_id"])}
    ids_equipamentos = {row[0] for row in dbmod.consultar_ids(
        conn, "SELECT DISTINCT equipamento_id FROM INSTALACAO WHERE ponto_id IN ({ids})", pontos)}
    visao.precarregar("equipamento", ids_equipamentos)
    equipamentos = {visao.canonico("equipamento", eid) for eid in ids_equipamentos}
    return records, {
        "total_pontos": total,
        "total_equipamentos": len(equipamentos),
        "retornados": len(records),
        "proximo_cursor": str(offset + limite) if limite and offset + limite < total else None,
        "total_inferidos": sum(r["qualidade"] == georesolver.QUALIDADE_INFERIDA for _, r in dentro),
    }


def _row_to_base(r, distancia_metros=None):
    return {
        "id": "P-%d" % r["ponto_id"],
        "tipo_registro": "ponto_fiscalizacao",
        "situacao_operacional": r["situacao_operacional"],
        "situacao_original": None,
        "localizacao": {
            "latitude": r["latitude"],
            "longitude": r["longitude"],
            "distancia_metros": distancia_metros,
            "precisao_metros": r["precisao_metros"],
            "qualidade": r["qualidade"],
            "metodo_obtencao": r["metodo_obtencao"],
            "uf": r["uf"],
            "municipio": r["municipio"],
            "codigo_ibge": r["codigo_ibge"],
            "endereco": ({"logradouro": r["logradouro"], "numero": r["endereco_numero"],
                          "bairro": r["bairro"], "complemento": r["complemento"],
                          "cep": r["cep"], "ponto_referencia": r["ponto_referencia"]}
                         if r["endereco_id"] is not None else {}),
            "via": {"codigo": r["via_codigo"], "tipo": r["via_tipo"],
                    "nome": r["via_nome"]},
            "km": r["km"],
            "tipo_pista": r["tipo_pista"],
        },
        "data_inicio_operacao": r["inicio_operacao"],
        "data_inativacao": r["data_inativacao"],
        "motivo_inativacao": None,
    }


def _resolver_velocidades(limites):
    """Agrupa limites por (categoria, faixa) e NUNCA arbitra conflito.

    Quando a mesma categoria/faixa traz mais de um valor publicado, a
    velocidade resolvida fica None e todos os valores ficam expostos em
    `valores_publicados_kmh` (spec 8/17.4: nao fabricar valor consolidado).
    Retorna (resolvidos, conflitos).
    """
    por_escopo = {}
    for lim in limites:
        escopo = (lim["categoria_veiculo"], lim["faixa_id"])
        por_escopo.setdefault(escopo, []).append(lim)
    resolvidos, conflitos = [], []
    for (categoria, faixa), obs in sorted(
            por_escopo.items(), key=lambda kv: (kv[0][0] or "",
                                                kv[0][1] or "")):
        valores = sorted({o["velocidade_kmh"] for o in obs
                          if o["velocidade_kmh"] is not None})
        if len(valores) > 1:
            conflitos.append({
                "campo": "limite_velocidade", "categoria": categoria,
                "faixa_id": faixa, "valores_kmh": valores})
        resolvidos.append({
            "categoria": categoria, "faixa_id": faixa,
            "velocidade_kmh": valores[0] if len(valores) == 1 else None,
            "estado": "conflitante" if len(valores) > 1 else "sem_conflito",
            "valores_publicados_kmh": valores,
        })
    return resolvidos, conflitos


def _top_velocidade(resolvidos, categoria):
    """Limite de escopo geral (sem faixa) para a categoria, se nao conflitar."""
    for r in resolvidos:
        if r["categoria"] == categoria and r["faixa_id"] is None:
            return r["velocidade_kmh"]
    return None


_VINCULOS_DOCUMENTO = {
    "ponto": ("DOCUMENTO_PONTO", "ponto_id"),
    "equipamento": ("DOCUMENTO_EQUIPAMENTO", "equipamento_id"),
    "verificacao": ("DOCUMENTO_VERIFICACAO", "verificacao_id"),
    "operacao": ("DOCUMENTO_OPERACAO", "operacao_id"),
    "trecho": ("DOCUMENTO_TRECHO", "trecho_id"),
}
_VINCULOS_IDENTIFICADOR = {
    "ponto": ("IDENTIFICADOR_PONTO", "ponto_id"),
    "equipamento": ("IDENTIFICADOR_EQUIPAMENTO", "equipamento_id"),
    "operacao": ("IDENTIFICADOR_OPERACAO", "operacao_id"),
}


def _documentos_de(conn, tipo, ids):
    tabela, coluna = _VINCULOS_DOCUMENTO[tipo]
    grupos = defaultdict(list)
    rows = dbmod.consultar_ids(conn, f"""
        SELECT v.{coluna} AS entidade_id, v.documento_id, td.codigo AS tipo, d.codigo_documento,
               d.titulo, d.url, d.data_emissao, d.validade_ate,
               o.nome AS orgao_emissor, d.hash_conteudo, d.descricao
        FROM {tabela} v
        LEFT JOIN DOCUMENTO d ON d.id=v.documento_id
        LEFT JOIN TIPO_DOCUMENTO td ON td.id=d.tipo_documento_id
        LEFT JOIN ORGANIZACAO o ON o.id=d.orgao_emissor_id
        WHERE v.{coluna} IN ({{ids}}) ORDER BY v.documento_id
        """, ids)
    for d in rows:
        grupos[d["entidade_id"]].append({
            "id": "D-%d" % d["documento_id"], "tipo_documento": d["tipo"],
            **{k: d[k] for k in ("codigo_documento", "titulo", "url", "data_emissao",
                                 "validade_ate", "orgao_emissor", "hash_conteudo", "descricao")},
        })
    return grupos


def _documentos(conn, tipo, entidade_id):
    return _documentos_de(conn, tipo, [entidade_id])[entidade_id]


def _identificadores_de(conn, tipo, ids):
    tabela, coluna = _VINCULOS_IDENTIFICADOR[tipo]
    grupos = defaultdict(list)
    rows = dbmod.consultar_ids(conn, f"""
        SELECT v.{coluna} AS entidade_id, COALESCE(g.valor_original, ex.valor) AS valor,
               ti.codigo AS tipo, f.nome AS fonte, v.vigencia_inicio, v.vigencia_fim
        FROM {tabela} v
        LEFT JOIN IDENTIFICADOR_EXTERNO ex ON ex.id=v.identificador_id
        LEFT JOIN IDENTIFICADOR_GRAFIA g ON g.identificador_id=ex.id
        LEFT JOIN TIPO_IDENTIFICADOR ti ON ti.id=ex.tipo_identificador_id
        LEFT JOIN FONTE f ON f.id=ex.fonte_id
        WHERE v.{coluna} IN ({{ids}}) ORDER BY v.id
        """, ids)
    for r in rows:
        grupos[r["entidade_id"]].append({
            "fonte": r["fonte"], "tipo": r["tipo"], "valor": r["valor"],
            "vigencia": {"inicio": r["vigencia_inicio"], "fim": r["vigencia_fim"]},
        })
    return grupos


def _primeira_url(documentos):
    return next((d["url"] for d in documentos if d["url"]), None)


def _url_certificado(documentos, numero):
    urls = {d["url"] for d in documentos if d["tipo_documento"] == "certificado" and d["url"]
            and (not numero or d["codigo_documento"] == numero)}
    return next(iter(urls)) if len(urls) == 1 else None


_FAIXAS_SQL = """
    SELECT f.ponto_id, f.id, f.numero_faixa, f.sentido_original, s.codigo AS sentido
    FROM FAIXA_FISCALIZACAO f
    LEFT JOIN SENTIDO s ON s.id=f.sentido_id
    WHERE f.ponto_id IN ({ids}) ORDER BY f.id
"""
_LIMITES_SQL = """
    SELECT vinculo.ponto_id, vinculo.id, vinculo.faixa_id, vinculo.velocidade_kmh,
           vinculo.vigencia_inicio, vinculo.vigencia_fim, vinculo.registro_fonte_id,
           c.codigo AS categoria
    FROM (
        SELECT l.ponto_id, l.id, l.faixa_id, l.velocidade_kmh, l.vigencia_inicio,
               l.vigencia_fim, l.registro_fonte_id, l.categoria_veiculo_id
        FROM LIMITE_VELOCIDADE l WHERE l.ponto_id IS NOT NULL
        UNION ALL
        SELECT f.ponto_id, l.id, l.faixa_id, l.velocidade_kmh, l.vigencia_inicio,
               l.vigencia_fim, l.registro_fonte_id, l.categoria_veiculo_id
        FROM LIMITE_VELOCIDADE l JOIN FAIXA_FISCALIZACAO f ON f.id=l.faixa_id
        WHERE l.ponto_id IS NULL
    ) vinculo LEFT JOIN CATEGORIA_VEICULO c ON c.id=vinculo.categoria_veiculo_id
    WHERE vinculo.ponto_id IN ({ids}) ORDER BY vinculo.id
"""
_REGIMES_SQL = """
    SELECT r.ponto_id, r.id, r.inicio_em, r.fim_em,
           mf.codigo AS modalidade, tm.codigo AS tipo_medicao, so.codigo AS situacao
    FROM REGIME_FISCALIZACAO r
    LEFT JOIN MODALIDADE_FISCALIZACAO mf ON mf.id=r.modalidade_id
    LEFT JOIN TIPO_MEDICAO tm ON tm.id=r.tipo_medicao_id
    LEFT JOIN SITUACAO_OPERACIONAL so ON so.id=r.situacao_operacional_id
    WHERE r.ponto_id IN ({ids}) ORDER BY r.id
"""
_INSTALACOES_SQL = """
    SELECT i.ponto_id, i.equipamento_id AS id, e.numero_serie, e.ano_fabricacao,
           tr.codigo AS tipo_radar, mo.nome_modelo, fa.nome AS fabricante,
           i.id AS instalacao_id, i.inicio_em, i.fim_em
    FROM INSTALACAO i
    LEFT JOIN EQUIPAMENTO e ON e.id=i.equipamento_id
    LEFT JOIN TIPO_RADAR tr ON tr.id=e.tipo_radar_id
    LEFT JOIN MODELO_EQUIPAMENTO mo ON mo.id=e.modelo_id
    LEFT JOIN ORGANIZACAO fa ON fa.id=mo.fabricante_id
    WHERE i.ponto_id IN ({ids}) ORDER BY i.id
"""
_ORGANIZACOES_SQL = """
    SELECT po.ponto_id, po.organizacao_id AS id, o.nome, p.codigo AS papel, po.inicio_em, po.fim_em
    FROM PONTO_ORGANIZACAO po
    LEFT JOIN ORGANIZACAO o ON o.id=po.organizacao_id
    LEFT JOIN PAPEL_ORGANIZACAO p ON p.id=po.papel_id
    WHERE po.ponto_id IN ({ids})
"""


def _dados_dos_pontos(conn, linhas, incluir_operacoes):
    # Cada relação 1:N é lida em lote para evitar multiplicar faixas, limites
    # e fontes entre si. A montagem do JSON só usa as linhas já carregadas.
    ids = linhas.keys()
    return {
        "faixas": _agrupar_ids(conn, _FAIXAS_SQL, ids, "ponto_id"),
        "limites": _agrupar_ids(conn, _LIMITES_SQL, ids, "ponto_id"),
        "regimes": _agrupar_ids(conn, _REGIMES_SQL, ids, "ponto_id"),
        "equipamentos": _agrupar_ids(conn, _INSTALACOES_SQL, ids, "ponto_id"),
        "organizacoes": _agrupar_ids(conn, _ORGANIZACOES_SQL, ids, "ponto_id"),
        "documentos": _documentos_de(conn, "ponto", ids),
        "identificadores": _identificadores_de(conn, "ponto", ids),
        "fontes": _fontes_dos_pontos(conn, ids),
        "operacoes": _operacoes_dos_pontos(conn, ids) if incluir_operacoes else {},
        "governanca": _governanca_dos_pontos(conn, ids),
    }


def _montar_registro_original(r, dados, distancia_metros=None):
    pid = r["ponto_id"]
    reg = _row_to_base(r, distancia_metros)

    faixas = []
    for f in dados["faixas"].get(pid, ()):
        faixas.append({"id": "F-%d" % f["id"], "numero": f["numero_faixa"],
                       "sentido": f["sentido"],
                       "sentido_original": f["sentido_original"]})
    reg["faixas"] = faixas

    limites = []
    for lim in dados["limites"].get(pid, ()):
        limites.append({
            "faixa_id": ("F-%d" % lim["faixa_id"]) if lim["faixa_id"] else None,
            "categoria_veiculo": lim["categoria"],
            "velocidade_kmh": lim["velocidade_kmh"],
            "vigencia_inicio": lim["vigencia_inicio"],
            "vigencia_fim": lim["vigencia_fim"],
            "fonte_registro_id": lim["registro_fonte_id"],
        })
    reg["limites_velocidade"] = limites
    resolvidos, conflitos_velocidade = _resolver_velocidades(limites)
    reg["velocidades_resolvidas"] = resolvidos
    reg["velocidade_leves_kmh"] = _top_velocidade(resolvidos, "leves")
    reg["velocidade_pesados_kmh"] = _top_velocidade(resolvidos, "pesados")
    reg["velocidade_geral_kmh"] = _top_velocidade(resolvidos, "geral")
    reg["conflitos"] = conflitos_velocidade
    reg["quantidade_faixas_declarada"] = None

    regimes = []
    for rg in dados["regimes"].get(pid, ()):
        regimes.append({
            "id": "R-%d" % rg["id"],
            "modalidade_fiscalizacao": rg["modalidade"],
            "tipo_medicao": rg["tipo_medicao"],
            "situacao_operacional": rg["situacao"],
            "inicio_em": rg["inicio_em"], "fim_em": rg["fim_em"],
        })
    reg["regimes"] = regimes
    reg["fiscalizacao_pontual"] = _derivar_pontual(regimes)

    equipamentos = []
    tipos = []
    for eq in dados["equipamentos"].get(pid, ()):
        equipamentos.append({
            "id": "E-%d" % eq["id"],
            "tipo_radar": eq["tipo_radar"],
            "tipo_radar_original": None,
            "funcao_equipamento": None,
            "sigla_equipamento_original": None,
            "fabricante": eq["fabricante"],
            "modelo": eq["nome_modelo"],
            "tecnologia_medicao": None,
            "numero_serie": eq["numero_serie"],
            "ano_fabricacao": eq["ano_fabricacao"],
            "registro_aprovacao_modelo": None,
            "portaria_aprovacao_modelo": None,
            "identificadores_oficiais": [],
            "instalacoes": [{"id": "I-%d" % eq["instalacao_id"],
                             "ponto_id": reg["id"],
                             "inicio_em": eq["inicio_em"],
                             "fim_em": eq["fim_em"],
                             "situacao": r["situacao_operacional"],
                             "faixas_ids": [],
                             "data_inicio_educativo": None,
                             "data_inicio_autuacao": None}],
            "verificacoes_metrologicas": [],
            "proprietario": None, "mantenedor": None,
            "ultima_manutencao": None, "observacoes": None,
        })
        if eq["tipo_radar"] and eq["tipo_radar"] not in tipos:
            tipos.append(eq["tipo_radar"])
    reg["equipamentos"] = equipamentos
    reg["tipos_radar_presentes"] = tipos

    organizacoes = []
    for org in dados["organizacoes"].get(pid, ()):
        organizacoes.append({"id": "O-%d" % org["id"], "nome": org["nome"],
                             "papel": org["papel"],
                             "inicio_em": org["inicio_em"],
                             "fim_em": org["fim_em"]})
    reg["organizacoes"] = organizacoes

    reg["documentos"] = list(dados["documentos"].get(pid, ()))
    reg["identificadores_oficiais"] = list(dados["identificadores"].get(pid, ()))
    reg["fontes"] = list(dados["fontes"].get(pid, ()))
    reg["operacoes"] = list(dados["operacoes"].get(pid, ()))
    reg["primeira_observacao"] = None
    reg["ultima_confirmacao"] = None
    reg["ultima_coleta"] = _ultima_coleta(reg["fontes"])
    reg["confianca"] = ("conflitante" if conflitos_velocidade
                        else "nao_avaliada")
    reg["observacoes"] = r["observacoes"]
    reg["proveniencia_campos"] = {}
    gov = dict(dados["governanca"].get(pid, {}))
    if gov:
        reg["procedencia"] = gov.get("procedencia")
        reg["verificacao_status"] = gov.get("verificacao_status")
        reg["removido_em"] = gov.get("removido_em")
        reg["motivo_remocao"] = gov.get("motivo_remocao")
    return reg


def _unicos(itens):
    vistos, saida = set(), []
    for item in itens:
        chave = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if chave not in vistos:
            vistos.add(chave)
            saida.append(item)
    return saida


##-- BUNDITA DE URSO #{1} -- Aliases precisam resolver o ponto vencedor sem ressuscitar entidades removidas. ##
def _contexto_canonico(conn, rows, visao):
    """Carrega os vencedores dos aliases em lote para a consulta atual."""
    visao.precarregar("ponto", (r["ponto_id"] for r in rows))
    aliases = [r for r in rows if visao.canonico("ponto", r["ponto_id"]) != r["ponto_id"]]
    ids = {visao.canonico("ponto", r["ponto_id"]) for r in aliases}
    canonicos = {r["ponto_id"]: r for r in dbmod.consultar_ids(
        conn, _PONTO_SQL + " WHERE p.id IN ({ids})", ids)}
    ocultos = set()
    if canonicos:
        from .governanca import clausulas_consulta
        clausulas, params = clausulas_consulta(conn)
        if clausulas:
            visiveis = {r[0] for r in dbmod.consultar_ids(
                conn, "SELECT p.id FROM PONTO_FISCALIZACAO p WHERE p.id IN ({ids}) AND "
                + " AND ".join(clausulas), canonicos, params)}
            ocultos = canonicos.keys() - visiveis
    return canonicos, ocultos


def _linha_canonica(conn, row, visao, contexto=None):
    pid = visao.canonico("ponto", row["ponto_id"])
    if pid == row["ponto_id"]:
        return row
    canonicos, ocultos = _contexto_canonico(conn, [row], visao) if contexto is None else contexto
    canonico = canonicos.get(pid)
    if canonico is None:
        return row
    ##-- BUNDITA DE URSO #{20} -- Escolher o ID canonico nao pode apagar GPS divergente, valido ou inferido de outra fonte. ##
    localizado = row["latitude"] is not None and row["longitude"] is not None
    if localizado and any(row[k] != canonico[k] for k in ("latitude", "longitude")):
        return row
    # Filtros foram satisfeitos pela observacao original. Nao trocar seus
    # atributos por uma versao inativa ou de outra UF/via depois do filtro.
    if any(row[k] != canonico[k] for k in
           ("codigo_ibge", "via_codigo", "km", "situacao_operacional")):
        return row
    if row["uf"] != canonico["uf"]:
        return row
    # Remover o canônico só oculta aliases equivalentes.
    return None if pid in ocultos else canonico


def montar_registro(conn, r, distancia_metros=None, incluir_operacoes=True, visao=None):
    visao = visao or IdentidadeSQL(conn)
    r = _linha_canonica(conn, r, visao)
    if r is None:
        return None
    return _montar_pontos(conn, [(r, distancia_metros)], incluir_operacoes, visao)[0]


def _montar_pontos(conn, recorte, incluir_operacoes, visao, *, correspondencia=None):
    if not recorte:
        return []
    principais = {r["ponto_id"]: r for r, _ in recorte}
    visao.precarregar("ponto", principais)
    grupos = {pid: visao.membros("ponto", pid) for pid in principais}
    outros = {membro for pid, membros in grupos.items() for membro in membros if membro != pid}
    originais = {r["ponto_id"]: r for r in dbmod.consultar_ids(
        conn, _PONTO_SQL + " WHERE p.id IN ({ids})", outros)}
    dados = _dados_dos_pontos(conn, {**originais, **principais}, incluir_operacoes)
    ids = {r["id"] for linhas in dados["equipamentos"].values() for r in linhas}
    visao.precarregar("equipamento", ids)
    canonicos = {visao.canonico("equipamento", eid) for eid in ids}
    visao.precarregar("equipamento", canonicos)
    agrupados = {eid for eid in canonicos if len(visao.membros("equipamento", eid)) > 1}
    alvos = agrupados
    if correspondencia is not None:
        alvos = agrupados | ids | {_id_equipamento(c["equipamento_id"]) for c in correspondencia["candidatos"]}
    instrumentos = montar_equipamentos(conn, alvos, visao)
    instrumentos_agrupados = {eid: instrumentos[eid] for eid in agrupados & instrumentos.keys()}
    pontos = [_consolidar_ponto(r, distancia, grupos[r["ponto_id"]], originais, dados, visao, instrumentos_agrupados)
              for r, distancia in recorte]
    if correspondencia is not None:
        for ponto in pontos:
            ponto["equipamentos"] = [instrumentos.get(_id_equipamento(e["id"]), e) for e in ponto["equipamentos"]]
        for candidato in correspondencia["candidatos"]:
            instrumento = instrumentos.get(_id_equipamento(candidato["equipamento_id"]), {})
            registros = set(candidato["registros_origem"])
            candidato["verificacoes_metrologicas"] = [v for v in instrumento.get("verificacoes_metrologicas", ())
                                                    if v["fonte_registro_id"] in registros]
    return pontos


def _consolidar_ponto(r, distancia_metros, membros, originais, dados, visao, instrumentos):
    pid = r["ponto_id"]
    reg = _montar_registro_original(r, dados, distancia_metros)
    campos_lista = ("faixas", "limites_velocidade", "regimes", "equipamentos",
                    "organizacoes", "documentos", "identificadores_oficiais", "operacoes")
    for outro in membros:
        if outro == pid:
            continue
        row = originais.get(outro)
        if row is None:
            continue
        original = _montar_registro_original(row, dados)
        for campo in campos_lista:
            reg[campo].extend(original[campo])
        reg["fontes"].extend(original["fontes"])
        endereco = original["localizacao"]["endereco"]
        if endereco and not reg["localizacao"]["endereco"]:
            reg["localizacao"]["endereco"] = endereco
            reg["proveniencia_campos"]["endereco"] = {"ponto_origem_id": original["id"]}
        elif endereco and endereco != reg["localizacao"]["endereco"]:
            reg["conflitos"].append({"campo": "endereco", "ponto_original_id": original["id"],
                                     "valor_original": endereco})
        ##-- BUNDITA DE URSO #{20} -- Ausencia de GPS nao e uma coordenada contraditoria; preservar e comparar apenas valores publicados. ##
        comparaveis = [(original["localizacao"].get(k), reg["localizacao"].get(k))
                      for k in ("latitude", "longitude", "km", "uf", "codigo_ibge")]
        comparaveis.append((original["localizacao"]["via"].get("codigo"),
                            reg["localizacao"]["via"].get("codigo")))
        if any(a is not None and b is not None and a != b for a, b in comparaveis):
            reg["conflitos"].append({"campo": "localizacao", "ponto_original_id": original["id"],
                                     "valor_original": original["localizacao"]})
    for campo in campos_lista:
        reg[campo] = _unicos(reg[campo])
    if len(membros) > 1:
        reg["fontes"] = _fontes_por_recurso(reg["fontes"])
        reg["ultima_coleta"] = _ultima_coleta(reg["fontes"])
    # Mesmo instrumento em duas instalacoes e uma entidade, com ambos os historicos.
    equipamentos, vistos = [], set()
    for equip in reg["equipamentos"]:
        eid = visao.canonico("equipamento", int(equip["id"][2:]))
        if eid in vistos:
            continue
        vistos.add(eid)
        equipamentos.append(instrumentos.get(eid, equip))
    reg["equipamentos"] = equipamentos
    reg["tipos_radar_presentes"] = sorted({e["tipo_radar"] for e in equipamentos if e["tipo_radar"]})
    resolvidos, conflitos = _resolver_velocidades(reg["limites_velocidade"])
    reg["velocidades_resolvidas"] = resolvidos
    for categoria in ("leves", "pesados", "geral"):
        reg["velocidade_" + categoria + "_kmh"] = _top_velocidade(resolvidos, categoria)
    reg["conflitos"] = _unicos(reg["conflitos"] + conflitos)
    reg["fiscalizacao_pontual"] = _derivar_pontual(reg["regimes"])
    if reg["conflitos"]:
        reg["confianca"] = "conflitante"
    if len(membros) > 1:
        reg["aliases"] = ["P-%d" % i for i in membros if i != pid]
        ##-- BUNDITA DE URSO #{20} -- Uma marcacao preservada precisa informar sua identidade comum sem perder a coordenada original. ##
        reg["ponto_canonico_id"] = "P-%d" % visao.canonico("ponto", pid)
        reg["proveniencia_campos"]["reconciliacao"] = {
            "ponto_canonico_id": reg["ponto_canonico_id"],
            "marcacao_original_id": reg["id"],
            "pontos_originais": ["P-%d" % i for i in membros],
        }
    return reg


def _derivar_pontual(regimes):
    if not regimes:
        return None
    modalidades = [rg.get("modalidade_fiscalizacao") for rg in regimes]
    if any(m == "pontual" for m in modalidades):
        ##-- BUNDITA DE URSO #{21} -- Modalidades permanente e pontual coexistentes nao cabem num unico booleano. ##
        if any(m not in (None, "", "pontual", "desconhecida") for m in modalidades):
            return None
        return True
    if all(m and m != "desconhecida" for m in modalidades):
        return False
    return None


def _fmt_fonte(f):
    return {
        "id": "S-%d" % f["id"] if f["id"] is not None else None,
        "recurso_id": f["recurso_id"], "artefato_id": f["artefato_id"],
        "nome": f["nome"], "esfera": f["esfera"],
        "organizacao": f["organizacao"], "url": f["url_institucional"],
        "recurso_url": f["url_recurso"],
        "id_registro_original": None,
        "publicado_em": None, "coletado_em": f["iniciada_em"],
        "validado_em": f["baixado_em"],
        "ultima_verificacao_acesso": f["baixado_em"],
        "hash_artefato": f["hash_sha256"],
        "status_integracao": f["status_integracao"],
        "idade_dados_segundos": None,
    }


_FONTES_SQL = """
, confirmacoes AS MATERIALIZED (
    SELECT c.artefato_id, u.iniciada_em
    FROM (SELECT DISTINCT artefato_id FROM selecionados) c
    JOIN ULTIMA_CONFIRMACAO_ARTEFATO u ON u.artefato_id=c.artefato_id
)
SELECT s.alvo_id, rf.fonte_id AS id, rf.id AS recurso_id, fo.nome, fo.esfera,
       org.nome AS organizacao, fo.url_institucional, rf.url_recurso, rf.status_integracao,
       a.id AS artefato_id, a.hash_sha256, a.baixado_em, c.iniciada_em
FROM selecionados s
LEFT JOIN ARTEFATO_COLETA a ON a.id=s.artefato_id
LEFT JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
LEFT JOIN FONTE fo ON fo.id=rf.fonte_id
LEFT JOIN ORGANIZACAO org ON org.id=fo.organizacao_id
LEFT JOIN confirmacoes c ON c.artefato_id=s.artefato_id
ORDER BY s.alvo_id, CASE WHEN c.iniciada_em IS NULL THEN 1 ELSE 0 END,
         c.iniciada_em DESC, rf.id
"""


def _fontes_dos_pontos(conn, ids):
    sql = """
    WITH recentes AS (
        SELECT vp.ponto_id AS alvo_id, a.id AS artefato_id,
               ROW_NUMBER() OVER (
                   PARTITION BY vp.ponto_id, a.recurso_id ORDER BY a.baixado_em DESC, a.id DESC
               ) AS ordem
        FROM VINCULO_REGISTRO_PONTO vp
        LEFT JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
        LEFT JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        WHERE vp.ponto_id IN ({ids}) AND vp.decisao_id IS NULL
        GROUP BY vp.ponto_id, a.recurso_id, a.id, a.baixado_em
    ), selecionados AS MATERIALIZED (
        SELECT alvo_id, artefato_id FROM recentes WHERE ordem=1
    )
    """
    return _fontes_selecionadas(conn, sql, ids)


def _fontes_dos_registros(conn, ids):
    sql = """
    WITH selecionados AS MATERIALIZED (
        SELECT id AS alvo_id, artefato_id FROM REGISTRO_FONTE WHERE id IN ({ids})
    )
    """
    return _fontes_selecionadas(conn, sql, ids)


def _fontes_selecionadas(conn, partes, ids):
    out = defaultdict(list)
    for fonte in dbmod.consultar_ids(conn, partes + _FONTES_SQL, ids):
        out[fonte["alvo_id"]].append(_fmt_fonte(fonte))
    return out


def _chave_data(valor):
    if valor:
        try:
            instante = datetime.datetime.fromisoformat(valor)
            return instante if instante.tzinfo else instante.replace(tzinfo=datetime.timezone.utc)
        except (TypeError, ValueError):
            pass
    return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)


def _fontes_por_recurso(fontes):
    recentes = {}
    for f in fontes:
        chave = f["recurso_id"]
        atual = recentes.get(chave)
        if atual is None or (_chave_data(f["validado_em"]), f["artefato_id"] or 0) > (
                _chave_data(atual["validado_em"]), atual["artefato_id"] or 0):
            recentes[chave] = f
    return sorted(recentes.values(), key=lambda f: (_chave_data(f["coletado_em"]),
                  -(f["recurso_id"] or 0)), reverse=True)


def _ultima_coleta(fontes):
    return max((f["coletado_em"] for f in fontes if f["coletado_em"]), key=_chave_data, default=None)


def _fontes_por_registro(conn, registro_id):
    return _fontes_dos_registros(conn, [registro_id])[registro_id] if registro_id is not None else []


# O cadastro proprio pode guardar contato e metadados privados no bruto.
# Apenas campos de radar ja aceitos pelo normalizador entram no detalhe publico.
_CAMPOS_PUBLICOS_CADASTRO = frozenset((
    "identificador", "id_orgao", "codigo", "id", "ID", "tipo_identificador",
    "latitude", "lat", "longitude", "lon", "lng", "precisao_metros", "precisao",
    "qualidade", "qualidade_posicao", "metodo_obtencao", "municipio",
    "municipio_nome", "cidade", "municipio_ibge", "codigo_ibge", "ibge",
    "uf", "UF", "estado", "via", "via_codigo", "rodovia", "br", "km",
    "quilometro", "tipo_pista", "pista", "faixa", "situacao", "status",
    "tipo_radar", "tipo", "modalidade", "numero_serie", "serie", "fabricante",
    "marca", "modelo", "ano_fabricacao", "velocidade_leves", "velocidade_pesados",
    "velocidade_geral", "velocidade", "sentido", "observacoes",
))


def _dados_por_fonte(conn, pid, visao, registros_metrologicos=(), registros_cadastrais=()):
    """Publicacoes originais por fonte, somente no detalhe do ponto.

    Nao atribui campos consolidados a todas as fontes nem reinterpreta o bruto
    com o normalizador atual. Preserva valores divergentes e coletas historicas.
    """
    grupos, registros = {}, {}
    membros = visao.membros("ponto", pid)
    registros_do_ponto = {r[0] for r in dbmod.consultar_ids(
        conn, "SELECT DISTINCT registro_id FROM VINCULO_REGISTRO_PONTO WHERE ponto_id IN ({ids})", membros)}
    selecionados = registros_do_ponto | {r[0] for r in dbmod.consultar_ids(conn, """
        SELECT DISTINCT ve.registro_id FROM INSTALACAO i
        JOIN VINCULO_REGISTRO_EQUIPAMENTO ve ON ve.equipamento_id=i.equipamento_id
        WHERE i.ponto_id IN ({ids}) AND ve.decisao_id IS NULL
    """, membros)}
    selecionados.update(rid for rid in registros_metrologicos if rid is not None)
    selecionados.update(registros_cadastrais)
    for row in dbmod.consultar_ids(conn, """
        SELECT r.id AS registro_id, r.identificador_na_fonte,
               r.payload_original, a.hash_sha256, a.baixado_em,
               rf.nome AS recurso, rf.url_recurso,
               rf.fonte_id, fo.nome, fo.url_institucional,
               n.codigo AS natureza, org.nome AS organizacao
        FROM REGISTRO_FONTE_DETALHE r
        LEFT JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        LEFT JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
        LEFT JOIN FONTE fo ON fo.id=rf.fonte_id
        LEFT JOIN NATUREZA_FONTE n ON n.id=fo.natureza_id
        LEFT JOIN ORGANIZACAO org ON org.id=fo.organizacao_id
        WHERE r.id IN ({ids}) ORDER BY r.id
    """, selecionados):
        registros[row["registro_id"]] = row
    for row in sorted(registros.values(),
                      key=lambda r: (r["baixado_em"] or "", r["registro_id"]), reverse=True):
        fid = row["fonte_id"]
        chave = fid if fid is not None else ("origem_desconhecida", row["registro_id"])
        grupo = grupos.setdefault(chave, {
            "id": "S-%d" % fid if fid is not None else None, "nome": row["nome"],
            "organizacao": row["organizacao"], "natureza": row["natureza"],
            "url": row["url_institucional"], "registros": [],
        })
        try:
            dados = json.loads(row["payload_original"])
        except (ValueError, TypeError):
            dados = None
        if row["natureza"] != "oficial":
            campos = _CAMPOS_PUBLICOS_CADASTRO
            if row["nome"] == "MapaRadar":
                campos = campos | {"id_maparadar", "tipo_codigo", "velocidade_kmh", "azimute_graus",
                                   "via_publicada", "km_publicado", "atualizado_em"}
            dados = {k: v for k, v in dados.items()
                     if k in campos
                     and not isinstance(v, (dict, list))} if isinstance(dados, dict) else {}
        grupo["registros"].append({
            "registro_id": row["registro_id"],
            "id_registro_original": row["identificador_na_fonte"],
            "recurso": row["recurso"], "recurso_url": row["url_recurso"],
            "coletado_em": row["baixado_em"],
            "hash_artefato": row["hash_sha256"], "dados_publicados": dados,
            "escopo_vinculo": ("ponto" if row["registro_id"] in registros_do_ponto else
                              "correspondencia_cadastral" if row["registro_id"] in registros_cadastrais else "equipamento"),
        })
    return sorted(grupos.values(), key=lambda grupo: ((grupo["nome"] or "").casefold(), grupo["id"] or ""))


def _operacoes_dos_pontos(conn, ids):
    """Operações publicadas dos pontos selecionados."""
    rows = list(dbmod.consultar_ids(conn, _OPERACAO_SQL + " WHERE o.ponto_id IN ({ids}) ORDER BY o.id", ids))
    out = defaultdict(list)
    for r, registro in zip(rows, _montar_operacoes(conn, rows)):
        out[r["ponto_id"]].append(registro)
    return out


##-- BUNDITA DE URSO #{1} -- O detalhe de um alias deve retornar a mesma entidade canonica da busca. ##
def buscar_ponto_por_id(conn, pid_str, *, incluir_ocultos=False):
    """Detalhe público filtrado; ocultos são consultados pela gestão autenticada."""
    try:
        pid = int(str(pid_str).upper().replace("P-", ""))
    except (TypeError, ValueError):
        return None
    visao = IdentidadeSQL(conn)
    ##-- BUNDITA DE URSO #{20} -- O detalhe do alias tambem precisa preservar a posicao que aparece no mapa. ##
    clausulas, params = [], []
    if not incluir_ocultos:
        from .governanca import clausulas_consulta
        clausulas, params = clausulas_consulta(conn)
    sql = _PONTO_SQL + " WHERE p.id = ?"
    if clausulas:
        sql += " AND " + " AND ".join(clausulas)
    r = dbmod.query_one(conn, sql, [pid] + params)
    if r is None:
        return None
    r = _linha_canonica(conn, r, visao)
    if r is None:
        return None
    from .metrologia import correspondencias_por_local
    correspondencia = correspondencias_por_local(conn, pid, visao)
    registro = _montar_pontos(conn, [(r, None)], True, visao, correspondencia=correspondencia)[0]
    if registro is not None:
        if r["qualidade"] == "inferida" and r["registro_posicao"] is not None:
            registro["localizacao"]["fonte_posicao"] = next(
                iter(_fontes_por_registro(conn, r["registro_posicao"])), None)
        verificacoes = [v for e in registro["equipamentos"] for v in e["verificacoes_metrologicas"]]
        origens = [origem for v in verificacoes for origem in v.get("origens", [v])]
        registro["correspondencia_metrologica"] = correspondencia
        registro["conflitos"] = _unicos(registro["conflitos"] + correspondencia["divergencias"])
        if correspondencia["divergencias"]:
            registro["confianca"] = "conflitante"
        from .governanca import historico
        registro['historico_atualizacoes'] = historico(conn, pid, publico=True, preparar=False, visao=visao)
        registro["dados_por_fonte"] = _dados_por_fonte(
            conn, pid, visao, [v["fonte_registro_id"] for v in origens], correspondencia["registros_relacionados"])
        registro["fontes"] = _fontes_por_recurso(
            registro["fontes"] + [v["fonte"] for v in origens if v["fonte"]])
        registro["ultima_coleta"] = _ultima_coleta(registro["fontes"])
        # Complementos sao inferencias da base, nao publicacoes da fonte do envio.
        # O detalhe expoe a origem separadamente, sem reescrever o bruto.
        try:
            alteracoes = dbmod.query_all(
                conn, "SELECT campos_json FROM RADAR_ALTERACAO WHERE ponto_id=? "
                "AND tipo='editado' ORDER BY id DESC", (int(registro["id"][2:]),))
        except sqlite3.OperationalError:
            alteracoes = []
        for alteracao in alteracoes:
            try:
                complemento = json.loads(alteracao["campos_json"] or "{}").get("complemento_proximidade")
            except (ValueError, TypeError, AttributeError):
                continue
            if complemento:
                registro["proveniencia_campos"]["complemento_proximidade"] = complemento
                break
    return registro


def listar_fontes(conn):
    fontes = {}
    for f in conn.execute("""
        SELECT f.id, f.nome, f.esfera, f.situacao,
               f.url_institucional, f.periodicidade_declarada,
               o.nome AS organizacao, n.codigo AS natureza,
               rf.id AS recurso_id, rf.nome AS recurso_nome, rf.url_recurso,
               rf.formato_origem, rf.status_integracao
        FROM FONTE f
        LEFT JOIN ORGANIZACAO o ON o.id=f.organizacao_id
        LEFT JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
        LEFT JOIN RECURSO_FONTE rf ON rf.fonte_id=f.id
        ORDER BY f.nome, rf.id
    """):
        fonte = fontes.get(f["id"])
        if fonte is None:
            fonte = {"id": "S-%d" % f["id"], "recursos": [],
                     **{k: f[k] for k in ("nome", "esfera", "natureza", "organizacao",
                                           "url_institucional", "situacao", "periodicidade_declarada")}}
            fontes[f["id"]] = fonte
        if f["recurso_id"] is not None:
            fonte["recursos"].append({"id": "RF-%d" % f["recurso_id"], "nome": f["recurso_nome"],
                                      "url_recurso": f["url_recurso"], "formato_origem": f["formato_origem"],
                                      "status_integracao": f["status_integracao"]})
    return list(fontes.values())


def metadados_base(conn):
    """Metadados da publicação local e das últimas tentativas de cada recurso."""
    fotografia = dbmod.query_one(conn, """
        SELECT id, identificador_versao, publicado_em
        FROM SNAPSHOT_PUBLICADO WHERE status='publicado' ORDER BY publicado_em DESC, id DESC LIMIT 1
    """)
    meta = {"snapshot_id": fotografia[1] if fotografia else None,
            "publicado_em": fotografia[2] if fotografia else None, "fontes": [],
            "fontes_indisponiveis": [], "limitacoes": [],
            "ultima_sincronizacao_valida": None, "publicacao_origem": None}
    for r in conn.execute("""
        SELECT f.nome,
               MAX((SELECT sucesso.terminada_em FROM EXECUCAO_COLETA sucesso
                    WHERE sucesso.recurso_id=rf.id AND sucesso.status IN ('ok','sem_mudanca','documentado')
                      AND sucesso.terminada_em IS NOT NULL ORDER BY sucesso.id DESC LIMIT 1)) AS sucesso,
               MAX(CASE WHEN e.status IN ('erro','sem_dados','parcial') THEN 1 ELSE 0 END) AS falha,
               MAX(CASE WHEN rf.id IS NOT NULL AND u.execucao_id IS NULL THEN 1 ELSE 0 END) AS pendente
        FROM FONTE f
        LEFT JOIN RECURSO_FONTE rf ON rf.fonte_id=f.id AND rf.ativo=1
        LEFT JOIN ULTIMA_EXECUCAO_RECURSO u ON u.recurso_id=rf.id
        LEFT JOIN EXECUCAO_COLETA e ON e.id=u.execucao_id
        WHERE f.situacao='ativa' AND NOT EXISTS (
            SELECT 1 FROM RECURSO_FONTE desativado WHERE desativado.fonte_id=f.id AND desativado.ativo=0
            AND rf.id IS NULL
        )
        GROUP BY f.id,f.nome ORDER BY f.nome
    """):
        meta["fontes"].append({"nome": r["nome"]})
        if r["falha"]:
            meta["fontes_indisponiveis"].append(r["nome"])
        if r["pendente"]:
            meta["limitacoes"].append(f"{r['nome']} tem recurso sem coleta registrada.")
        anterior = meta["ultima_sincronizacao_valida"]
        if r["sucesso"] and (anterior is None or r["sucesso"] > anterior):
            meta["ultima_sincronizacao_valida"] = r["sucesso"]
    if fotografia:
        meta["publicacao_origem"] = dbmod.scalar(conn, """
            SELECT MAX(a.data_publicacao_origem) FROM SNAPSHOT_RECURSO s
            JOIN ARTEFATO_COLETA a ON a.id=s.artefato_id WHERE s.snapshot_id=?
        """, (fotografia[0],))
    if meta["fontes_indisponiveis"]:
        meta["limitacoes"].append("O arquivo local pode conter dados anteriores à última tentativa de coleta.")
    return meta


##-- BUNDITA DE URSO #{1} -- As contagens publicas ainda somavam aliases como entidades distintas. ##
def status_base(conn):
    snap = dbmod.query_one(
        conn, "SELECT id, identificador_versao, publicado_em, status "
        "FROM SNAPSHOT_PUBLICADO ORDER BY publicado_em DESC LIMIT 1")
    totais = dbmod.query_one(conn, """
        SELECT (SELECT count(*) FROM PONTO_FISCALIZACAO) AS pontos,
               (SELECT count(*) FROM EQUIPAMENTO) AS equipamentos
    """)
    visao = IdentidadeSQL(conn)
    fontes = listar_fontes(conn)
    return {
        "snapshot_id": (snap["identificador_versao"] if snap else None),
        "publicado_em": (snap["publicado_em"] if snap else None),
        "total_pontos": totais["pontos"] - visao.total_aliases("ponto"),
        "total_equipamentos": totais["equipamentos"] - visao.total_aliases("equipamento"),
        "total_fontes": len(fontes),
        "fontes": fontes,
    }


# =========================================================================
# /api/v1/trechos — TRECHO ELEGIVEL PARA RADAR PORTATIL (spec 11.5)
# =========================================================================
# NAO e radar nem operacao confirmada: indica apenas que PODE haver
# fiscalizacao. `radar_instalado_confirmado` NUNCA e inferido como True.
_TRECHO_SQL = """
SELECT t.id AS trecho_id, t.km_inicio AS km_inicio, t.km_fim AS km_fim,
       t.criterio_inclusao AS criterio_inclusao,
       t.vigencia_inicio AS vigencia_inicio, t.vigencia_fim AS vigencia_fim,
       t.situacao AS situacao, t.registro_fonte_id AS registro_fonte_id,
       v.codigo AS via_codigo, v.nome AS via_nome,
       s.codigo AS sentido, t.uf_sigla AS uf_sigla
FROM TRECHO_ELEGIVEL t
LEFT JOIN VIA v ON v.id = t.via_id
LEFT JOIN SENTIDO s ON s.id = t.sentido_id
"""


def _filtros_trecho(filtros):
    clauses, params = ["NOT EXISTS (SELECT 1 FROM VINCULO_REGISTRO_TRECHO vt "
                       "WHERE vt.registro_id=t.registro_fonte_id AND vt.trecho_id<t.id)"], []
    if filtros.get("uf"):
        clauses.append(
            "(t.uf_sigla = ? OR t.id IN (SELECT tm.trecho_id FROM TRECHO_MUNICIPIO tm "
            "JOIN MUNICIPIO m ON m.codigo_ibge=tm.municipio_id "
            "WHERE m.uf_sigla = ?))")
        params.extend([filtros["uf"].upper()] * 2)
    if filtros.get("municipio_ibge"):
        clauses.append(
            "t.id IN (SELECT trecho_id FROM TRECHO_MUNICIPIO "
            "WHERE municipio_id = ?)")
        params.append(filtros["municipio_ibge"])
    if filtros.get("rodovia"):
        clauses.append("v.codigo = ?")
        params.append(filtros["rodovia"])
    if filtros.get("sentido"):
        clauses.append("s.codigo = ?")
        params.append(filtros["sentido"])
    return clauses, params


def _clausula_bbox_vertices(bb):
    """Clausula de bounding box sobre TRECHO_VERTICE (spec 9.1)."""
    if bb.get("cruza_antimeridiano"):
        cond = ("vp.latitude BETWEEN ? AND ? AND "
                "(vp.longitude >= ? OR vp.longitude <= ?)")
        params = [bb["lat_min"], bb["lat_max"],
                  geo.normaliza_longitude(bb["lon_min"]),
                  geo.normaliza_longitude(bb["lon_max"])]
    elif bb.get("inclui_polos"):
        cond = "vp.latitude BETWEEN ? AND ?"
        params = [bb["lat_min"], bb["lat_max"]]
    else:
        cond = ("vp.latitude BETWEEN ? AND ? AND vp.longitude BETWEEN ? AND ?")
        params = [bb["lat_min"], bb["lat_max"], bb["lon_min"], bb["lon_max"]]
    return ("t.id IN (SELECT tv.trecho_id FROM TRECHO_VERTICE tv "
            "JOIN POSICAO_GEOGRAFICA vp ON vp.id=tv.posicao_id WHERE %s)" % cond,
            params)


def _dist_trecho(lat, lon, vertices):
    """Menor distancia Haversine aos vertices; None se nao houver geometria.

    Spec 9.6: so mede distancia a segmento quando existe tracado confiavel;
    nao estima distancia ao longo da rodovia a partir dos kms.
    """
    if not vertices:
        return None
    return min(geo.haversine_m(lat, lon, v["latitude"], v["longitude"])
               for v in vertices)


def _offset_cursor(cursor):
    try:
        return max(0, int(cursor))
    except (TypeError, ValueError):
        return 0


def montar_trecho(conn, r):
    tid = r["trecho_id"]
    municipios = []
    uf = r["uf_sigla"]
    for m in dbmod.query_all(
            conn, "SELECT tm.municipio_id AS codigo_ibge, m.nome, m.uf_sigla "
            "FROM TRECHO_MUNICIPIO tm LEFT JOIN MUNICIPIO m "
            "ON m.codigo_ibge=tm.municipio_id WHERE tm.trecho_id=? "
            "ORDER BY m.nome", (tid,)):
        municipios.append({"codigo_ibge": m["codigo_ibge"], "nome": m["nome"],
                           "uf": m["uf_sigla"]})
        uf = uf or m["uf_sigla"]
    vertices = []
    evidencias_geometria = set()
    inferida = False
    for v in dbmod.query_all(
            conn, "SELECT p.latitude, p.longitude, p.registro_fonte_id, q.codigo "
            "FROM TRECHO_VERTICE tv JOIN POSICAO_GEOGRAFICA p ON p.id=tv.posicao_id "
            "LEFT JOIN QUALIDADE_POSICAO q ON q.id=p.qualidade_posicao_id "
            "WHERE tv.trecho_id=? ORDER BY tv.ordem", (tid,)):
        vertices.append({"latitude": v["latitude"],
                         "longitude": v["longitude"]})
        if v["codigo"] == "inferida":
            inferida = True
            if v["registro_fonte_id"] is not None:
                evidencias_geometria.add(v["registro_fonte_id"])
    fontes_geometria = _fontes_dos_registros(conn, evidencias_geometria)
    documentos = _documentos(conn, "trecho", tid)
    return {
        "id": "T-%d" % tid,
        "tipo_registro": "trecho_elegivel",
        "via": r["via_codigo"],
        "via_nome": r["via_nome"],
        "uf": uf,
        "municipios": municipios,
        "km_inicio": r["km_inicio"],
        "km_fim": r["km_fim"],
        "sentido": r["sentido"],
        "situacao": r["situacao"],
        "vertices": vertices,
        "geometria_confirmada": bool(vertices) and not inferida,
        "geometria_inferida": inferida,
        "fontes_geometria": _fontes_por_recurso(f for fontes in fontes_geometria.values() for f in fontes),
        "criterio_inclusao": r["criterio_inclusao"],
        "vigencia_inicio": r["vigencia_inicio"],
        "vigencia_fim": r["vigencia_fim"],
        "documento_url": _primeira_url(documentos),
        "documentos": documentos,
        "fontes": _fontes_por_recurso(fonte for fontes in _fontes_dos_registros(conn, {
            r["registro_fonte_id"], *(v[0] for v in conn.execute(
                "SELECT registro_id FROM VINCULO_REGISTRO_TRECHO WHERE trecho_id=?", (tid,)))
        }).values() for fonte in fontes),
        "indicador": "pode_haver_fiscalizacao",
        "radar_instalado_confirmado": None,
    }


def buscar_trechos(conn, lat=None, lon=None, raio=None, filtros=None,
                   limite=100, cursor=None):
    """Trechos elegiveis. Localizacao (lat/lon/raio) e opcional; quando
    informada, considera apenas trechos com vertice dentro do raio (sem
    inventar geometria: trecho sem vertices nunca e posicionado)."""
    filtros = filtros or {}
    clauses, params = _filtros_trecho(filtros)
    usar_loc = lat is not None and lon is not None and raio is not None
    bbox_params = []
    if usar_loc:
        bb = geo.bounding_box(lat, lon, raio)
        cond, bbox_params = _clausula_bbox_vertices(bb)
        clauses.append(cond)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    offset = _offset_cursor(cursor)
    if not usar_loc:
        total = dbmod.scalar(conn, "SELECT COUNT(*) FROM TRECHO_ELEGIVEL t "
                             "LEFT JOIN VIA v ON v.id=t.via_id "
                             "LEFT JOIN SENTIDO s ON s.id=t.sentido_id" + where, params)
        # A ordem por ID textual mantém os cursores do contrato existente.
        rows = dbmod.query_all(conn, _TRECHO_SQL + where +
                              " ORDER BY CAST(t.id AS TEXT) LIMIT ? OFFSET ?",
                              params + [dbmod.limite_sql(conn, limite), offset])
        recorte = [montar_trecho(conn, r) for r in rows]
        proximo = str(offset + limite) if limite and offset + limite < total else None
        return recorte, {"total_trechos": total, "retornados": len(recorte),
                         "proximo_cursor": proximo}

    rows = dbmod.query_all(conn, _TRECHO_SQL + where, params + bbox_params)
    recs = []
    for r in rows:
        trecho = montar_trecho(conn, r)
        if usar_loc:
            dist = _dist_trecho(lat, lon, trecho["vertices"])
            if dist is None or dist > raio:
                continue
        recs.append(trecho)
    recs.sort(key=lambda t: t["id"])

    total = len(recs)
    recorte = recs[offset:offset + limite if limite else None]
    proximo = None
    if limite and offset + limite < total:
        proximo = str(offset + limite)
    return recorte, {"total_trechos": total, "retornados": len(recorte),
                     "proximo_cursor": proximo}


# =========================================================================
# /api/v1/operacoes — OPERACAO DE FISCALIZACAO (spec 11.4)
# =========================================================================
# Somente operacoes reais publicadas por fonte. TRECHO ELEGIVEL nunca vira
# operacao ficticia. Sem data/hora oficial a operacao vem com inicio_em NULL
# e evidencia_operacao='desconhecida' (nao se inventa horario).
_OPERACAO_SQL = """
SELECT o.id AS operacao_id, o.km AS km, o.descricao AS descricao,
       o.inicio_em AS inicio_em, o.fim_em AS fim_em,
       o.fuso_original AS fuso_original, o.publicado_em AS publicado_em,
       o.ponto_id AS ponto_id, o.trecho_id AS trecho_id,
       o.registro_fonte_id AS registro_fonte_id,
       pos.latitude AS latitude, pos.longitude AS longitude,
       v.codigo AS via_codigo, v.nome AS via_nome,
       m.nome AS municipio, m.uf_sigla AS uf,
       mf.codigo AS modalidade, so.codigo AS situacao_operacao,
       org.nome AS orgao_responsavel
FROM OPERACAO_FISCALIZACAO o
LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id = o.posicao_id
LEFT JOIN VIA v ON v.id = o.via_id
LEFT JOIN MUNICIPIO m ON m.codigo_ibge = o.municipio_id
LEFT JOIN MODALIDADE_FISCALIZACAO mf ON mf.id = o.modalidade_id
LEFT JOIN SITUACAO_OPERACAO so ON so.id = o.situacao_operacao_id
LEFT JOIN ORGANIZACAO org ON org.id = o.organizacao_id
"""


def _fiscalizacao_pontual(modalidade):
    if modalidade is None:
        return None
    if modalidade == "pontual":
        return True
    if modalidade == "desconhecida":
        return None
    return False


def _montar_operacoes(conn, rows):
    ids = [r["operacao_id"] for r in rows]
    equipamentos = _agrupar_ids(conn, """
        SELECT operacao_id, equipamento_id FROM OPERACAO_EQUIPAMENTO
        WHERE operacao_id IN ({ids}) ORDER BY equipamento_id
    """, ids, "operacao_id")
    faixas = _agrupar_ids(conn, """
        SELECT operacao_id, faixa_id FROM OPERACAO_FAIXA
        WHERE operacao_id IN ({ids}) ORDER BY faixa_id
    """, ids, "operacao_id")
    recorrencias = _agrupar_ids(conn, """
        SELECT operacao_id, id, regra_repeticao, fuso_horario, data_inicio, data_fim
        FROM OPERACAO_RECORRENCIA WHERE operacao_id IN ({ids}) ORDER BY id
    """, ids, "operacao_id")
    dias = _agrupar_ids(conn, """
        SELECT recorrencia_id, dia_semana, hora_inicio, hora_fim FROM RECORRENCIA_DIA
        WHERE recorrencia_id IN ({ids}) ORDER BY dia_semana, hora_inicio
    """, [rc["id"] for grupo in recorrencias.values() for rc in grupo], "recorrencia_id")
    docs = _documentos_de(conn, "operacao", ids)
    identificadores = _identificadores_de(conn, "operacao", ids)
    fontes = _fontes_dos_registros(conn, [r["registro_fonte_id"] for r in rows if r["registro_fonte_id"] is not None])
    return [_montar_operacao(r, equipamentos, faixas, recorrencias, dias, docs, identificadores, fontes) for r in rows]


def _montar_operacao(r, equipamentos, faixas, recorrencias, dias, documentos, identificadores, fontes):
    oid = r["operacao_id"]
    recorrencias_definidas = [
        {"regra": rc["regra_repeticao"], "fuso": rc["fuso_horario"],
         "inicio": rc["data_inicio"], "fim": rc["data_fim"],
         "dias": [{k: d[k] for k in ("dia_semana", "hora_inicio", "hora_fim")}
                  for d in dias[rc["id"]]]}
        for rc in recorrencias[oid]]
    docs = documentos[oid]
    if r["inicio_em"]:
        evidencia = "confirmada"
    elif r["publicado_em"]:
        evidencia = "planejada"
    else:
        evidencia = "desconhecida"
    return {
        "id": "O-%d" % oid,
        "tipo_registro": "operacao_fiscalizacao",
        "modalidade": r["modalidade"],
        "fiscalizacao_pontual": _fiscalizacao_pontual(r["modalidade"]),
        "situacao_operacao": r["situacao_operacao"],
        "tipo_operacao_original": r["descricao"],
        "inicio_em": r["inicio_em"],
        "fim_em": r["fim_em"],
        "fuso_original": r["fuso_original"],
        "publicado_em": r["publicado_em"],
        "recorrencias": recorrencias_definidas,
        "ponto_id": ("P-%d" % r["ponto_id"]) if r["ponto_id"] else None,
        "trecho_id": ("T-%d" % r["trecho_id"]) if r["trecho_id"] else None,
        "latitude": r["latitude"],
        "longitude": r["longitude"],
        "via": r["via_codigo"],
        "via_nome": r["via_nome"],
        "km": r["km"],
        "municipio": r["municipio"],
        "uf": r["uf"],
        "orgao_responsavel": r["orgao_responsavel"],
        "equipamentos_ids": ["E-%d" % e["equipamento_id"] for e in equipamentos[oid]],
        "faixas_ids": ["F-%d" % f["faixa_id"] for f in faixas[oid]],
        "documento_url": _primeira_url(docs),
        "documentos": docs,
        "identificadores_oficiais": identificadores[oid],
        "fontes": fontes[r["registro_fonte_id"]],
        "evidencia_operacao": evidencia,
    }


def _filtros_operacao(filtros):
    clauses, params = [], []
    if filtros.get("uf"):
        clauses.append("m.uf_sigla = ?")
        params.append(filtros["uf"].upper())
    if filtros.get("municipio_ibge"):
        clauses.append("o.municipio_id = ?")
        params.append(filtros["municipio_ibge"])
    if filtros.get("rodovia"):
        clauses.append("v.codigo = ?")
        params.append(filtros["rodovia"])
    if filtros.get("modalidade"):
        clauses.append("mf.codigo = ?")
        params.append(filtros["modalidade"])
    if filtros.get("em"):
        clauses.append("o.inicio_em IS NOT NULL AND o.inicio_em <= ? AND "
                       "(o.fim_em IS NULL OR o.fim_em >= ?)")
        params.append(filtros["em"])
        params.append(filtros["em"])
    return clauses, params


def _clausula_bbox_posicao(bb):
    """Clausula de bounding box sobre POSICAO_GEOGRAFICA (operacoes)."""
    if bb.get("cruza_antimeridiano"):
        cond = ("pos.latitude BETWEEN ? AND ? AND "
                "(pos.longitude >= ? OR pos.longitude <= ?)")
        params = [bb["lat_min"], bb["lat_max"],
                  geo.normaliza_longitude(bb["lon_min"]),
                  geo.normaliza_longitude(bb["lon_max"])]
    elif bb.get("inclui_polos"):
        cond = "pos.latitude BETWEEN ? AND ?"
        params = [bb["lat_min"], bb["lat_max"]]
    else:
        cond = ("pos.latitude BETWEEN ? AND ? AND pos.longitude BETWEEN ? AND ?")
        params = [bb["lat_min"], bb["lat_max"], bb["lon_min"], bb["lon_max"]]
    return cond, params


def _pagina_sql(conn, sql, params, id_coluna, ordem, limite, cursor):
    offset = _offset_cursor(cursor)
    resultado = dbmod.query_all(conn, f"""
        WITH filtrados AS NOT MATERIALIZED ({sql}),
             pagina AS (SELECT * FROM filtrados ORDER BY {ordem} LIMIT ? OFFSET ?)
        SELECT total.quantidade, pagina.*
        FROM (SELECT COUNT(*) AS quantidade FROM filtrados) total
        LEFT JOIN pagina ON 1=1
        ORDER BY {ordem}
    """, [*params, dbmod.limite_sql(conn, limite), offset])
    total = resultado[0]["quantidade"]
    rows = [{k: row[k] for k in row.keys() if k != "quantidade"}
            for row in resultado if row[id_coluna] is not None]
    proximo = str(offset + limite) if limite and offset + limite < total else None
    return rows, total, proximo


def buscar_operacoes(conn, lat=None, lon=None, raio=None, filtros=None,
                     limite=100, cursor=None):
    """Operacoes de fiscalizacao publicadas. Com lat/lon/raio, considera
    apenas operacoes com posicao valida dentro do raio (Haversine)."""
    filtros = filtros or {}
    clauses, params = _filtros_operacao(filtros)
    usar_loc = lat is not None and lon is not None and raio is not None
    if not usar_loc:
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows, total, proximo = _pagina_sql(
            conn, _OPERACAO_SQL + where, params, "operacao_id", "CAST(operacao_id AS TEXT)", limite, cursor)
        recorte = _montar_operacoes(conn, rows)
        return recorte, {"total_operacoes": total, "retornados": len(recorte),
                         "proximo_cursor": proximo}

    bb = geo.bounding_box(lat, lon, raio)
    cond, bbox_params = _clausula_bbox_posicao(bb)
    clauses.extend(["pos.id IS NOT NULL", cond])
    where = " WHERE " + " AND ".join(clauses)
    rows = dbmod.query_all(conn, _OPERACAO_SQL + where, params + bbox_params)
    rows = [r for r in rows if r["latitude"] is not None and r["longitude"] is not None
            and geo.haversine_m(lat, lon, r["latitude"], r["longitude"]) <= raio]

    # A ordenação pública é pelo ID formatado. Só carregar complementos da página.
    rows.sort(key=lambda r: "O-%d" % r["operacao_id"])
    total = len(rows)
    offset = _offset_cursor(cursor)
    recorte = _montar_operacoes(conn, rows[offset:offset + limite if limite else None])
    proximo = None
    if limite and offset + limite < total:
        proximo = str(offset + limite)
    return recorte, {"total_operacoes": total, "retornados": len(recorte),
                     "proximo_cursor": proximo}


# =========================================================================
# /api/v1/equipamentos/{id} — EQUIPAMENTO FISICO (spec 11.3)
# =========================================================================
_EQUIP_SQL = """
SELECT e.id AS equipamento_id, e.numero_serie AS numero_serie,
       e.ano_fabricacao AS ano_fabricacao, e.observacoes AS observacoes,
       tr.codigo AS tipo_radar,
       mo.nome_modelo AS nome_modelo,
       mo.registro_aprovacao_inmetro AS registro_aprovacao,
       mo.portaria_aprovacao_modelo AS portaria_aprovacao,
       tm.codigo AS tecnologia_medicao,
       fa.nome AS fabricante
FROM EQUIPAMENTO e
LEFT JOIN TIPO_RADAR tr ON tr.id = e.tipo_radar_id
LEFT JOIN MODELO_EQUIPAMENTO mo ON mo.id = e.modelo_id
LEFT JOIN TECNOLOGIA_MEDICAO tm ON tm.id = mo.tecnologia_id
LEFT JOIN ORGANIZACAO fa ON fa.id = mo.fabricante_id
WHERE e.id IN ({ids})
"""


def _situacao_metrologica(validade_ate):
    try:
        validade = datetime.date.fromisoformat(str(validade_ate)[:10])
    except ValueError:
        return "desconhecida"
    hoje = datetime.datetime.now(datetime.timezone.utc).date()
    return "vencida" if validade < hoje else "valida"


def _situacao_metrologica_atual(verificacoes):
    por_data = defaultdict(set)
    hoje = datetime.datetime.now(datetime.timezone.utc).date()
    for verificacao in verificacoes:
        try:
            data = datetime.date.fromisoformat(str(verificacao["data_verificacao"])[:10])
        except ValueError:
            continue
        if data <= hoje:
            situacao = verificacao["situacao_metrologica_derivada"]
            if verificacao["resultado"] == "nao_conforme":
                situacao = "nao_conforme"
            elif situacao == "valida" and verificacao["resultado"] != "conforme":
                situacao = "desconhecida"
            por_data[data].add(situacao)
    if por_data:
        mais_recentes = por_data[max(por_data)]
        if len(mais_recentes) == 1:
            return next(iter(mais_recentes))
    return "desconhecida"


def _dados_dos_equipamentos(conn, membros, relacionados, visao):
    instalacoes = _agrupar_ids(conn, """
        SELECT i.equipamento_id, i.id, i.ponto_id, i.inicio_em, i.fim_em,
               i.data_inicio_autuacao, i.data_inicio_educativo, so.codigo AS situacao, fe.descricao AS funcao
        FROM INSTALACAO i
        LEFT JOIN SITUACAO_OPERACIONAL so ON so.id=i.situacao_operacional_id
        LEFT JOIN FUNCAO_EQUIPAMENTO fe ON fe.id=i.funcao_equipamento_id
        WHERE i.equipamento_id IN ({ids}) ORDER BY i.id
    """, membros, "equipamento_id")
    visao.precarregar("ponto", (i["ponto_id"] for linhas in instalacoes.values() for i in linhas))
    faixas = _agrupar_ids(conn, """
        SELECT instalacao_id, faixa_id FROM INSTALACAO_FAIXA
        WHERE instalacao_id IN ({ids}) ORDER BY faixa_id
    """, (i["id"] for linhas in instalacoes.values() for i in linhas), "instalacao_id")
    verificacoes = _agrupar_ids(conn, """
        SELECT v.equipamento_id, v.id, tv.codigo AS tipo, v.data_verificacao,
               v.validade_ate, rv.codigo AS resultado, v.numero_certificado,
               v.norma_aplicada, v.observacoes, v.registro_fonte_id, org.nome AS orgao
        FROM VERIFICACAO_METROLOGICA v
        LEFT JOIN TIPO_VERIFICACAO tv ON tv.id=v.tipo_verificacao_id
        LEFT JOIN RESULTADO_VERIFICACAO rv ON rv.id=v.resultado_id
        LEFT JOIN ORGANIZACAO org ON org.id=v.orgao_executor_id
        WHERE v.equipamento_id IN ({ids}) ORDER BY v.id
    """, membros | relacionados, "equipamento_id")
    return {
        "instalacoes": instalacoes, "faixas": faixas, "verificacoes": verificacoes,
        "documentos": _documentos_de(conn, "equipamento", membros),
        "identificadores": _identificadores_de(conn, "equipamento", membros),
        "documentos_verificacao": _documentos_de(conn, "verificacao", (
            v["id"] for linhas in verificacoes.values() for v in linhas)),
        "fontes": _fontes_dos_registros(conn, (
            v["registro_fonte_id"] for linhas in verificacoes.values()
            for v in linhas if v["registro_fonte_id"] is not None)),
    }


def _montar_verificacoes(eid, dados):
    verificacoes = []
    for v in dados["verificacoes"][eid]:
        documentos_verificacao = dados["documentos_verificacao"][v["id"]]
        verificacoes.append({
            "id": "V-%d" % v["id"],
            "tipo_verificacao": v["tipo"],
            "data_verificacao": v["data_verificacao"],
            "validade_ate": v["validade_ate"],
            "resultado": v["resultado"],
            "numero_certificado": v["numero_certificado"],
            "certificado_url": _url_certificado(documentos_verificacao, v["numero_certificado"]),
            "orgao_executor": v["orgao"],
            "norma_aplicada": v["norma_aplicada"],
            "situacao_metrologica_derivada": _situacao_metrologica(
                v["validade_ate"]),
            "documentos": documentos_verificacao,
            "fonte_registro_id": v["registro_fonte_id"],
            "fonte": (dados["fontes"][v["registro_fonte_id"]] or [None])[0],
            "observacoes": v["observacoes"],
        })

    return verificacoes


def _montar_equipamento_original(r, dados):
    eid = r["equipamento_id"]
    instalacoes = []
    funcao = None
    for i in dados["instalacoes"][eid]:
        faixas_ids = ["F-%d" % f["faixa_id"] for f in dados["faixas"][i["id"]]]
        instalacoes.append({
            "id": "I-%d" % i["id"],
            "ponto_id": ("P-%d" % i["ponto_id"]) if i["ponto_id"] else None,
            "inicio_em": i["inicio_em"], "fim_em": i["fim_em"],
            "situacao": i["situacao"], "faixas_ids": faixas_ids,
            "data_inicio_educativo": i["data_inicio_educativo"],
            "data_inicio_autuacao": i["data_inicio_autuacao"],
        })
        funcao = funcao or i["funcao"]

    observacoes = r["observacoes"] if "observacoes" in r.keys() else None
    return {
        "id": "E-%d" % eid,
        "tipo_registro": "equipamento",
        "tipo_radar": r["tipo_radar"],
        "tipo_radar_original": None,
        "funcao_equipamento": funcao,
        "sigla_equipamento_original": None,
        "fabricante": r["fabricante"],
        "modelo": r["nome_modelo"],
        "tecnologia_medicao": r["tecnologia_medicao"],
        "numero_serie": r["numero_serie"],
        "ano_fabricacao": r["ano_fabricacao"],
        "registro_aprovacao_modelo": r["registro_aprovacao"],
        "portaria_aprovacao_modelo": r["portaria_aprovacao"],
        "identificadores_oficiais": list(dados["identificadores"][eid]),
        "instalacoes": instalacoes,
        "verificacoes_metrologicas": _montar_verificacoes(eid, dados),
        "documentos": list(dados["documentos"][eid]),
        "proprietario": None,
        "mantenedor": None,
        "ultima_manutencao": None,
        "observacoes": observacoes,
    }


##-- BUNDITA DE URSO #{1} -- Um instrumento consolidado precisa manter todas as instalacoes e verificacoes. ##
def montar_equipamentos(conn, ids, visao=None):
    """Monte detalhes em lote, com o ID solicitado como chave (inclusive aliases)."""
    ids = set(ids)
    if not ids:
        return {}
    from .metrologia import equipamentos_relacionados_em_lote

    visao = visao or IdentidadeSQL(conn)
    visao.precarregar("equipamento", ids)
    canonicos = {eid: visao.canonico("equipamento", eid) for eid in ids}
    visao.precarregar("equipamento", canonicos.values())
    grupos = {eid: visao.membros("equipamento", eid) for eid in set(canonicos.values())}
    membros = {membro for grupo in grupos.values() for membro in grupo} | grupos.keys()
    linhas = {r["equipamento_id"]: r for r in dbmod.consultar_ids(conn, _EQUIP_SQL, membros)}
    relacionados = equipamentos_relacionados_em_lote(
        conn, {eid: r["numero_serie"] for eid, r in linhas.items()}, visao)
    dados = _dados_dos_equipamentos(
        conn, linhas.keys(), {eid for destinos in relacionados.values() for eid in destinos}, visao)
    detalhes = {eid: _consolidar_equipamento(eid, grupo, linhas, dados, relacionados, visao)
                for eid, grupo in grupos.items() if eid in linhas}
    return {eid: detalhes[canonico] for eid, canonico in canonicos.items() if canonico in detalhes}


def _consolidar_equipamento(eid, membros, linhas, dados, relacoes, visao):
    reg = _montar_equipamento_original(linhas[eid], dados)
    conjunto_membros = set(membros)
    relacionados = {}
    for membro in membros:
        if membro != eid and membro in linhas:
            original = _montar_equipamento_original(linhas[membro], dados)
            for campo in ("instalacoes", "verificacoes_metrologicas", "identificadores_oficiais", "documentos"):
                reg[campo].extend(original[campo])
        for outro, registros in relacoes.get(membro, {}).items():
            if outro not in conjunto_membros:
                relacionados.setdefault(outro, set()).update(registros)
    for outro in sorted(relacionados):
        # A juncao e do instrumento: nao copia GPS, limite da via ou instalacoes.
        for v in _montar_verificacoes(outro, dados):
            if v["fonte_registro_id"] in relacionados[outro]:
                v["equipamento_origem_id"] = "E-%d" % outro
                reg["verificacoes_metrologicas"].append(v)
    if relacionados:
        reg["juncao_metrologica"] = {
            "criterio": "serie_exata_tipo_e_municipio",
            "equipamentos_origem": ["E-%d" % i for i in sorted(relacionados)],
        }
    for campo in ("instalacoes", "identificadores_oficiais", "documentos"):
        reg[campo] = _unicos(reg[campo])
    for instalacao in reg["instalacoes"]:
        if instalacao["ponto_id"]:
            instalacao["ponto_id"] = "P-%d" % visao.canonico("ponto", int(instalacao["ponto_id"][2:]))
    ##-- BUNDITA DE URSO #{1} -- Certificado sem data ou executor nao basta para eliminar uma verificacao do historico. ##
    vistos, verificacoes = {}, []
    for verificacao in reg["verificacoes_metrologicas"]:
        certificado = (verificacao["numero_certificado"] and verificacao["data_verificacao"]
                       and verificacao["orgao_executor"])
        chave = tuple(verificacao.get(k) for k in
                      ("numero_certificado", "data_verificacao", "tipo_verificacao", "orgao_executor",
                       "resultado", "validade_ate", "norma_aplicada")) if certificado else verificacao["id"]
        if chave in vistos:
            anterior = vistos[chave]
            anterior.setdefault("aliases", []).append(verificacao["id"])
            def origem(v):
                return {k: v[k] for k in ("id", "fonte_registro_id", "fonte")}
            anterior.setdefault("origens", [origem(anterior)]).append(origem(verificacao))
            anterior["documentos"] = _unicos(anterior["documentos"] + verificacao["documentos"])
            anterior["certificado_url"] = _url_certificado(anterior["documentos"], anterior["numero_certificado"])
        else:
            vistos[chave] = verificacao
            verificacoes.append(verificacao)
    reg["verificacoes_metrologicas"] = verificacoes
    reg["situacao_metrologica_atual"] = _situacao_metrologica_atual(verificacoes)
    if len(membros) > 1:
        reg["aliases"] = ["E-%d" % i for i in membros if i != eid]
    return reg


##-- BUNDITA DE URSO #{1} -- IDs de equipamento reconciliados nao eram resolvidos nas consultas. ##
def _id_equipamento(ident):
    return int(str(ident).upper().replace("E-", ""))


def buscar_equipamento_por_id(conn, ident, visao=None):
    try:
        eid = _id_equipamento(ident)
    except (TypeError, ValueError):
        return None
    return montar_equipamentos(conn, [eid], visao).get(eid)


# =========================================================================
# /api/v1/fontes/{id} — detalhe de UMA fonte
# =========================================================================
def buscar_fonte_por_id(conn, ident):
    try:
        fid = int(str(ident).upper().replace("S-", ""))
    except (TypeError, ValueError):
        return None
    for f in listar_fontes(conn):
        if f["id"] == "S-%d" % fid:
            return f
    return None


# =========================================================================
# /api/v1/atualizacoes — historico de execucoes/snapshots por fonte
# =========================================================================
_EXEC_SQL = """
SELECT ac.id AS execucao_id, ac.iniciada_em, ac.terminada_em, ac.status,
       ac.http_status, ac.tentativas, ac.linhas_recebidas, ac.linhas_validas,
       ac.linhas_rejeitadas, ac.registros_criados, ac.registros_alterados,
       ac.erro_codigo, ac.erro_detalhe, ac.artefato_id,
       ac.recurso_id, rf.nome AS recurso_nome, rf.url_recurso,
       rf.fonte_id, f.nome AS fonte_nome, f.esfera AS fonte_esfera,
       a.hash_sha256 AS artefato_hash
FROM EXECUCAO_COLETA_DETALHE ac
LEFT JOIN RECURSO_FONTE rf ON rf.id = ac.recurso_id
LEFT JOIN FONTE f ON f.id = rf.fonte_id
LEFT JOIN ARTEFATO_COLETA a ON a.id = ac.artefato_id
"""


def montar_execucao(conn, r):
    return {
        "id": "X-%d" % r["execucao_id"],
        "tipo_registro": "execucao_coleta",
        "fonte": r["fonte_nome"],
        "fonte_id": "S-%d" % r["fonte_id"] if r["fonte_id"] is not None else None,
        "esfera": r["fonte_esfera"],
        "recurso": r["recurso_nome"],
        "recurso_id": "RF-%d" % r["recurso_id"],
        "recurso_url": r["url_recurso"],
        "iniciada_em": r["iniciada_em"],
        "terminada_em": r["terminada_em"],
        "status": r["status"],
        "http_status": r["http_status"],
        "tentativas": r["tentativas"],
        "linhas_recebidas": r["linhas_recebidas"],
        "linhas_validas": r["linhas_validas"],
        "linhas_rejeitadas": r["linhas_rejeitadas"],
        "registros_criados": r["registros_criados"],
        "registros_alterados": r["registros_alterados"],
        "erro_codigo": r["erro_codigo"],
        "erro_detalhe": r["erro_detalhe"],
        "artefato_id": (("A-%d" % r["artefato_id"])
                        if r["artefato_id"] else None),
        "artefato_hash": r["artefato_hash"],
    }


def listar_atualizacoes(conn, filtros=None, limite=100, cursor=None):
    """Historico de execucoes de coleta (mais recentes primeiro)."""
    filtros = filtros or {}
    clauses, params = [], []
    if filtros.get("fonte"):
        clauses.append("f.nome = ?")
        params.append(filtros["fonte"])
    if filtros.get("fonte_id"):
        clauses.append("rf.fonte_id = ?")
        params.append(filtros["fonte_id"])
    if filtros.get("recurso"):
        clauses.append("rf.nome = ?")
        params.append(filtros["recurso"])
    if filtros.get("status"):
        clauses.append("ac.status = ?")
        params.append(filtros["status"])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows, total, proximo = _pagina_sql(
        conn, _EXEC_SQL + where, params, "execucao_id", "iniciada_em DESC, execucao_id DESC", limite, cursor)
    records = [montar_execucao(conn, r) for r in rows]
    return records, {"total_atualizacoes": total, "retornados": len(records),
                     "proximo_cursor": proximo}


def listar_snapshots(conn, limite=50):
    out = []
    for s in dbmod.query_all(
            conn, "SELECT id, identificador_versao, publicado_em, status, "
            "resumo_validacao, anterior_id FROM SNAPSHOT_PUBLICADO "
            "ORDER BY publicado_em DESC, id DESC LIMIT ?", (dbmod.limite_sql(conn, limite),)):
        out.append({
            "id": "SN-%d" % s["id"],
            "identificador_versao": s["identificador_versao"],
            "publicado_em": s["publicado_em"],
            "status": s["status"],
            "resumo_validacao": s["resumo_validacao"],
            "anterior_id": (("SN-%d" % s["anterior_id"])
                            if s["anterior_id"] else None),
        })
    return out


# =========================================================================
# /api/v1/trafego — OBSERVACAO AGREGADA DE TRAFEGO
# =========================================================================
# Velocidade de PASSAGEM observada, JAMAIS limite regulamentado da via.
_TRAFEGO_SQL = """
SELECT o.id AS observacao_id, o.ponto_id AS ponto_id,
       o.equipamento_id AS equipamento_id, o.faixa_id AS faixa_id,
       o.instante_observacao AS instante_observacao,
       o.data_observacao AS data_observacao,
       o.velocidade_publicada AS velocidade_publicada,
       o.velocidade_kmh AS velocidade_kmh, o.volume_total AS volume_total,
       o.registro_fonte_id AS registro_fonte_id,
       c.codigo AS categoria, s.codigo AS sentido
FROM OBSERVACAO_TRAFEGO_LOCAL o
LEFT JOIN CATEGORIA_VEICULO c ON c.id = o.categoria_veiculo_id
LEFT JOIN SENTIDO s ON s.id = o.sentido_id
"""


def montar_observacao_trafego(conn, r):
    fontes = _fontes_por_registro(conn, r["registro_fonte_id"])
    return {
        "id": "OT-%d" % r["observacao_id"],
        "tipo_registro": "observacao_trafego",
        "ponto_id": ("P-%d" % r["ponto_id"]) if r["ponto_id"] else None,
        "equipamento_id": (("E-%d" % r["equipamento_id"])
                           if r["equipamento_id"] else None),
        "faixa_id": ("F-%d" % r["faixa_id"]) if r["faixa_id"] else None,
        "categoria_veiculo": r["categoria"],
        "sentido": r["sentido"],
        "data_observacao": r["data_observacao"],
        "instante_observacao": r["instante_observacao"],
        "velocidade_publicada": r["velocidade_publicada"],
        "velocidade_observada_kmh": r["velocidade_kmh"],
        "volume_total": r["volume_total"],
        "fonte": (fontes[0] if fontes else None),
    }


def buscar_trafego(conn, limite=100, ponto_id=None, cursor=None):
    """Observacoes agregadas de trafego (mais recentes primeiro)."""
    clauses, params = [], []
    if ponto_id is not None:
        clauses.append("o.ponto_id = ?")
        params.append(int(ponto_id))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows, total, proximo = _pagina_sql(
        conn, _TRAFEGO_SQL + where, params, "observacao_id", "observacao_id DESC", limite, cursor)
    recs = [montar_observacao_trafego(conn, r) for r in rows]
    return recs, {"total_observacoes": total, "retornados": len(recs),
                  "proximo_cursor": proximo}


# =========================================================================
# /api/v1/radares/busca — BUSCA CADASTRAL (sem coordenada/raio)
# =========================================================================
# Mesma projecao de /radares. Cobertura parcial: ausencia de resultado NAO
# prova ausencia de fiscalizacao.
##-- BUNDITA DE URSO #{1} -- Busca cadastral tambem precisa consolidar antes de paginar. ##
_CANDIDATOS_UF = """
uf_alvo AS (SELECT CAST(? AS CHAR(2)) AS uf),
candidatos_uf AS MATERIALIZED (
    SELECT p.id FROM PONTO_FISCALIZACAO p JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id
    JOIN uf_alvo u ON u.uf=m.uf_sigla
    UNION ALL
    SELECT ponto_id FROM ({ufs_publicadas}) classificados
    WHERE uf=(SELECT uf FROM uf_alvo)
),
"""


def _resolver_aliases_cadastrais(conn, clausulas, filtra_uf):
    visibilidade, params = clausulas
    visivel = " AND ".join(visibilidade) if visibilidade else "1=1"
    sementes = """
        SELECT c.id FROM candidatos c
        WHERE EXISTS (SELECT 1 FROM membros_decididos m WHERE m.id=c.id)
    """
    grafo = componentes("ponto", sementes)
    if filtra_uf:
        cte_uf = ""
        unir_uf = "LEFT JOIN candidatos_uf u ON u.id=p.id"
        uf = "CASE WHEN u.id IS NOT NULL THEN 1 ELSE 0 END"
    else:
        consultados = uf_sem_municipio(postgres=dbmod.e_postgres(conn), recorte="JOIN ids_grupo i ON i.id=p.id")
        cte_uf = f", ufs AS MATERIALIZED ({consultados})"
        unir_uf = """LEFT JOIN ufs u ON u.ponto_id=p.id
                     LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id"""
        uf = "COALESCE(m.uf_sigla,u.uf)"
    igual = "IS NOT DISTINCT FROM" if dbmod.e_postgres(conn) else "IS"
    mesmos_campos = " AND ".join(f"x.{k} {igual} c.{k}"
                                for k in ("codigo_ibge", "via_codigo", "km", "situacao_operacional", "uf"))
    sql = f"""
        , {grafo}, grupo AS MATERIALIZED (
            SELECT entidade_id AS ponto_id, canonico_id FROM grupos_identidade
            WHERE entidade_id<>canonico_id
        ), ids_grupo AS (
            SELECT ponto_id AS id FROM grupo UNION SELECT canonico_id FROM grupo
        ) {cte_uf}, descricoes AS MATERIALIZED (
            SELECT p.id AS ponto_id, p.municipio_id AS codigo_ibge, p.km,
                   v.codigo AS via_codigo, so.codigo AS situacao_operacional,
                   pos.latitude, pos.longitude, {uf} AS uf,
                   ({visivel}) AS visivel
            FROM PONTO_FISCALIZACAO p
            JOIN ids_grupo g ON g.id=p.id
            LEFT JOIN SITUACAO_OPERACIONAL so ON so.id=p.situacao_operacional_id
            LEFT JOIN VIA v ON v.id=p.via_id
            LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id
            {unir_uf}
        ), resolvidos AS (
            SELECT q.id FROM candidatos q
            WHERE NOT EXISTS (SELECT 1 FROM grupo g WHERE g.ponto_id=q.id)
            UNION
            SELECT CASE
                WHEN c.ponto_id IS NULL OR NOT ({mesmos_campos})
                     OR (x.latitude IS NOT NULL AND x.longitude IS NOT NULL
                         AND NOT (x.latitude {igual} c.latitude AND x.longitude {igual} c.longitude))
                    THEN g.ponto_id
                WHEN c.visivel THEN c.ponto_id
            END
            FROM grupo g JOIN descricoes x ON x.ponto_id=g.ponto_id
            LEFT JOIN descricoes c ON c.ponto_id=g.canonico_id
        )
    """
    return sql, params


def buscar_cadastral(conn, filtros=None, limite=100, cursor=None):
    from .governanca import clausulas_consulta

    filtros = filtros or {}
    visao = IdentidadeSQL(conn)
    offset = max(0, _offset_cursor(cursor))
    uf = filtros["uf"].upper() if filtros.get("uf") else None
    visibilidade, params_visibilidade = clausulas_consulta(conn)
    clauses, params = _filtros_extra({k: v for k, v in filtros.items() if k != "uf"})
    clauses.extend(visibilidade)
    params.extend(params_visibilidade)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    # Conta e pagina IDs antes de carregar os demais campos.
    prefixo = _CANDIDATOS_UF.format(ufs_publicadas=uf_sem_municipio(postgres=dbmod.e_postgres(conn))) if uf else ""
    recorte = "JOIN candidatos_uf u ON u.id=p.id" if uf else ""
    # A UF deve ser calculada para os IDs da página, depois do LIMIT.
    # Vincular a subconsulta a pg.id impede sua avaliação nos demais pontos.
    if uf:
        uf_pagina = "SELECT id, CAST((SELECT uf FROM uf_alvo) AS TEXT) AS uf FROM pagina"
    else:
        publicado = _UF_PUBLICADA_PONTO.replace("vp.ponto_id=p.id", "vp.ponto_id=pg.id")
        uf_pagina = f"""SELECT pg.id, COALESCE(m.uf_sigla, ({publicado})) AS uf
            FROM pagina pg JOIN PONTO_FISCALIZACAO p ON p.id=pg.id
            LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id"""
    selecao = _PONTO_SQL.replace(_UF_PONTO, "pagina_territorio.uf")
    resolver, params_alias = _resolver_aliases_cadastrais(conn, (visibilidade, params_visibilidade), bool(uf))
    pagina = dbmod.query_all(conn, f"""
        WITH RECURSIVE {prefixo} candidatos AS MATERIALIZED (
            SELECT p.id FROM PONTO_FISCALIZACAO p {recorte}
            LEFT JOIN VIA v ON v.id=p.via_id
            LEFT JOIN SITUACAO_OPERACIONAL so ON so.id=p.situacao_operacional_id
            {where}
        ) {resolver}, filtrados AS MATERIALIZED (
            SELECT id FROM resolvidos WHERE id IS NOT NULL
        ), pagina AS MATERIALIZED (SELECT id FROM filtrados ORDER BY id LIMIT ? OFFSET ?),
        pagina_territorio AS MATERIALIZED ({uf_pagina})
        SELECT total.quantidade, selecionados.*
        FROM (SELECT COUNT(*) AS quantidade FROM filtrados) total
        LEFT JOIN (
            {selecao}
            JOIN pagina_territorio ON pagina_territorio.id=p.id
        ) selecionados ON 1=1
        ORDER BY selecionados.ponto_id
    """, [*([uf] if uf else []), *params, *params_alias,
          dbmod.limite_sql(conn, limite), offset])
    total = pagina[0]["quantidade"]
    rows = [(r, None) for r in pagina if r["ponto_id"] is not None]
    recs = _montar_pontos(conn, rows, filtros.get("incluir_operacoes", True), visao)
    return recs, {"total_pontos": total, "retornados": len(recs),
                  "proximo_cursor": str(offset + limite) if limite and offset + limite < total else None}


def exportar_cadastral(conn, lote=200):
    """Projeção pública do cadastro num único snapshot, incluindo inativos."""
    clausulas, params = _filtros_extra({"incluir_inativos": True}, conn)
    sql = _PONTO_SQL + (" WHERE " + " AND ".join(clausulas) if clausulas else "")
    visao = IdentidadeSQL(conn)
    rows = dbmod.query_all(conn, sql + " ORDER BY p.id", params)
    contexto = _contexto_canonico(conn, rows, visao)
    pontos = {}
    for row in rows:
        row = _linha_canonica(conn, row, visao, contexto)
        if row is not None:
            pontos[row["ponto_id"]] = row
    ids = sorted(pontos)
    for inicio in range(0, len(ids), lote):
        recorte = [(pontos[pid], None) for pid in ids[inicio:inicio + lote]]
        yield from _montar_pontos(conn, recorte, True, visao)
