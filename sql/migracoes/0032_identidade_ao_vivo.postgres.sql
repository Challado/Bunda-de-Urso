-- Desfaça apenas os gatilhos instalados pela 0031 no esquema da instalação.
-- RESTRICT impede a remoção acidental de dependências externas.
DO $$
DECLARE
    origem text;
BEGIN
    FOREACH origem IN ARRAY ARRAY[
        'decisao_duplicidade', 'decisao_duplicidade_aplicacao',
        'decisao_duplicidade_ponto', 'decisao_duplicidade_equipamento',
        'vinculo_registro_ponto', 'vinculo_registro_equipamento'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS identidade_inserir ON %I', origem);
        EXECUTE format('DROP TRIGGER IF EXISTS identidade_excluir ON %I', origem);
        EXECUTE format('DROP TRIGGER IF EXISTS identidade_modificar ON %I', origem);
    END LOOP;
    FOREACH origem IN ARRAY ARRAY[
        'registro_fonte', 'artefato_coleta', 'recurso_fonte', 'fonte', 'natureza_fonte'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS identidade_origem ON %I', origem);
    END LOOP;
END $$;

DROP FUNCTION IF EXISTS invalidar_identidade() RESTRICT;
DROP MATERIALIZED VIEW IF EXISTS IDENTIDADE_PONTO_PUBLICADA RESTRICT;
DROP MATERIALIZED VIEW IF EXISTS IDENTIDADE_EQUIPAMENTO_PUBLICADA RESTRICT;
DROP MATERIALIZED VIEW IF EXISTS REVISAO_IDENTIDADE_PUBLICADA RESTRICT;
DROP MATERIALIZED VIEW IF EXISTS REVISAO_IDENTIDADE RESTRICT;
