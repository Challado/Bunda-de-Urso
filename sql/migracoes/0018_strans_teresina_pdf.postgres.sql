-- Encerra a coleta do mapa sem alterar os artefatos e pontos já cadastrados.
UPDATE RECURSO_FONTE
SET ativo=0
WHERE nome='Mapa de fiscalizacao eletronica (KML)'
  AND fonte_id IN (
      SELECT id FROM FONTE WHERE nome='STRANS Teresina - Localizacao de radares'
  );
