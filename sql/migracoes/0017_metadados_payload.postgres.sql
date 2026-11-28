ALTER TABLE PAYLOAD_FONTE ADD COLUMN IF NOT EXISTS uf_publicada_sigla CHAR(2) REFERENCES UF(sigla) ON DELETE RESTRICT;

ALTER TABLE PAYLOAD_FONTE ADD COLUMN IF NOT EXISTS serie_cadastral TEXT;

CREATE FUNCTION pg_temp.radar_metadados_payload(texto TEXT) RETURNS TABLE (sigla CHAR(2), serie TEXT)
LANGUAGE plpgsql STABLE AS $$
DECLARE
    documento JSON;
    numero_serie JSON;
BEGIN
    documento := texto::json;
    IF json_typeof(documento) <> 'object' THEN
        RETURN;
    END IF;
    SELECT u.sigla INTO sigla
    FROM json_each(documento) WITH ORDINALITY AS j(chave, valor, ordem)
    JOIN UF u ON u.sigla = upper(btrim(j.valor #>> '{}', E' \t\n\r\v\f'))
    WHERE json_typeof(j.valor) = 'string'
      AND lower(btrim(j.chave, E' \t\n\r\v\f')) IN ('uf', 'sigla uf', 'siglauf', 'estado uf', 'uf_sigla')
    ORDER BY CASE lower(btrim(j.chave, E' \t\n\r\v\f'))
        WHEN 'uf' THEN 1 WHEN 'sigla uf' THEN 2 WHEN 'siglauf' THEN 3
        WHEN 'estado uf' THEN 4 ELSE 5 END, j.ordem DESC
    LIMIT 1;
    numero_serie := documento->'NumeroSerie';
    IF numero_serie IS NULL OR json_typeof(numero_serie) NOT IN ('string', 'number')
       OR (json_typeof(numero_serie) = 'string' AND numero_serie #>> '{}' = '')
       OR (json_typeof(numero_serie) = 'number' AND (numero_serie #>> '{}')::numeric = 0) THEN
        numero_serie := documento->'EQUIPAMENTO';
    END IF;
    IF json_typeof(numero_serie) IN ('string', 'number') THEN
        serie := nullif(upper(btrim(numero_serie #>> '{}', E' \t\n\r\v\f')), '');
    END IF;
    RETURN NEXT;
EXCEPTION WHEN data_exception THEN
    RETURN;
END;
$$;

WITH extraidos AS MATERIALIZED (
    SELECT p.hash_registro, d.sigla, d.serie
    FROM PAYLOAD_FONTE p CROSS JOIN LATERAL pg_temp.radar_metadados_payload(p.payload_original) d
    WHERE p.uf_publicada_sigla IS NULL OR p.serie_cadastral IS NULL
)
UPDATE PAYLOAD_FONTE p
SET uf_publicada_sigla = coalesce(p.uf_publicada_sigla, e.sigla),
    serie_cadastral = coalesce(p.serie_cadastral, e.serie)
FROM extraidos e
WHERE p.hash_registro=e.hash_registro
  AND ((p.uf_publicada_sigla IS NULL AND e.sigla IS NOT NULL)
       OR (p.serie_cadastral IS NULL AND e.serie IS NOT NULL));

DROP FUNCTION pg_temp.radar_metadados_payload(TEXT);
