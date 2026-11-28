-- +COLUNA PAYLOAD_FONTE uf_publicada_sigla CHAR(2) REFERENCES UF(sigla) ON DELETE RESTRICT
-- +COLUNA PAYLOAD_FONTE serie_cadastral TEXT

WITH documentos AS (
    SELECT hash_registro, CASE WHEN json_valid(payload_original) THEN payload_original ELSE '{}' END AS json
    FROM PAYLOAD_FONTE
    WHERE uf_publicada_sigla IS NULL OR serie_cadastral IS NULL
), extraidos AS MATERIALIZED (
    SELECT p.hash_registro, (
        SELECT u.sigla
        FROM json_each(p.json) j
        JOIN UF u ON u.sigla = upper(trim(j.value, char(9,10,11,12,13,32)))
        WHERE typeof(j.key) = 'text' AND j.type = 'text'
          AND lower(trim(j.key, char(9,10,11,12,13,32))) IN ('uf', 'sigla uf', 'siglauf', 'estado uf', 'uf_sigla')
        ORDER BY CASE lower(trim(j.key, char(9,10,11,12,13,32)))
            WHEN 'uf' THEN 1 WHEN 'sigla uf' THEN 2 WHEN 'siglauf' THEN 3
            WHEN 'estado uf' THEN 4 ELSE 5 END, j.id DESC
        LIMIT 1
    ) AS sigla, nullif(upper(trim(CASE
        WHEN json_type(p.json, '$.NumeroSerie') IN ('text', 'integer', 'real')
             AND json_extract(p.json, '$.NumeroSerie') NOT IN ('', 0)
        THEN json_extract(p.json, '$.NumeroSerie')
        WHEN json_type(p.json, '$.EQUIPAMENTO') IN ('text', 'integer', 'real')
        THEN json_extract(p.json, '$.EQUIPAMENTO')
    END, char(9,10,11,12,13,32))), '') AS serie
    FROM documentos p
)
UPDATE PAYLOAD_FONTE AS p
SET uf_publicada_sigla = coalesce(p.uf_publicada_sigla, e.sigla),
    serie_cadastral = coalesce(p.serie_cadastral, e.serie)
FROM extraidos e
WHERE p.hash_registro=e.hash_registro
  AND ((p.uf_publicada_sigla IS NULL AND e.sigla IS NOT NULL)
       OR (p.serie_cadastral IS NULL AND e.serie IS NOT NULL));
