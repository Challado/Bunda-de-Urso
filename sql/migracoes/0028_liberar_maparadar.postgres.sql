-- Libera somente pontos ativos de origem direta MapaRadar.
-- Um envio do formulário continua sujeito à vistoria mesmo se houver outro vínculo.
UPDATE PONTO_FISCALIZACAO
SET verificacao_status='verificado'
WHERE procedencia='colaborativo' AND verificacao_status='nao_verificado'
  AND removido_em IS NULL
  AND EXISTS (
      SELECT 1
      FROM VINCULO_REGISTRO_PONTO vp
      JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
      JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
      JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
      JOIN FONTE f ON f.id=rf.fonte_id
      WHERE vp.ponto_id=PONTO_FISCALIZACAO.id AND vp.decisao_id IS NULL
        AND f.nome='MapaRadar'
  )
  AND NOT EXISTS (
      SELECT 1
      FROM VINCULO_REGISTRO_PONTO vp
      JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
      JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
      JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
      JOIN FONTE f ON f.id=rf.fonte_id
      WHERE vp.ponto_id=PONTO_FISCALIZACAO.id AND vp.decisao_id IS NULL
        AND f.nome='Contribuicoes publicas do Bunda de Urso'
  );
