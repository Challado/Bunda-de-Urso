CREATE TABLE IF NOT EXISTS CONFIRMACAO_ARTEFATO_ATUAL (
    artefato_id BIGINT PRIMARY KEY NOT NULL REFERENCES ARTEFATO_COLETA(id) ON DELETE RESTRICT,
    execucao_id BIGINT NOT NULL REFERENCES EXECUCAO_COLETA(id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS IX_EXECUCAO_ARTEFATO ON EXECUCAO_ARTEFATO(artefato_id, execucao_id);
CREATE OR REPLACE VIEW ULTIMA_CONFIRMACAO_ARTEFATO AS
SELECT a.id AS artefato_id, COALESCE(ultima.iniciada_em,
       (SELECT MAX(e.iniciada_em) FROM EXECUCAO_ARTEFATO ea
        JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
        WHERE ea.artefato_id=a.id AND e.status IN ('ok','sem_mudanca','documentado'))) AS iniciada_em
FROM ARTEFATO_COLETA a
LEFT JOIN CONFIRMACAO_ARTEFATO_ATUAL ca ON ca.artefato_id=a.id
LEFT JOIN EXECUCAO_COLETA ultima ON ultima.id=ca.execucao_id;

CREATE TABLE IF NOT EXISTS COBERTURA_PONTO_RESUMO (
    ponto_id BIGINT PRIMARY KEY NOT NULL,
    uf CHAR(2),
    municipio_id CHAR(7),
    esfera TEXT NOT NULL,
    classificacao TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_COBERTURA_PONTO_UF ON COBERTURA_PONTO_RESUMO(uf,ponto_id);

CREATE TABLE IF NOT EXISTS COBERTURA_RESUMO (
    singleton INTEGER PRIMARY KEY NOT NULL CHECK (singleton=1),
    snapshot_id BIGINT NOT NULL REFERENCES SNAPSHOT_PUBLICADO(id) ON DELETE RESTRICT,
    valido_ate TIMESTAMPTZ,
    resumo TEXT NOT NULL
);

CREATE OR REPLACE FUNCTION cobertura_invalidar() RETURNS trigger AS $$
BEGIN
    PERFORM pg_advisory_xact_lock_shared(792078962);
    DELETE FROM COBERTURA_RESUMO WHERE singleton=1;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql SET search_path FROM CURRENT;

DO $$
DECLARE
    tabela text;
BEGIN
    FOREACH tabela IN ARRAY ARRAY[
        'ponto_fiscalizacao', 'vinculo_registro_ponto', 'instalacao', 'equipamento',
        'tipo_radar', 'decisao_duplicidade', 'candidato_duplicidade', 'correspondencia_ponto',
        'registro_fonte', 'payload_fonte', 'artefato_coleta', 'recurso_fonte',
        'fonte', 'natureza_fonte', 'organizacao', 'ponto_organizacao',
        'papel_organizacao', 'municipio', 'posicao_geografica', 'qualidade_posicao', 'snapshot_publicado'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS cobertura_invalidar ON %I', tabela);
        EXECUTE format('CREATE TRIGGER cobertura_invalidar BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON %I '
                       'FOR EACH STATEMENT EXECUTE FUNCTION cobertura_invalidar()', tabela);
    END LOOP;
END $$;

INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
SELECT artefato_id, execucao_id FROM (
    SELECT ea.artefato_id, ea.execucao_id, ROW_NUMBER() OVER (
        PARTITION BY ea.artefato_id ORDER BY e.iniciada_em DESC,e.id DESC
    ) AS ordem
    FROM EXECUCAO_ARTEFATO ea JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
    WHERE e.status IN ('ok','sem_mudanca','documentado')
) ultimas WHERE ordem=1
ON CONFLICT (artefato_id) DO UPDATE SET execucao_id=excluded.execucao_id;

CREATE OR REPLACE FUNCTION confirmacao_atualizar() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE
    anterior bigint;
    alvo bigint;
    substituida bigint;
    tentativa bigint;
BEGIN
    IF TG_OP='TRUNCATE' THEN
        DELETE FROM CONFIRMACAO_ARTEFATO_ATUAL;
        RETURN NULL;
    END IF;
    IF TG_TABLE_NAME = 'execucao_coleta' THEN
        SELECT artefato_id INTO alvo FROM EXECUCAO_ARTEFATO WHERE execucao_id=NEW.id;
        tentativa := NEW.id;
        IF NEW.status NOT IN ('ok','sem_mudanca','documentado') OR NEW.iniciada_em<OLD.iniciada_em THEN
            anterior := alvo;
            substituida := OLD.id;
        END IF;
    ELSE
        IF TG_OP<>'INSERT' THEN
            anterior := OLD.artefato_id;
            substituida := OLD.execucao_id;
        END IF;
        IF TG_OP<>'DELETE' THEN
            alvo := NEW.artefato_id;
            tentativa := NEW.execucao_id;
        END IF;
        IF (anterior,substituida) IS NOT DISTINCT FROM (alvo,tentativa) THEN
            anterior := NULL;
        END IF;
    END IF;
    IF anterior IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('radar.confirmacao.' || anterior,0));
        DELETE FROM CONFIRMACAO_ARTEFATO_ATUAL WHERE artefato_id=anterior AND execucao_id=substituida;
        IF FOUND THEN
            INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
            SELECT ea.artefato_id,e.id
            FROM EXECUCAO_ARTEFATO ea JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
            WHERE ea.artefato_id=anterior AND e.status IN ('ok','sem_mudanca','documentado')
            ORDER BY e.iniciada_em DESC,e.id DESC LIMIT 1;
        END IF;
    END IF;
    IF alvo IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('radar.confirmacao.' || alvo,0));
    INSERT INTO CONFIRMACAO_ARTEFATO_ATUAL(artefato_id,execucao_id)
    SELECT alvo, e.id FROM EXECUCAO_COLETA e WHERE e.id=tentativa
      AND e.status IN ('ok','sem_mudanca','documentado')
    ON CONFLICT (artefato_id) DO UPDATE SET execucao_id=excluded.execucao_id
    WHERE (SELECT iniciada_em FROM EXECUCAO_COLETA WHERE id=excluded.execucao_id)
         >= (SELECT iniciada_em FROM EXECUCAO_COLETA WHERE id=CONFIRMACAO_ARTEFATO_ATUAL.execucao_id);
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS confirmacao_vinculo ON EXECUCAO_ARTEFATO;
CREATE TRIGGER confirmacao_vinculo AFTER INSERT OR UPDATE OR DELETE ON EXECUCAO_ARTEFATO
FOR EACH ROW EXECUTE FUNCTION confirmacao_atualizar();
DROP TRIGGER IF EXISTS confirmacao_execucao ON EXECUCAO_COLETA;
CREATE TRIGGER confirmacao_execucao AFTER UPDATE OF status,iniciada_em ON EXECUCAO_COLETA
FOR EACH ROW WHEN (NEW.status IS DISTINCT FROM OLD.status OR NEW.iniciada_em IS DISTINCT FROM OLD.iniciada_em)
EXECUTE FUNCTION confirmacao_atualizar();

DROP TRIGGER IF EXISTS confirmacao_limpar ON EXECUCAO_ARTEFATO;
CREATE TRIGGER confirmacao_limpar BEFORE TRUNCATE ON EXECUCAO_ARTEFATO
FOR EACH STATEMENT EXECUTE FUNCTION confirmacao_atualizar();
