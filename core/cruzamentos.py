"""Reconsulta fontes oficiais locais sem mudar a origem da contribuicao.

Chamado pela API, em unidades pequenas. Sugestoes usam a mesma tabela de
correspondencias do cadastro; decisoes anteriores nunca sao reabertas.
"""
from . import config, consultas, db, geo, governanca as gov
from .leitura_sql import Leitura, agrupar


def incluir_evidencias(q, ids):
    q.definir("comparar", ids)
    q.incluir("comparacao", gov._RESUMO_PONTO_SQL + " WHERE p.id IN (SELECT id FROM comparar)",
              "id procedencia verificacao_status removido_em motivo_remocao km tipo_pista observacoes "
              "latitude longitude municipio uf via")
    q.incluir("valores", """SELECT l.ponto_id,c.codigo,l.velocidade_kmh FROM LIMITE_VELOCIDADE l
        LEFT JOIN CATEGORIA_VEICULO c ON c.id=l.categoria_veiculo_id
        WHERE l.ponto_id IN (SELECT id FROM comparar) ORDER BY l.id""", "ponto_id codigo velocidade_kmh")
    q.incluir("oficiais", """SELECT DISTINCT vp.ponto_id,f.nome,rf.url_recurso AS url
        FROM VINCULO_REGISTRO_PONTO vp JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
        JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
        JOIN FONTE f ON f.id=rf.fonte_id JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
        WHERE vp.ponto_id IN (SELECT id FROM comparar) AND vp.decisao_id IS NULL AND n.codigo='oficial'
        ORDER BY f.nome""", "ponto_id nome url")


def organizar(linhas):
    from collections import defaultdict
    pontos = {r["id"]: gov._formatar_resumo_ponto(r) for r in linhas["comparacao"]}
    velocidades, fontes = defaultdict(dict), defaultdict(list)
    for r in linhas["valores"]:
        velocidades[r["ponto_id"]][r["codigo"]] = r["velocidade_kmh"]
    for r in linhas["oficiais"]:
        fontes[r["ponto_id"]].append({"nome": r["nome"], "url": r["url"]})
    return pontos, velocidades, fontes


def evidencia(conn, colaborativo_id, oficial_id):
    q = Leitura(conn)
    q.definir("entrada", *db.entrada_ids(conn, [colaborativo_id, oficial_id]))
    incluir_evidencias(q, "SELECT id FROM entrada")
    return comparar(organizar(q.executar()), colaborativo_id, oficial_id)


def comparar(dados, colaborativo_id, oficial_id):
    pontos, velocidades, publicacoes = dados
    atual, oficial = pontos.get(colaborativo_id), pontos.get(oficial_id)
    if atual is None or oficial is None:
        return None
    coordenadas = (atual["latitude"], atual["longitude"], oficial["latitude"], oficial["longitude"])
    distancia = (round(geo.haversine_m(*coordenadas), 3)
                 if all(v is not None for v in coordenadas) else None)
    dentro_raio = distancia is not None and distancia <= config.RAIO_CORRESPONDENCIA_M
    divergencias = []
    for campo, rotulo in (("municipio", "Município"), ("uf", "UF"),
                          ("via", "Rodovia"), ("km", "Quilômetro")):
        a, b = atual[campo], oficial[campo]
        if a is not None and b is not None and a != b:
            divergencias.append("%s: contribuição %s; fonte oficial %s" % (rotulo, a, b))
    va, vb = velocidades[colaborativo_id], velocidades[oficial_id]
    for categoria in va.keys() & vb.keys():
        if va[categoria] != vb[categoria]:
            divergencias.append("Velocidade (%s): contribuição %s; fonte oficial %s km/h" %
                                (categoria, va[categoria], vb[categoria]))
    fontes = publicacoes[oficial_id]
    return {"id": oficial["id"], "distancia_metros": distancia,
            "municipio": oficial["municipio"], "uf": oficial["uf"],
            "via": oficial["via"], "km": oficial["km"],
            "velocidades": vb, "fontes": fontes, "divergencias": divergencias,
            "dentro_raio": dentro_raio,
            "disponivel": dentro_raio and bool(fontes) and oficial["removido_em"] is None
            and oficial["verificacao_status"] != "desabilitado"}


def incluir_pares(q, raio):
    """Candidatos oficiais para todos os centros de uma consulta ou submissão."""
    caixa, params = consultas._caixa_relativa("pos.latitude", "pos.longitude", raio)
    distancia = consultas._distancia("pos.latitude", "pos.longitude", "centro.latitude", "centro.longitude")
    q.definir("proximos", f"""
        SELECT centro.id AS origem,p.id AS oficial,{distancia} AS distancia
        FROM centros centro JOIN POSICAO_GEOGRAFICA pos ON {caixa}
        JOIN PONTO_FISCALIZACAO p ON p.posicao_id=pos.id
        WHERE COALESCE(p.procedencia,'')<>'colaborativo' AND p.removido_em IS NULL
          AND COALESCE(p.verificacao_status,'')<>'desabilitado'
          AND p.id IN (SELECT vp.ponto_id FROM VINCULO_REGISTRO_PONTO vp
                       JOIN REGISTRO_FONTE_OFICIAL o ON o.registro_id=vp.registro_id
                       WHERE vp.decisao_id IS NULL)
    """, params)
    q.definir("pares", "SELECT * FROM proximos WHERE distancia<=?", [raio])


def _ler_cruzamento(conn, *, ponto_id=None, cursor=0, teto=None, limite=0):
    """Leia a página, possíveis correspondências e todas as evidências juntas."""
    q = Leitura(conn)
    raio = config.RAIO_CORRESPONDENCIA_M
    if ponto_id is None:
        q.definir("corte", "SELECT COALESCE(CAST(? AS BIGINT),MAX(id),0) AS teto FROM PONTO_FISCALIZACAO", [teto])
        q.pagina("""
            SELECT p.id FROM PONTO_FISCALIZACAO p
            WHERE p.id>? AND p.id<=(SELECT teto FROM corte) AND p.procedencia='colaborativo'
              AND p.removido_em IS NULL AND COALESCE(p.verificacao_status,'')<>'desabilitado'
              AND """ + gov._ORIGEM_BUNDITA_SQL, [cursor], "id", limite, 0)
        q.incluir("corte", "SELECT teto FROM corte", "teto")
    else:
        q.definir("pagina", "SELECT CAST(? AS BIGINT) AS id", [ponto_id])
    q.incluir("pagina", "SELECT id FROM pagina ORDER BY id", "id")
    q.definir("centros", """SELECT pg.id,pos.latitude,pos.longitude FROM pagina pg
        JOIN PONTO_FISCALIZACAO p ON p.id=pg.id JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id""")
    incluir_pares(q, raio)
    q.incluir("pares", "SELECT * FROM pares ORDER BY origem,distancia,oficial", "origem oficial distancia")
    incluir_evidencias(q, "SELECT id FROM pagina UNION SELECT oficial FROM pares")
    return q.executar()


def cruzar(conn, ponto_id, ctx, ip=None, *, auditar=True):
    if auditar:
        gov.garantir_esquema(conn)
    linhas = _ler_cruzamento(conn, ponto_id=ponto_id)
    return _aplicar(conn, ponto_id, organizar(linhas), linhas["pares"], ctx, ip, auditar)


def _aplicar(conn, ponto_id, dados, candidatos, ctx, ip, auditar=True):
    ponto = dados[0].get(ponto_id)
    if ponto is None:
        raise gov.GovernancaError(404, "ponto_nao_encontrado", "Radar não encontrado.")
    if (ponto["removido_em"] or ponto["verificacao_status"] == "desabilitado"
            or ponto["procedencia"] != "colaborativo"):
        raise gov.GovernancaError(409, "radar_nao_elegivel",
                                 "Escolha uma contribuição ativa, verificada ou não.")
    raio = config.RAIO_CORRESPONDENCIA_M
    lat, lon = ponto["latitude"], ponto["longitude"]
    resultado = {"id": ponto["id"], "raio_metros": raio, "novas_correspondencias": 0,
                 "status": "sem_coordenadas" if lat is None or lon is None else "sem_correspondencias",
                 "candidatos": []}
    for candidato in candidatos:
        oid = candidato["oficial"]
        distancia = round(candidato["distancia"], 3)
        nova = gov._inserir_correspondencia(conn, ponto_id, oid, distancia, "corroborado")
        if nova is not None:
            resultado["novas_correspondencias"] += 1
            vinculo = {"id": nova, "status": "corroborado", "resolvido_em": None}
        else:
            # A decisão humana pode ter mudado desde a leitura. Preserve-a
            # e obtenha a situação vigente no próprio comando de escrita.
            vinculo = conn.execute("""
                UPDATE CORRESPONDENCIA_PONTO SET distancia_metros=
                    CASE WHEN resolvido_em IS NULL THEN ? ELSE distancia_metros END
                WHERE ponto_colaborativo_id=? AND ponto_oficial_id=?
                RETURNING id,status,resolvido_em
            """, (distancia, ponto_id, oid)).fetchone()
        item = comparar(dados, ponto_id, oid)
        item.update(correspondencia_id=vinculo["id"], status=vinculo["status"],
                    resolvido_em=vinculo["resolvido_em"])
        resultado["candidatos"].append(item)
    if resultado["candidatos"]:
        resultado["status"] = "revisar"
    if auditar:
        gov.registrar_alteracao(conn, ponto_id, ctx, "editado",
                               motivo="Cruzamento com fontes oficiais; cadastro e verificação preservados",
                               campos={"cruzamento_oficial": resultado}, ip=ip)
    return resultado


def cruzar_lote(conn, dados, ctx, ip=None):
    """Recruza envios do Bundita com paginação por ID e corte estável."""
    gov.garantir_esquema(conn)
    if not isinstance(dados, dict) or set(dados) - {"cursor", "ate_id", "limite"}:
        raise gov.GovernancaError(422, "parametro_invalido", "Envie cursor, ate_id e limite, se necessários.")
    for chave in ("cursor", "ate_id", "limite"):
        if chave in dados and (type(dados[chave]) is not int or not 0 <= dados[chave] <= 2**63 - 1):
            raise gov.GovernancaError(422, "parametro_invalido", "%s deve ser inteiro não negativo." % chave)
    limite = dados.get("limite", 20)
    if not 0 <= limite <= 20:
        raise gov.GovernancaError(422, "limite_invalido", "O limite deve ser de 0 a 20.")
    linhas = _ler_cruzamento(conn, cursor=dados.get("cursor", 0), teto=dados.get("ate_id"), limite=limite)
    ids = [r["id"] for r in linhas["pagina"]]
    pares = agrupar(linhas["pares"], "origem")
    evidencias = organizar(linhas)
    resultados = [_aplicar(conn, pid, evidencias, pares[pid], ctx, ip) for pid in ids]
    return {"resultados": resultados, "processados": len(resultados), "ate_id": linhas["corte"][0]["teto"],
            "proximo_cursor": ids[-1] if ids and linhas["pagina_contagem"][0]["n"] > len(ids) else None}
