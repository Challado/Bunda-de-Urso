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


# ---------------------------------------------------------------------------
# Desempate entre o MapaRadar e o cadastro oficial
# ---------------------------------------------------------------------------
# Regra aprovada pelo responsável em 24/12/2026 e ampliada em 25/12/2026.
# Proximidade continua sem provar identidade: a sugestão só é resolvida
# sozinha quando o marcador está em cima de um ponto oficial, os demais dados
# conferem e esse oficial ainda não escondeu outro marcador. O resto fica
# para revisão humana, e uma decisão já tomada nunca é reaberta.
DESEMPATE_RAIO_M = 30
DESEMPATE_ROTULO = "Desempate automático"
DESEMPATE_FONTE = "MapaRadar"
_FONTES_DO_PONTO = """
    SELECT 1 FROM VINCULO_REGISTRO_PONTO vp
    JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
    JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
    JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
    JOIN FONTE f ON f.id=rf.fonte_id
    WHERE vp.ponto_id=p.id AND vp.decisao_id IS NULL
"""
_ATIVO = "{0}.removido_em IS NULL AND COALESCE({0}.verificacao_status,'')<>'desabilitado'"
_TIPOS_DO_PONTO = """
    JOIN INSTALACAO i ON i.ponto_id={ponto}
    JOIN EQUIPAMENTO eq ON eq.id=i.equipamento_id
    JOIN TIPO_RADAR tr ON tr.id=eq.tipo_radar_id
"""


def _ler_desempate(conn, ids):
    """Leia de uma vez os pares candidatos e tudo que a regra confere."""
    q = Leitura(conn)
    q.definir("entrada", *db.entrada_ids(conn, ids))
    # Cada oficial esconde um marcador só, e o par exige o mesmo município.
    # Avaliar o município inteiro faz o resultado não depender do lote.
    q.definir("municipios", """
        SELECT DISTINCT p.municipio_id FROM entrada e JOIN PONTO_FISCALIZACAO p ON p.id=e.id
        WHERE p.municipio_id IS NOT NULL
    """)
    q.definir("alvo", """
        SELECT e.id FROM entrada e
        UNION
        SELECT p.id FROM municipios m JOIN PONTO_FISCALIZACAO p ON p.municipio_id=m.municipio_id
        WHERE p.procedencia='colaborativo'
    """)
    q.definir("centros", f"""
        SELECT p.id, pos.latitude, pos.longitude, p.municipio_id
        FROM alvo e JOIN PONTO_FISCALIZACAO p ON p.id=e.id
        JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id
        WHERE p.procedencia='colaborativo' AND {_ATIVO.format("p")}
          AND EXISTS ({_FONTES_DO_PONTO} AND f.nome=?)
          AND NOT EXISTS ({_FONTES_DO_PONTO} AND f.nome<>?)
    """, [DESEMPATE_FONTE, DESEMPATE_FONTE])
    incluir_pares(q, DESEMPATE_RAIO_M)
    # Registros unificados do mesmo radar oficial contam como um só.
    q.definir("identidade", "SELECT entidade_id, canonico_id FROM IDENTIDADE_PONTO")
    q.definir("vizinhos", """
        SELECT pr.origem, pr.oficial, pr.distancia, COALESCE(i.canonico_id, pr.oficial) AS canonico
        FROM pares pr LEFT JOIN identidade i ON i.entidade_id=pr.oficial
    """)
    q.definir("oficiais", "SELECT DISTINCT oficial, canonico FROM vizinhos")
    q.definir("grupo", """
        SELECT canonico, oficial AS ponto_id FROM oficiais
        UNION SELECT canonico, canonico FROM oficiais
        UNION SELECT o.canonico, i.entidade_id FROM oficiais o JOIN identidade i ON i.canonico_id=o.canonico
    """)
    # Oficial que já teve uma correspondência decidida não esconde outro marcador.
    q.definir("decididos", """
        SELECT DISTINCT g.canonico FROM grupo g
        JOIN CORRESPONDENCIA_PONTO cp ON cp.ponto_oficial_id=g.ponto_id
        WHERE cp.resolvido_em IS NOT NULL
    """)
    # Contribuição de outra origem junto do oficial pede revisão humana. Quem
    # está a até 30 m do oficial está a até 60 m do marcador, então a busca
    # parte dos mesmos centros. A etapa espacial fica sozinha numa CTE, só
    # contra POSICAO_GEOGRAFICA: assim o PostgreSQL usa o índice de latitude
    # por centro. Junta com os pontos, ele chegou a comparar cada centro com
    # todas as contribuições do país e levou 19 s no lote de São Paulo.
    caixa, params = consultas._caixa_relativa("pos.latitude", "pos.longitude", 2 * DESEMPATE_RAIO_M)
    q.definir("posicoes_vizinhas", f"""
        SELECT centro.id AS origem, pos.id AS posicao_id, pos.latitude, pos.longitude
        FROM centros centro JOIN POSICAO_GEOGRAFICA pos ON {caixa}
    """, params)
    # As fontes só são conferidas para as poucas vizinhas que não são
    # marcadores do lote.
    q.definir("vizinhas", f"""
        SELECT pv.origem, p.id, pv.latitude, pv.longitude
        FROM posicoes_vizinhas pv JOIN PONTO_FISCALIZACAO p ON p.posicao_id=pv.posicao_id
        WHERE p.procedencia='colaborativo' AND {_ATIVO.format("p")}
          AND p.id NOT IN (SELECT c.id FROM centros c)
    """)
    q.definir("estranhas", f"""
        SELECT p.origem, p.id, p.latitude, p.longitude FROM vizinhas p
        WHERE NOT EXISTS ({_FONTES_DO_PONTO} AND f.nome=?)
        UNION
        SELECT p.origem, p.id, p.latitude, p.longitude FROM vizinhas p
        WHERE EXISTS ({_FONTES_DO_PONTO} AND f.nome<>?)
    """, [DESEMPATE_FONTE, DESEMPATE_FONTE])
    distancia = consultas._distancia("x.latitude", "x.longitude", "po.latitude", "po.longitude")
    q.definir("outras", f"""
        SELECT v.oficial, COUNT(DISTINCT x.id) AS n
        FROM vizinhos v JOIN estranhas x ON x.origem=v.origem
        JOIN PONTO_FISCALIZACAO o ON o.id=v.oficial
        JOIN POSICAO_GEOGRAFICA po ON po.id=o.posicao_id
        WHERE {distancia}<=?
        GROUP BY v.oficial
    """, [DESEMPATE_RAIO_M])
    q.incluir("alvos", "SELECT c.id FROM centros c", "id")
    q.incluir("pares", """
        SELECT v.origem, v.oficial, v.canonico, v.distancia, c.municipio_id AS municipio_origem,
               o.municipio_id AS municipio_oficial, qp.codigo AS qualidade,
               COALESCE(k.n,0) AS outras, CASE WHEN d.canonico IS NULL THEN 0 ELSE 1 END AS decidido,
               cp.id AS correspondencia_id
        FROM vizinhos v JOIN centros c ON c.id=v.origem
        JOIN PONTO_FISCALIZACAO o ON o.id=v.oficial
        JOIN POSICAO_GEOGRAFICA po ON po.id=o.posicao_id
        LEFT JOIN QUALIDADE_POSICAO qp ON qp.id=po.qualidade_posicao_id
        LEFT JOIN outras k ON k.oficial=v.oficial
        LEFT JOIN decididos d ON d.canonico=v.canonico
        LEFT JOIN CORRESPONDENCIA_PONTO cp ON cp.ponto_colaborativo_id=v.origem
             AND cp.ponto_oficial_id=v.oficial AND cp.resolvido_em IS NULL
    """, "origem oficial canonico distancia municipio_origem municipio_oficial qualidade outras decidido "
         "correspondencia_id")
    q.incluir("tipos", f"""
        SELECT DISTINCT 'origem' AS lado, m.origem AS chave, tr.codigo
        FROM (SELECT DISTINCT origem FROM vizinhos) m {_TIPOS_DO_PONTO.format(ponto="m.origem")}
        UNION
        SELECT DISTINCT 'oficial', g.canonico, tr.codigo
        FROM grupo g {_TIPOS_DO_PONTO.format(ponto="g.ponto_id")}
    """, "lado chave codigo")
    return q.executar()


def _avaliar_desempate(par, tipos):
    """Devolva None se o par passa em todos os critérios, ou o que impediu."""
    if par["correspondencia_id"] is None:
        return "sem_sugestao_pendente"
    if par["decidido"]:
        return "oficial_com_decisao_anterior"
    if par["outras"]:
        return "oficial_com_outra_contribuicao"
    if par["qualidade"] != "oficial":
        return "posicao_oficial_nao_publicada"
    if not par["municipio_origem"] or par["municipio_origem"] != par["municipio_oficial"]:
        return "municipio_diferente"
    if not tipos["origem", par["origem"]] & tipos["oficial", par["canonico"]]:
        return "tipo_diferente"
    return None


def desempatar(conn, ids, *, aplicar=True):
    """Resolva a favor do oficial as sugestões do MapaRadar que a regra cobre.

    Os pares são percorridos do mais próximo para o mais distante. Cada
    marcador fica com o primeiro oficial que passa nos critérios e cada
    oficial esconde um marcador só. A avaliação cobre os municípios dos
    pontos recebidos, então pode resolver marcadores vizinhos fora de `ids`.

    O ponto do MapaRadar é desabilitado, não removido: "Verificar", no painel
    de gestão, devolve-o à consulta pública e a decisão não é refeita.
    """
    from collections import Counter, defaultdict

    resumo = {"avaliados": 0, "unidos": 0, "motivos": {}, "pares": []}
    ids = list(ids)
    if not ids:
        return resumo
    linhas = _ler_desempate(conn, ids)
    tipos = defaultdict(set)
    for r in linhas["tipos"]:
        tipos[r["lado"], r["chave"]].add(r["codigo"])
    resumo["avaliados"] = len(linhas["alvos"])
    recusas, resolvidos, ocupados = {}, set(), set()
    agora = gov._agora()
    for par in sorted(linhas["pares"], key=lambda r: (float(r["distancia"]), r["origem"], r["oficial"])):
        origem = par["origem"]
        if origem in resolvidos:
            continue
        impedimento = _avaliar_desempate(par, tipos)
        if impedimento is None and par["canonico"] in ocupados:
            impedimento = "oficial_com_outro_marcador"
        if impedimento:
            # O motivo informado é o do oficial mais próximo.
            recusas.setdefault(origem, impedimento)
            continue
        distancia = round(float(par["distancia"]), 1)
        motivo = ("%s: ponto oficial P-%d a %s m, com posição publicada pelo órgão, mesmo tipo e "
                  "mesmo município; é o marcador mais próximo dele ainda sem par."
                  % (DESEMPATE_ROTULO, par["oficial"], ("%.1f" % distancia).replace(".", ",")))
        if aplicar:
            resolvida = conn.execute("""
                UPDATE CORRESPONDENCIA_PONTO SET status='oficial_vence', resolvido_por=?,
                       resolvido_em=?, motivo=?
                WHERE id=? AND resolvido_em IS NULL RETURNING id
            """, (DESEMPATE_ROTULO, agora, motivo, par["correspondencia_id"])).fetchone()
            if resolvida is None:
                # Uma decisão humana chegou entre a leitura e a escrita.
                recusas.setdefault(origem, "sem_sugestao_pendente")
                continue
            gov.desabilitar_radar(conn, origem, {"rotulo": DESEMPATE_ROTULO}, motivo)
        ocupados.add(par["canonico"])
        resolvidos.add(origem)
        resumo["unidos"] += 1
        resumo["pares"].append({"contribuicao": "P-%d" % origem, "oficial": "P-%d" % par["oficial"],
                                "distancia_metros": distancia})
    motivos = Counter(recusas[r["id"]] if r["id"] in recusas else "sem_oficial_no_raio"
                      for r in linhas["alvos"] if r["id"] not in resolvidos)
    resumo["motivos"] = dict(sorted(motivos.items()))
    return resumo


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
