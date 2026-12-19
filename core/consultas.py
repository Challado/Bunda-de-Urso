# -*- coding: utf-8 -*-
"""Consultas read-only sobre o banco local (spec 9, 11, 14).

Recorte, identidade, totais e relações da página compartilham uma fotografia.
Enriquecimentos usam LEFT JOIN: dado complementar ausente nao elimina o principal.
"""
import datetime
import json
import math
import re
from collections import defaultdict

from . import db as dbmod
from . import geo, identidade_sql
from .leitura_sql import Leitura, agrupar
from . import georesolver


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
FROM alvos a
JOIN PONTO_FISCALIZACAO p ON p.id=a.id
LEFT JOIN ENDERECO en ON en.id = p.endereco_id
LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id = p.posicao_id
LEFT JOIN QUALIDADE_POSICAO qp ON qp.id = pos.qualidade_posicao_id
LEFT JOIN MUNICIPIO m ON m.codigo_ibge = p.municipio_id
LEFT JOIN VIA v ON v.id = p.via_id
LEFT JOIN TIPO_VIA tv ON tv.id = v.tipo_via_id
LEFT JOIN SITUACAO_OPERACIONAL so ON so.id = p.situacao_operacional_id
"""


def _filtros_extra(filtros, *, recortar_uf=False):
    clauses = []
    params = []
    if filtros.get("uf") and not recortar_uf:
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
    return clauses, params


def _distancia(lat, lon, origem_lat="?", origem_lon="?"):
    """Haversine em metros nos dois motores, incluindo o antimeridiano."""
    return f"""({2 * geo.EARTH_RADIUS_M} * asin(sqrt(
        power(sin(radians({lat} - {origem_lat}) / 2.0), 2) +
        cos(radians({origem_lat})) * cos(radians({lat})) * power(sin(radians({lon} - {origem_lon}) / 2.0), 2)
    )))"""


def _caixa_relativa(lat, lon, raio):
    """Expanda o centro de cada busca, inclusive na linha de mudança de data."""
    delta = math.degrees(raio / geo.EARTH_RADIUS_M)
    return f"""({lat} BETWEEN centro.latitude-? AND centro.latitude+?
        AND (ABS(centro.latitude)+?>=90 OR
            ABS({lon}-centro.longitude) * cos(radians(ABS(centro.latitude)+?))<=?
            OR ABS({lon}-centro.longitude)>180))""", [delta] * 5


def _incluir_calibracao(q):
    # O CSV é entrada externa. Cada intervalo só cobre o próprio segmento.
    intervalos = []
    for via, ancoras in georesolver.calibracao().items():
        if len(ancoras) < 2:
            continue
        for grupo in georesolver.agrupar_segmentos(ancoras).values():
            for ordem, (a, b) in enumerate(zip(grupo, grupo[1:] or grupo)):
                intervalos.append(dict(via=via, k1=a["km"], k2=b["km"], x1=a["lat"], x2=b["lat"],
                                       y1=a["lon"], y2=b["lon"], primeiro=int(ordem == 0)))
    if not intervalos:
        return False
    if q.postgres:
        entrada = """SELECT * FROM json_to_recordset(CAST(? AS json)) AS t(
            via text,k1 float8,k2 float8,x1 float8,x2 float8,y1 float8,y2 float8,primeiro int)"""
    else:
        entrada = "SELECT " + ", ".join(f"json_extract(value,'$.{k}') AS {k}" for k in intervalos[0])
        entrada += " FROM json_each(?)"
    q.definir("intervalos", entrada, [json.dumps(intervalos)])
    q.definir("inferidos", """
        SELECT id, MAX(x1 + t*(x2-x1)) AS lat, MAX(y1 + t*(y2-y1)) AS lon FROM (
            SELECT p.id,a.*, COALESCE(1.0*(p.km-a.k1)/NULLIF(a.k2-a.k1,0),0) AS t
            FROM PONTO_FISCALIZACAO p JOIN VIA v ON v.id=p.via_id
            JOIN intervalos a ON a.via=v.codigo AND p.km BETWEEN a.k1 AND a.k2
              AND (a.primeiro=1 OR p.km>a.k1)
            WHERE p.posicao_id IS NULL
        ) pares GROUP BY id HAVING COUNT(*)=1
    """)
    return True


def _pagina_raio(q, raio, pontual, limite, offset):
    """Filtre o grupo antes da paginação. Os totais usam todos os elegíveis."""
    elegiveis, argumentos = "distancia<=?", [raio]
    origem = "membros_raio m"
    if q.postgres:
        q.definir("membros_raio", """
            SELECT d.id, COALESCE(m.entidade_id,d.id) AS membro FROM distancias d
            LEFT JOIN mapa_ponto i ON i.entidade_id=d.id
            LEFT JOIN mapa_ponto m ON m.canonico_id=i.canonico_id WHERE d.distancia<=?
        """, [raio])
    if pontual is not None:
        operador = "=" if pontual else "<>"
        if q.postgres:
            prefixo, membro, argumentos = "id IN (SELECT m.id FROM membros_raio m", "m.membro", []
            origem = "pagina_total d JOIN membros_raio m ON m.id=d.id"
        else:
            # Semente correlacionada. Uma segunda referência a distancias
            # repetiria a expansão de toda a raiz em cada ramo da página.
            membros = identidade_sql.membros_sqlite("ponto", "SELECT d.id AS id")
            prefixo, membro = f"distancia<=? AND EXISTS (SELECT 1 FROM ({membros}) m", "m.id"
        elegiveis = f"""{prefixo}
            JOIN REGIME_FISCALIZACAO r ON r.ponto_id={membro}
            JOIN MODALIDADE_FISCALIZACAO f ON f.id=r.modalidade_id
            WHERE f.codigo<>'desconhecida' AND f.codigo {operador} 'pontual')"""
    q.pagina(f"SELECT * FROM distancias d WHERE {elegiveis}", argumentos, "distancia,id", limite, offset)
    if not q.postgres:
        membros = identidade_sql.membros_sqlite("ponto", "SELECT id FROM pagina_total")
        q.definir("membros_raio", f"SELECT id AS membro FROM ({membros})")
    return origem


def buscar_pontos(conn, lat, lon, raio, filtros=None, limite=100, cursor=None, *,
                  base=None, incluir_trechos=False):
    filtros = filtros or {}
    q = Leitura(conn)
    publicacao = dbmod.publicacao(conn)
    _identidades(q, publicacao)
    inferidos = _incluir_calibracao(q)
    bb = geo.bounding_box(lat, lon, raio)
    bbox, valores = _clausula_bbox_posicao(bb)
    cond, params = _filtros_extra(filtros)
    cond.append(f"(({bbox}) OR inf.id IS NOT NULL)" if inferidos else bbox)
    from .governanca import clausulas_consulta
    regras, argumentos = clausulas_consulta(conn)
    _resolver_pontos(q, cond + regras, params + valores + argumentos, publicacao,
                     inferidos=inferidos)
    x, y = "pos.latitude", "pos.longitude"
    complemento = ""
    if inferidos:
        x, y = "COALESCE(pos.latitude,inf.lat)", "COALESCE(pos.longitude,inf.lon)"
        complemento = "LEFT JOIN inferidos inf ON inf.id=p.id"
    q.definir("distancias", f"""
        SELECT p.id, {_distancia(x, y)} AS distancia, {x} AS lat, {y} AS lon,
               CASE WHEN p.posicao_id IS NULL OR qp.codigo='inferida' THEN 1 ELSE 0 END AS inferida
        FROM resolvidos r JOIN PONTO_FISCALIZACAO p ON p.id=r.id
        LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id
        LEFT JOIN QUALIDADE_POSICAO qp ON qp.id=pos.qualidade_posicao_id
        {complemento}
    """, [lat, lat, lon])
    pontual = filtros.get("fiscalizacao_pontual")
    offset = _offset_cursor(cursor)
    origem = _pagina_raio(q, raio, pontual, limite, offset)
    q.definir("equipamentos_raio", f"""
        SELECT DISTINCT COALESCE(l.equipamento_id,i.equipamento_id) AS id
        FROM {origem} JOIN INSTALACAO i ON i.ponto_id=m.membro
        LEFT JOIN legados l ON l.alias_id=i.equipamento_id
    """)
    q.incluir("totais", """
        SELECT (SELECT COUNT(*) FROM pagina_total WHERE inferida=1) AS inferidos,
               COUNT(DISTINCT COALESCE(me.canonico_id,e.id)) AS equipamentos
        FROM equipamentos_raio e LEFT JOIN mapa_equipamento me ON me.entidade_id=e.id
    """, "inferidos equipamentos")
    _incluir_pontos(q, publicacao, filtros.get("incluir_operacoes", True), raio=True)
    if inferidos:
        q.incluir("inferidos", "SELECT id,lat,lon FROM pagina WHERE id IN (SELECT id FROM inferidos)",
                  "id lat lon")
    if incluir_trechos:
        _incluir_trechos(q, lat, lon, raio, filtros, limite, 0)
    linhas = _ler(q, base)
    visao = _Identidades(linhas)
    por_id = {r["id"]:r for r in linhas["inferidos"]}
    for r in linhas["pontos"]:
        if r["principal"] in por_id:
            i = por_id[r["principal"]]
            r.update(latitude=i["lat"], longitude=i["lon"], qualidade=georesolver.QUALIDADE_INFERIDA,
                     metodo_obtencao=georesolver.METODO)
    records = _formatar_pontos(linhas, visao, _formatar_instrumentos(linhas, visao))
    meta = _meta_pagina(linhas, "total_pontos", records, limite, offset)
    totais = linhas["totais"][0]
    meta.update(total_equipamentos=totais["equipamentos"], total_inferidos=totais["inferidos"])
    if incluir_trechos:
        meta.update(trechos=_formatar_trechos(linhas), total_trechos=linhas["trechos_contagem"][0]["n"])
    return records, meta


def _meta_pagina(linhas, campo, registros, limite, offset, nome="pagina"):
    total = linhas[nome + "_contagem"][0]["n"]
    return {campo: total, "retornados": len(registros),
            "proximo_cursor": str(offset + limite) if limite and offset + limite < total else None}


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


def _documentos_sql(tipo):
    tabela, coluna = _VINCULOS_DOCUMENTO[tipo]
    return f"""
        SELECT v.{coluna} AS entidade_id, v.documento_id, td.codigo AS tipo, d.codigo_documento,
               d.titulo, d.url, d.data_emissao, d.validade_ate,
               o.nome AS orgao_emissor, d.hash_conteudo, d.descricao
        FROM {tabela} v
        LEFT JOIN DOCUMENTO d ON d.id=v.documento_id
        LEFT JOIN TIPO_DOCUMENTO td ON td.id=d.tipo_documento_id
        LEFT JOIN ORGANIZACAO o ON o.id=d.orgao_emissor_id
        WHERE v.{coluna} IN ({{ids}}) ORDER BY v.documento_id
        """


def _formatar_documentos(rows):
    grupos = defaultdict(list)
    for d in rows:
        grupos[d["entidade_id"]].append({
            "id": "D-%d" % d["documento_id"], "tipo_documento": d["tipo"],
            **{k: d[k] for k in ("codigo_documento", "titulo", "url", "data_emissao",
                                 "validade_ate", "orgao_emissor", "hash_conteudo", "descricao")},
        })
    return grupos


def _identificadores_sql(tipo):
    tabela, coluna = _VINCULOS_IDENTIFICADOR[tipo]
    return f"""
        SELECT v.{coluna} AS entidade_id, COALESCE(g.valor_original, ex.valor) AS valor,
               ti.codigo AS tipo, f.nome AS fonte, v.vigencia_inicio, v.vigencia_fim
        FROM {tabela} v
        LEFT JOIN IDENTIFICADOR_EXTERNO ex ON ex.id=v.identificador_id
        LEFT JOIN IDENTIFICADOR_GRAFIA g ON g.identificador_id=ex.id
        LEFT JOIN TIPO_IDENTIFICADOR ti ON ti.id=ex.tipo_identificador_id
        LEFT JOIN FONTE f ON f.id=ex.fonte_id
        WHERE v.{coluna} IN ({{ids}}) ORDER BY v.id
        """


def _formatar_identificadores(rows):
    grupos = defaultdict(list)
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
        FROM LIMITE_VELOCIDADE l WHERE l.ponto_id IN ({ids})
        UNION ALL
        SELECT f.ponto_id, l.id, l.faixa_id, l.velocidade_kmh, l.vigencia_inicio,
               l.vigencia_fim, l.registro_fonte_id, l.categoria_veiculo_id
        FROM LIMITE_VELOCIDADE l JOIN FAIXA_FISCALIZACAO f ON f.id=l.faixa_id
        WHERE l.ponto_id IS NULL AND f.ponto_id IN ({ids})
    ) vinculo LEFT JOIN CATEGORIA_VEICULO c ON c.id=vinculo.categoria_veiculo_id
    ORDER BY vinculo.id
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
    if len(itens) < 2:
        return itens
    vistos, saida = set(), []
    for item in itens:
        chave = json.dumps(item, sort_keys=True, ensure_ascii=False)
        if chave not in vistos:
            vistos.add(chave)
            saida.append(item)
    return saida


##-- BUNDITA DE URSO #{1} -- Aliases precisam resolver o ponto vencedor sem ressuscitar entidades removidas. ##
def _linha_canonica(row):
    """Projeção geográfica compartilhada com a auditoria de conservação."""
    if row["id"] is not None:
        return row["lat_projetada"], row["lon_projetada"]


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


_FONTES_PONTOS = """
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


_FONTES_REGISTROS = """
    WITH selecionados AS MATERIALIZED (
        SELECT id AS alvo_id, artefato_id FROM REGISTRO_FONTE WHERE id IN ({ids})
    )
    """


def _fontes_dos_registros(conn, ids):
    sql = _FONTES_REGISTROS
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


def _incluir_publicacoes(q):
    q.definir("evidencias", """
        SELECT registro_id, MAX(direto) AS direto, MAX(proprio) AS proprio FROM (
            SELECT registro_id,1 AS direto,1 AS proprio FROM VINCULO_REGISTRO_PONTO
            WHERE ponto_id IN (SELECT id FROM alvos)
            UNION ALL SELECT ve.registro_id,0,1 FROM INSTALACAO i
            JOIN VINCULO_REGISTRO_EQUIPAMENTO ve ON ve.equipamento_id=i.equipamento_id
            WHERE i.ponto_id IN (SELECT id FROM alvos) AND ve.decisao_id IS NULL
            UNION ALL SELECT registro_fonte_id,0,0 FROM verificacoes
            UNION ALL SELECT registro_id,0,0 FROM locais
            UNION ALL SELECT id,0,0 FROM outras
        ) vinculos GROUP BY registro_id
    """)
    q.incluir("evidencias", """
        SELECT e.direto,e.proprio,r.id AS registro_id, r.identificador_na_fonte,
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
        JOIN evidencias e ON e.registro_id=r.id
        ORDER BY COALESCE(CAST(a.baixado_em AS TEXT),'') DESC,r.id DESC
    """, "direto proprio registro_id identificador_na_fonte payload_original hash_sha256 baixado_em recurso "
         "url_recurso fonte_id nome url_institucional natureza organizacao")


def _dados_por_fonte(linhas, registros_metrologicos, registros_cadastrais):
    grupos = {}
    relacionados = set(registros_metrologicos) | set(registros_cadastrais)
    for row in linhas["evidencias"]:
        if not row["proprio"] and row["registro_id"] not in relacionados:
            continue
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
            "escopo_vinculo": ("ponto" if row["direto"] else
                              "correspondencia_cadastral" if row["registro_id"] in registros_cadastrais else "equipamento"),
        })
    return sorted(grupos.values(), key=lambda grupo: ((grupo["nome"] or "").casefold(), grupo["id"] or ""))


def buscar_ponto_por_id(conn, pid_str, *, incluir_ocultos=False, base=None):
    """Detalhe público filtrado; ocultos são consultados pela gestão autenticada."""
    try:
        pid = int(str(pid_str).upper().replace("P-", ""))
    except (TypeError, ValueError):
        return None
    from . import governanca, metrologia
    q = Leitura(conn)
    publicacao = dbmod.publicacao(conn)
    _identidades(q, publicacao)
    cond = _visibilidade(publicacao)
    _resolver_pontos(q, ["p.id=?"] + ([] if incluir_ocultos else cond), [pid], publicacao)
    q.definir("pagina", "SELECT id,NULL AS distancia FROM resolvidos WHERE id IS NOT NULL")
    metrologia.incluir_correspondencias(q, pid, cond)
    _incluir_pontos(q, publicacao, True, detalhe=True)
    _incluir_publicacoes(q)
    if incluir_ocultos and publicacao:
        governanca.incluir_gestao(q, pid)
    _incluir_fontes(q, "posicao", """SELECT pos.registro_fonte_id FROM pagina pg
        JOIN PONTO_FISCALIZACAO p ON p.id=pg.id JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id""")
    if publicacao:
        q.incluir("hist", """SELECT id,ponto_id,quem_rotulo,quando,tipo,motivo,campos_json
            FROM RADAR_ALTERACAO WHERE ponto_id IN (SELECT id FROM alvos) ORDER BY quando,id""",
                  "id ponto_id quem_rotulo quando tipo motivo campos_json")
    linhas = _ler(q, base)
    if not linhas["pontos"]:
        return None
    visao = _Identidades(linhas)
    instrumentos = _formatar_instrumentos(linhas, visao)
    correspondencia = metrologia.correspondencias_por_local(linhas, pid, visao)
    registro = _formatar_pontos(linhas, visao, instrumentos)[0]
    for candidato in correspondencia["candidatos"]:
        instrumento = instrumentos.get(_id_equipamento(candidato["equipamento_id"]), {})
        registros = set(candidato["registros_origem"])
        candidato["verificacoes_metrologicas"] = [v for v in instrumento.get("verificacoes_metrologicas", ())
                                                if v["fonte_registro_id"] in registros]
    r = next(r for r in linhas["pontos"] if r["principal"] is not None)
    if r["qualidade"] == "inferida" and r["registro_posicao"] is not None:
        fontes_posicao = _formatar_fontes(linhas, "posicao")[r["registro_posicao"]]
        registro["localizacao"]["fonte_posicao"] = next(iter(fontes_posicao), None)
    verificacoes = [v for e in registro["equipamentos"] for v in e["verificacoes_metrologicas"]]
    origens = [origem for v in verificacoes for origem in v.get("origens", [v])]
    registro["correspondencia_metrologica"] = correspondencia
    registro["conflitos"] = _unicos(registro["conflitos"] + correspondencia["divergencias"])
    if correspondencia["divergencias"]:
        registro["confianca"] = "conflitante"
    registro['historico_atualizacoes'] = governanca.formatar_historico(linhas["hist"], publico=True)
    registro["dados_por_fonte"] = _dados_por_fonte(
        linhas, [v["fonte_registro_id"] for v in origens], correspondencia["registros_relacionados"])
    registro["fontes"] = _fontes_por_recurso(registro["fontes"] + [v["fonte"] for v in origens if v["fonte"]])
    registro["ultima_coleta"] = _ultima_coleta(registro["fontes"])
    for alteracao in sorted(linhas["hist"], key=lambda r: r["id"], reverse=True):
        if alteracao["ponto_id"] != r["ponto_id"] or alteracao["tipo"] != "editado":
            continue
        try:
            complemento = json.loads(alteracao["campos_json"] or "{}").get("complemento_proximidade")
        except (ValueError, TypeError, AttributeError):
            continue
        if complemento:
            registro["proveniencia_campos"]["complemento_proximidade"] = complemento
            break
    if incluir_ocultos and publicacao:
        governanca.montar_gestao(registro, linhas)
    return registro


def _incluir_catalogo(q, fid=None):
    filtro = "WHERE f.id=?" if fid is not None else ""
    q.incluir("catalogo", f"""
        SELECT f.id, f.nome, f.esfera, f.situacao,
               f.url_institucional, f.periodicidade_declarada,
               o.nome AS organizacao, n.codigo AS natureza,
               rf.id AS recurso_id, rf.nome AS recurso_nome, rf.url_recurso,
               rf.formato_origem, rf.status_integracao
        FROM FONTE f
        LEFT JOIN ORGANIZACAO o ON o.id=f.organizacao_id
        LEFT JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
        LEFT JOIN RECURSO_FONTE rf ON rf.fonte_id=f.id
        {filtro} ORDER BY f.nome, rf.id
    """, "id nome esfera situacao url_institucional periodicidade_declarada organizacao natureza recurso_id "
         "recurso_nome url_recurso formato_origem status_integracao", [fid] if filtro else [])


def listar_fontes(conn):
    q = Leitura(conn)
    _incluir_catalogo(q)
    return _formatar_catalogo(q.executar()["catalogo"])


def _formatar_catalogo(rows):
    fontes = {}
    for f in rows:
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


def _incluir_base(q):
    q.incluir("foto", """
        SELECT s.identificador_versao, s.publicado_em,
               (SELECT MAX(a.data_publicacao_origem) FROM SNAPSHOT_RECURSO sr
                JOIN ARTEFATO_COLETA a ON a.id=sr.artefato_id WHERE sr.snapshot_id=s.id) AS origem
        FROM SNAPSHOT_PUBLICADO s WHERE s.status='publicado'
        ORDER BY s.publicado_em DESC, s.id DESC LIMIT 1
    """, "identificador_versao publicado_em origem")
    q.incluir("base", """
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
    """, "nome sucesso falha pendente")


def metadados_base(conn):
    q = Leitura(conn)
    _incluir_base(q)
    return _metadados(q.executar())


def _ler(q, base):
    if base is not None:
        _incluir_base(q)
    linhas = q.executar()
    if base is not None:
        base.update(_metadados(linhas))
    return linhas


def _metadados(linhas):
    fotografia = next(iter(linhas["foto"]), {})
    meta = {"snapshot_id": fotografia.get("identificador_versao"),
            "publicado_em": fotografia.get("publicado_em"), "fontes": [],
            "fontes_indisponiveis": [], "limitacoes": [],
            "ultima_sincronizacao_valida": None, "publicacao_origem": fotografia.get("origem")}
    for r in linhas["base"]:
        meta["fontes"].append({"nome": r["nome"]})
        if r["falha"]:
            meta["fontes_indisponiveis"].append(r["nome"])
        if r["pendente"]:
            meta["limitacoes"].append(f"{r['nome']} tem recurso sem coleta registrada.")
        anterior = meta["ultima_sincronizacao_valida"]
        if r["sucesso"] and (anterior is None or r["sucesso"] > anterior):
            meta["ultima_sincronizacao_valida"] = r["sucesso"]
    if meta["fontes_indisponiveis"]:
        meta["limitacoes"].append("O arquivo local pode conter dados anteriores à última tentativa de coleta.")
    return meta


##-- BUNDITA DE URSO #{1} -- As contagens publicas ainda somavam aliases como entidades distintas. ##
def status_base(conn):
    q = Leitura(conn)
    _incluir_catalogo(q)
    publica = "_PUBLICA" if dbmod.publicacao(conn) else ""
    q.incluir("resumo", f"""
        SELECT (SELECT count(*) FROM PONTO_FISCALIZACAO) -
               (SELECT count(*) FROM IDENTIDADE_PONTO WHERE entidade_id<>canonico_id) AS total_pontos,
               (SELECT count(*) FROM EQUIPAMENTO) -
               (SELECT count(*) FROM IDENTIDADE_EQUIPAMENTO{publica} WHERE entidade_id<>canonico_id)
               AS total_equipamentos, s.identificador_versao AS snapshot_id,s.publicado_em
        FROM (SELECT 1) base LEFT JOIN (
            SELECT identificador_versao,publicado_em FROM SNAPSHOT_PUBLICADO ORDER BY publicado_em DESC LIMIT 1
        ) s ON 1=1""", "total_pontos total_equipamentos snapshot_id publicado_em")
    linhas = q.executar()
    fontes = _formatar_catalogo(linhas["catalogo"])
    return dict(linhas["resumo"][0], total_fontes=len(fontes), fontes=fontes)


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


def _offset_cursor(cursor):
    try:
        return max(0, int(cursor))
    except (TypeError, ValueError):
        return 0


def _montar_trecho(r, cidades, geometrias, origens, fontes, docs):
    tid = r["trecho_id"]
    municipios = []
    uf = r["uf_sigla"]
    for m in cidades[tid]:
        municipios.append({"codigo_ibge": m["codigo_ibge"], "nome": m["nome"],
                           "uf": m["uf_sigla"]})
        uf = uf or m["uf_sigla"]
    vertices = []
    evidencias_geometria = set()
    inferida = False
    for v in geometrias[tid]:
        vertices.append({"latitude": v["latitude"],
                         "longitude": v["longitude"]})
        if v["codigo"] == "inferida":
            inferida = True
            if v["registro_fonte_id"] is not None:
                evidencias_geometria.add(v["registro_fonte_id"])
    fontes_geometria = {i: fontes[i] for i in sorted(evidencias_geometria)}
    documentos = docs[tid]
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
        "fontes": _fontes_por_recurso(f for o in origens[tid] for f in fontes[o["registro_id"]]),
        "indicador": "pode_haver_fiscalizacao",
        "radar_instalado_confirmado": None,
    }


def _incluir_trechos(q, lat, lon, raio, filtros, limite, offset):
    clauses, params = _filtros_trecho(filtros)
    if lat is not None and lon is not None and raio is not None:
        cond, bbox = _clausula_bbox_vertices(geo.bounding_box(lat, lon, raio))
        clauses.append(cond[:-1] + " AND " + _distancia("vp.latitude", "vp.longitude") + "<=?)")
        params.extend([*bbox, lat, lat, lon, raio])
    ordem = "CAST(trecho_id AS TEXT)"
    q.pagina(_TRECHO_SQL + " WHERE " + " AND ".join(clauses), params, ordem, limite, offset, "trechos")
    q.incluir("trechos", "SELECT * FROM trechos ORDER BY " + ordem,
              "trecho_id km_inicio km_fim criterio_inclusao vigencia_inicio vigencia_fim situacao "
              "registro_fonte_id via_codigo via_nome sentido uf_sigla")
    q.incluir("cidades", """SELECT tm.trecho_id,tm.municipio_id AS codigo_ibge,m.nome,m.uf_sigla
        FROM TRECHO_MUNICIPIO tm JOIN trechos t ON t.trecho_id=tm.trecho_id
        LEFT JOIN MUNICIPIO m ON m.codigo_ibge=tm.municipio_id ORDER BY m.nome""",
              "trecho_id codigo_ibge nome uf_sigla")
    q.definir("vertices", """SELECT tv.trecho_id,tv.ordem,p.latitude,p.longitude,p.registro_fonte_id,q.codigo
        FROM TRECHO_VERTICE tv JOIN trechos t ON t.trecho_id=tv.trecho_id
        JOIN POSICAO_GEOGRAFICA p ON p.id=tv.posicao_id
        LEFT JOIN QUALIDADE_POSICAO q ON q.id=p.qualidade_posicao_id""")
    q.incluir("vertices", "SELECT * FROM vertices ORDER BY ordem",
              "trecho_id latitude longitude registro_fonte_id codigo")
    q.definir("origens", """SELECT trecho_id,registro_fonte_id AS registro_id FROM trechos UNION
        SELECT v.trecho_id,v.registro_id FROM VINCULO_REGISTRO_TRECHO v JOIN trechos t ON t.trecho_id=v.trecho_id""")
    q.incluir("origens", "SELECT * FROM origens ORDER BY registro_id", "trecho_id registro_id")
    _incluir_fontes(q, "trecho", "SELECT registro_id FROM origens UNION SELECT registro_fonte_id FROM vertices")
    _incluir_anexos(q, "trecho", "SELECT trecho_id FROM trechos")


def _formatar_trechos(linhas):
    cidades, vertices, origens = (agrupar(linhas[k], "trecho_id") for k in ("cidades", "vertices", "origens"))
    fontes = _formatar_fontes(linhas, "trecho")
    docs = _formatar_documentos(linhas["doc_trecho"])
    return [_montar_trecho(r, cidades, vertices, origens, fontes, docs) for r in linhas["trechos"]]


def buscar_trechos(conn, lat=None, lon=None, raio=None, filtros=None, limite=100, cursor=None, *, base=None):
    q = Leitura(conn)
    offset = _offset_cursor(cursor)
    _incluir_trechos(q, lat, lon, raio, filtros or {}, limite, offset)
    linhas = _ler(q, base)
    registros = _formatar_trechos(linhas)
    return registros, _meta_pagina(linhas, "total_trechos", registros, limite, offset, "trechos")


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


_OP_DIAS = """
        SELECT recorrencia_id, dia_semana, hora_inicio, hora_fim FROM RECORRENCIA_DIA
        WHERE recorrencia_id IN ({ids}) ORDER BY dia_semana, hora_inicio
    """

_OP_RECORRENCIAS = """
        SELECT operacao_id, id, regra_repeticao, fuso_horario, data_inicio, data_fim
        FROM OPERACAO_RECORRENCIA WHERE operacao_id IN ({ids}) ORDER BY id
    """

_OP_FAIXAS = """
        SELECT operacao_id, faixa_id FROM OPERACAO_FAIXA
        WHERE operacao_id IN ({ids}) ORDER BY faixa_id
    """

_OP_EQUIPAMENTOS = """
        SELECT operacao_id, equipamento_id FROM OPERACAO_EQUIPAMENTO
        WHERE operacao_id IN ({ids}) ORDER BY equipamento_id
    """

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


def buscar_operacoes(conn, lat=None, lon=None, raio=None, filtros=None,
                     limite=100, cursor=None, *, base=None):
    q = Leitura(conn)
    clauses, params = _filtros_operacao(filtros or {})
    if lat is not None and lon is not None and raio is not None:
        cond, bbox = _clausula_bbox_posicao(geo.bounding_box(lat, lon, raio))
        clauses.extend([cond, _distancia("pos.latitude", "pos.longitude") + "<=?"])
        params.extend([*bbox, lat, lat, lon, raio])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    ordem = "CAST(operacao_id AS TEXT)"
    offset = _offset_cursor(cursor)
    q.pagina(_OPERACAO_SQL + where, params, ordem, limite, offset)
    _incluir_operacoes(q, "SELECT * FROM pagina", ordem)
    linhas = _ler(q, base)
    registros = _formatar_operacoes(linhas)
    return registros, _meta_pagina(linhas, "total_operacoes", registros, limite, offset)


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


_EQ_VERIFICACOES = """
        SELECT v.equipamento_id, v.id, tv.codigo AS tipo, v.data_verificacao,
               v.validade_ate, rv.codigo AS resultado, v.numero_certificado,
               v.norma_aplicada, v.observacoes, v.registro_fonte_id, org.nome AS orgao
        FROM VERIFICACAO_METROLOGICA v
        LEFT JOIN TIPO_VERIFICACAO tv ON tv.id=v.tipo_verificacao_id
        LEFT JOIN RESULTADO_VERIFICACAO rv ON rv.id=v.resultado_id
        LEFT JOIN ORGANIZACAO org ON org.id=v.orgao_executor_id
        WHERE v.equipamento_id IN ({ids}) ORDER BY v.id
    """

_EQ_FAIXAS = """
        SELECT instalacao_id, faixa_id FROM INSTALACAO_FAIXA
        WHERE instalacao_id IN ({ids}) ORDER BY faixa_id
    """

_EQ_INSTALACOES = """
        SELECT i.equipamento_id, i.id, i.ponto_id, i.inicio_em, i.fim_em,
               i.data_inicio_autuacao, i.data_inicio_educativo, so.codigo AS situacao, fe.descricao AS funcao
        FROM INSTALACAO i
        LEFT JOIN SITUACAO_OPERACIONAL so ON so.id=i.situacao_operacional_id
        LEFT JOIN FUNCAO_EQUIPAMENTO fe ON fe.id=i.funcao_equipamento_id
        WHERE i.equipamento_id IN ({ids}) ORDER BY i.id
    """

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
def montar_equipamentos(conn, ids, visao=None, *, base=None):
    ids = set(ids)
    if not ids:
        return {}
    q = Leitura(conn)
    publicacao = dbmod.publicacao(conn)
    _identidades(q, publicacao)
    q.definir("entrada", *dbmod.entrada_ids(conn, ids))
    _incluir_instrumentos(q, "SELECT id FROM entrada", publicacao, completos=True)
    linhas = _ler(q, base)
    visao = _Identidades(linhas)
    detalhes = _formatar_instrumentos(linhas, visao)
    return {eid: detalhes[cid] for eid in ids if (cid := visao.canonico("equipamento", eid)) in detalhes}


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


def buscar_equipamento_por_id(conn, ident, visao=None, *, base=None):
    try:
        eid = _id_equipamento(ident)
    except (TypeError, ValueError):
        return None
    return montar_equipamentos(conn, [eid], visao, base=base).get(eid)


# =========================================================================
# /api/v1/fontes/{id} — detalhe de UMA fonte
# =========================================================================
def buscar_fonte_por_id(conn, ident, *, base=None):
    try:
        fid = int(str(ident).upper().replace("S-", ""))
    except (TypeError, ValueError):
        return None
    q = Leitura(conn)
    _incluir_catalogo(q, fid)
    return next(iter(_formatar_catalogo(_ler(q, base)["catalogo"])), None)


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


def listar_atualizacoes(conn, filtros=None, limite=100, cursor=None, *, base=None, snapshots=None):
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
    q = Leitura(conn)
    offset = _offset_cursor(cursor)
    ordem = "iniciada_em DESC, execucao_id DESC"
    q.pagina(_EXEC_SQL + where, params, ordem, limite, offset)
    q.incluir("execucoes", "SELECT * FROM pagina ORDER BY " + ordem,
              "execucao_id iniciada_em terminada_em status http_status tentativas linhas_recebidas "
              "linhas_validas linhas_rejeitadas registros_criados registros_alterados erro_codigo erro_detalhe "
              "artefato_id recurso_id recurso_nome url_recurso fonte_id fonte_nome fonte_esfera artefato_hash")
    if snapshots is not None:
        _incluir_snapshots(q, 50 if limite else 0)
    linhas = _ler(q, base)
    if snapshots is not None:
        snapshots.extend(_formatar_snapshots(linhas["snapshots"]))
    records = [montar_execucao(conn, r) for r in linhas["execucoes"]]
    return records, _meta_pagina(linhas, "total_atualizacoes", records, limite, offset)


def _incluir_snapshots(q, limite):
    q.incluir("snapshots", """SELECT id,identificador_versao,publicado_em,status,resumo_validacao,anterior_id
        FROM SNAPSHOT_PUBLICADO ORDER BY publicado_em DESC,id DESC""" + (" LIMIT ?" if limite else ""),
        "id identificador_versao publicado_em status resumo_validacao anterior_id", [limite] if limite else [])


def listar_snapshots(conn, limite=50):
    q = Leitura(conn)
    _incluir_snapshots(q, limite)
    return _formatar_snapshots(q.executar()["snapshots"])


def _formatar_snapshots(rows):
    out = []
    for s in rows:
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


def _montar_observacao_trafego(r, fontes):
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


def buscar_trafego(conn, limite=100, ponto_id=None, cursor=None, *, base=None):
    """Observacoes agregadas de trafego (mais recentes primeiro)."""
    clauses, params = [], []
    if ponto_id is not None:
        clauses.append("o.ponto_id = ?")
        params.append(int(ponto_id))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    q = Leitura(conn)
    offset = _offset_cursor(cursor)
    q.pagina(_TRAFEGO_SQL + where, params, "observacao_id DESC", limite, offset)
    q.incluir("observacoes", "SELECT * FROM pagina ORDER BY observacao_id DESC",
              "observacao_id ponto_id equipamento_id faixa_id instante_observacao data_observacao "
              "velocidade_publicada velocidade_kmh volume_total registro_fonte_id categoria sentido")
    _incluir_fontes(q, "trafego", "SELECT registro_fonte_id FROM pagina")
    linhas = _ler(q, base)
    fontes = _formatar_fontes(linhas, "trafego")
    registros = [_montar_observacao_trafego(r, fontes[r["registro_fonte_id"]]) for r in linhas["observacoes"]]
    return registros, _meta_pagina(linhas, "total_observacoes", registros, limite, offset)


# =========================================================================
# /api/v1/radares/busca — BUSCA CADASTRAL (sem coordenada/raio)
# =========================================================================
# Mesma projecao de /radares. Cobertura parcial: ausencia de resultado NAO
# prova ausencia de fiscalizacao.
##-- BUNDITA DE URSO #{1} -- Busca cadastral tambem precisa consolidar antes de paginar. ##
def _resolver_pontos(q, condicoes, params, publicacao, *, inferidos=False, auditar=False,
                     uf=None, nome="resolvidos", com_centro=False):
    """Preserve marcações divergentes. Um alias equivalente segue a visibilidade do canônico."""
    igual = "IS NOT DISTINCT FROM" if q.postgres else "IS"
    visivel = re.sub(r"\bp\.", "alvo.", " AND ".join(_visibilidade(publicacao))) or "1=1"
    uf_alvo = _UF_PONTO.replace("m.uf_sigla", "ma.uf_sigla").replace("=p.id", "=alvo.id")
    latitude = "COALESCE(pos.latitude, inf.lat)" if inferidos else "pos.latitude"
    longitude = "COALESCE(pos.longitude, inf.lon)" if inferidos else "pos.longitude"
    complemento = "LEFT JOIN inferidos inf ON inf.id=p.id" if inferidos else ""
    origem = "p.id AS original, pos.latitude, pos.longitude," if auditar else ""
    origem_pontos = "PONTO_FISCALIZACAO"
    if uf and "p.municipio_id = ?" in condicoes:
        # Município confirmado prevalece sobre a UF da publicação.
        condicoes = [*condicoes, "m.uf_sigla=?"]
        params = [*params, uf.upper()]
    elif uf:
        # Caminhos disjuntos. A UF do município tem precedência. Só os
        # pontos sem município precisam consultar a publicação de origem.
        campos = "p.id,p.municipio_id,p.situacao_operacional_id,p.km,p.posicao_id,p.via_id"
        if publicacao:
            campos += ",p.removido_em,p.verificacao_status"
        q.definir("pontos_uf", f"""
            SELECT {campos} FROM MUNICIPIO m JOIN PONTO_FISCALIZACAO p ON p.municipio_id=m.codigo_ibge
            WHERE m.uf_sigla=?
            UNION ALL
            SELECT {campos} FROM PONTO_FISCALIZACAO p
            WHERE p.municipio_id IS NULL AND ({_UF_PUBLICADA_PONTO})=?
        """, (uf.upper(), uf.upper()))
        origem_pontos = "pontos_uf"
    recorte = "candidatos_" + nome
    mapa = "mapa_ponto" if nome == "resolvidos" else "mapa_" + nome
    filtro = " AND ".join(condicoes) or "1=1"
    tabelas = (("m", "MUNICIPIO m ON m.codigo_ibge=p.municipio_id"),
               ("v", "VIA v ON v.id=p.via_id"),
               ("so", "SITUACAO_OPERACIONAL so ON so.id=p.situacao_operacional_id"),
               ("pos", "POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id"))
    juncoes = " ".join("LEFT JOIN " + tabela for alias, tabela in tabelas
                       if re.search(rf"\b{alias}\.", filtro))
    q.definir(recorte, f"""
        SELECT p.id FROM {"centro CROSS JOIN " if com_centro else ""}{origem_pontos} p
        {juncoes} {complemento}
        WHERE {filtro}
    """, params)
    _mapa(q, "ponto", f"SELECT id FROM {recorte}", mapa)
    q.definir(nome, f"""
        SELECT DISTINCT {origem} CASE
            WHEN alvo.id IS NULL OR NOT (
                p.municipio_id {igual} alvo.municipio_id AND v.codigo {igual} va.codigo
                AND p.km {igual} alvo.km AND so.codigo {igual} sa.codigo
                AND {_UF_PONTO} {igual} {uf_alvo}
                AND ({latitude} IS NULL OR {longitude} IS NULL OR
                    ({latitude} {igual} pa.latitude AND {longitude} {igual} pa.longitude)))
                THEN p.id
            WHEN {visivel} THEN alvo.id
        END AS id
        FROM {recorte} c JOIN PONTO_FISCALIZACAO p ON p.id=c.id
        LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id
        LEFT JOIN VIA v ON v.id=p.via_id
        LEFT JOIN SITUACAO_OPERACIONAL so ON so.id=p.situacao_operacional_id
        LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id
        {complemento}
        LEFT JOIN {mapa} i ON i.entidade_id=p.id AND i.canonico_id<>p.id
        LEFT JOIN PONTO_FISCALIZACAO alvo ON alvo.id=i.canonico_id
        LEFT JOIN MUNICIPIO ma ON ma.codigo_ibge=alvo.municipio_id
        LEFT JOIN VIA va ON va.id=alvo.via_id
        LEFT JOIN SITUACAO_OPERACIONAL sa ON sa.id=alvo.situacao_operacional_id
        LEFT JOIN POSICAO_GEOGRAFICA pa ON pa.id=alvo.posicao_id
    """)


def buscar_cadastral(conn, filtros=None, limite=100, cursor=None, *, base=None):
    filtros = filtros or {}
    q = Leitura(conn)
    publicacao = dbmod.publicacao(conn)
    _identidades(q, publicacao)
    offset = max(0, _offset_cursor(cursor))
    uf = filtros.get("uf") if not filtros.get("rodovia") else None
    clauses, params = _filtros_extra(filtros, recortar_uf=bool(uf))
    _resolver_pontos(q, clauses + _visibilidade(publicacao), params, publicacao, uf=uf)
    q.pagina("SELECT id, NULL AS distancia FROM resolvidos WHERE id IS NOT NULL",
             [], "id", limite, offset)
    _incluir_pontos(q, publicacao, filtros.get("incluir_operacoes", True),
                    pagina_curta=q.postgres and 0 < (limite or 0) <= 200)
    linhas = _ler(q, base)
    total = linhas["pagina_contagem"][0]["n"]
    visao = _Identidades(linhas)
    recs = _formatar_pontos(linhas, visao, _formatar_instrumentos(linhas, visao))
    return recs, {"total_pontos": total, "retornados": len(recs),
                  "proximo_cursor": str(offset + limite) if limite and offset + limite < total else None}


def exportar_cadastral(conn, lote=200):
    """Uma fotografia da base inteira, inclusive os inativos."""
    yield from buscar_cadastral(conn, {"incluir_inativos": True}, limite=0)[0]


def _visibilidade(publicacao):
    from .cobertura_sql import VISIBILIDADE_BASE, VISIBILIDADE_CORRESPONDENCIA
    return [*VISIBILIDADE_BASE, VISIBILIDADE_CORRESPONDENCIA] if publicacao else []


def _recortar(modelo, ids, pagina_curta):
    # Na busca curta do PostgreSQL, IN estimava milhares de membros e
    # preferia varrer as tabelas filhas. O array nasce e morre na instrução.
    # Na exportação sem teto preserve o semijoin, inclusive para grandes UFs.
    if pagina_curta:
        modelo = modelo.replace(" IN ({ids})", " = ANY(ARRAY({ids}))")
    return modelo.format(ids=ids)


def _incluir_anexos(q, tipo, ids, pagina_curta=False):
    q.incluir("doc_" + tipo, _recortar(_documentos_sql(tipo), ids, pagina_curta),
              "entidade_id documento_id tipo codigo_documento titulo url data_emissao validade_ate "
              "orgao_emissor hash_conteudo descricao")
    if tipo in _VINCULOS_IDENTIFICADOR:
        q.incluir("ident_" + tipo, _recortar(_identificadores_sql(tipo), ids, pagina_curta),
                  "entidade_id valor tipo fonte vigencia_inicio vigencia_fim")


def _incluir_fontes(q, tipo, ids, pagina_curta=False):
    origem = _FONTES_PONTOS if tipo == "ponto" else _FONTES_REGISTROS
    q.incluir("fonte_" + tipo, _recortar(origem + _FONTES_SQL, ids, pagina_curta),
              "alvo_id id recurso_id nome esfera organizacao url_institucional url_recurso "
              "status_integracao artefato_id hash_sha256 baixado_em iniciada_em")


def _formatar_fontes(linhas, tipo):
    fontes = defaultdict(list)
    for r in linhas["fonte_" + tipo]:
        fontes[r["alvo_id"]].append(_fmt_fonte(r))
    return fontes


def _incluir_operacoes(q, sql, ordem):
    q.definir("operacoes", sql)
    q.incluir("ops", "SELECT * FROM operacoes ORDER BY " + ordem,
              "operacao_id km descricao inicio_em fim_em fuso_original publicado_em ponto_id trecho_id "
              "registro_fonte_id latitude longitude via_codigo via_nome municipio uf modalidade "
              "situacao_operacao orgao_responsavel")
    ids = "SELECT operacao_id FROM operacoes"
    q.incluir("op_eq", _OP_EQUIPAMENTOS.format(ids=ids), "operacao_id equipamento_id")
    q.incluir("op_fx", _OP_FAIXAS.format(ids=ids), "operacao_id faixa_id")
    q.definir("recorrencias", _OP_RECORRENCIAS.format(ids=ids))
    q.incluir("op_rc", "SELECT * FROM recorrencias ORDER BY id",
              "operacao_id id regra_repeticao fuso_horario data_inicio data_fim")
    q.incluir("op_dia", _OP_DIAS.format(ids="SELECT id FROM recorrencias"),
              "recorrencia_id dia_semana hora_inicio hora_fim")
    _incluir_anexos(q, "operacao", ids)
    _incluir_fontes(q, "operacao", "SELECT registro_fonte_id FROM operacoes")


def _formatar_operacoes(linhas):
    dados = (agrupar(linhas["op_eq"], "operacao_id"), agrupar(linhas["op_fx"], "operacao_id"),
             agrupar(linhas["op_rc"], "operacao_id"), agrupar(linhas["op_dia"], "recorrencia_id"),
             _formatar_documentos(linhas["doc_operacao"]),
             _formatar_identificadores(linhas["ident_operacao"]), _formatar_fontes(linhas, "operacao"))
    return [_montar_operacao(r, *dados) for r in linhas["ops"]]


class _Identidades:
    """Identidades já resolvidas no SELECT. A montagem não recebe conexão."""
    def __init__(self, linhas):
        self.mapas = {}
        self.grupos = {}
        self.pares = {}
        for tipo in ("ponto", "equipamento"):
            mapa, grupos = {}, defaultdict(list)
            for r in linhas["mapa_" + tipo]:
                mapa[r["entidade_id"]] = r["canonico_id"]
                grupos[r["canonico_id"]].append(r["entidade_id"])
            self.mapas[tipo], self.grupos[tipo] = mapa, grupos
            self.pares[tipo] = {(self.canonico(tipo, r["entidade_a"]), self.canonico(tipo, r["entidade_b"]))
                                for r in linhas["sep_" + tipo]}
        for r in linhas["legados"]:
            self.mapas["equipamento"][r["alias_id"]] = self.canonico("equipamento", r["equipamento_id"])

    def canonico(self, tipo, eid):
        return self.mapas[tipo].get(eid, eid)

    def membros(self, tipo, eid):
        cid = self.canonico(tipo, eid)
        return self.grupos[tipo].get(cid, [cid])

    def separados(self, tipo, a, b):
        x, y = self.canonico(tipo, a), self.canonico(tipo, b)
        return (x, y) in self.pares[tipo] or (y, x) in self.pares[tipo]


def _identidades(q, publicacao):
    q.definir("legados", "SELECT alias_id,equipamento_id FROM EQUIPAMENTO_ALIAS" if publicacao else
              "SELECT id AS alias_id,id AS equipamento_id FROM EQUIPAMENTO WHERE 1=0")


def _mapa(q, tipo, ids, nome):
    q.definir(nome, identidade_sql.mapa_recortado(tipo, ids, postgres=q.postgres))


def _incluir_mapa(q, tipo, ids, *, anterior=False, separacoes=True):
    # Instalações e verificações podem citar pontos e instrumentos de fora
    # da página. Complete apenas esses componentes na própria instrução.
    mapa = "mapa_" + tipo
    if not q.postgres:
        if tipo == "ponto" and separacoes:
            q.definir("pontos_referidos", ids)
            ids = "SELECT id FROM pontos_referidos"
        # Um único consumidor para cada recorte. A semente inclui também
        # os destinos externos de instalações e verificações.
        _mapa(q, tipo, ids, "saida_" + tipo)
        sql = f"SELECT * FROM saida_{tipo}"
    elif anterior:
        _mapa(q, tipo, f"{ids} EXCEPT SELECT entidade_id FROM {mapa}", "extras_" + tipo)
        sql = f"""SELECT * FROM {mapa} WHERE canonico_id IN (
            SELECT canonico_id FROM {mapa} WHERE entidade_id IN ({ids})
        ) UNION ALL SELECT * FROM extras_{tipo}"""
    else:
        _mapa(q, tipo, ids, mapa)
        sql = f"SELECT * FROM {mapa}"
    q.incluir(mapa, sql + " ORDER BY entidade_id", "entidade_id canonico_id")
    if not separacoes:
        return
    if not q.postgres:
        q.incluir("sep_" + tipo, f"""SELECT entidade_a,entidade_b FROM SEPARACAO_{tipo} s
            WHERE EXISTS (SELECT 1 FROM ({ids}) alvo WHERE alvo.id IN (s.entidade_a,s.entidade_b))""",
                  "entidade_a entidade_b")
        return
    q.incluir("sep_" + tipo, f"""SELECT entidade_a,entidade_b FROM SEPARACAO_{tipo}
        WHERE entidade_a IN ({ids}) OR entidade_b IN ({ids})""", "entidade_a entidade_b")


def _incluir_instrumentos(q, pedidos, publicacao, *, completos, pontos="SELECT ponto_id AS id FROM eq_inst",
                          com_pagina=False, raio=False, pagina_curta=False):
    from . import metrologia
    q.definir("pedidos", pedidos)
    q.incluir("legados", "SELECT * FROM legados WHERE alias_id IN (SELECT id FROM pedidos)", "alias_id equipamento_id")
    sementes = """SELECT COALESCE(l.equipamento_id,p.id) AS id FROM pedidos p
        LEFT JOIN legados l ON l.alias_id=p.id"""
    if not q.postgres:
        if raio:
            _mapa(q, "equipamento", "SELECT id FROM equipamentos_raio", "mapa_equipamento")
        q.definir("membros_eq", identidade_sql.membros_sqlite("equipamento", sementes, apenas_grupos=not completos))
    else:
        if raio:
            sementes = "SELECT id FROM equipamentos_raio"
        _mapa(q, "equipamento", sementes, "mapa_equipamento")
        q.definir("instrumentos", """
            SELECT DISTINCT COALESCE(m.canonico_id,l.equipamento_id,p.id) AS id
            FROM pedidos p LEFT JOIN legados l ON l.alias_id=p.id
            LEFT JOIN mapa_equipamento m ON m.entidade_id=COALESCE(l.equipamento_id,p.id)
            """ + ("" if completos else "WHERE m.entidade_id IS NOT NULL"))
        q.definir("membros_eq", """
            SELECT DISTINCT COALESCE(m.entidade_id,i.id) AS id FROM instrumentos i
            LEFT JOIN mapa_equipamento m ON m.canonico_id=i.id
        """)
    ids = "SELECT id FROM membros_eq"
    q.incluir("eq", _recortar(_EQUIP_SQL, ids, pagina_curta),
              "equipamento_id numero_serie ano_fabricacao observacoes tipo_radar nome_modelo "
              "registro_aprovacao portaria_aprovacao tecnologia_medicao fabricante")
    q.definir("eq_inst", _recortar(_EQ_INSTALACOES, ids, pagina_curta))
    q.incluir("eq_inst", "SELECT * FROM eq_inst ORDER BY id", "equipamento_id id ponto_id inicio_em fim_em "
              "data_inicio_autuacao data_inicio_educativo situacao funcao")
    q.incluir("eq_fx", _EQ_FAIXAS.format(ids="SELECT id FROM eq_inst"), "instalacao_id faixa_id")
    todos = metrologia.incluir_relacoes(q, ids, cond=_visibilidade(publicacao))
    q.definir("verificacoes", _EQ_VERIFICACOES.format(ids=todos))
    q.incluir("ver", "SELECT * FROM verificacoes ORDER BY id",
              "equipamento_id id tipo data_verificacao validade_ate resultado numero_certificado "
              "norma_aplicada observacoes registro_fonte_id orgao")
    _incluir_anexos(q, "equipamento", ids, pagina_curta)
    _incluir_anexos(q, "verificacao", "SELECT id FROM verificacoes")
    _incluir_fontes(q, "verificacao", "SELECT registro_fonte_id FROM verificacoes")
    _incluir_mapa(q, "equipamento", todos, anterior=True)
    _incluir_mapa(q, "ponto", pontos, anterior=com_pagina, separacoes=com_pagina and completos)


def _formatar_instrumentos(linhas, visao):
    from . import metrologia
    equipamentos = {e["equipamento_id"]: e for e in linhas["eq"]}
    relacoes = metrologia.relacoes(linhas, visao)
    dados = {"instalacoes": agrupar(linhas["eq_inst"], "equipamento_id"),
             "faixas": agrupar(linhas["eq_fx"], "instalacao_id"),
             "verificacoes": agrupar(linhas["ver"], "equipamento_id"),
             "documentos": _formatar_documentos(linhas["doc_equipamento"]),
             "identificadores": _formatar_identificadores(linhas["ident_equipamento"]),
             "documentos_verificacao": _formatar_documentos(linhas["doc_verificacao"]),
             "fontes": _formatar_fontes(linhas, "verificacao")}
    return {eid: _consolidar_equipamento(eid, visao.membros("equipamento", eid), equipamentos,
                                         dados, relacoes, visao)
            for eid in equipamentos if visao.canonico("equipamento", eid) == eid}


def _incluir_pontos(q, publicacao, operacoes, *, detalhe=False, raio=False, pagina_curta=False):
    ordem = "a.distancia,a.principal" if raio else "a.principal"
    if not q.postgres:
        q.definir("alvos", identidade_sql.membros_sqlite("ponto", "SELECT id,distancia FROM pagina", pagina=True))
    else:
        q.definir("alvos", """
            SELECT id,id AS principal,distancia FROM pagina
            UNION ALL
            SELECT entidade_id,NULL,NULL FROM mapa_ponto
            WHERE canonico_id IN (SELECT canonico_id FROM mapa_ponto
                                  WHERE entidade_id IN (SELECT id FROM pagina))
              AND entidade_id NOT IN (SELECT id FROM pagina)
        """)
    ids = "SELECT id FROM alvos"
    gov = "procedencia verificacao_status removido_em motivo_remocao" if publicacao else ""
    projecao = _PONTO_SQL.replace("SELECT p.id", "SELECT a.principal, a.distancia, "
                                 + "".join("p." + c + ", " for c in gov.split()) + "p.id", 1)
    q.incluir("pontos", projecao + " ORDER BY " + ordem, "principal distancia ponto_id km tipo_pista observacoes inicio_operacao "
              "data_inativacao posicao_id latitude longitude precisao_metros metodo_obtencao registro_posicao "
              "qualidade codigo_ibge municipio uf via_codigo via_nome via_tipo situacao_operacional endereco_id "
              "logradouro endereco_numero bairro complemento cep ponto_referencia " + gov)
    q.incluir("faixas", _recortar(_FAIXAS_SQL, ids, pagina_curta), "ponto_id id numero_faixa sentido_original sentido")
    q.incluir("limites", _recortar(_LIMITES_SQL, ids, pagina_curta),
              "ponto_id id faixa_id velocidade_kmh vigencia_inicio vigencia_fim registro_fonte_id categoria")
    q.incluir("regimes", _recortar(_REGIMES_SQL, ids, pagina_curta), "ponto_id id inicio_em fim_em modalidade tipo_medicao situacao")
    q.incluir("equipamentos", _recortar(_INSTALACOES_SQL, ids, pagina_curta),
              "ponto_id id numero_serie ano_fabricacao tipo_radar nome_modelo fabricante instalacao_id inicio_em fim_em")
    q.incluir("organizacoes", _recortar(_ORGANIZACOES_SQL, ids, pagina_curta), "ponto_id id nome papel inicio_em fim_em")
    _incluir_anexos(q, "ponto", ids, pagina_curta)
    _incluir_fontes(q, "ponto", ids, pagina_curta)
    if operacoes:
        filtro = _recortar(" WHERE o.ponto_id IN ({ids})", ids, pagina_curta)
        _incluir_operacoes(q, _OPERACAO_SQL + filtro, "operacao_id")
    pedidos = _recortar("SELECT DISTINCT equipamento_id AS id FROM INSTALACAO WHERE ponto_id IN ({ids})",
                        ids, pagina_curta)
    pontos = "SELECT ponto_id AS id FROM eq_inst UNION SELECT id FROM alvos"
    if detalhe:
        pedidos += " UNION SELECT equipamento_id FROM locais"
        pontos += " UNION SELECT ponto_id FROM locais"
    _incluir_instrumentos(q, pedidos, publicacao, completos=detalhe, pontos=pontos,
                          com_pagina=True, raio=raio, pagina_curta=pagina_curta)


def _formatar_pontos(linhas, visao, instrumentos):
    originais = {r["ponto_id"]: r for r in linhas["pontos"]}
    operacoes = defaultdict(list)
    for r, op in zip(linhas["ops"], _formatar_operacoes(linhas)):
        operacoes[r["ponto_id"]].append(op)
    dados = {nome: agrupar(linhas[nome], "ponto_id")
             for nome in ("faixas", "limites", "regimes", "equipamentos", "organizacoes")}
    dados.update(documentos=_formatar_documentos(linhas["doc_ponto"]),
                 identificadores=_formatar_identificadores(linhas["ident_ponto"]),
                 fontes=_formatar_fontes(linhas, "ponto"), operacoes=operacoes,
                 governanca=originais if originais and "procedencia" in linhas["pontos"][0] else {})
    return [_consolidar_ponto(r, round(r["distancia"], 3) if r["distancia"] is not None else None,
                              visao.membros("ponto", r["ponto_id"]), originais, dados, visao, instrumentos)
            for r in linhas["pontos"] if r["principal"] is not None]
