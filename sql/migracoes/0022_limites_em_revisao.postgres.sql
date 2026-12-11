CREATE TABLE IF NOT EXISTS LIMITE_VELOCIDADE_REVISAO (
    limite_id BIGINT NOT NULL PRIMARY KEY,
    ponto_id BIGINT,
    faixa_id BIGINT,
    categoria_veiculo_id BIGINT NOT NULL,
    velocidade_kmh NUMERIC NOT NULL,
    vigencia_inicio TIMESTAMPTZ,
    vigencia_fim TIMESTAMPTZ,
    registro_fonte_id BIGINT,
    arquivado_em TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS IX_REGISTRO_FONTE_PAYLOAD ON REGISTRO_FONTE(hash_registro);

INSERT INTO LIMITE_VELOCIDADE_REVISAO (
    limite_id, ponto_id, faixa_id, categoria_veiculo_id, velocidade_kmh,
    vigencia_inicio, vigencia_fim, registro_fonte_id, arquivado_em)
SELECT id, ponto_id, faixa_id, categoria_veiculo_id, velocidade_kmh,
       vigencia_inicio, vigencia_fim, registro_fonte_id, CURRENT_TIMESTAMP
FROM LIMITE_VELOCIDADE
WHERE velocidade_kmh NOT BETWEEN 20 AND 120
   OR velocidade_kmh <> (CAST(velocidade_kmh AS INTEGER) / 10) * 10
ON CONFLICT (limite_id) DO NOTHING;

INSERT INTO ERRO_VALIDACAO (registro_id, campo_origem, codigo_erro, descricao, severidade, registrado_em)
SELECT r.registro_fonte_id, 'velocidade_kmh', 'limite_velocidade_legado_invalido',
       'Limite de ' || CAST(r.velocidade_kmh AS TEXT) || ' km/h encaminhado para revisão (limite '
         || CAST(r.limite_id AS TEXT) || ').',
       'aviso', r.arquivado_em
FROM LIMITE_VELOCIDADE_REVISAO r JOIN LIMITE_VELOCIDADE l ON l.id=r.limite_id
WHERE r.registro_fonte_id IS NOT NULL;

DELETE FROM LIMITE_VELOCIDADE WHERE id IN (SELECT limite_id FROM LIMITE_VELOCIDADE_REVISAO);
