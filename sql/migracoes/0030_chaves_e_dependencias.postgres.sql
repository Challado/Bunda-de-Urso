-- A triagem classifica o candidato. O encaminhamento decorre do nível.
-- Os documentos de auditoria originais não são reescritos.
ALTER TABLE TRIAGEM_CANDIDATO DROP COLUMN IF EXISTS encaminhamento;
CREATE OR REPLACE VIEW TRIAGEM_CANDIDATO_DETALHE AS
SELECT candidato_id, nivel,
       CASE WHEN nivel IN ('forte','moderado') THEN 'revisao'
            WHEN nivel='ja_associado' THEN 'ja_associado'
            WHEN nivel IN ('fraco','contraditorio') THEN 'diagnostico'
       END AS encaminhamento
FROM TRIAGEM_CANDIDATO;
CREATE OR REPLACE VIEW SEPARACAO_PONTO AS
SELECT DISTINCT a.ponto_id AS entidade_a, b.ponto_id AS entidade_b
FROM DECISAO_DUPLICIDADE_VIGENTE d
JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
JOIN DECISAO_DUPLICIDADE_PONTO a ON a.decisao_id=d.id AND a.registro_id=c.registro_a_id
JOIN DECISAO_DUPLICIDADE_PONTO b ON b.decisao_id=d.id AND b.registro_id=c.registro_b_id
WHERE d.decisao='manter_separados';
CREATE OR REPLACE VIEW SEPARACAO_EQUIPAMENTO AS
SELECT DISTINCT a.equipamento_id AS entidade_a, b.equipamento_id AS entidade_b
FROM DECISAO_DUPLICIDADE_VIGENTE d
JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
JOIN DECISAO_DUPLICIDADE_EQUIPAMENTO a ON a.decisao_id=d.id AND a.registro_id=c.registro_a_id
JOIN DECISAO_DUPLICIDADE_EQUIPAMENTO b ON b.decisao_id=d.id AND b.registro_id=c.registro_b_id
WHERE d.decisao='manter_separados';

-- O identificador público OT deve ter um único gerador. Conserve o número
-- antigo do arquivo sem local, inclusive se já foi usado por outra observação.
DROP VIEW IF EXISTS OBSERVACAO_TRAFEGO_LOCAL;
LOCK TABLE OBSERVACAO_TRAFEGO, OBSERVACAO_TRAFEGO_SEM_LOCAL IN ACCESS EXCLUSIVE MODE;
ALTER TABLE OBSERVACAO_TRAFEGO DROP CONSTRAINT IF EXISTS CK_TRAFEGO_UM_LOCAL;
-- O gerador anterior também instalava um CHECK sem nome, além do da 0027.
DO $$
DECLARE restricao text;
BEGIN
 FOR restricao IN SELECT conname FROM pg_constraint
   WHERE conrelid='observacao_trafego'::regclass AND contype='c'
     AND pg_get_expr(conbin,conrelid) = '((ponto_id IS NULL) <> (faixa_id IS NULL))'
 LOOP
  EXECUTE format('ALTER TABLE observacao_trafego DROP CONSTRAINT %I', restricao);
 END LOOP;
 IF NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='observacao_trafego'::regclass
                AND attname='id_legado_sem_local' AND NOT attisdropped) THEN
  ALTER TABLE OBSERVACAO_TRAFEGO ADD COLUMN id_legado_sem_local BIGINT UNIQUE,
    ADD CONSTRAINT ck_trafego_origem CHECK (
      ((ponto_id IS NULL) <> (faixa_id IS NULL) AND id_legado_sem_local IS NULL)
      OR (ponto_id IS NULL AND faixa_id IS NULL AND id_legado_sem_local IS NOT NULL));
 END IF;
END $$;
CREATE TEMP TABLE sequencia_ot ON COMMIT DROP AS
SELECT GREATEST(COALESCE(pg_sequence_last_value(pg_get_serial_sequence('observacao_trafego','id')::regclass),0),
                COALESCE(pg_sequence_last_value(pg_get_serial_sequence('observacao_trafego_sem_local','id')::regclass),0)) AS ultimo;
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
DO $$
DECLARE proximo bigint;
BEGIN
 SELECT GREATEST((SELECT ultimo FROM sequencia_ot), (SELECT MAX(id) FROM OBSERVACAO_TRAFEGO), 0)+1 INTO proximo;
 EXECUTE format('ALTER TABLE observacao_trafego ALTER COLUMN id RESTART WITH %s',proximo);
END $$;
DROP TABLE sequencia_ot;
CREATE OR REPLACE VIEW OBSERVACAO_TRAFEGO_LOCAL AS
SELECT o.id, COALESCE(o.ponto_id, f.ponto_id) AS ponto_id, o.faixa_id,
       o.equipamento_id, o.categoria_veiculo_id, o.sentido_id, o.instante_observacao, o.data_observacao, o.velocidade_publicada, o.velocidade_kmh, o.volume_total, o.registro_fonte_id
FROM OBSERVACAO_TRAFEGO o
LEFT JOIN FAIXA_FISCALIZACAO f ON f.id=o.faixa_id;

-- Leve para a revisão as referências originais. O limite arquivado já saiu
-- da tabela de limites vigentes, por isso limite_id é a chave histórica.
ALTER TABLE LIMITE_VELOCIDADE_REVISAO
 DROP CONSTRAINT IF EXISTS limite_velocidade_revisao_ponto_id_fkey,
 DROP CONSTRAINT IF EXISTS limite_velocidade_revisao_faixa_id_fkey,
 DROP CONSTRAINT IF EXISTS limite_velocidade_revisao_categoria_veiculo_id_fkey,
 DROP CONSTRAINT IF EXISTS limite_velocidade_revisao_registro_fonte_id_fkey,
 DROP CONSTRAINT IF EXISTS limite_velocidade_revisao_check;
ALTER TABLE LIMITE_VELOCIDADE_REVISAO
 ADD FOREIGN KEY (ponto_id) REFERENCES PONTO_FISCALIZACAO(id) ON DELETE RESTRICT,
 ADD FOREIGN KEY (faixa_id) REFERENCES FAIXA_FISCALIZACAO(id) ON DELETE RESTRICT,
 ADD FOREIGN KEY (categoria_veiculo_id) REFERENCES CATEGORIA_VEICULO(id) ON DELETE RESTRICT,
 ADD FOREIGN KEY (registro_fonte_id) REFERENCES REGISTRO_FONTE(id) ON DELETE RESTRICT,
 ADD CHECK ((ponto_id IS NULL) <> (faixa_id IS NULL));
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

-- Explique no catálogo do servidor a chave lógica que o diagrama não infere.
COMMENT ON VIEW ALERTA_OPERACIONAL_DETALHE IS
 'Chave lógica (id). Recurso direto ou recurso da execução, por alerta.';
COMMENT ON VIEW ARTEFATO_COLETA_DETALHE IS
 'Chave lógica (id). ARTEFATO_COLETA e tamanho em CONTEUDO_ARTEFATO pelo hash.';
COMMENT ON VIEW CANDIDATO_DUPLICIDADE_ESTADO IS
 'Chave lógica (id). Candidato com a decisão vigente e sua aplicação, preservado quando nenhuma existe.';
COMMENT ON VIEW COBERTURA_FONTE_DETALHE IS
 'Chave lógica (id). Abrangência da fonte, com UF derivada do município se houver.';
COMMENT ON VIEW COBERTURA_PONTO_ATUAL IS
 'Chave lógica (id). Projeção de cobertura por ponto canônico.';
COMMENT ON MATERIALIZED VIEW COBERTURA_PONTO_PUBLICADA IS
 'Chave lógica (id). Visão materializada no PostgreSQL com índice único por ponto, renovada na publicação.';
COMMENT ON VIEW DECISAO_DUPLICIDADE_VIGENTE IS
 'Chave lógica (candidato_id). Última decisão não revertida. O ID do ato também é único.';
COMMENT ON VIEW EXECUCAO_COLETA_DETALHE IS
 'Chave lógica (id). Execução com artefato confirmado, se houver.';
COMMENT ON VIEW IDENTIDADE_EQUIPAMENTO IS
 'Chave lógica (entidade_id). Instrumento no componente de identidade e seu canônico.';
COMMENT ON VIEW IDENTIDADE_EQUIPAMENTO_PUBLICA IS
 'Chave lógica (entidade_id). Resolução do ID, incluindo endereços históricos sem duplicar o ID atual.';
COMMENT ON VIEW IDENTIDADE_PONTO IS
 'Chave lógica (entidade_id). Ponto no componente de identidade e seu canônico.';
COMMENT ON VIEW OBSERVACAO_TRAFEGO_LOCAL IS
 'Chave lógica (id). Medição única. O ponto pode vir da faixa ou estar ausente no arquivo legado.';
COMMENT ON VIEW REGISTRO_FONTE_DETALHE IS
 'Chave lógica (id). Linha publicada e documento por hash.';
COMMENT ON VIEW REGISTRO_FONTE_OFICIAL IS
 'Chave lógica (registro_id). Projeção de pertencimento a fonte de natureza oficial. Os demais dados vêm de REGISTRO_FONTE por ID.';
COMMENT ON VIEW SEPARACAO_EQUIPAMENTO IS
 'Chave lógica (entidade_a, entidade_b). Par orientado de instrumentos. Decisões distintas sobre o mesmo par não multiplicam resultados.';
COMMENT ON VIEW SEPARACAO_PONTO IS
 'Chave lógica (entidade_a, entidade_b). Par orientado de pontos com decisão de separação. O histórico fica nas decisões.';
COMMENT ON VIEW SNAPSHOT_RECURSO_DETALHE IS
 'Chave lógica (snapshot_id, artefato_id). Recurso derivado pelo artefato. Também há uma única versão por recurso na edição.';
COMMENT ON VIEW TRIAGEM_CANDIDATO_DETALHE IS
 'Chave lógica (candidato_id). Nível registrado e encaminhamento calculado pelo nível.';
COMMENT ON VIEW ULTIMA_CONFIRMACAO_ARTEFATO IS
 'Chave lógica (artefato_id). Confirmação de coleta por artefato.';
COMMENT ON VIEW ULTIMA_EXECUCAO_RECURSO IS
 'Chave lógica (recurso_id). Última execução do recurso ou referência nula se nunca foi consultado.';
COMMENT ON COLUMN REGISTRO_FONTE_OFICIAL.registro_id IS
 'REGISTRO_FONTE.id cujo artefato pertence a um recurso de fonte oficial.';
COMMENT ON COLUMN OBSERVACAO_TRAFEGO.id_legado_sem_local IS
 'ID do arquivo histórico sem localização, anterior à migração 0030. O ID público é id.';
COMMENT ON COLUMN LIMITE_VELOCIDADE_REVISAO.limite_id IS
 'Chave histórica própria. O limite retirado da tabela ativa não é uma referência de destino.';
COMMENT ON COLUMN EQUIPAMENTO_ALIAS.alias_id IS
 'ID público anterior à consolidação. A FK equipamento_id aponta ao instrumento remanescente.';
COMMENT ON TABLE SUBMISSAO_PUBLICA IS
 'Contabiliza também tentativas recusadas antes de qualquer cadastro. IP não é chave de usuário.';
COMMENT ON TABLE TRASEIRO_LOCAL IS
 'Identidade própria da instalação. Existe mesmo quando não há pares cadastrados.';
