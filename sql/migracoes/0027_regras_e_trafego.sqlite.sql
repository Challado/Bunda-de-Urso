-- +RECRIAR_TABELA
-- +COLUNA DECISAO_DUPLICIDADE escopo TEXT CHECK (escopo IN ('ponto','equipamento','ambos'))
-- +COLUNA DECISAO_DUPLICIDADE forcar INTEGER NOT NULL DEFAULT 0 CHECK (forcar IN (0,1))
CREATE TABLE IF NOT EXISTS TRIAGEM_CANDIDATO (
    candidato_id INTEGER PRIMARY KEY NOT NULL REFERENCES CANDIDATO_DUPLICIDADE(id) ON DELETE RESTRICT,
    nivel TEXT,
    encaminhamento TEXT
);
CREATE TABLE IF NOT EXISTS AVALIACAO_CANDIDATO (
    candidato_id INTEGER NOT NULL REFERENCES CANDIDATO_DUPLICIDADE(id) ON DELETE RESTRICT,
    escopo TEXT NOT NULL CHECK (escopo IN ('ponto','equipamento')),
    nivel TEXT,
    score DECIMAL(5,4),
    PRIMARY KEY (candidato_id, escopo)
);
CREATE TABLE IF NOT EXISTS BLOQUEADOR_CANDIDATO (
    candidato_id INTEGER NOT NULL REFERENCES CANDIDATO_DUPLICIDADE(id) ON DELETE RESTRICT,
    escopo TEXT NOT NULL CHECK (escopo IN ('geral','ponto','equipamento')),
    codigo TEXT NOT NULL,
    PRIMARY KEY (candidato_id, escopo, codigo)
);
CREATE TABLE IF NOT EXISTS OBSERVACAO_TRAFEGO_SEM_LOCAL (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    registro_fonte_id INTEGER NOT NULL REFERENCES REGISTRO_FONTE(id) ON DELETE RESTRICT,
    equipamento_id INTEGER REFERENCES EQUIPAMENTO(id) ON DELETE RESTRICT,
    categoria_veiculo_id INTEGER REFERENCES CATEGORIA_VEICULO(id) ON DELETE RESTRICT,
    sentido_id INTEGER REFERENCES SENTIDO(id) ON DELETE RESTRICT,
    instante_observacao TEXT,
    data_observacao DATE,
    velocidade_publicada TEXT,
    velocidade_kmh DECIMAL(6,2),
    volume_total INTEGER,
    CHECK (volume_total IS NULL OR volume_total >= 0),
    CHECK (velocidade_kmh IS NULL OR velocidade_kmh >= 0)
);

DROP VIEW IF EXISTS OBSERVACAO_TRAFEGO_LOCAL;
INSERT INTO OBSERVACAO_TRAFEGO_SEM_LOCAL (id,equipamento_id, categoria_veiculo_id, sentido_id, instante_observacao, data_observacao, velocidade_publicada, velocidade_kmh, volume_total, registro_fonte_id)
SELECT id,equipamento_id, categoria_veiculo_id, sentido_id, instante_observacao, data_observacao, velocidade_publicada, velocidade_kmh, volume_total, registro_fonte_id FROM OBSERVACAO_TRAFEGO
WHERE ponto_id IS NULL AND faixa_id IS NULL ON CONFLICT DO NOTHING;

CREATE TEMP TABLE sequencia_trafego AS SELECT seq FROM sqlite_sequence WHERE name='OBSERVACAO_TRAFEGO';
ALTER TABLE OBSERVACAO_TRAFEGO RENAME TO OBSERVACAO_TRAFEGO_ANTIGA;
CREATE TABLE IF NOT EXISTS OBSERVACAO_TRAFEGO (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    registro_fonte_id INTEGER NOT NULL REFERENCES REGISTRO_FONTE(id) ON DELETE RESTRICT,
    equipamento_id INTEGER REFERENCES EQUIPAMENTO(id) ON DELETE RESTRICT,
    ponto_id INTEGER REFERENCES PONTO_FISCALIZACAO(id) ON DELETE RESTRICT,
    faixa_id INTEGER REFERENCES FAIXA_FISCALIZACAO(id) ON DELETE RESTRICT,
    categoria_veiculo_id INTEGER REFERENCES CATEGORIA_VEICULO(id) ON DELETE RESTRICT,
    sentido_id INTEGER REFERENCES SENTIDO(id) ON DELETE RESTRICT,
    instante_observacao TEXT,
    data_observacao DATE,
    velocidade_publicada TEXT,
    velocidade_kmh DECIMAL(6,2),
    volume_total INTEGER,
    CHECK (volume_total IS NULL OR volume_total >= 0),
    CHECK (velocidade_kmh IS NULL OR velocidade_kmh >= 0),
    CHECK ((ponto_id IS NULL) <> (faixa_id IS NULL))
);
INSERT INTO OBSERVACAO_TRAFEGO (id,ponto_id,faixa_id,equipamento_id, categoria_veiculo_id, sentido_id, instante_observacao, data_observacao, velocidade_publicada, velocidade_kmh, volume_total, registro_fonte_id)
SELECT id,CASE WHEN faixa_id IS NULL THEN ponto_id END,faixa_id,equipamento_id, categoria_veiculo_id, sentido_id, instante_observacao, data_observacao, velocidade_publicada, velocidade_kmh, volume_total, registro_fonte_id
FROM OBSERVACAO_TRAFEGO_ANTIGA WHERE ponto_id IS NOT NULL OR faixa_id IS NOT NULL;
DROP TABLE OBSERVACAO_TRAFEGO_ANTIGA;
INSERT INTO sqlite_sequence(name,seq)
SELECT 'OBSERVACAO_TRAFEGO',seq FROM sequencia_trafego
WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name='OBSERVACAO_TRAFEGO');
UPDATE sqlite_sequence SET seq=MAX(seq, COALESCE((SELECT seq FROM sequencia_trafego),0))
WHERE name='OBSERVACAO_TRAFEGO';
DROP TABLE sequencia_trafego;

CREATE VIEW IF NOT EXISTS OBSERVACAO_TRAFEGO_LOCAL AS
SELECT o.id, COALESCE(o.ponto_id, f.ponto_id) AS ponto_id, o.faixa_id,
       o.equipamento_id, o.categoria_veiculo_id, o.sentido_id, o.instante_observacao, o.data_observacao, o.velocidade_publicada, o.velocidade_kmh, o.volume_total, o.registro_fonte_id
FROM OBSERVACAO_TRAFEGO o
LEFT JOIN FAIXA_FISCALIZACAO f ON f.id=o.faixa_id
UNION ALL
SELECT id, NULL, NULL, equipamento_id, categoria_veiculo_id, sentido_id, instante_observacao, data_observacao, velocidade_publicada, velocidade_kmh, volume_total, registro_fonte_id FROM OBSERVACAO_TRAFEGO_SEM_LOCAL;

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

-- A 0026 já recuperou a aplicação legada antes de descartar o estado redundante.
UPDATE CANDIDATO_DUPLICIDADE SET estado='pendente'
WHERE estado IN ('decidido_unificar','decidido_manter_separados','consolidado')
   OR (estado='revisar' AND EXISTS (
       SELECT 1 FROM DECISAO_DUPLICIDADE d WHERE d.candidato_id=CANDIDATO_DUPLICIDADE.id
   ));

CREATE TRIGGER IF NOT EXISTS CK_CANDIDATO_ESTADO_INDEPENDENTE_INSERT
BEFORE INSERT ON CANDIDATO_DUPLICIDADE
WHEN NEW.estado IN ('decidido_unificar','decidido_manter_separados','consolidado')
BEGIN SELECT RAISE(ABORT, 'estado do candidato deriva da decisao vigente'); END;

CREATE TRIGGER IF NOT EXISTS CK_CANDIDATO_ESTADO_INDEPENDENTE_UPDATE
BEFORE UPDATE OF estado ON CANDIDATO_DUPLICIDADE
WHEN NEW.estado IN ('decidido_unificar','decidido_manter_separados','consolidado')
BEGIN SELECT RAISE(ABORT, 'estado do candidato deriva da decisao vigente'); END;
