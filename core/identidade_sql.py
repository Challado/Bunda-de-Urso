"""Definições compartilhadas entre as views de identidade e os recortes da API."""

TIPOS_SQL = {
    "ponto": ("DECISAO_DUPLICIDADE_PONTO", "VINCULO_REGISTRO_PONTO", "ponto_id"),
    "equipamento": ("DECISAO_DUPLICIDADE_EQUIPAMENTO", "VINCULO_REGISTRO_EQUIPAMENTO", "equipamento_id"),
}


def componentes(tipo, sementes, *, lateral=False, indexado=False):
    """CTEs recursivas. Cada semente só percorre as arestas que alcança."""
    decisao, vinculo, chave = TIPOS_SQL[tipo]
    membros_decididos = f"""
    membros_decididos AS MATERIALIZED (
        SELECT DISTINCT p.decisao_id, p.{chave} AS id,
               MIN(p.{chave}) OVER (PARTITION BY p.decisao_id) AS primeiro_id
        FROM {decisao} p
        JOIN DECISAO_DUPLICIDADE_VIGENTE d ON d.id=p.decisao_id AND d.decisao='unificar'
        JOIN DECISAO_DUPLICIDADE_APLICACAO ap ON ap.decisao_id=d.id
    ),
    arestas_identidade AS MATERIALIZED (
        SELECT primeiro_id AS origem, id AS destino FROM membros_decididos WHERE id<>primeiro_id
        UNION ALL
        SELECT id, primeiro_id FROM membros_decididos WHERE id<>primeiro_id
    ),
    """
    # Ligar cada membro ao primeiro preserva o componente da decisão e
    # evita o produto cartesiano entre participantes de um mesmo grupo.
    arestas = "JOIN arestas_identidade a ON a.origem=r.entidade_id"
    alvo = "a.destino"
    if indexado and not lateral:
        # SQLite visita os índices da entidade e da decisão a partir do
        # vértice recursivo. Não construa arestas para todo o país.
        membros_decididos = ""
        arestas = f"""
        JOIN {decisao} src ON src.{chave}=r.entidade_id
        JOIN DECISAO_DUPLICIDADE_VIGENTE d ON d.id=src.decisao_id AND d.decisao='unificar'
        JOIN DECISAO_DUPLICIDADE_APLICACAO ap ON ap.decisao_id=d.id
        JOIN {decisao} dst ON dst.decisao_id=src.decisao_id AND dst.{chave}<>r.entidade_id
        """
        alvo = f"dst.{chave}"
    if lateral:
        # Um recorte pequeno deve alcançar os índices do vértice e da decisão.
        # OFFSET 0 evita que o PostgreSQL transforme o recorte em hash global.
        membros_decididos = ""
        arestas = f"""
        JOIN LATERAL (
            SELECT dst.{chave} AS id
            FROM {decisao} src
            JOIN DECISAO_DUPLICIDADE_VIGENTE d ON d.id=src.decisao_id AND d.decisao='unificar'
            JOIN DECISAO_DUPLICIDADE_APLICACAO ap ON ap.decisao_id=d.id
            JOIN {decisao} dst ON dst.decisao_id=src.decisao_id
            WHERE src.{chave}=r.entidade_id AND dst.{chave}<>r.entidade_id
            OFFSET 0
        ) vizinho ON true
        """
        alvo = "vizinho.id"
    oficial = (f"""COALESCE((
        SELECT 1 FROM {vinculo} v JOIN REGISTRO_FONTE_OFICIAL o ON o.registro_id=v.registro_id
        WHERE v.{chave}=m.entidade_id AND v.decisao_id IS NULL LIMIT 1
    ),0)""" if lateral else f"""CASE WHEN EXISTS (
        SELECT 1 FROM {vinculo} v JOIN REGISTRO_FONTE_OFICIAL o ON o.registro_id=v.registro_id
        WHERE v.{chave}=m.entidade_id AND v.decisao_id IS NULL
    ) THEN 1 ELSE 0 END""")
    percurso = f"""
    {membros_decididos}sementes_identidade AS MATERIALIZED ({sementes}),
    alcance(semente, entidade_id) AS (
        SELECT id, id FROM sementes_identidade
        UNION
        SELECT r.semente, {alvo}
        FROM alcance r
        {arestas.strip()}
    )"""
    if indexado:
        # O percurso é simétrico. Cada semente alcança todos os membros
        # e a janela dá a mesma preferência oficial a cada um deles.
        return percurso + f""",
        grupos_identidade AS (
            SELECT DISTINCT m.entidade_id,
                   COALESCE(MIN(CASE WHEN {oficial}=1 THEN m.entidade_id END)
                            OVER (PARTITION BY m.semente),
                            MIN(m.entidade_id) OVER (PARTITION BY m.semente)) AS canonico_id
            FROM alcance m
        )"""
    return percurso.lstrip() + f""",
    membros_identidade AS MATERIALIZED (
        SELECT DISTINCT entidade_id FROM alcance
    ),
    preferencias AS MATERIALIZED (
        SELECT m.entidade_id, {oficial} AS oficial
        FROM membros_identidade m
    ),
    grupos_identidade AS (
        SELECT a.semente AS entidade_id, COALESCE(
                   MIN(CASE WHEN p.oficial=1 THEN a.entidade_id END), MIN(a.entidade_id)
               ) AS canonico_id
        FROM alcance a JOIN preferencias p ON p.entidade_id=a.entidade_id
        GROUP BY a.semente
    )
    """.strip()


REVISAO_VIGENTE = """
SELECT EXISTS (
    SELECT 1 FROM REVISAO_IDENTIDADE r JOIN REVISAO_IDENTIDADE_PUBLICADA p
      USING (id, transacao, instante)
)
"""


def mapa_recortado(tipo, ids, *, postgres):
    """Mesma projeção da view para todos os componentes tocados pelas sementes.

    Uma entidade sem unificação aplicada não pertence ao mapa. Essa diferença
    importa na lista, que só expande o equipamento se ele estiver no mapa.
    """
    if postgres:
        # A mesma fotografia decide a origem e lê os membros. Mesmo um mapa
        # publicado vazio é válido. Só expanda os grupos tocados pela leitura.
        publicada = "IDENTIDADE_" + tipo.upper() + "_PUBLICADA"
        atual = _mapa_atual(tipo, "SELECT id FROM recorte WHERE NOT (SELECT ok FROM vigente)", postgres)
        return f"""
            WITH recorte AS MATERIALIZED ({ids}),
                 vigente AS MATERIALIZED ({REVISAO_VIGENTE} AS ok)
            SELECT i.entidade_id,c.canonico_id FROM (
                SELECT DISTINCT m.canonico_id FROM recorte r
                CROSS JOIN LATERAL (SELECT canonico_id FROM {publicada}
                                    WHERE entidade_id=r.id OFFSET 0) m
                WHERE (SELECT ok FROM vigente)
            ) c CROSS JOIN LATERAL (
                SELECT entidade_id FROM {publicada}
                WHERE canonico_id=c.canonico_id OFFSET 0
            ) i
            UNION ALL SELECT * FROM ({atual}) vivo
        """
    return _mapa_atual(tipo, ids, postgres)


def _mapa_atual(tipo, ids, postgres):
    tabela, _, chave = TIPOS_SQL[tipo]
    sementes = f"""
        SELECT DISTINCT s.id FROM ({ids}) s
        WHERE EXISTS (
            SELECT 1 FROM {tabela} src
            JOIN DECISAO_DUPLICIDADE_VIGENTE d ON d.id=src.decisao_id AND d.decisao='unificar'
            JOIN DECISAO_DUPLICIDADE_APLICACAO ap ON ap.decisao_id=d.id
            WHERE src.{chave}=s.id LIMIT 1 {"OFFSET 0" if postgres else ""}
        )
    """
    return f"""
        WITH RECURSIVE {componentes(tipo, sementes, lateral=postgres, indexado=True)}
        SELECT entidade_id,canonico_id FROM grupos_identidade
    """


VISOES = """
CREATE VIEW IF NOT EXISTS REGISTRO_FONTE_OFICIAL AS
SELECT r.id AS registro_id FROM REGISTRO_FONTE r
JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
JOIN FONTE f ON f.id=rf.fonte_id
JOIN NATUREZA_FONTE n ON n.id=f.natureza_id AND n.codigo='oficial';
"""

for _tipo, (_decisao, _, _chave) in TIPOS_SQL.items():
    VISOES += f"""
CREATE INDEX IF NOT EXISTS IX_DECISAO_IDENTIDADE_{_tipo.upper()}
    ON {_decisao}({_chave},decisao_id);
CREATE VIEW IF NOT EXISTS IDENTIDADE_{_tipo.upper()} AS
WITH RECURSIVE {componentes(_tipo, 'SELECT DISTINCT id FROM membros_decididos')}
SELECT entidade_id, canonico_id FROM grupos_identidade;
CREATE VIEW IF NOT EXISTS SEPARACAO_{_tipo.upper()} AS
SELECT DISTINCT a.{_chave} AS entidade_a, b.{_chave} AS entidade_b
FROM DECISAO_DUPLICIDADE_VIGENTE d
JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
JOIN {_decisao} a ON a.decisao_id=d.id AND a.registro_id=c.registro_a_id
JOIN {_decisao} b ON b.decisao_id=d.id AND b.registro_id=c.registro_b_id
WHERE d.decisao='manter_separados';
"""

# O ID legado é um endereço público alternativo. O alias não vira membro de
# um grupo de decisões e pode identificar um equipamento que já foi removido.
VISAO_EQUIPAMENTO_LEGADO = """
CREATE VIEW IF NOT EXISTS IDENTIDADE_EQUIPAMENTO_PUBLICA AS
SELECT entidade_id, canonico_id FROM IDENTIDADE_EQUIPAMENTO i
WHERE NOT EXISTS (SELECT 1 FROM EQUIPAMENTO_ALIAS a WHERE a.alias_id=i.entidade_id)
UNION ALL
SELECT a.alias_id, COALESCE(i.canonico_id,a.equipamento_id)
FROM EQUIPAMENTO_ALIAS a LEFT JOIN IDENTIDADE_EQUIPAMENTO i ON i.entidade_id=a.equipamento_id;
"""

ULTIMA_CONFIRMACAO = """
CREATE INDEX IF NOT EXISTS IX_EXECUCAO_ARTEFATO ON EXECUCAO_ARTEFATO(artefato_id, execucao_id);
CREATE VIEW IF NOT EXISTS ULTIMA_CONFIRMACAO_ARTEFATO AS
SELECT a.id AS artefato_id,
       (SELECT MAX(e.iniciada_em) FROM EXECUCAO_ARTEFATO ea
        JOIN EXECUCAO_COLETA e ON e.id=ea.execucao_id
        WHERE ea.artefato_id=a.id AND e.status IN ('ok','sem_mudanca','documentado')) AS iniciada_em
FROM ARTEFATO_COLETA a;
"""

# As duas barreiras preservam o recorte de artefato e o acesso por PK à
# execução quando o PostgreSQL estima que um hash global custaria menos.
ULTIMA_CONFIRMACAO_POSTGRES = """
CREATE INDEX IF NOT EXISTS IX_EXECUCAO_ARTEFATO ON EXECUCAO_ARTEFATO(artefato_id, execucao_id);
CREATE VIEW IF NOT EXISTS ULTIMA_CONFIRMACAO_ARTEFATO AS
SELECT a.id AS artefato_id,
       (SELECT MAX(e.iniciada_em)
        FROM LATERAL (
            SELECT ea.execucao_id FROM EXECUCAO_ARTEFATO ea
            WHERE ea.artefato_id=a.id ORDER BY ea.execucao_id OFFSET 0
        ) confirmacao
        JOIN LATERAL (
            SELECT iniciada_em FROM EXECUCAO_COLETA e
            WHERE e.id=confirmacao.execucao_id AND e.status IN ('ok','sem_mudanca','documentado')
            OFFSET 0
        ) e ON true) AS iniciada_em
FROM ARTEFATO_COLETA a;
"""
