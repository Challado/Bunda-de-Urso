"""Publicação transacional das projeções descartáveis usadas nas consultas."""

from . import db, identidade


# Mesma precedência de _UF_PUBLICADA_PONTO: UF declarada no documento vem
# antes da abrangência do recurso. Entre registros equivalentes vence o menor ID.
UF_SEM_MUNICIPIO = """
SELECT vp.ponto_id, COALESCE(pf.uf_publicada_sigla,rf.uf_publicacao_sigla) AS uf,
       ROW_NUMBER() OVER (
           PARTITION BY vp.ponto_id
           ORDER BY CASE WHEN pf.uf_publicada_sigla IS NOT NULL THEN 0 ELSE 1 END, r.id
       ) AS ordem
FROM PONTO_FISCALIZACAO p
LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id
JOIN VINCULO_REGISTRO_PONTO vp ON vp.ponto_id=p.id AND vp.decisao_id IS NULL
JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
JOIN PAYLOAD_FONTE pf ON pf.hash_registro=r.hash_registro
JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
WHERE m.codigo_ibge IS NULL
  AND (pf.uf_publicada_sigla IS NOT NULL OR rf.uf_publicacao_sigla IS NOT NULL)
"""


def atualizar(conn, *, incluir_uf=True):
    """Recalcula sob a trava de publicação, sem confirmar a transação do chamador."""
    if not db.tabela_existe(conn, "PROJECAO_CONSULTA_INVALIDA"):
        return
    desejadas = {"identidade", "uf_cadastral"} if incluir_uf else {"identidade"}
    if desejadas <= db.projecoes_validas(conn) or not db.travar_projecoes(conn):
        return
    # Depois de obter a trava uma outra publicação pode já ter concluído.
    faltam = desejadas - db.projecoes_validas(conn)
    if "identidade" in faltam:
        identidade.materializar(conn)
    if "uf_cadastral" in faltam:
        db.gravar_uf_cadastral(conn, """
            INSERT INTO UF_CADASTRAL_PUBLICADA (ponto_id, uf_sigla)
            SELECT ponto_id, uf FROM (""" + UF_SEM_MUNICIPIO + """) classificadas
            WHERE ordem=1
        """)
