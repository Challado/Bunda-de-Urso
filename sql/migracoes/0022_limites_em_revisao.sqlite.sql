CREATE TABLE IF NOT EXISTS LIMITE_VELOCIDADE_REVISAO (
    limite_id INTEGER NOT NULL PRIMARY KEY,
    ponto_id INTEGER,
    faixa_id INTEGER,
    categoria_veiculo_id INTEGER NOT NULL,
    velocidade_kmh DECIMAL(6,2) NOT NULL,
    vigencia_inicio TEXT,
    vigencia_fim TEXT,
    registro_fonte_id INTEGER,
    arquivado_em TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS IX_REGISTRO_FONTE_PAYLOAD ON REGISTRO_FONTE(hash_registro);

INSERT INTO LIMITE_VELOCIDADE_REVISAO (
    limite_id, ponto_id, faixa_id, categoria_veiculo_id, velocidade_kmh,
    vigencia_inicio, vigencia_fim, registro_fonte_id, arquivado_em)
SELECT id, ponto_id, faixa_id, categoria_veiculo_id, velocidade_kmh,
       vigencia_inicio, vigencia_fim, registro_fonte_id, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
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
