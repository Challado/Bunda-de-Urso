-- As duas revisões são escalares nativos. A origem acompanha a transação
-- de escrita. A segunda é capturada ANTES das três projeções, no mesmo
-- commit delas. Uma edição concorrente só pode tornar o conjunto inválido.
CREATE MATERIALIZED VIEW REVISAO_IDENTIDADE AS
SELECT 1 AS id, txid_current() AS transacao, clock_timestamp() AS instante;
CREATE UNIQUE INDEX IX_REVISAO_IDENTIDADE ON REVISAO_IDENTIDADE(id);
COMMENT ON MATERIALIZED VIEW REVISAO_IDENTIDADE IS
 'Chave lógica (id). Revisão transacional das dependências de identidade.';

CREATE MATERIALIZED VIEW REVISAO_IDENTIDADE_PUBLICADA AS
SELECT * FROM REVISAO_IDENTIDADE;
CREATE UNIQUE INDEX IX_REVISAO_IDENTIDADE_PUBLICADA ON REVISAO_IDENTIDADE_PUBLICADA(id);
COMMENT ON MATERIALIZED VIEW REVISAO_IDENTIDADE_PUBLICADA IS
 'Chave lógica (id). Revisão incorporada nas projeções publicadas.';

CREATE MATERIALIZED VIEW IDENTIDADE_PONTO_PUBLICADA AS
SELECT entidade_id, canonico_id FROM IDENTIDADE_PONTO;
CREATE UNIQUE INDEX IX_IPP_ENTIDADE ON IDENTIDADE_PONTO_PUBLICADA(entidade_id);
CREATE INDEX IX_IPP_CANONICO ON IDENTIDADE_PONTO_PUBLICADA(canonico_id, entidade_id);
COMMENT ON MATERIALIZED VIEW IDENTIDADE_PONTO_PUBLICADA IS
 'Chave lógica (entidade_id). Componente publicado do ponto.';

CREATE MATERIALIZED VIEW IDENTIDADE_EQUIPAMENTO_PUBLICADA AS
SELECT entidade_id, canonico_id FROM IDENTIDADE_EQUIPAMENTO;
CREATE UNIQUE INDEX IX_IEP_ENTIDADE ON IDENTIDADE_EQUIPAMENTO_PUBLICADA(entidade_id);
CREATE INDEX IX_IEP_CANONICO ON IDENTIDADE_EQUIPAMENTO_PUBLICADA(canonico_id, entidade_id);
COMMENT ON MATERIALIZED VIEW IDENTIDADE_EQUIPAMENTO_PUBLICADA IS
 'Chave lógica (entidade_id). Componente publicado do instrumento.';

-- Inclua decisões já confirmadas que ainda não estavam na cobertura anterior.
REFRESH MATERIALIZED VIEW COBERTURA_PONTO_PUBLICADA;

-- Uma escrita invalida também durante a própria transação. A alteração do
-- escalar participa de COMMIT/ROLLBACK e não recalcula os componentes.
CREATE FUNCTION invalidar_identidade() RETURNS trigger SET search_path FROM CURRENT AS $$
BEGIN
    -- Nem um conflito ignorado nem uma remoção sem alvos afetam o mapa.
    IF TG_OP IN ('INSERT','DELETE') THEN
        IF NOT EXISTS (SELECT 1 FROM afetadas) THEN
            RETURN NULL;
        END IF;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM REVISAO_IDENTIDADE r
                   WHERE r.transacao=txid_current()
                     AND NOT EXISTS (SELECT 1 FROM REVISAO_IDENTIDADE_PUBLICADA p
                                     WHERE (p.transacao,p.instante)=(r.transacao,r.instante))) THEN
        REFRESH MATERIALIZED VIEW CONCURRENTLY REVISAO_IDENTIDADE;
    END IF;
    RETURN NULL;
END
$$ LANGUAGE plpgsql;

-- Um disparo por instrução inclusive em COPY e exclusões em massa.
DO $$
DECLARE
    origem text;
BEGIN
    FOREACH origem IN ARRAY ARRAY[
        'decisao_duplicidade', 'decisao_duplicidade_aplicacao',
        'decisao_duplicidade_ponto', 'decisao_duplicidade_equipamento',
        'vinculo_registro_ponto', 'vinculo_registro_equipamento'
    ] LOOP
        EXECUTE format('CREATE TRIGGER identidade_inserir AFTER INSERT ON %I
                        REFERENCING NEW TABLE AS afetadas
                        FOR EACH STATEMENT EXECUTE FUNCTION invalidar_identidade()', origem);
        EXECUTE format('CREATE TRIGGER identidade_excluir AFTER DELETE ON %I
                        REFERENCING OLD TABLE AS afetadas
                        FOR EACH STATEMENT EXECUTE FUNCTION invalidar_identidade()', origem);
        EXECUTE format('CREATE TRIGGER identidade_modificar AFTER UPDATE OR TRUNCATE
                        ON %I FOR EACH STATEMENT EXECUTE FUNCTION invalidar_identidade()', origem);
    END LOOP;
END $$;

-- As FKs impedem apagar um ancestral enquanto houver vínculo. A criação
-- do vínculo já invalida a revisão. Em ancestrais só a troca da referência
-- ou da natureza oficial pode mudar a preferência entre membros.
CREATE TRIGGER identidade_origem AFTER UPDATE OF artefato_id ON REGISTRO_FONTE
FOR EACH ROW WHEN (OLD.artefato_id IS DISTINCT FROM NEW.artefato_id)
EXECUTE FUNCTION invalidar_identidade();
CREATE TRIGGER identidade_origem AFTER UPDATE OF recurso_id ON ARTEFATO_COLETA
FOR EACH ROW WHEN (OLD.recurso_id IS DISTINCT FROM NEW.recurso_id)
EXECUTE FUNCTION invalidar_identidade();
CREATE TRIGGER identidade_origem AFTER UPDATE OF fonte_id ON RECURSO_FONTE
FOR EACH ROW WHEN (OLD.fonte_id IS DISTINCT FROM NEW.fonte_id)
EXECUTE FUNCTION invalidar_identidade();
CREATE TRIGGER identidade_origem AFTER UPDATE OF natureza_id ON FONTE
FOR EACH ROW WHEN (OLD.natureza_id IS DISTINCT FROM NEW.natureza_id)
EXECUTE FUNCTION invalidar_identidade();
CREATE TRIGGER identidade_origem AFTER UPDATE OF codigo ON NATUREZA_FONTE
FOR EACH ROW WHEN (OLD.codigo IS DISTINCT FROM NEW.codigo)
EXECUTE FUNCTION invalidar_identidade();
