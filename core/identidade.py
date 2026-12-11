# -*- coding: utf-8 -*-
"""Visao canonica derivada das decisoes aplicadas, sem alterar a origem.

Pontos e instrumentos formam grafos separados. A reconstrução sempre parte
do grafo inteiro: remover uma aresta pode dividir um grupo. As consultas
podem ler os resultados relacionais da última reconstrução válida.
"""
import json

from . import db


##-- BUNDITA DE URSO #{2} -- Identidade do instrumento nao implica identidade do ponto de instalacao. ##
TIPOS = {
    "ponto": ("VINCULO_REGISTRO_PONTO", "ponto_id"),
    "equipamento": ("VINCULO_REGISTRO_EQUIPAMENTO", "equipamento_id"),
}
ESCOPOS = {"ponto": ("ponto",), "equipamento": ("equipamento",),
           "ambos": ("ponto", "equipamento")}


def objeto(texto):
    try:
        valor = json.loads(texto or "{}")
    except (TypeError, ValueError):
        return {}
    return valor if isinstance(valor, dict) else {}


def originais(conn, tipo, registro_id):
    tabela, coluna = TIPOS[tipo]
    return [r[0] for r in conn.execute(
        "SELECT %s FROM %s WHERE registro_id=? AND decisao_id IS NULL "
        "ORDER BY %s" % (coluna, tabela, coluna), (registro_id,))]


def aliases_ponto_sql(conn, visao):
    """Relação de aliases. O fallback usa um parâmetro mesmo no SQLite."""
    if visao.materializada:
        return ("""SELECT entidade_id AS ponto_id, canonico_id FROM CANONICO_ENTIDADE
                   WHERE tipo='ponto' AND entidade_id<>canonico_id""", ())
    mapa = {item: visao.canonico("ponto", item) for item in visao.aliases("ponto")}
    leitor = ("jsonb_each_text(CAST(? AS JSONB))" if db.e_postgres(conn) else "json_each(?)")
    return ("SELECT CAST(key AS BIGINT) AS ponto_id, CAST(value AS BIGINT) AS canonico_id FROM " + leitor,
            (json.dumps(mapa),))


##-- BUNDITA DE URSO #{1} -- A API ignorava os aliases e continuava exibindo pontos e instrumentos duplicados. ##
class VisaoCanonica:
    def __init__(self, conn, *, ao_vivo=False):
        self.conn = conn
        self.validas = set() if ao_vivo else db.projecoes_validas(conn)
        self.materializada = "identidade" in self.validas
        self._mapas = {tipo: {} for tipo in TIPOS}
        self._grupos = {tipo: {} for tipo in TIPOS}
        self._separacoes = {tipo: set() for tipo in TIPOS}
        self._decisoes = []
        self._aliases_legados = {}
        self._resolvidos = {tipo: {} for tipo in TIPOS}
        self._grupos_lidos = {tipo: {} for tipo in TIPOS}
        self._separacoes_lidas = {tipo: {} for tipo in TIPOS}
        if not self.materializada:
            self._calcular()

    def _calcular(self):
        conn = self.conn
        separacoes = []
        for row in conn.execute("""
            SELECT d.id, d.candidato_id, d.decisao, d.observacoes, c.registro_a_id,
                   c.registro_b_id, c.estado,
                   CASE WHEN d.decisao='unificar' THEN c.evidencias_resumo END AS evidencias_resumo
            FROM DECISAO_DUPLICIDADE_VIGENTE d
            JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id
            WHERE d.decisao IN ('unificar', 'manter_separados')
            ORDER BY d.id
        """):
            if row["decisao"] == "manter_separados":
                separacoes.append(row)
                continue
            obs = objeto(row["observacoes"])
            # Compatibilidade com decisoes aplicadas antes de existir escopo.
            legado = ("escopo" not in obs and row["estado"] == "consolidado"
                      and objeto(row["evidencias_resumo"]).get("aplicado_em"))
            if not obs.get("aplicada_em") and not legado:
                continue
            tipos = ESCOPOS.get(obs.get("escopo", "ambos"), ())
            entidades = obs.get("entidades")
            if entidades is None:
                entidades = {
                    tipo: {str(rid): originais(conn, tipo, rid)
                           for rid in (row["registro_a_id"], row["registro_b_id"])}
                    for tipo in tipos}
            self._decisoes.append({"id": row["id"],
                                   "candidato_id": row["candidato_id"],
                                   "entidades": entidades, "tipos": tipos})

        for tipo, (tabela, coluna) in TIPOS.items():
            parents = {}

            def raiz(item):
                parents.setdefault(item, item)
                while parents[item] != item:
                    parents[item] = parents[parents[item]]
                    item = parents[item]
                return item

            for decisao in self._decisoes:
                if tipo not in decisao["tipos"]:
                    continue
                ids = sorted({item for valores in
                              decisao["entidades"].get(tipo, {}).values()
                              for item in valores})
                for item in ids[1:]:
                    parents[raiz(item)] = raiz(ids[0])
                if ids:
                    raiz(ids[0])
            if not parents:
                continue
            consulta = """
                SELECT DISTINCT v.{coluna} FROM {tabela} v
                JOIN REGISTRO_FONTE r ON r.id=v.registro_id
                JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
                JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
                JOIN FONTE f ON f.id=rf.fonte_id
                JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
                WHERE v.{coluna} {filtro} AND v.decisao_id IS NULL AND n.codigo='oficial'
            """
            if db.e_postgres(conn):
                linhas = conn.execute(consulta.format(coluna=coluna, tabela=tabela, filtro="= ANY(?)"),
                                      (list(parents),))
            else:
                linhas = db.consultar_ids(conn, consulta.format(coluna=coluna, tabela=tabela, filtro="IN ({ids})"),
                                          parents)
            oficiais = {r[0] for r in linhas}
            componentes = {}
            for item in parents:
                componentes.setdefault(raiz(item), []).append(item)
            for membros in componentes.values():
                canonico = min(membros, key=lambda i: (i not in oficiais, i))
                self._grupos[tipo][canonico] = sorted(membros)
                self._mapas[tipo].update({item: canonico for item in membros})
        self._validar_separacoes(conn, separacoes)
        if db.tabela_existe(conn, "EQUIPAMENTO_ALIAS"):
            for alias, eid in conn.execute("SELECT alias_id, equipamento_id FROM EQUIPAMENTO_ALIAS"):
                canonico = self.canonico("equipamento", eid)
                self._mapas["equipamento"][alias] = canonico
                self._aliases_legados[alias] = canonico


    ##-- BUNDITA DE URSO #{3} -- Unificacoes transitivas nao podem contrariar uma decisao ativa de manter separados. ##
    def _validar_separacoes(self, conn, decisoes):
        for row in decisoes:
            obs = objeto(row["observacoes"])
            for tipo in ESCOPOS.get(obs.get("escopo") or "ambos", ()):
                entidades = obs.get("entidades", {}).get(tipo, {})
                a, b = (entidades[str(rid)] if str(rid) in entidades else originais(conn, tipo, rid)
                        for rid in (row["registro_a_id"], row["registro_b_id"]))
                if {self.canonico(tipo, i) for i in a} & {self.canonico(tipo, i) for i in b}:
                    raise ValueError("unificacao conflita com decisao ativa de manter separados (%s)" % row["id"])
                self._separacoes[tipo].update(
                    tuple(sorted((self.canonico(tipo, x), self.canonico(tipo, y))))
                    for x in a for y in b)

    def separados(self, tipo, a, b):
        self.precarregar(tipo, (a, b))
        raiz_a, raiz_b = self.canonico(tipo, a), self.canonico(tipo, b)
        if self.materializada:
            self.precarregar_separacoes(tipo, (a,))
            return raiz_b in self._separacoes_lidas[tipo][raiz_a]
        return tuple(sorted((raiz_a, raiz_b))) in self._separacoes[tipo]

    def precarregar_separacoes(self, tipo, ids):
        if not self.materializada:
            return
        ids = set(ids)
        self.precarregar(tipo, ids)
        separacoes = self._separacoes_lidas[tipo]
        pendentes = {self.canonico(tipo, eid) for eid in ids} - separacoes.keys()
        separacoes.update((eid, set()) for eid in pendentes)
        for origem, destino in db.consultar_ids(self.conn, """
            SELECT origem, destino FROM (
                SELECT tipo, canonico_a AS origem, canonico_b AS destino FROM SEPARACAO_CANONICA
                UNION ALL
                SELECT tipo, canonico_b, canonico_a FROM SEPARACAO_CANONICA
            ) pares WHERE origem IN ({ids}) AND tipo=?
        """, pendentes, (tipo,)):
            separacoes[origem].add(destino)

    def canonico(self, tipo, entidade_id):
        if entidade_id is None:
            return None
        if self.materializada:
            self.precarregar(tipo, (entidade_id,))
            return self._resolvidos[tipo][entidade_id]
        return self._mapas[tipo].get(entidade_id, entidade_id)

    def membros(self, tipo, entidade_id):
        self.precarregar(tipo, (entidade_id,))
        canonico = self.canonico(tipo, entidade_id)
        grupos = self._grupos_lidos if self.materializada else self._grupos
        return grupos[tipo].get(canonico, [canonico])

    def aliases(self, tipo):
        if self.materializada:
            return [r[0] for r in self.conn.execute(
                """SELECT entidade_id FROM MAPA_CANONICO_ENTIDADE
                   WHERE tipo=? AND entidade_id<>canonico_id ORDER BY entidade_id""", (tipo,))]
        return sorted(i for i, c in self._mapas[tipo].items() if i != c)

    def precarregar(self, tipo, ids):
        if not self.materializada:
            return
        mapa, grupos = self._resolvidos[tipo], self._grupos_lidos[tipo]
        pendentes = {eid for eid in ids if eid is not None} - mapa.keys()
        if not pendentes:
            return
        mapa.update((eid, eid) for eid in pendentes)
        tabela = "CANONICO_ENTIDADE" if tipo == "ponto" else "MAPA_CANONICO_ENTIDADE"
        # Um alias de equipamento pode ter sido excluído da tabela original.
        # A resolução não depende da presença do ID em EQUIPAMENTO.
        encontrados = db.consultar_ids(self.conn, f"""
            WITH alvos AS MATERIALIZED (
                SELECT entidade_id, canonico_id FROM {tabela} WHERE entidade_id IN ({{ids}}) AND tipo=?
            )
            SELECT entidade_id, canonico_id, NULL AS membro_id FROM alvos
            UNION ALL
            SELECT NULL, a.canonico_id, m.entidade_id
            FROM (SELECT DISTINCT canonico_id FROM alvos) a
            JOIN CANONICO_ENTIDADE m ON m.tipo=? AND m.canonico_id=a.canonico_id
        """, pendentes, (tipo, tipo))
        lidos = {}
        for eid, cid, membro in encontrados:
            if membro is None:
                mapa[eid] = cid
            else:
                lidos.setdefault(cid, set()).add(membro)
                if tipo == "ponto":
                    mapa[membro] = cid
        grupos.update((cid, sorted(membros)) for cid, membros in lidos.items())

    @property
    def mapas(self):
        if not self.materializada:
            return self._mapas
        mapas = {tipo: {} for tipo in TIPOS}
        for tipo, eid, cid in self.conn.execute(
                "SELECT tipo, entidade_id, canonico_id FROM MAPA_CANONICO_ENTIDADE"):
            mapas[tipo][eid] = cid
        return mapas

    @property
    def grupos(self):
        if not self.materializada:
            return self._grupos
        grupos = {tipo: {} for tipo in TIPOS}
        for tipo, cid, eid in self.conn.execute(
                """SELECT tipo, canonico_id, entidade_id FROM CANONICO_ENTIDADE
                   ORDER BY tipo, canonico_id, entidade_id"""):
            grupos[tipo].setdefault(cid, []).append(eid)
        return grupos

    @property
    def separacoes(self):
        if not self.materializada:
            return self._separacoes
        separacoes = {tipo: set() for tipo in TIPOS}
        for tipo, a, b in self.conn.execute("SELECT tipo, canonico_a, canonico_b FROM SEPARACAO_CANONICA"):
            separacoes[tipo].add((a, b))
        return separacoes

    @property
    def decisoes(self):
        if self.materializada:
            return VisaoCanonica(self.conn, ao_vivo=True).decisoes
        return self._decisoes


def materializar(conn):
    visao = VisaoCanonica(conn, ao_vivo=True)
    db.gravar_projecao_identidade(conn, visao.grupos, visao._aliases_legados, visao.separacoes)


##-- BUNDITA DE URSO #{3} -- Reverter A-B deixava B-C ativo com vinculos inconsistentes; recalcular o grafo restante. ##
def reconstruir_vinculos(conn):
    """Reconstroi apenas os vinculos derivados, dentro da transacao do chamador."""
    visao = VisaoCanonica(conn, ao_vivo=True)
    for tipo, (tabela, coluna) in TIPOS.items():
        conn.execute("DELETE FROM %s WHERE decisao_id IN "
                     "(SELECT id FROM DECISAO_DUPLICIDADE)" % tabela)
        for decisao in visao.decisoes:
            if tipo not in decisao["tipos"]:
                continue
            for rid, entidades in decisao["entidades"].get(tipo, {}).items():
                for entidade in entidades:
                    conn.execute(
                        "INSERT OR IGNORE INTO %s (registro_id, %s, decisao_id) "
                        "VALUES (?,?,?)" % (tabela, coluna),
                        (int(rid), visao.canonico(tipo, entidade), decisao["id"]))
    return visao
