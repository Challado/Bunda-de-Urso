"""Conteúdo relacional das decisões e conversão do histórico anterior à 0026."""

from datetime import datetime

from . import db

TIPOS = {
    "ponto": ("VINCULO_REGISTRO_PONTO", "ponto_id"),
    "equipamento": ("VINCULO_REGISTRO_EQUIPAMENTO", "equipamento_id"),
}
ESCOPOS = {"ponto": ("ponto",), "equipamento": ("equipamento",),
           "ambos": ("ponto", "equipamento")}


def registrar_entidades(conn, decisoes):
    """Guarde os participantes fixados no ato da decisão, separados por tipo."""
    for tipo, (_, chave) in TIPOS.items():
        linhas = [(did, int(rid), eid) for did, entidades in decisoes
                  for rid, ids in entidades.get(tipo, {}).items() for eid in ids]
        db.inserir_lote_relacional(conn, f"DECISAO_DUPLICIDADE_{tipo.upper()}",
                                  ("decisao_id", "registro_id", chave), ("bigint",) * 3, linhas)


def registrar_aplicacoes(conn, linhas):
    db.inserir_lote_relacional(conn, "DECISAO_DUPLICIDADE_APLICACAO",
                              ("decisao_id", "aplicada_em", "aplicada_por"),
                              ("bigint", "timestamptz", "text"), linhas)


def migrar_historico(conn):
    from .identidade import objeto

    from collections import defaultdict
    from .leitura_sql import Leitura

    entidades, aplicacoes = [], []
    q = Leitura(conn)
    q.definir("historico", """
        SELECT d.id, d.decisao, d.observacoes, d.decidida_em, d.revertida_em,
               c.registro_a_id, c.registro_b_id, c.estado, c.evidencias_resumo
        FROM DECISAO_DUPLICIDADE d JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
        WHERE d.decisao IN ('unificar','manter_separados')
    """)
    q.definir("registros", "SELECT registro_a_id AS id FROM historico UNION SELECT registro_b_id FROM historico")
    for tipo, (tabela, coluna) in TIPOS.items():
        q.incluir(tipo, f"""
            SELECT v.registro_id,v.{coluna} AS entidade FROM {tabela} v
            JOIN registros r ON r.id=v.registro_id
            WHERE v.decisao_id IS NULL ORDER BY v.registro_id,v.{coluna}
        """, "registro_id entidade")
    q.incluir("decisoes", "SELECT * FROM historico ORDER BY id",
              "id decisao observacoes decidida_em revertida_em registro_a_id registro_b_id estado evidencias_resumo")
    linhas = q.executar()
    originais = defaultdict(list)
    for tipo in TIPOS:
        for r in linhas[tipo]:
            originais[tipo, r["registro_id"]].append(r["entidade"])
    for row in linhas["decisoes"]:
        obs, evid = objeto(row["observacoes"]), objeto(row["evidencias_resumo"])
        escopo = obs.get("escopo", "ambos")
        if row["decisao"] == "manter_separados":
            escopo = escopo or "ambos"
        lados = {}
        for tipo in ESCOPOS.get(escopo, ()):
            ids = (obs.get("entidades") or {}).get(tipo, {})
            lados[tipo] = {}
            for rid in (row["registro_a_id"], row["registro_b_id"]):
                if str(rid) in ids:
                    lados[tipo][str(rid)] = ids[str(rid)]
                elif row["decisao"] == "manter_separados" or obs.get("entidades") is None:
                    lados[tipo][str(rid)] = originais[tipo, rid]
        entidades.append((row["id"], lados))
        aplicada = obs.get("aplicada_em")
        if not aplicada and "escopo" not in obs and row["estado"] == "consolidado":
            aplicada = evid.get("aplicado_em") if not row["revertida_em"] else None
        if row["decisao"] == "unificar" and aplicada:
            try:
                datetime.fromisoformat(aplicada)
            except (TypeError, ValueError):
                aplicada = row["decidida_em"]
            aplicacoes.append((row["id"], aplicada, obs.get("aplicada_por") or evid.get("aplicado_por")))
    registrar_entidades(conn, entidades)
    registrar_aplicacoes(conn, aplicacoes)


def registrar_avaliacoes(conn, candidatos):
    """Transforme a avaliação calculada em dados que a aplicação pode consultar."""
    triagens, avaliacoes, bloqueios = [], [], []
    for cid, evidencia in candidatos:
        triagens.append((cid, evidencia.get("nivel")))
        escopos = evidencia.get("avaliacao_escopos") or {}
        sugeridos = evidencia.get("escopos_sugeridos") or ()
        bloqueios.extend((cid, "geral", b["nome"]) for b in evidencia.get("bloqueadores", ()))
        for escopo in TIPOS:
            dados = escopos.get(escopo)
            if dados is not None:
                avaliacoes.append((cid, escopo, dados.get("nivel"), dados.get("score", 0)))
                bloqueios.extend((cid, escopo, b["nome"]) for b in dados.get("bloqueadores", ()))
            elif escopo in sugeridos:
                avaliacoes.append((cid, escopo, "moderado", None))
    db.inserir_lote_relacional(conn, "TRIAGEM_CANDIDATO", ("candidato_id", "nivel"),
                              ("bigint", "text"), triagens)
    db.inserir_lote_relacional(conn, "AVALIACAO_CANDIDATO", ("candidato_id", "escopo", "nivel", "score"),
                              ("bigint", "text", "text", "numeric"), avaliacoes)
    db.inserir_lote_relacional(conn, "BLOQUEADOR_CANDIDATO", ("candidato_id", "escopo", "codigo"),
                              ("bigint", "text", "text"), bloqueios)


def substituir_avaliacao(conn, cid, evidencia):
    for tabela in ("TRIAGEM_CANDIDATO", "AVALIACAO_CANDIDATO", "BLOQUEADOR_CANDIDATO"):
        conn.execute(f"DELETE FROM {tabela} WHERE candidato_id=?", (cid,))
    registrar_avaliacoes(conn, [(cid, evidencia)])


def normalizar_regras(conn):
    from .identidade import objeto

    decisoes, candidatos = [], []
    for tipo, did, texto in conn.execute("""
        SELECT 'decisao',id,observacoes FROM DECISAO_DUPLICIDADE WHERE observacoes IS NOT NULL
        UNION ALL
        SELECT 'candidato',id,evidencias_resumo FROM CANDIDATO_DUPLICIDADE WHERE evidencias_resumo IS NOT NULL
    """):
        if tipo == "candidato":
            candidatos.append((did, objeto(texto)))
            if len(candidatos) == 1000:
                registrar_avaliacoes(conn, candidatos)
                candidatos.clear()
            continue
        obs = objeto(texto)
        escopo = obs.get("escopo", "ambos")
        decisoes.append((escopo if escopo in ESCOPOS else None, int(bool(obs.get("forcar"))), did))
    if decisoes and db.e_postgres(conn):
        conn.execute("""
            UPDATE DECISAO_DUPLICIDADE d SET escopo=v.escopo, forcar=v.forcar
            FROM unnest(CAST(? AS text[]), CAST(? AS integer[]), CAST(? AS bigint[])) v(escopo,forcar,id)
            WHERE d.id=v.id
        """, [list(c) for c in zip(*decisoes)])
    elif decisoes:
        conn.executemany("UPDATE DECISAO_DUPLICIDADE SET escopo=?, forcar=? WHERE id=?", decisoes)
    if candidatos:
        registrar_avaliacoes(conn, candidatos)


def bloqueadores(conn, candidato_id, tipos):
    entrada, params = db.entrada_ids(conn, tipos)
    return {r[0] for r in conn.execute(f"""
        WITH criterio AS (SELECT EXISTS (
            SELECT 1 FROM AVALIACAO_CANDIDATO WHERE candidato_id=? AND score IS NOT NULL
        ) AS avaliado)
        SELECT codigo FROM BLOQUEADOR_CANDIDATO CROSS JOIN criterio
        WHERE candidato_id=? AND ((avaliado AND escopo IN ({entrada}))
            OR (NOT avaliado AND escopo='geral'
                AND (?<>'ponto' OR codigo NOT IN ('serie_conflitante','modelo_conflitante','fabricante_conflitante'))
                AND (?<>'equipamento' OR codigo NOT IN ('sentido_oposto','km_incompativel'))))
    """, (candidato_id,candidato_id,*params,*([tipos[0] if len(tipos)==1 else "ambos"]*2)))}
