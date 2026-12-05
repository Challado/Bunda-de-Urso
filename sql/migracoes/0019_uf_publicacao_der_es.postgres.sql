ALTER TABLE RECURSO_FONTE ADD COLUMN IF NOT EXISTS uf_publicacao_sigla CHAR(2) REFERENCES UF(sigla) ON DELETE RESTRICT;

-- Todos os pontos desta publicação pertencem ao Espírito Santo.
UPDATE RECURSO_FONTE
SET uf_publicacao_sigla='ES'
WHERE uf_publicacao_sigla IS NULL AND nome='DER-ES - Equipamentos de fiscalizacao'
  AND fonte_id IN (SELECT id FROM FONTE WHERE nome='DER-ES - Equipamentos de fiscalizacao');
