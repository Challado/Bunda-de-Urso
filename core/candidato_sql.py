"""Views de estado cadastral e de observações de tráfego."""

ESTADO_CANDIDATO = """
CREATE VIEW IF NOT EXISTS CANDIDATO_DUPLICIDADE_ESTADO AS
SELECT c.id, CASE d.decisao
    WHEN 'unificar' THEN CASE WHEN a.decisao_id IS NULL THEN 'decidido_unificar' ELSE 'consolidado' END
    WHEN 'manter_separados' THEN 'decidido_manter_separados'
    WHEN 'revisar' THEN 'revisar'
    ELSE c.estado
END AS estado
FROM CANDIDATO_DUPLICIDADE c
LEFT JOIN DECISAO_DUPLICIDADE_VIGENTE d ON d.candidato_id=c.id
LEFT JOIN DECISAO_DUPLICIDADE_APLICACAO a ON a.decisao_id=d.id;

CREATE VIEW IF NOT EXISTS TRIAGEM_CANDIDATO_DETALHE AS
SELECT candidato_id, nivel,
       CASE WHEN nivel IN ('forte','moderado') THEN 'revisao'
            WHEN nivel='ja_associado' THEN 'ja_associado'
            WHEN nivel IN ('fraco','contraditorio') THEN 'diagnostico'
       END AS encaminhamento
FROM TRIAGEM_CANDIDATO;
"""

CAMPOS_TRAFEGO = ("equipamento_id, categoria_veiculo_id, sentido_id, instante_observacao, "
                 "data_observacao, velocidade_publicada, velocidade_kmh, volume_total, registro_fonte_id")

TRAFEGO_LOCAL = f"""
CREATE VIEW IF NOT EXISTS OBSERVACAO_TRAFEGO_LOCAL AS
SELECT o.id, COALESCE(o.ponto_id, f.ponto_id) AS ponto_id, o.faixa_id,
       {', '.join('o.' + c for c in CAMPOS_TRAFEGO.split(', '))}
FROM OBSERVACAO_TRAFEGO o
LEFT JOIN FAIXA_FISCALIZACAO f ON f.id=o.faixa_id;
"""
