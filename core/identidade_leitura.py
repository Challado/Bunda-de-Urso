"""Resolução SQL sob demanda. O cache dura apenas a operação de leitura."""

from . import db
from .identidade_sql import TIPOS_SQL, componentes


class IdentidadeSQL:
    def __init__(self, conn):
        self.conn = conn
        self._mapas = {tipo: {} for tipo in TIPOS_SQL}
        self._grupos = {tipo: {} for tipo in TIPOS_SQL}
        self._separacoes = {tipo: {} for tipo in TIPOS_SQL}

    def _legados(self, tipo):
        return tipo == "equipamento" and db.tabela_existe(self.conn, "EQUIPAMENTO_ALIAS")

    def _consultar(self, sql, ids):
        if not ids:
            return
        if db.e_postgres(self.conn):
            entrada = "SELECT unnest(CAST(? AS BIGINT[])) AS id"
            yield from self.conn.execute(sql.format(entrada=entrada), (sorted(ids),))
        else:
            entrada = "SELECT column1 AS id FROM (VALUES {ids})"
            for inicio in range(0, len(ids), 500):
                lote = sorted(ids)[inicio:inicio+500]
                args = ",".join("(?)" for _ in lote)
                yield from self.conn.execute(sql.format(entrada=entrada.format(ids=args)), lote)

    def precarregar(self, tipo, ids):
        mapa, grupos = self._mapas[tipo], self._grupos[tipo]
        pendentes = {i for i in ids if i is not None} - mapa.keys()
        if not pendentes:
            return
        legados = self._legados(tipo)
        alvos = ("SELECT e.id AS solicitado, COALESCE(a.equipamento_id,e.id) AS id "
                 "FROM entrada e LEFT JOIN EQUIPAMENTO_ALIAS a ON a.alias_id=e.id" if legados
                 else "SELECT id AS solicitado, id FROM entrada")
        # O mapeamento é calculado para todos os alvos do lote de uma vez.
        sql = f"""
        WITH RECURSIVE entrada AS ({{entrada}}), alvos AS MATERIALIZED ({alvos}),
        {componentes(tipo, 'SELECT DISTINCT id FROM alvos', lateral=db.e_postgres(self.conn))},
        mapa AS MATERIALIZED (
            SELECT a.solicitado, a.id, g.canonico_id
            FROM alvos a JOIN grupos_identidade g ON g.entidade_id=a.id
        )
        SELECT solicitado, canonico_id, CAST(NULL AS BIGINT) AS membro FROM mapa
        UNION ALL
        SELECT DISTINCT CAST(NULL AS BIGINT), m.canonico_id, r.entidade_id
        FROM mapa m JOIN alcance r ON r.semente=m.id
        """
        lidos = {}
        for eid, cid, membro in self._consultar(sql, pendentes):
            if membro is None:
                mapa[eid] = cid
            else:
                lidos.setdefault(cid, set()).add(membro)
                if not legados:
                    mapa[membro] = cid
        grupos.update((cid, sorted(membros)) for cid, membros in lidos.items())

    def canonico(self, tipo, eid):
        if eid is None:
            return None
        self.precarregar(tipo, [eid])
        return self._mapas[tipo][eid]

    def membros(self, tipo, eid):
        canonico = self.canonico(tipo, eid)
        return self._grupos[tipo].get(canonico, [canonico])

    def precarregar_separacoes(self, tipo, ids):
        ids = set(ids)
        self.precarregar(tipo, ids)
        cache = self._separacoes[tipo]
        pendentes = {self.canonico(tipo, eid) for eid in ids} - cache.keys()
        if not pendentes:
            return
        origens = {membro: cid for cid in pendentes for membro in self._grupos[tipo].get(cid, [cid])}
        cache.update((cid, set()) for cid in pendentes)
        sql = f"""
        WITH RECURSIVE entrada AS MATERIALIZED ({{entrada}}),
        pares AS MATERIALIZED (
            SELECT s.entidade_a AS origem, s.entidade_b AS destino
            FROM entrada a JOIN SEPARACAO_{tipo.upper()} s ON s.entidade_a=a.id
            UNION
            SELECT s.entidade_b, s.entidade_a
            FROM entrada a JOIN SEPARACAO_{tipo.upper()} s ON s.entidade_b=a.id
        ),
        {componentes(tipo, 'SELECT DISTINCT destino AS id FROM pares', lateral=db.e_postgres(self.conn))}
        SELECT p.origem, g.canonico_id
        FROM pares p JOIN grupos_identidade g ON g.entidade_id=p.destino
        """
        for origem, destino in self._consultar(sql, origens.keys()):
            cache[origens[origem]].add(destino)

    def separados(self, tipo, a, b):
        self.precarregar(tipo, [a, b])
        self.precarregar_separacoes(tipo, [a])
        return self.canonico(tipo, b) in self._separacoes[tipo][self.canonico(tipo, a)]

    def total_aliases(self, tipo):
        sufixo = "_PUBLICA" if self._legados(tipo) else ""
        return db.scalar(self.conn, f"""SELECT count(*) FROM IDENTIDADE_{tipo.upper()}{sufixo}
                                      WHERE entidade_id<>canonico_id""")
