-- As relações abaixo registram o conteúdo da decisão. A leitura usa SQL ao vivo.
DROP TRIGGER IF EXISTS projecao_decisao_duplicidade_insert;
DROP TRIGGER IF EXISTS projecao_decisao_duplicidade_update;
DROP TRIGGER IF EXISTS projecao_decisao_duplicidade_delete;
DROP TRIGGER IF EXISTS projecao_candidato_duplicidade_insert;
DROP TRIGGER IF EXISTS projecao_candidato_duplicidade_update;
DROP TRIGGER IF EXISTS projecao_candidato_duplicidade_delete;
DROP TRIGGER IF EXISTS projecao_vinculo_registro_ponto_insert;
DROP TRIGGER IF EXISTS projecao_vinculo_registro_ponto_update;
DROP TRIGGER IF EXISTS projecao_vinculo_registro_ponto_delete;
DROP TRIGGER IF EXISTS projecao_vinculo_registro_equipamento_insert;
DROP TRIGGER IF EXISTS projecao_vinculo_registro_equipamento_update;
DROP TRIGGER IF EXISTS projecao_vinculo_registro_equipamento_delete;
DROP TRIGGER IF EXISTS projecao_equipamento_alias_insert;
DROP TRIGGER IF EXISTS projecao_equipamento_alias_update;
DROP TRIGGER IF EXISTS projecao_equipamento_alias_delete;
DROP TRIGGER IF EXISTS projecao_fonte_insert;
DROP TRIGGER IF EXISTS projecao_fonte_update;
DROP TRIGGER IF EXISTS projecao_fonte_delete;
DROP TRIGGER IF EXISTS projecao_natureza_fonte_insert;
DROP TRIGGER IF EXISTS projecao_natureza_fonte_update;
DROP TRIGGER IF EXISTS projecao_natureza_fonte_delete;
DROP TRIGGER IF EXISTS projecao_recurso_fonte_insert;
DROP TRIGGER IF EXISTS projecao_recurso_fonte_update;
DROP TRIGGER IF EXISTS projecao_recurso_fonte_delete;
DROP TRIGGER IF EXISTS projecao_artefato_coleta_insert;
DROP TRIGGER IF EXISTS projecao_artefato_coleta_update;
DROP TRIGGER IF EXISTS projecao_artefato_coleta_delete;
DROP TRIGGER IF EXISTS projecao_registro_fonte_insert;
DROP TRIGGER IF EXISTS projecao_registro_fonte_update;
DROP TRIGGER IF EXISTS projecao_registro_fonte_delete;
DROP TRIGGER IF EXISTS projecao_payload_fonte_insert;
DROP TRIGGER IF EXISTS projecao_payload_fonte_update;
DROP TRIGGER IF EXISTS projecao_payload_fonte_delete;
DROP TRIGGER IF EXISTS projecao_ponto_fiscalizacao_insert;
DROP TRIGGER IF EXISTS projecao_ponto_fiscalizacao_update;
DROP TRIGGER IF EXISTS projecao_ponto_fiscalizacao_delete;
DROP TRIGGER IF EXISTS projecao_municipio_insert;
DROP TRIGGER IF EXISTS projecao_municipio_update;
DROP TRIGGER IF EXISTS projecao_municipio_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_ponto_fiscalizacao_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_ponto_fiscalizacao_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_ponto_fiscalizacao_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_vinculo_registro_ponto_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_vinculo_registro_ponto_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_vinculo_registro_ponto_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_instalacao_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_instalacao_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_instalacao_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_equipamento_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_equipamento_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_equipamento_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_tipo_radar_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_tipo_radar_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_tipo_radar_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_decisao_duplicidade_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_decisao_duplicidade_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_decisao_duplicidade_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_candidato_duplicidade_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_candidato_duplicidade_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_candidato_duplicidade_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_correspondencia_ponto_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_correspondencia_ponto_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_correspondencia_ponto_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_registro_fonte_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_registro_fonte_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_registro_fonte_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_payload_fonte_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_payload_fonte_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_payload_fonte_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_artefato_coleta_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_artefato_coleta_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_artefato_coleta_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_recurso_fonte_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_recurso_fonte_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_recurso_fonte_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_fonte_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_fonte_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_fonte_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_natureza_fonte_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_natureza_fonte_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_natureza_fonte_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_organizacao_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_organizacao_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_organizacao_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_ponto_organizacao_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_ponto_organizacao_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_ponto_organizacao_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_papel_organizacao_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_papel_organizacao_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_papel_organizacao_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_municipio_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_municipio_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_municipio_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_posicao_geografica_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_posicao_geografica_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_posicao_geografica_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_qualidade_posicao_insert;
DROP TRIGGER IF EXISTS cobertura_invalidar_qualidade_posicao_update;
DROP TRIGGER IF EXISTS cobertura_invalidar_qualidade_posicao_delete;
DROP TRIGGER IF EXISTS cobertura_invalidar_snapshot_delete;
DROP TRIGGER IF EXISTS confirmacao_inserir;
DROP TRIGGER IF EXISTS confirmacao_excluir;
DROP TRIGGER IF EXISTS confirmacao_mover;
DROP TRIGGER IF EXISTS confirmacao_alterar;

DROP VIEW IF EXISTS MAPA_CANONICO_ENTIDADE;
DROP VIEW IF EXISTS ULTIMA_CONFIRMACAO_ARTEFATO;
DROP TABLE IF EXISTS CANONICO_ENTIDADE;
DROP TABLE IF EXISTS CANONICO_ALIAS_EQUIPAMENTO;
DROP TABLE IF EXISTS SEPARACAO_CANONICA;
DROP TABLE IF EXISTS PROJECAO_CONSULTA_INVALIDA;
DROP TABLE IF EXISTS UF_CADASTRAL_PUBLICADA;
DROP TABLE IF EXISTS COBERTURA_RESUMO;
DROP TABLE IF EXISTS COBERTURA_PONTO_RESUMO;
DROP TABLE IF EXISTS CONFIRMACAO_ARTEFATO_ATUAL;

CREATE TABLE IF NOT EXISTS DECISAO_DUPLICIDADE_PONTO (
    decisao_id INTEGER NOT NULL REFERENCES DECISAO_DUPLICIDADE(id) ON DELETE RESTRICT,
    registro_id INTEGER NOT NULL REFERENCES REGISTRO_FONTE(id) ON DELETE RESTRICT,
    ponto_id INTEGER NOT NULL REFERENCES PONTO_FISCALIZACAO(id) ON DELETE RESTRICT,
    PRIMARY KEY (decisao_id, registro_id, ponto_id)
);
CREATE TABLE IF NOT EXISTS DECISAO_DUPLICIDADE_EQUIPAMENTO (
    decisao_id INTEGER NOT NULL REFERENCES DECISAO_DUPLICIDADE(id) ON DELETE RESTRICT,
    registro_id INTEGER NOT NULL REFERENCES REGISTRO_FONTE(id) ON DELETE RESTRICT,
    equipamento_id INTEGER NOT NULL REFERENCES EQUIPAMENTO(id) ON DELETE RESTRICT,
    PRIMARY KEY (decisao_id, registro_id, equipamento_id)
);
CREATE TABLE IF NOT EXISTS DECISAO_DUPLICIDADE_APLICACAO (
    decisao_id INTEGER PRIMARY KEY NOT NULL REFERENCES DECISAO_DUPLICIDADE(id) ON DELETE RESTRICT,
    aplicada_em TEXT NOT NULL,
    aplicada_por TEXT
);

CREATE INDEX IF NOT EXISTS IX_EXECUCAO_ARTEFATO ON EXECUCAO_ARTEFATO(artefato_id, execucao_id);
CREATE VIEW IF NOT EXISTS ULTIMA_CONFIRMACAO_ARTEFATO AS
SELECT a.id AS artefato_id,
       (SELECT MAX(e.iniciada_em) FROM EXECUCAO_ARTEFATO ea
        JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
        WHERE ea.artefato_id=a.id AND e.status IN ('ok','sem_mudanca','documentado')) AS iniciada_em
FROM ARTEFATO_COLETA a;

CREATE VIEW IF NOT EXISTS REGISTRO_FONTE_OFICIAL AS
SELECT r.id AS registro_id FROM REGISTRO_FONTE r
JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
JOIN FONTE f ON f.id=rf.fonte_id
JOIN NATUREZA_FONTE n ON n.id=f.natureza_id AND n.codigo='oficial';

CREATE INDEX IF NOT EXISTS IX_DECISAO_IDENTIDADE_PONTO
    ON DECISAO_DUPLICIDADE_PONTO(ponto_id,decisao_id);
CREATE VIEW IF NOT EXISTS IDENTIDADE_PONTO AS
WITH RECURSIVE membros_decididos AS MATERIALIZED (
        SELECT DISTINCT p.decisao_id, p.ponto_id AS id,
               MIN(p.ponto_id) OVER (PARTITION BY p.decisao_id) AS primeiro_id
        FROM DECISAO_DUPLICIDADE_PONTO p
        JOIN DECISAO_DUPLICIDADE_VIGENTE d ON d.id=p.decisao_id AND d.decisao='unificar'
        JOIN DECISAO_DUPLICIDADE_APLICACAO ap ON ap.decisao_id=d.id
    ),
    arestas_identidade AS MATERIALIZED (
        SELECT primeiro_id AS origem, id AS destino FROM membros_decididos WHERE id<>primeiro_id
        UNION ALL
        SELECT id, primeiro_id FROM membros_decididos WHERE id<>primeiro_id
    ),
    sementes_identidade AS MATERIALIZED (SELECT DISTINCT id FROM membros_decididos),
    alcance(semente, entidade_id) AS (
        SELECT id, id FROM sementes_identidade
        UNION
        SELECT r.semente, a.destino
        FROM alcance r
        JOIN arestas_identidade a ON a.origem=r.entidade_id
    ),
    membros_identidade AS MATERIALIZED (
        SELECT DISTINCT entidade_id FROM alcance
    ),
    preferencias AS MATERIALIZED (
        SELECT m.entidade_id, CASE WHEN EXISTS (
        SELECT 1 FROM VINCULO_REGISTRO_PONTO v JOIN REGISTRO_FONTE_OFICIAL o ON o.registro_id=v.registro_id
        WHERE v.ponto_id=m.entidade_id AND v.decisao_id IS NULL
    ) THEN 1 ELSE 0 END AS oficial
        FROM membros_identidade m
    ),
    grupos_identidade AS (
        SELECT a.semente AS entidade_id, COALESCE(
                   MIN(CASE WHEN p.oficial=1 THEN a.entidade_id END), MIN(a.entidade_id)
               ) AS canonico_id
        FROM alcance a JOIN preferencias p ON p.entidade_id=a.entidade_id
        GROUP BY a.semente
    )
SELECT entidade_id, canonico_id FROM grupos_identidade;
CREATE VIEW IF NOT EXISTS SEPARACAO_PONTO AS
SELECT a.ponto_id AS entidade_a, b.ponto_id AS entidade_b
FROM DECISAO_DUPLICIDADE_VIGENTE d
JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
JOIN DECISAO_DUPLICIDADE_PONTO a ON a.decisao_id=d.id AND a.registro_id=c.registro_a_id
JOIN DECISAO_DUPLICIDADE_PONTO b ON b.decisao_id=d.id AND b.registro_id=c.registro_b_id
WHERE d.decisao='manter_separados';

CREATE INDEX IF NOT EXISTS IX_DECISAO_IDENTIDADE_EQUIPAMENTO
    ON DECISAO_DUPLICIDADE_EQUIPAMENTO(equipamento_id,decisao_id);
CREATE VIEW IF NOT EXISTS IDENTIDADE_EQUIPAMENTO AS
WITH RECURSIVE membros_decididos AS MATERIALIZED (
        SELECT DISTINCT p.decisao_id, p.equipamento_id AS id,
               MIN(p.equipamento_id) OVER (PARTITION BY p.decisao_id) AS primeiro_id
        FROM DECISAO_DUPLICIDADE_EQUIPAMENTO p
        JOIN DECISAO_DUPLICIDADE_VIGENTE d ON d.id=p.decisao_id AND d.decisao='unificar'
        JOIN DECISAO_DUPLICIDADE_APLICACAO ap ON ap.decisao_id=d.id
    ),
    arestas_identidade AS MATERIALIZED (
        SELECT primeiro_id AS origem, id AS destino FROM membros_decididos WHERE id<>primeiro_id
        UNION ALL
        SELECT id, primeiro_id FROM membros_decididos WHERE id<>primeiro_id
    ),
    sementes_identidade AS MATERIALIZED (SELECT DISTINCT id FROM membros_decididos),
    alcance(semente, entidade_id) AS (
        SELECT id, id FROM sementes_identidade
        UNION
        SELECT r.semente, a.destino
        FROM alcance r
        JOIN arestas_identidade a ON a.origem=r.entidade_id
    ),
    membros_identidade AS MATERIALIZED (
        SELECT DISTINCT entidade_id FROM alcance
    ),
    preferencias AS MATERIALIZED (
        SELECT m.entidade_id, CASE WHEN EXISTS (
        SELECT 1 FROM VINCULO_REGISTRO_EQUIPAMENTO v JOIN REGISTRO_FONTE_OFICIAL o ON o.registro_id=v.registro_id
        WHERE v.equipamento_id=m.entidade_id AND v.decisao_id IS NULL
    ) THEN 1 ELSE 0 END AS oficial
        FROM membros_identidade m
    ),
    grupos_identidade AS (
        SELECT a.semente AS entidade_id, COALESCE(
                   MIN(CASE WHEN p.oficial=1 THEN a.entidade_id END), MIN(a.entidade_id)
               ) AS canonico_id
        FROM alcance a JOIN preferencias p ON p.entidade_id=a.entidade_id
        GROUP BY a.semente
    )
SELECT entidade_id, canonico_id FROM grupos_identidade;
CREATE VIEW IF NOT EXISTS SEPARACAO_EQUIPAMENTO AS
SELECT a.equipamento_id AS entidade_a, b.equipamento_id AS entidade_b
FROM DECISAO_DUPLICIDADE_VIGENTE d
JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
JOIN DECISAO_DUPLICIDADE_EQUIPAMENTO a ON a.decisao_id=d.id AND a.registro_id=c.registro_a_id
JOIN DECISAO_DUPLICIDADE_EQUIPAMENTO b ON b.decisao_id=d.id AND b.registro_id=c.registro_b_id
WHERE d.decisao='manter_separados';

CREATE VIEW IF NOT EXISTS IDENTIDADE_EQUIPAMENTO_PUBLICA AS
SELECT entidade_id, canonico_id FROM IDENTIDADE_EQUIPAMENTO i
WHERE NOT EXISTS (SELECT 1 FROM EQUIPAMENTO_ALIAS a WHERE a.alias_id=i.entidade_id)
UNION ALL
SELECT a.alias_id, COALESCE(i.canonico_id,a.equipamento_id)
FROM EQUIPAMENTO_ALIAS a LEFT JOIN IDENTIDADE_EQUIPAMENTO i ON i.entidade_id=a.equipamento_id;
CREATE VIEW IF NOT EXISTS COBERTURA_PONTO_ATUAL AS
WITH aliases(ponto_id, canonico_id) AS MATERIALIZED (SELECT entidade_id, canonico_id FROM IDENTIDADE_PONTO WHERE entidade_id<>canonico_id),
visiveis AS MATERIALIZED (
    SELECT p.id, m.codigo_ibge AS municipio_id
    FROM PONTO_FISCALIZACAO p
    LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id
    WHERE p.removido_em IS NULL AND (p.verificacao_status IS NULL OR p.verificacao_status <> 'desabilitado') AND
p.id NOT IN (
    SELECT cp.ponto_oficial_id FROM CORRESPONDENCIA_PONTO cp
    JOIN PONTO_FISCALIZACAO c ON c.id=cp.ponto_colaborativo_id
    WHERE cp.status='colaborativo_vence' AND cp.resolvido_em IS NOT NULL
      AND c.verificacao_status='verificado' AND c.removido_em IS NULL
)

),
municipios_alias AS (
    SELECT a.canonico_id, v.municipio_id,
           ROW_NUMBER() OVER (PARTITION BY a.canonico_id ORDER BY v.id) AS ordem
    FROM aliases a JOIN visiveis v ON v.id=a.ponto_id
    WHERE v.municipio_id IS NOT NULL
),
raizes AS MATERIALIZED (
    SELECT v.id, COALESCE(v.municipio_id, ma.municipio_id) AS municipio_id
    FROM visiveis v
    LEFT JOIN municipios_alias ma ON ma.canonico_id=v.id AND ma.ordem=1
    WHERE NOT EXISTS (SELECT 1 FROM aliases a WHERE a.ponto_id=v.id)
),
membros AS MATERIALIZED (
    SELECT id AS ponto_id, id AS canonico_id FROM raizes
    UNION ALL
    SELECT a.ponto_id, a.canonico_id FROM aliases a JOIN raizes z ON z.id=a.canonico_id
),
ufs_publicadas AS (
    SELECT mb.canonico_id,
           MAX(CASE WHEN pf.uf_publicada_sigla IS NOT NULL THEN r.id END) AS registro_uf,
           MAX(CASE WHEN rf.uf_publicacao_sigla IS NOT NULL THEN r.id END) AS registro_abrangencia
    FROM raizes z JOIN membros mb ON mb.canonico_id=z.id
    JOIN VINCULO_REGISTRO_PONTO vp ON vp.ponto_id=mb.ponto_id AND vp.decisao_id IS NULL
    JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
    JOIN PAYLOAD_FONTE pf ON pf.hash_registro=r.hash_registro
    JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
    JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
    WHERE z.municipio_id IS NULL
    GROUP BY mb.canonico_id
),
territorio AS (
    SELECT z.id, z.municipio_id, m.nome AS municipio,
           COALESCE(m.uf_sigla, pf.uf_publicada_sigla, rf.uf_publicacao_sigla) AS uf
    FROM raizes z
    LEFT JOIN MUNICIPIO m ON m.codigo_ibge=z.municipio_id
    LEFT JOIN ufs_publicadas u ON u.canonico_id=z.id
    LEFT JOIN REGISTRO_FONTE r ON r.id=u.registro_uf
    LEFT JOIN PAYLOAD_FONTE pf ON pf.hash_registro=r.hash_registro
    LEFT JOIN REGISTRO_FONTE ra ON ra.id=u.registro_abrangencia
    LEFT JOIN ARTEFATO_COLETA a ON a.id=ra.artefato_id
    LEFT JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
),
alvos AS MATERIALIZED (
    SELECT t.*
    FROM territorio t
),
membros_alvo AS MATERIALIZED (
    SELECT mb.* FROM membros mb JOIN alvos t ON t.id=mb.canonico_id
),
somente_portateis AS (
    SELECT mb.canonico_id FROM membros_alvo mb
    JOIN visiveis v ON v.id=mb.ponto_id
    JOIN INSTALACAO i ON i.ponto_id=mb.ponto_id
    JOIN EQUIPAMENTO e ON e.id=i.equipamento_id
    JOIN TIPO_RADAR tr ON tr.id=e.tipo_radar_id
    GROUP BY mb.canonico_id
    HAVING MIN(CASE WHEN tr.codigo='portatil' THEN 1 ELSE 0 END)=1
),
cobertos AS MATERIALIZED (
    SELECT alvos.* FROM alvos
    LEFT JOIN somente_portateis sp ON sp.canonico_id=alvos.id
    WHERE sp.canonico_id IS NULL
),

fontes AS MATERIALIZED (
    SELECT DISTINCT mb.canonico_id AS ponto_id, rf.fonte_id
    FROM membros_alvo mb JOIN cobertos t ON t.id=mb.canonico_id
    JOIN VINCULO_REGISTRO_PONTO vp ON vp.ponto_id=mb.ponto_id AND vp.decisao_id IS NULL
    JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
    JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
    JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
),
fiscais AS MATERIALIZED (
    SELECT DISTINCT mb.canonico_id AS ponto_id, o.nome, f.esfera
    FROM membros_alvo mb JOIN cobertos t ON t.id=mb.canonico_id
    JOIN PONTO_ORGANIZACAO po ON po.ponto_id=mb.ponto_id
    JOIN ORGANIZACAO o ON o.id=po.organizacao_id
    JOIN PAPEL_ORGANIZACAO papel ON papel.id=po.papel_id
    LEFT JOIN FONTE f ON f.organizacao_id=o.id AND UPPER(f.nome) NOT LIKE 'INMETRO%'
                     AND o.nome<>'Instituto Nacional de Metrologia, Qualidade e Tecnologia'
    LEFT JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
    WHERE papel.codigo='fiscalizador'
      AND (po.inicio_em IS NULL OR po.inicio_em<=strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))
      AND (po.fim_em IS NULL OR po.fim_em>strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))
      AND (f.id IS NULL OR n.codigo='oficial')
),
evidencias AS MATERIALIZED (
    SELECT ponto_id, nome, esfera, 1 AS fiscal FROM fiscais
    UNION ALL
    SELECT fs.ponto_id, COALESCE(NULLIF(o.nome,''), f.nome), f.esfera, 0
    FROM fontes fs
    JOIN FONTE f ON f.id=fs.fonte_id
    JOIN NATUREZA_FONTE n ON n.id=f.natureza_id AND n.codigo='oficial'
    LEFT JOIN ORGANIZACAO o ON o.id=f.organizacao_id
    WHERE UPPER(f.nome) NOT LIKE 'INMETRO%' AND (o.nome IS NULL OR o.nome<>'Instituto Nacional de Metrologia, Qualidade e Tecnologia')
      AND NOT EXISTS (SELECT 1 FROM fiscais x WHERE x.ponto_id=fs.ponto_id)
),
esferas AS (
    SELECT ponto_id, nome, fiscal,
           CASE WHEN esfera='distrital' THEN 'estadual'
                WHEN esfera IN ('federal','estadual','municipal') THEN esfera END AS esfera
    FROM evidencias
)
,
jurisdicao AS (
    SELECT ponto_id, COUNT(DISTINCT esfera) AS n, MIN(esfera) AS esfera, MAX(fiscal) AS fiscal
    FROM esferas GROUP BY ponto_id
),
pontos AS MATERIALIZED (
    SELECT t.*, pos.latitude, pos.longitude, qp.codigo AS qualidade_posicao,
           CASE WHEN j.n=1 THEN j.esfera ELSE 'nao_classificado' END AS esfera,
           CASE WHEN j.n>1 THEN 'conflitante'
                WHEN j.n=1 AND j.fiscal=1 THEN 'orgao_fiscalizador'
                WHEN j.n=1 THEN 'fonte_oficial' ELSE 'sem_comprovacao' END AS classificacao
    FROM cobertos t
    JOIN PONTO_FISCALIZACAO p ON p.id=t.id
    LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id
    LEFT JOIN QUALIDADE_POSICAO qp ON qp.id=pos.qualidade_posicao_id
    LEFT JOIN jurisdicao j ON j.ponto_id=t.id
)
SELECT * FROM pontos;
