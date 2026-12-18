-- +RECRIAR_TABELA
PRAGMA legacy_alter_table=ON;
-- A triagem classifica o candidato. O encaminhamento decorre do nível.
-- Os documentos de auditoria originais não são reescritos.
-- +SE_COLUNA TRIAGEM_CANDIDATO encaminhamento
ALTER TABLE TRIAGEM_CANDIDATO DROP COLUMN encaminhamento;
-- +FIM
CREATE VIEW IF NOT EXISTS TRIAGEM_CANDIDATO_DETALHE AS
SELECT candidato_id, nivel,
       CASE WHEN nivel IN ('forte','moderado') THEN 'revisao'
            WHEN nivel='ja_associado' THEN 'ja_associado'
            WHEN nivel IN ('fraco','contraditorio') THEN 'diagnostico'
       END AS encaminhamento
FROM TRIAGEM_CANDIDATO;
DROP VIEW IF EXISTS SEPARACAO_PONTO;
CREATE VIEW IF NOT EXISTS SEPARACAO_PONTO AS
SELECT DISTINCT a.ponto_id AS entidade_a, b.ponto_id AS entidade_b
FROM DECISAO_DUPLICIDADE_VIGENTE d
JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
JOIN DECISAO_DUPLICIDADE_PONTO a ON a.decisao_id=d.id AND a.registro_id=c.registro_a_id
JOIN DECISAO_DUPLICIDADE_PONTO b ON b.decisao_id=d.id AND b.registro_id=c.registro_b_id
WHERE d.decisao='manter_separados';
DROP VIEW IF EXISTS SEPARACAO_EQUIPAMENTO;
CREATE VIEW IF NOT EXISTS SEPARACAO_EQUIPAMENTO AS
SELECT DISTINCT a.equipamento_id AS entidade_a, b.equipamento_id AS entidade_b
FROM DECISAO_DUPLICIDADE_VIGENTE d
JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
JOIN DECISAO_DUPLICIDADE_EQUIPAMENTO a ON a.decisao_id=d.id AND a.registro_id=c.registro_a_id
JOIN DECISAO_DUPLICIDADE_EQUIPAMENTO b ON b.decisao_id=d.id AND b.registro_id=c.registro_b_id
WHERE d.decisao='manter_separados';

-- O identificador público OT deve ter um único gerador. Conserve o número
-- antigo do arquivo sem local, inclusive se já foi usado por outra observação.
DROP VIEW IF EXISTS OBSERVACAO_TRAFEGO_LOCAL;
CREATE TEMP TABLE sequencia_ot AS
SELECT COALESCE(MAX(seq),0) AS ultimo FROM sqlite_sequence
WHERE name IN ('OBSERVACAO_TRAFEGO','OBSERVACAO_TRAFEGO_SEM_LOCAL');
ALTER TABLE OBSERVACAO_TRAFEGO RENAME TO OBSERVACAO_ANTIGA;
CREATE TABLE OBSERVACAO_TRAFEGO (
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
    id_legado_sem_local INTEGER UNIQUE,
    CHECK (volume_total IS NULL OR volume_total >= 0),
    CHECK (velocidade_kmh IS NULL OR velocidade_kmh >= 0),
    CHECK (((ponto_id IS NULL) <> (faixa_id IS NULL) AND id_legado_sem_local IS NULL) OR (ponto_id IS NULL AND faixa_id IS NULL AND id_legado_sem_local IS NOT NULL))
);
INSERT INTO OBSERVACAO_TRAFEGO
    (id, registro_fonte_id, equipamento_id, ponto_id, faixa_id, categoria_veiculo_id, sentido_id,
     instante_observacao, data_observacao, velocidade_publicada, velocidade_kmh, volume_total)
SELECT id, registro_fonte_id, equipamento_id, ponto_id, faixa_id, categoria_veiculo_id, sentido_id,
       instante_observacao, data_observacao, velocidade_publicada, velocidade_kmh, volume_total
FROM OBSERVACAO_ANTIGA;
DROP TABLE OBSERVACAO_ANTIGA;
WITH teto AS (
 SELECT MAX(id) AS ultimo FROM (
   SELECT MAX(id) AS id FROM OBSERVACAO_TRAFEGO
   UNION ALL SELECT MAX(id) FROM OBSERVACAO_TRAFEGO_SEM_LOCAL
   UNION ALL SELECT ultimo FROM sequencia_ot
 ) limites
), conflitos AS (
 SELECT s.id, t.ultimo + ROW_NUMBER() OVER (ORDER BY s.id) AS novo
 FROM OBSERVACAO_TRAFEGO_SEM_LOCAL s JOIN OBSERVACAO_TRAFEGO o ON o.id=s.id CROSS JOIN teto t
)
INSERT INTO OBSERVACAO_TRAFEGO
    (id, id_legado_sem_local, registro_fonte_id, equipamento_id, categoria_veiculo_id, sentido_id,
     instante_observacao, data_observacao, velocidade_publicada, velocidade_kmh, volume_total)
SELECT COALESCE(c.novo,s.id), s.id, s.registro_fonte_id, s.equipamento_id, s.categoria_veiculo_id, s.sentido_id,
       s.instante_observacao, s.data_observacao, s.velocidade_publicada, s.velocidade_kmh, s.volume_total
FROM OBSERVACAO_TRAFEGO_SEM_LOCAL s LEFT JOIN conflitos c ON c.id=s.id;
DROP TABLE OBSERVACAO_TRAFEGO_SEM_LOCAL;
INSERT INTO sqlite_sequence(name,seq)
SELECT 'OBSERVACAO_TRAFEGO',ultimo FROM sequencia_ot
WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name='OBSERVACAO_TRAFEGO');
UPDATE sqlite_sequence SET seq=MAX(seq,(SELECT ultimo FROM sequencia_ot)) WHERE name='OBSERVACAO_TRAFEGO';
DROP TABLE sequencia_ot;
CREATE VIEW IF NOT EXISTS OBSERVACAO_TRAFEGO_LOCAL AS
SELECT o.id, COALESCE(o.ponto_id, f.ponto_id) AS ponto_id, o.faixa_id,
       o.equipamento_id, o.categoria_veiculo_id, o.sentido_id, o.instante_observacao, o.data_observacao, o.velocidade_publicada, o.velocidade_kmh, o.volume_total, o.registro_fonte_id
FROM OBSERVACAO_TRAFEGO o
LEFT JOIN FAIXA_FISCALIZACAO f ON f.id=o.faixa_id;

-- Leve para a revisão as referências originais. O limite arquivado já saiu
-- da tabela de limites vigentes, por isso limite_id é a chave histórica.
ALTER TABLE LIMITE_VELOCIDADE_REVISAO RENAME TO REVISAO_ANTIGA;
CREATE TABLE LIMITE_VELOCIDADE_REVISAO (
    limite_id INTEGER NOT NULL PRIMARY KEY,
    ponto_id INTEGER REFERENCES PONTO_FISCALIZACAO(id) ON DELETE RESTRICT,
    faixa_id INTEGER REFERENCES FAIXA_FISCALIZACAO(id) ON DELETE RESTRICT,
    categoria_veiculo_id INTEGER NOT NULL REFERENCES CATEGORIA_VEICULO(id) ON DELETE RESTRICT,
    velocidade_kmh DECIMAL(6,2) NOT NULL,
    vigencia_inicio TEXT,
    vigencia_fim TEXT,
    registro_fonte_id INTEGER REFERENCES REGISTRO_FONTE(id) ON DELETE RESTRICT,
    arquivado_em TEXT NOT NULL,
    CHECK ((ponto_id IS NULL) <> (faixa_id IS NULL))
);
INSERT INTO LIMITE_VELOCIDADE_REVISAO
SELECT limite_id,ponto_id,faixa_id,categoria_veiculo_id,velocidade_kmh,vigencia_inicio,
       vigencia_fim,registro_fonte_id,arquivado_em FROM REVISAO_ANTIGA;
DROP TABLE REVISAO_ANTIGA;
CREATE INDEX IF NOT EXISTS ix_revisao_ponto ON LIMITE_VELOCIDADE_REVISAO(ponto_id);
CREATE INDEX IF NOT EXISTS ix_revisao_faixa ON LIMITE_VELOCIDADE_REVISAO(faixa_id);
CREATE INDEX IF NOT EXISTS ix_revisao_categoria ON LIMITE_VELOCIDADE_REVISAO(categoria_veiculo_id);
CREATE INDEX IF NOT EXISTS ix_revisao_registro ON LIMITE_VELOCIDADE_REVISAO(registro_fonte_id);

-- Conserve o menor ID de cada vínculo exatamente repetido. Datas diferentes
-- são fatos históricos distintos. Não há referências aos IDs das cópias.
DELETE FROM IDENTIFICADOR_PONTO WHERE id IN (
 SELECT id FROM (
  SELECT id, ROW_NUMBER() OVER (PARTITION BY identificador_id, ponto_id, vigencia_inicio, vigencia_fim ORDER BY id) AS ordem
  FROM IDENTIFICADOR_PONTO
 ) repetidos WHERE ordem > 1
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_ponto_00 ON IDENTIFICADOR_PONTO (identificador_id, ponto_id)
 WHERE vigencia_inicio IS NULL AND vigencia_fim IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_ponto_01 ON IDENTIFICADOR_PONTO (identificador_id, ponto_id, vigencia_fim)
 WHERE vigencia_inicio IS NULL AND vigencia_fim IS NOT NULL;

-- Conserve o menor ID de cada vínculo exatamente repetido. Datas diferentes
-- são fatos históricos distintos. Não há referências aos IDs das cópias.
DELETE FROM IDENTIFICADOR_EQUIPAMENTO WHERE id IN (
 SELECT id FROM (
  SELECT id, ROW_NUMBER() OVER (PARTITION BY identificador_id, equipamento_id, vigencia_inicio, vigencia_fim ORDER BY id) AS ordem
  FROM IDENTIFICADOR_EQUIPAMENTO
 ) repetidos WHERE ordem > 1
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_equipamento_00 ON IDENTIFICADOR_EQUIPAMENTO (identificador_id, equipamento_id)
 WHERE vigencia_inicio IS NULL AND vigencia_fim IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_equipamento_01 ON IDENTIFICADOR_EQUIPAMENTO (identificador_id, equipamento_id, vigencia_fim)
 WHERE vigencia_inicio IS NULL AND vigencia_fim IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_equipamento_10 ON IDENTIFICADOR_EQUIPAMENTO (identificador_id, equipamento_id, vigencia_inicio)
 WHERE vigencia_inicio IS NOT NULL AND vigencia_fim IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_equipamento_11 ON IDENTIFICADOR_EQUIPAMENTO (identificador_id, equipamento_id, vigencia_inicio, vigencia_fim)
 WHERE vigencia_inicio IS NOT NULL AND vigencia_fim IS NOT NULL;

-- Conserve o menor ID de cada vínculo exatamente repetido. Datas diferentes
-- são fatos históricos distintos. Não há referências aos IDs das cópias.
DELETE FROM IDENTIFICADOR_OPERACAO WHERE id IN (
 SELECT id FROM (
  SELECT id, ROW_NUMBER() OVER (PARTITION BY identificador_id, operacao_id, vigencia_inicio, vigencia_fim ORDER BY id) AS ordem
  FROM IDENTIFICADOR_OPERACAO
 ) repetidos WHERE ordem > 1
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_operacao_00 ON IDENTIFICADOR_OPERACAO (identificador_id, operacao_id)
 WHERE vigencia_inicio IS NULL AND vigencia_fim IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_operacao_01 ON IDENTIFICADOR_OPERACAO (identificador_id, operacao_id, vigencia_fim)
 WHERE vigencia_inicio IS NULL AND vigencia_fim IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_operacao_10 ON IDENTIFICADOR_OPERACAO (identificador_id, operacao_id, vigencia_inicio)
 WHERE vigencia_inicio IS NOT NULL AND vigencia_fim IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_id_operacao_11 ON IDENTIFICADOR_OPERACAO (identificador_id, operacao_id, vigencia_inicio, vigencia_fim)
 WHERE vigencia_inicio IS NOT NULL AND vigencia_fim IS NOT NULL;
PRAGMA legacy_alter_table=OFF;
