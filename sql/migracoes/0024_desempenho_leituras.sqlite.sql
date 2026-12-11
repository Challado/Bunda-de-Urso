CREATE TABLE IF NOT EXISTS CONFIRMACAO_ARTEFATO_ATUAL (
    artefato_id INTEGER PRIMARY KEY NOT NULL REFERENCES ARTEFATO_COLETA(id) ON DELETE RESTRICT,
    execucao_id INTEGER NOT NULL REFERENCES EXECUCAO_COLETA(id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS IX_EXECUCAO_ARTEFATO ON EXECUCAO_ARTEFATO(artefato_id, execucao_id);
CREATE VIEW IF NOT EXISTS ULTIMA_CONFIRMACAO_ARTEFATO AS
SELECT a.id AS artefato_id, COALESCE(ultima.iniciada_em,
       (SELECT MAX(e.iniciada_em) FROM EXECUCAO_ARTEFATO ea
        JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
        WHERE ea.artefato_id=a.id AND e.status IN ('ok','sem_mudanca','documentado'))) AS iniciada_em
FROM ARTEFATO_COLETA a
LEFT JOIN CONFIRMACAO_ARTEFATO_ATUAL ca ON ca.artefato_id=a.id
LEFT JOIN EXECUCAO_COLETA ultima ON ultima.id=ca.execucao_id;

CREATE TABLE IF NOT EXISTS COBERTURA_PONTO_RESUMO (
    ponto_id INTEGER PRIMARY KEY NOT NULL,
    uf CHAR(2),
    municipio_id CHAR(7),
    esfera TEXT NOT NULL,
    classificacao TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_COBERTURA_PONTO_UF ON COBERTURA_PONTO_RESUMO(uf,ponto_id);

CREATE TABLE IF NOT EXISTS COBERTURA_RESUMO (
    singleton INTEGER PRIMARY KEY NOT NULL CHECK (singleton=1),
    snapshot_id INTEGER NOT NULL REFERENCES SNAPSHOT_PUBLICADO(id) ON DELETE RESTRICT,
    valido_ate TEXT,
    resumo TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_ponto_fiscalizacao_insert AFTER INSERT ON ponto_fiscalizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_ponto_fiscalizacao_update AFTER UPDATE ON ponto_fiscalizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_ponto_fiscalizacao_delete AFTER DELETE ON ponto_fiscalizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_vinculo_registro_ponto_insert AFTER INSERT ON vinculo_registro_ponto
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_vinculo_registro_ponto_update AFTER UPDATE ON vinculo_registro_ponto
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_vinculo_registro_ponto_delete AFTER DELETE ON vinculo_registro_ponto
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_instalacao_insert AFTER INSERT ON instalacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_instalacao_update AFTER UPDATE ON instalacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_instalacao_delete AFTER DELETE ON instalacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_equipamento_insert AFTER INSERT ON equipamento
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_equipamento_update AFTER UPDATE ON equipamento
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_equipamento_delete AFTER DELETE ON equipamento
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_tipo_radar_insert AFTER INSERT ON tipo_radar
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_tipo_radar_update AFTER UPDATE ON tipo_radar
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_tipo_radar_delete AFTER DELETE ON tipo_radar
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_decisao_duplicidade_insert AFTER INSERT ON decisao_duplicidade
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_decisao_duplicidade_update AFTER UPDATE ON decisao_duplicidade
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_decisao_duplicidade_delete AFTER DELETE ON decisao_duplicidade
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_candidato_duplicidade_insert AFTER INSERT ON candidato_duplicidade
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_candidato_duplicidade_update AFTER UPDATE ON candidato_duplicidade
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_candidato_duplicidade_delete AFTER DELETE ON candidato_duplicidade
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_correspondencia_ponto_insert AFTER INSERT ON correspondencia_ponto
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_correspondencia_ponto_update AFTER UPDATE ON correspondencia_ponto
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_correspondencia_ponto_delete AFTER DELETE ON correspondencia_ponto
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_registro_fonte_insert AFTER INSERT ON registro_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_registro_fonte_update AFTER UPDATE ON registro_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_registro_fonte_delete AFTER DELETE ON registro_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_payload_fonte_insert AFTER INSERT ON payload_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_payload_fonte_update AFTER UPDATE ON payload_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_payload_fonte_delete AFTER DELETE ON payload_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_artefato_coleta_insert AFTER INSERT ON artefato_coleta
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_artefato_coleta_update AFTER UPDATE ON artefato_coleta
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_artefato_coleta_delete AFTER DELETE ON artefato_coleta
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_recurso_fonte_insert AFTER INSERT ON recurso_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_recurso_fonte_update AFTER UPDATE ON recurso_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_recurso_fonte_delete AFTER DELETE ON recurso_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_fonte_insert AFTER INSERT ON fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_fonte_update AFTER UPDATE ON fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_fonte_delete AFTER DELETE ON fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_natureza_fonte_insert AFTER INSERT ON natureza_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_natureza_fonte_update AFTER UPDATE ON natureza_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_natureza_fonte_delete AFTER DELETE ON natureza_fonte
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_organizacao_insert AFTER INSERT ON organizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_organizacao_update AFTER UPDATE ON organizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_organizacao_delete AFTER DELETE ON organizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_ponto_organizacao_insert AFTER INSERT ON ponto_organizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_ponto_organizacao_update AFTER UPDATE ON ponto_organizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_ponto_organizacao_delete AFTER DELETE ON ponto_organizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_papel_organizacao_insert AFTER INSERT ON papel_organizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_papel_organizacao_update AFTER UPDATE ON papel_organizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_papel_organizacao_delete AFTER DELETE ON papel_organizacao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_municipio_insert AFTER INSERT ON municipio
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_municipio_update AFTER UPDATE ON municipio
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_municipio_delete AFTER DELETE ON municipio
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_posicao_geografica_insert AFTER INSERT ON posicao_geografica
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_posicao_geografica_update AFTER UPDATE ON posicao_geografica
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_posicao_geografica_delete AFTER DELETE ON posicao_geografica
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_qualidade_posicao_insert AFTER INSERT ON qualidade_posicao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_qualidade_posicao_update AFTER UPDATE ON qualidade_posicao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_qualidade_posicao_delete AFTER DELETE ON qualidade_posicao
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE singleton=1)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE singleton=1; END;

CREATE TRIGGER IF NOT EXISTS cobertura_invalidar_snapshot_delete BEFORE DELETE ON snapshot_publicado
WHEN EXISTS (SELECT 1 FROM COBERTURA_RESUMO WHERE snapshot_id=OLD.id)
BEGIN DELETE FROM COBERTURA_RESUMO WHERE snapshot_id=OLD.id; END;

INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
SELECT artefato_id, execucao_id FROM (
    SELECT ea.artefato_id, ea.execucao_id, ROW_NUMBER() OVER (
        PARTITION BY ea.artefato_id ORDER BY e.iniciada_em DESC,e.id DESC
    ) AS ordem
    FROM EXECUCAO_ARTEFATO ea JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
    WHERE e.status IN ('ok','sem_mudanca','documentado')
) ultimas WHERE ordem=1
ON CONFLICT (artefato_id) DO UPDATE SET execucao_id=excluded.execucao_id;
CREATE TRIGGER IF NOT EXISTS confirmacao_inserir AFTER INSERT ON EXECUCAO_ARTEFATO
BEGIN
    INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
    SELECT NEW.artefato_id, e.id FROM EXECUCAO_COLETA e WHERE e.id=NEW.execucao_id
      AND e.status IN ('ok','sem_mudanca','documentado')
    ON CONFLICT (artefato_id) DO UPDATE SET execucao_id=excluded.execucao_id
    WHERE (SELECT iniciada_em FROM EXECUCAO_COLETA WHERE id=excluded.execucao_id)
         >= (SELECT iniciada_em FROM EXECUCAO_COLETA WHERE id=CONFIRMACAO_ARTEFATO_ATUAL.execucao_id);
END;

CREATE TRIGGER IF NOT EXISTS confirmacao_excluir AFTER DELETE ON EXECUCAO_ARTEFATO
BEGIN
    INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
    SELECT ea.artefato_id,e.id FROM EXECUCAO_ARTEFATO ea JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
    WHERE ea.artefato_id=OLD.artefato_id AND e.status IN ('ok','sem_mudanca','documentado')
      AND 1=1
      AND EXISTS (SELECT 1 FROM CONFIRMACAO_ARTEFATO_ATUAL WHERE artefato_id=OLD.artefato_id AND execucao_id=OLD.execucao_id)
    ORDER BY e.iniciada_em DESC,e.id DESC LIMIT 1
    ON CONFLICT (artefato_id) DO UPDATE SET execucao_id=excluded.execucao_id;
    DELETE FROM CONFIRMACAO_ARTEFATO_ATUAL WHERE artefato_id=OLD.artefato_id AND execucao_id=OLD.execucao_id
      AND 1=1 AND NOT EXISTS (
          SELECT 1 FROM EXECUCAO_ARTEFATO ea JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
          WHERE ea.artefato_id=OLD.artefato_id AND e.id=OLD.execucao_id AND e.status IN ('ok','sem_mudanca','documentado')
      );
END;

CREATE TRIGGER IF NOT EXISTS confirmacao_mover AFTER UPDATE ON EXECUCAO_ARTEFATO
BEGIN
    INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
    SELECT ea.artefato_id,e.id FROM EXECUCAO_ARTEFATO ea JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
    WHERE ea.artefato_id=OLD.artefato_id AND e.status IN ('ok','sem_mudanca','documentado')
      AND (OLD.artefato_id<>NEW.artefato_id OR OLD.execucao_id<>NEW.execucao_id)
      AND EXISTS (SELECT 1 FROM CONFIRMACAO_ARTEFATO_ATUAL WHERE artefato_id=OLD.artefato_id AND execucao_id=OLD.execucao_id)
    ORDER BY e.iniciada_em DESC,e.id DESC LIMIT 1
    ON CONFLICT (artefato_id) DO UPDATE SET execucao_id=excluded.execucao_id;
    DELETE FROM CONFIRMACAO_ARTEFATO_ATUAL WHERE artefato_id=OLD.artefato_id AND execucao_id=OLD.execucao_id
      AND (OLD.artefato_id<>NEW.artefato_id OR OLD.execucao_id<>NEW.execucao_id) AND NOT EXISTS (
          SELECT 1 FROM EXECUCAO_ARTEFATO ea JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
          WHERE ea.artefato_id=OLD.artefato_id AND e.id=OLD.execucao_id AND e.status IN ('ok','sem_mudanca','documentado')
      );
    INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
    SELECT NEW.artefato_id, e.id FROM EXECUCAO_COLETA e WHERE e.id=NEW.execucao_id
      AND e.status IN ('ok','sem_mudanca','documentado')
    ON CONFLICT (artefato_id) DO UPDATE SET execucao_id=excluded.execucao_id
    WHERE (SELECT iniciada_em FROM EXECUCAO_COLETA WHERE id=excluded.execucao_id)
         >= (SELECT iniciada_em FROM EXECUCAO_COLETA WHERE id=CONFIRMACAO_ARTEFATO_ATUAL.execucao_id);
END;

CREATE TRIGGER IF NOT EXISTS confirmacao_alterar AFTER UPDATE OF status, iniciada_em ON EXECUCAO_COLETA
BEGIN
    INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
    SELECT ea.artefato_id,e.id FROM EXECUCAO_ARTEFATO ea JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
    WHERE ea.artefato_id=(SELECT artefato_id FROM EXECUCAO_ARTEFATO WHERE execucao_id=NEW.id) AND e.status IN ('ok','sem_mudanca','documentado')
      AND (NEW.status NOT IN ('ok','sem_mudanca','documentado') OR NEW.iniciada_em<OLD.iniciada_em)
      AND EXISTS (SELECT 1 FROM CONFIRMACAO_ARTEFATO_ATUAL WHERE artefato_id=(SELECT artefato_id FROM EXECUCAO_ARTEFATO WHERE execucao_id=NEW.id) AND execucao_id=NEW.id)
    ORDER BY e.iniciada_em DESC,e.id DESC LIMIT 1
    ON CONFLICT (artefato_id) DO UPDATE SET execucao_id=excluded.execucao_id;
    DELETE FROM CONFIRMACAO_ARTEFATO_ATUAL WHERE artefato_id=(SELECT artefato_id FROM EXECUCAO_ARTEFATO WHERE execucao_id=NEW.id) AND execucao_id=NEW.id
      AND (NEW.status NOT IN ('ok','sem_mudanca','documentado') OR NEW.iniciada_em<OLD.iniciada_em) AND NOT EXISTS (
          SELECT 1 FROM EXECUCAO_ARTEFATO ea JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
          WHERE ea.artefato_id=(SELECT artefato_id FROM EXECUCAO_ARTEFATO WHERE execucao_id=NEW.id) AND e.id=NEW.id AND e.status IN ('ok','sem_mudanca','documentado')
      );
    INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
    SELECT (SELECT artefato_id FROM EXECUCAO_ARTEFATO WHERE execucao_id=NEW.id), e.id FROM EXECUCAO_COLETA e WHERE e.id=NEW.id
      AND (SELECT artefato_id FROM EXECUCAO_ARTEFATO WHERE execucao_id=NEW.id) IS NOT NULL AND e.status IN ('ok','sem_mudanca','documentado')
    ON CONFLICT (artefato_id) DO UPDATE SET execucao_id=excluded.execucao_id
    WHERE (SELECT iniciada_em FROM EXECUCAO_COLETA WHERE id=excluded.execucao_id)
         >= (SELECT iniciada_em FROM EXECUCAO_COLETA WHERE id=CONFIRMACAO_ARTEFATO_ATUAL.execucao_id);
END;
