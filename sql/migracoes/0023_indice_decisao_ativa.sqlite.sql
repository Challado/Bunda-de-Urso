-- A consulta da decisão vigente procura apenas decisões ativas do candidato.
CREATE INDEX IF NOT EXISTS IX_DECISAO_DUPLICIDADE_ATIVA
    ON DECISAO_DUPLICIDADE(candidato_id, id) WHERE revertida_em IS NULL;

CREATE VIEW IF NOT EXISTS DECISAO_DUPLICIDADE_VIGENTE AS
SELECT d.id, d.candidato_id, d.decisao, d.observacoes
FROM DECISAO_DUPLICIDADE d
WHERE d.revertida_em IS NULL AND NOT EXISTS (
    SELECT 1 FROM DECISAO_DUPLICIDADE posterior
    WHERE posterior.candidato_id=d.candidato_id
      AND posterior.revertida_em IS NULL AND posterior.id>d.id
);
