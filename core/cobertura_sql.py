"""Consultas relacionais de território e cobertura."""

# Mesma precedência de _UF_PUBLICADA_PONTO: UF declarada no documento vem
# antes da abrangência do recurso. Entre registros equivalentes vence o menor ID.
_REGISTROS_TERRITORIAIS = """
WITH registros_territoriais AS MATERIALIZED (
    SELECT r.id, pf.uf_publicada_sigla, rf.uf_publicacao_sigla
    FROM REGISTRO_FONTE r
    JOIN PAYLOAD_FONTE pf ON pf.hash_registro=r.hash_registro
    JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
    JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
    WHERE pf.uf_publicada_sigla IS NOT NULL OR rf.uf_publicacao_sigla IS NOT NULL
)
"""
_PRIORIDADE_UF = "CASE WHEN r.uf_publicada_sigla IS NOT NULL THEN 0 ELSE 1 END, r.id"
_FONTE_UF_PUBLICADA = """
FROM PONTO_FISCALIZACAO p
{recorte}
JOIN VINCULO_REGISTRO_PONTO vp ON vp.ponto_id=p.id AND vp.decisao_id IS NULL
JOIN registros_territoriais r ON r.id=vp.registro_id
WHERE p.municipio_id IS NULL
"""


def uf_sem_municipio(*, postgres, recorte=""):
    """Uma UF por ponto, preservando a precedência da publicação."""
    campos = "vp.ponto_id, COALESCE(r.uf_publicada_sigla,r.uf_publicacao_sigla) AS uf"
    fonte = _FONTE_UF_PUBLICADA.format(recorte=recorte)
    if postgres:
        return f"""{_REGISTROS_TERRITORIAIS}
            SELECT DISTINCT ON (vp.ponto_id) {campos} {fonte}
            ORDER BY vp.ponto_id, {_PRIORIDADE_UF}"""
    return f"""{_REGISTROS_TERRITORIAIS}
        SELECT ponto_id, uf FROM (
            SELECT {campos}, ROW_NUMBER() OVER (
                PARTITION BY vp.ponto_id ORDER BY {_PRIORIDADE_UF}
            ) AS ordem {fonte}
        ) classificados WHERE ordem=1"""


ALIASES = "SELECT entidade_id, canonico_id FROM IDENTIDADE_PONTO WHERE entidade_id<>canonico_id"

# Restrinja os membros pela raiz no momento de cada JOIN. Repetir a origem
# recursiva em raizes, membros, alvos e cobertos multiplica o trabalho do
# planejador SQLite mesmo quando o estado não tem nenhum ponto.
BASE = """
WITH aliases(ponto_id, canonico_id) AS MATERIALIZED ({aliases}),
visiveis AS MATERIALIZED (
    SELECT p.id, m.codigo_ibge AS municipio_id
    FROM PONTO_FISCALIZACAO p
    LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id
    {visibilidade}
),
municipios_grupo AS (
    SELECT v.id, v.municipio_id, 0 AS prioridade FROM visiveis v
    WHERE v.id NOT IN (SELECT ponto_id FROM aliases)
    UNION ALL
    SELECT a.canonico_id, v.municipio_id, v.id FROM aliases a
    JOIN visiveis v ON v.id=a.ponto_id
    JOIN visiveis c ON c.id=a.canonico_id
    WHERE v.municipio_id IS NOT NULL AND c.municipio_id IS NULL
),
raizes AS MATERIALIZED (
    SELECT id, municipio_id FROM (
        SELECT id, municipio_id, ROW_NUMBER() OVER (
            PARTITION BY id ORDER BY municipio_id IS NULL, prioridade
        ) AS ordem FROM municipios_grupo
    ) classificados WHERE ordem=1
),
membros AS MATERIALIZED (
    SELECT id AS ponto_id, id AS canonico_id FROM visiveis
    UNION ALL
    SELECT a.ponto_id, a.canonico_id FROM aliases a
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
    SELECT z.id, z.municipio_id, m.nome AS municipio, m.uf_sigla AS uf
    FROM raizes z JOIN MUNICIPIO m ON m.codigo_ibge=z.municipio_id
    UNION ALL
    SELECT z.id, z.municipio_id, NULL,
           COALESCE(pf.uf_publicada_sigla, rf.uf_publicacao_sigla)
    FROM raizes z
    LEFT JOIN ufs_publicadas u ON u.canonico_id=z.id
    LEFT JOIN REGISTRO_FONTE r ON r.id=u.registro_uf
    LEFT JOIN PAYLOAD_FONTE pf ON pf.hash_registro=r.hash_registro
    LEFT JOIN REGISTRO_FONTE ra ON ra.id=u.registro_abrangencia
    LEFT JOIN ARTEFATO_COLETA a ON a.id=ra.artefato_id
    LEFT JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
    WHERE z.municipio_id IS NULL
),
alvos AS MATERIALIZED (
    SELECT t.*
    FROM territorio t {filtro_uf}
),
somente_portateis AS (
    SELECT mb.canonico_id FROM membros mb
    JOIN visiveis v ON v.id=mb.ponto_id
    JOIN INSTALACAO i ON i.ponto_id=mb.ponto_id
    JOIN EQUIPAMENTO e ON e.id=i.equipamento_id
    JOIN TIPO_RADAR tr ON tr.id=e.tipo_radar_id
    GROUP BY mb.canonico_id
    HAVING MIN(CASE WHEN tr.codigo='portatil' THEN 1 ELSE 0 END)=1
),
cobertos AS MATERIALIZED (
    SELECT alvos.* FROM alvos
    WHERE alvos.id NOT IN (SELECT canonico_id FROM somente_portateis)
),
membros_alvo AS MATERIALIZED (
    SELECT mb.* FROM membros mb JOIN cobertos t ON t.id=mb.canonico_id
),
{fontes},
jurisdicao AS (
    SELECT ponto_id, COUNT(DISTINCT esfera) AS n, MIN(esfera) AS esfera, MAX(fiscal) AS fiscal
    FROM (
        SELECT ponto_id, esfera, fiscal FROM esferas
        UNION ALL
        SELECT id, NULL, NULL FROM cobertos
    ) evidencias_por_ponto GROUP BY ponto_id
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
    JOIN jurisdicao j ON j.ponto_id=t.id
)
"""

FONTES = """
fontes AS MATERIALIZED (
    SELECT DISTINCT mb.canonico_id AS ponto_id, rf.fonte_id
    FROM membros_alvo mb
    JOIN VINCULO_REGISTRO_PONTO vp ON vp.ponto_id=mb.ponto_id AND vp.decisao_id IS NULL
    JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
    JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
    JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
),
fiscais AS MATERIALIZED (
    SELECT DISTINCT mb.canonico_id AS ponto_id, o.nome, f.esfera
    FROM membros_alvo mb
    JOIN PONTO_ORGANIZACAO po ON po.ponto_id=mb.ponto_id
    JOIN ORGANIZACAO o ON o.id=po.organizacao_id
    JOIN PAPEL_ORGANIZACAO papel ON papel.id=po.papel_id
    LEFT JOIN FONTE f ON f.organizacao_id=o.id AND UPPER(f.nome) NOT LIKE 'INMETRO%'
                     AND o.nome<>?
    LEFT JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
    WHERE papel.codigo='fiscalizador'
      AND (po.inicio_em IS NULL OR po.inicio_em<=?)
      AND (po.fim_em IS NULL OR po.fim_em>?)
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
    WHERE UPPER(f.nome) NOT LIKE 'INMETRO%' AND (o.nome IS NULL OR o.nome<>?)
      AND NOT EXISTS (SELECT 1 FROM fiscais x WHERE x.ponto_id=fs.ponto_id)
),
esferas AS (
    SELECT ponto_id, nome, fiscal,
           CASE WHEN esfera='distrital' THEN 'estadual'
                WHEN esfera IN ('federal','estadual','municipal') THEN esfera END AS esfera
    FROM evidencias
)
"""

# Agrupe os pontos antes de contar os municípios. COUNT ignora o grupo
# sem município, cujos pontos ainda entram nos demais totais.
CONTAGEM = """
SELECT uf, CAST(SUM(total) AS BIGINT) AS total,
       CAST(SUM(federal) AS BIGINT) AS federal, CAST(SUM(estadual) AS BIGINT) AS estadual,
       CAST(SUM(municipal) AS BIGINT) AS municipal,
       CAST(SUM(nao_classificado) AS BIGINT) AS nao_classificado,
       COUNT(municipio_id) AS municipios_com_pontos,
       CAST(SUM(coordenadas_oficiais) AS BIGINT) AS coordenadas_oficiais,
       CAST(SUM(coordenadas_inferidas) AS BIGINT) AS coordenadas_inferidas,
       CAST(SUM(sem_coordenadas) AS BIGINT) AS sem_coordenadas
FROM (
SELECT uf, municipio_id, COUNT(*) AS total,
       SUM(CASE WHEN esfera='federal' THEN 1 ELSE 0 END) AS federal,
       SUM(CASE WHEN esfera='estadual' THEN 1 ELSE 0 END) AS estadual,
       SUM(CASE WHEN esfera='municipal' THEN 1 ELSE 0 END) AS municipal,
       SUM(CASE WHEN esfera='nao_classificado' THEN 1 ELSE 0 END) AS nao_classificado,
       SUM(CASE WHEN qualidade_posicao IN ('oficial','oficial_imprecisa') THEN 1 ELSE 0 END) AS coordenadas_oficiais,
       SUM(CASE WHEN qualidade_posicao IN ('inferida','estimada') THEN 1 ELSE 0 END) AS coordenadas_inferidas,
       SUM(CASE WHEN latitude IS NULL OR longitude IS NULL THEN 1 ELSE 0 END) AS sem_coordenadas
FROM pontos GROUP BY uf, municipio_id
) municipios GROUP BY uf
"""

DETALHE = """
, pagina AS MATERIALIZED (
    SELECT * FROM pontos WHERE id>? ORDER BY id{limite}
),
fonte_detalhe AS (
    SELECT f.id, f.nome, f.esfera, f.url_institucional, n.codigo AS natureza, o.nome AS organizacao
    FROM FONTE f
    LEFT JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
    LEFT JOIN ORGANIZACAO o ON o.id=f.organizacao_id
),
quantidade_fonte AS (
    SELECT fonte_id, COUNT(*) AS pontos FROM fontes GROUP BY fonte_id
),
orgaos AS (
    SELECT DISTINCT ponto_id, nome FROM esferas WHERE nome IS NOT NULL AND nome<>''
)
SELECT * FROM (
    SELECT '0' AS tipo, pagina.id, CAST(NULL AS TEXT) AS nome_ordem,
           pagina.uf, pagina.municipio, pagina.municipio_id AS municipio_ibge,
           COALESCE(NULLIF(v.codigo,''),v.nome) AS via, p.km, pagina.latitude, pagina.longitude,
           pagina.qualidade_posicao, s.codigo AS situacao, pagina.esfera, pagina.classificacao,
           CAST(NULL AS BIGINT) AS fonte_id, CAST(NULL AS TEXT) AS url_institucional,
           CAST(NULL AS TEXT) AS natureza, CAST(NULL AS TEXT) AS organizacao,
           CAST(NULL AS BIGINT) AS quantidade
    FROM pagina JOIN PONTO_FISCALIZACAO p ON p.id=pagina.id
    LEFT JOIN VIA v ON v.id=p.via_id
    LEFT JOIN SITUACAO_OPERACIONAL s ON s.id=p.situacao_operacional_id
    UNION ALL
    SELECT '1', p.id, o.nome, {sem_ponto}, NULL, NULL, NULL, NULL, NULL, NULL, NULL
    FROM pagina p JOIN orgaos o ON o.ponto_id=p.id
    UNION ALL
    SELECT '2', p.id, f.nome, {sem_ponto}, f.esfera, NULL,
           f.id, f.url_institucional, f.natureza, f.organizacao, NULL
    FROM pagina p JOIN fontes fs ON fs.ponto_id=p.id
    JOIN fonte_detalhe f ON f.id=fs.fonte_id
    UNION ALL
    SELECT '3', 0, COALESCE(NULLIF(municipio,''),'Município não informado'),
           {sem_ponto}, NULL, NULL, NULL, NULL, NULL, NULL, COUNT(*)
    FROM pontos GROUP BY COALESCE(NULLIF(municipio,''),'Município não informado')
    UNION ALL
    SELECT '4', 0, nome, {sem_ponto}, NULL, NULL, NULL, NULL, NULL, NULL, COUNT(*)
    FROM orgaos GROUP BY nome
    UNION ALL
    SELECT '5', 0, f.nome, {sem_ponto}, f.esfera, NULL,
           f.id, f.url_institucional, f.natureza, f.organizacao, q.pontos
    FROM quantidade_fonte q JOIN fonte_detalhe f ON f.id=q.fonte_id
    UNION ALL
    SELECT '6', MAX(id), NULL, {sem_ponto}, NULL, NULL, NULL, NULL, NULL, NULL, NULL
    FROM pagina HAVING MAX(id)<(SELECT MAX(id) FROM pontos)
) linhas
ORDER BY tipo, id, nome_ordem COLLATE {collation}
"""
CAMPOS_PONTO = "uf municipio municipio_ibge via km latitude longitude qualidade_posicao situacao"
CAMPOS_DETALHE = ("tipo id nome_ordem " + CAMPOS_PONTO +
                  " esfera classificacao fonte_id url_institucional natureza organizacao quantidade")


VISIBILIDADE_BASE = ("p.removido_em IS NULL",
                     "(p.verificacao_status IS NULL OR p.verificacao_status <> 'desabilitado')")
VISIBILIDADE_CORRESPONDENCIA = """
p.id NOT IN (
    SELECT cp.ponto_oficial_id FROM CORRESPONDENCIA_PONTO cp
    JOIN PONTO_FISCALIZACAO c ON c.id=cp.ponto_colaborativo_id
    WHERE cp.status='colaborativo_vence' AND cp.resolvido_em IS NOT NULL
      AND c.verificacao_status='verificado' AND c.removido_em IS NULL
)
"""
INMETRO = "Instituto Nacional de Metrologia, Qualidade e Tecnologia"


def ddl_cobertura(dialeto):
    """A mesma consulta da API, com a data da transação no próprio SQL."""
    instante = "CURRENT_TIMESTAMP" if dialeto == "postgres" else "strftime('%Y-%m-%dT%H:%M:%f+00:00','now')"
    fontes = FONTES
    for parametro in (f"'{INMETRO}'", instante, instante, f"'{INMETRO}'"):
        fontes = fontes.replace("?", parametro, 1)
    ctes = BASE.format(aliases=ALIASES, fontes=fontes, filtro_uf="",
        visibilidade="WHERE " + " AND ".join((*VISIBILIDADE_BASE, VISIBILIDADE_CORRESPONDENCIA)))
    sql = "\n".join(linha.rstrip() for linha in ctes.strip().splitlines())
    return "CREATE VIEW IF NOT EXISTS COBERTURA_PONTO_ATUAL AS\n" + sql + "\nSELECT * FROM pontos;\n"


# Uma fotografia nacional alimenta a contagem e o detalhe. A consulta ao
# vivo precisa da identidade nacional para herdar a UF dos membros.
PUBLICADOS = """
SELECT id, municipio_id, municipio, uf, latitude, longitude, qualidade_posicao, esfera, classificacao
FROM COBERTURA_PONTO_PUBLICADA WHERE id=canonico_id AND (SELECT ok FROM vigencia)
"""


PUBLICACAO_VIGENTE = """
SELECT EXISTS (
    SELECT 1 FROM (SELECT snapshot_id, alteracao_id, gerada_em, valida_ate
                   FROM COBERTURA_PONTO_PUBLICADA LIMIT 1) m
    WHERE m.snapshot_id=(SELECT id FROM SNAPSHOT_PUBLICADO WHERE status='publicado'
                         ORDER BY publicado_em DESC, id DESC LIMIT 1)
      AND (m.valida_ate IS NULL OR m.valida_ate > CURRENT_TIMESTAMP)
      AND m.alteracao_id IS NOT DISTINCT FROM (SELECT MAX(id) FROM RADAR_ALTERACAO)
      AND NOT EXISTS (SELECT 1 FROM DECISAO_DUPLICIDADE d
                      WHERE d.revertida_em > m.gerada_em OR
                           (d.decisao='manter_separados' AND d.decidida_em > m.gerada_em))
      AND NOT EXISTS (SELECT 1 FROM DECISAO_DUPLICIDADE_APLICACAO a WHERE a.aplicada_em > m.gerada_em)
      AND NOT EXISTS (SELECT 1 FROM CORRESPONDENCIA_PONTO c
                      WHERE c.resolvido_em > TO_CHAR(m.gerada_em AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"+00:00"'))
)
"""

MATERIALIZADA = """
CREATE MATERIALIZED VIEW IF NOT EXISTS COBERTURA_PONTO_PUBLICADA AS
WITH cobertos AS MATERIALIZED (SELECT * FROM COBERTURA_PONTO_ATUAL),
projecao AS (
    SELECT p.*, p.id AS canonico_id FROM cobertos p
    UNION ALL
    SELECT a.entidade_id, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, a.canonico_id
    FROM IDENTIDADE_PONTO a JOIN cobertos p ON p.id=a.canonico_id
    WHERE a.entidade_id<>a.canonico_id
)
SELECT p.*,
       (SELECT MAX(id) FROM RADAR_ALTERACAO) AS alteracao_id,
       (SELECT id FROM SNAPSHOT_PUBLICADO WHERE status='publicado'
        ORDER BY publicado_em DESC, id DESC LIMIT 1) AS snapshot_id,
       CURRENT_TIMESTAMP AS gerada_em,
       (SELECT MIN(instante) FROM (
           SELECT MIN(inicio_em) AS instante FROM PONTO_ORGANIZACAO WHERE inicio_em>CURRENT_TIMESTAMP
           UNION ALL
           SELECT MIN(fim_em) FROM PONTO_ORGANIZACAO WHERE fim_em>CURRENT_TIMESTAMP
       ) transicoes) AS valida_ate
FROM projecao p;
CREATE UNIQUE INDEX IF NOT EXISTS IX_COBERTURA_PUBLICADA_ID ON COBERTURA_PONTO_PUBLICADA(id);
CREATE INDEX IF NOT EXISTS IX_COBERTURA_PUBLICADA_UF ON COBERTURA_PONTO_PUBLICADA(uf,id);
CREATE INDEX IF NOT EXISTS IX_COBERTURA_PUBLICADA_CANONICO ON COBERTURA_PONTO_PUBLICADA(canonico_id,id);
"""
