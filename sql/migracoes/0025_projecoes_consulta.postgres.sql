-- Projeções descartáveis. As decisões, os vínculos e o território de origem
-- continuam sendo as relações que exprimem os fatos.
CREATE TABLE IF NOT EXISTS PROJECAO_CONSULTA_INVALIDA (
    nome TEXT NOT NULL CHECK (nome IN ('identidade','uf_cadastral')),
    transacao BIGINT NOT NULL,
    PRIMARY KEY (nome, transacao)
);

INSERT INTO PROJECAO_CONSULTA_INVALIDA (nome, transacao)
VALUES ('identidade',0), ('uf_cadastral',0) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS CANONICO_ENTIDADE (
    tipo TEXT NOT NULL CHECK (tipo IN ('ponto','equipamento')),
    entidade_id BIGINT NOT NULL,
    canonico_id BIGINT NOT NULL,
    PRIMARY KEY (tipo, entidade_id)
);
CREATE INDEX IF NOT EXISTS IX_CANONICO_MEMBROS ON CANONICO_ENTIDADE(tipo,canonico_id,entidade_id);

-- Alias legado pode resolver um ID sem adicioná-lo ao grupo da decisão.
CREATE TABLE IF NOT EXISTS CANONICO_ALIAS_EQUIPAMENTO (
    alias_id BIGINT PRIMARY KEY NOT NULL,
    canonico_id BIGINT NOT NULL
);
CREATE OR REPLACE VIEW MAPA_CANONICO_ENTIDADE AS
SELECT tipo, entidade_id, canonico_id FROM CANONICO_ENTIDADE c
WHERE tipo='ponto' OR NOT EXISTS (
    SELECT 1 FROM CANONICO_ALIAS_EQUIPAMENTO a WHERE a.alias_id=c.entidade_id
)
UNION ALL
SELECT 'equipamento', alias_id, canonico_id FROM CANONICO_ALIAS_EQUIPAMENTO;

CREATE TABLE IF NOT EXISTS SEPARACAO_CANONICA (
    tipo TEXT NOT NULL CHECK (tipo IN ('ponto','equipamento')),
    canonico_a BIGINT NOT NULL,
    canonico_b BIGINT NOT NULL CHECK (canonico_a<canonico_b),
    PRIMARY KEY (tipo, canonico_a, canonico_b)
);
CREATE INDEX IF NOT EXISTS IX_SEPARACAO_CANONICA_B ON SEPARACAO_CANONICA(tipo,canonico_b,canonico_a);

CREATE TABLE IF NOT EXISTS UF_CADASTRAL_PUBLICADA (
    ponto_id BIGINT PRIMARY KEY NOT NULL,
    uf_sigla CHAR(2) NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_UF_CADASTRAL_PUBLICADA ON UF_CADASTRAL_PUBLICADA(uf_sigla,ponto_id);

-- A parte da busca que tem município segue ligada ao cadastro original.
CREATE INDEX IF NOT EXISTS IX_MUNICIPIO_UF_CADASTRAL ON MUNICIPIO(uf_sigla,codigo_ibge);
CREATE INDEX IF NOT EXISTS IX_PONTO_MUNICIPIO_CADASTRAL ON PONTO_FISCALIZACAO(municipio_id,id);

-- A mesma trava da publicação de cobertura protege as três projeções.
CREATE OR REPLACE FUNCTION projecao_consulta_invalidar() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
BEGIN
    PERFORM pg_advisory_xact_lock_shared(792078962);
    -- Inserções de transações concorrentes não disputam a mesma linha.
    INSERT INTO PROJECAO_CONSULTA_INVALIDA (nome, transacao)
    SELECT nome, txid_current() FROM (VALUES ('identidade'), ('uf_cadastral')) p(nome)
    WHERE TG_ARGV[0]='ambas' OR nome=TG_ARGV[0]
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON DECISAO_DUPLICIDADE;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF id,candidato_id,decisao,observacoes,revertida_em
OR DELETE OR TRUNCATE ON DECISAO_DUPLICIDADE
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('identidade');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON CANDIDATO_DUPLICIDADE;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF id,registro_a_id,registro_b_id,estado,evidencias_resumo
OR DELETE OR TRUNCATE ON CANDIDATO_DUPLICIDADE
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('identidade');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON VINCULO_REGISTRO_PONTO;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF registro_id,ponto_id,decisao_id
OR DELETE OR TRUNCATE ON VINCULO_REGISTRO_PONTO
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('ambas');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON VINCULO_REGISTRO_EQUIPAMENTO;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF registro_id,equipamento_id,decisao_id
OR DELETE OR TRUNCATE ON VINCULO_REGISTRO_EQUIPAMENTO
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('identidade');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON EQUIPAMENTO_ALIAS;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF alias_id,equipamento_id
OR DELETE OR TRUNCATE ON EQUIPAMENTO_ALIAS
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('identidade');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON FONTE;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF id,natureza_id
OR DELETE OR TRUNCATE ON FONTE
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('identidade');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON NATUREZA_FONTE;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF id,codigo
OR DELETE OR TRUNCATE ON NATUREZA_FONTE
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('identidade');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON RECURSO_FONTE;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF id,fonte_id,uf_publicacao_sigla
OR DELETE OR TRUNCATE ON RECURSO_FONTE
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('ambas');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON ARTEFATO_COLETA;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF id,recurso_id
OR DELETE OR TRUNCATE ON ARTEFATO_COLETA
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('ambas');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON REGISTRO_FONTE;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF id,artefato_id,hash_registro
OR DELETE OR TRUNCATE ON REGISTRO_FONTE
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('ambas');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON PAYLOAD_FONTE;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF hash_registro,uf_publicada_sigla
OR DELETE OR TRUNCATE ON PAYLOAD_FONTE
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('uf_cadastral');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON PONTO_FISCALIZACAO;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF id,municipio_id
OR DELETE OR TRUNCATE ON PONTO_FISCALIZACAO
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('uf_cadastral');
DROP TRIGGER IF EXISTS projecao_consulta_invalidar ON MUNICIPIO;
CREATE TRIGGER projecao_consulta_invalidar BEFORE INSERT OR UPDATE OF codigo_ibge
OR DELETE OR TRUNCATE ON MUNICIPIO
FOR EACH STATEMENT EXECUTE FUNCTION projecao_consulta_invalidar('uf_cadastral');
