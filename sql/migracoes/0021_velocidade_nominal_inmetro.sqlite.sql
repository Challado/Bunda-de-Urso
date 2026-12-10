CREATE TABLE IF NOT EXISTS VELOCIDADE_NOMINAL_INSTRUMENTO (
    registro_id INTEGER NOT NULL REFERENCES REGISTRO_FONTE(id) ON DELETE RESTRICT,
    velocidade_kmh DECIMAL(6,2) NOT NULL CHECK (velocidade_kmh > 0),
    PRIMARY KEY (registro_id, velocidade_kmh)
);

INSERT INTO VELOCIDADE_NOMINAL_INSTRUMENTO (registro_id,velocidade_kmh)
SELECT l.registro_fonte_id, l.velocidade_kmh
FROM LIMITE_VELOCIDADE l
JOIN REGISTRO_FONTE r ON r.id=l.registro_fonte_id
JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
JOIN FONTE f ON f.id=rf.fonte_id
WHERE f.nome='INMETRO / PSIE - Instrumentos verificados (medidores de velocidade)'
ON CONFLICT DO NOTHING;

DELETE FROM LIMITE_VELOCIDADE WHERE id IN (
SELECT l.id
FROM LIMITE_VELOCIDADE l
JOIN REGISTRO_FONTE r ON r.id=l.registro_fonte_id
JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
JOIN FONTE f ON f.id=rf.fonte_id
WHERE f.nome='INMETRO / PSIE - Instrumentos verificados (medidores de velocidade)'
);

-- Valores suspeitos identificados na auditoria. A publicação original fica preservada.
DELETE FROM LIMITE_VELOCIDADE WHERE id IN (
SELECT l.id FROM LIMITE_VELOCIDADE l
JOIN REGISTRO_FONTE r ON r.id=l.registro_fonte_id
JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
JOIN FONTE f ON f.id=rf.fonte_id
WHERE (f.nome='Belo Horizonte - Fiscalizacao eletronica' AND l.velocidade_kmh=260)
   OR (f.nome='ANTT - Dados dos radares em rodovias concedidas' AND l.velocidade_kmh IN (10,39,59,61))
);

-- O PDF da ASTT publica QD. 03 no endereço e 50 km/h em REGUL.
UPDATE LIMITE_VELOCIDADE SET velocidade_kmh=50 WHERE id IN (
SELECT l.id FROM LIMITE_VELOCIDADE l
JOIN REGISTRO_FONTE r ON r.id=l.registro_fonte_id
JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
JOIN FONTE f ON f.id=rf.fonte_id
WHERE f.nome='ASTT Araguaina - Medidores de velocidade (lista de enderecos)'
  AND r.identificador_na_fonte='ARAGU8030' AND l.velocidade_kmh=3
);

UPDATE TIPO_IDENTIFICADOR SET descricao='Número do instrumento no Inmetro'
WHERE codigo='numero_inmetro' AND descricao=codigo;
UPDATE QUALIDADE_POSICAO SET descricao='Posição não confirmada'
WHERE codigo='nao_confirmada' AND descricao=codigo;
