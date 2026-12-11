# -*- coding: utf-8 -*-
"""Visao canonica derivada das decisoes aplicadas, sem alterar a origem.

Pontos e instrumentos formam grafos separados. A reconstrução sempre parte
do grafo inteiro, pois remover uma aresta pode dividir um grupo. As leituras
usam as CTEs recursivas de identidade_sql.
"""
import json

from . import db
from .decisoes_identidade import ESCOPOS, TIPOS, originais


def objeto(texto):
    try:
        valor = json.loads(texto or "{}")
    except (TypeError, ValueError):
        return {}
    return valor if isinstance(valor, dict) else {}


class VisaoCanonica:
    """Reconstrói o grafo completo em operações de escrita e validação."""

    def __init__(self, conn):
        self.mapas = {tipo: {} for tipo in TIPOS}
        self.grupos = {tipo: {} for tipo in TIPOS}
        self.separacoes = {tipo: set() for tipo in TIPOS}
        self.decisoes = []
        decisoes = {}
        for tipo, (_, coluna) in TIPOS.items():
            for did, cid, rid, eid in conn.execute(f"""
                SELECT d.id, d.candidato_id, p.registro_id, p.{coluna}
                FROM DECISAO_DUPLICIDADE_VIGENTE d
                JOIN DECISAO_DUPLICIDADE_APLICACAO ap ON ap.decisao_id=d.id
                JOIN DECISAO_DUPLICIDADE_{tipo.upper()} p ON p.decisao_id=d.id
                WHERE d.decisao='unificar' ORDER BY d.id, p.registro_id, p.{coluna}
            """):
                decisao = decisoes.setdefault(did, {"id": did, "candidato_id": cid, "entidades": {}})
                decisao["entidades"].setdefault(tipo, {}).setdefault(str(rid), []).append(eid)
        self.decisoes = [dict(d, tipos=tuple(d["entidades"])) for _, d in sorted(decisoes.items())]

        for tipo, (tabela, coluna) in TIPOS.items():
            parents = {}

            def raiz(item):
                parents.setdefault(item, item)
                while parents[item] != item:
                    parents[item] = parents[parents[item]]
                    item = parents[item]
                return item

            for decisao in self.decisoes:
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
                self.grupos[tipo][canonico] = sorted(membros)
                self.mapas[tipo].update({item: canonico for item in membros})
        self._validar_separacoes(conn)
        if db.tabela_existe(conn, "EQUIPAMENTO_ALIAS"):
            for alias, eid in conn.execute("SELECT alias_id, equipamento_id FROM EQUIPAMENTO_ALIAS ORDER BY alias_id"):
                self.mapas["equipamento"][alias] = self.canonico("equipamento", eid)

    def _validar_separacoes(self, conn):
        for tipo in TIPOS:
            for a, b in conn.execute(f"SELECT entidade_a, entidade_b FROM SEPARACAO_{tipo.upper()}"):
                a, b = self.canonico(tipo, a), self.canonico(tipo, b)
                if a == b:
                    raise ValueError("unificacao conflita com decisao ativa de manter separados")
                self.separacoes[tipo].add(tuple(sorted((a, b))))

    def separados(self, tipo, a, b):
        return tuple(sorted((self.canonico(tipo, a), self.canonico(tipo, b)))) in self.separacoes[tipo]

    def canonico(self, tipo, entidade_id):
        return self.mapas[tipo].get(entidade_id, entidade_id)

    def membros(self, tipo, entidade_id):
        canonico = self.canonico(tipo, entidade_id)
        return self.grupos[tipo].get(canonico, [canonico])

    def aliases(self, tipo):
        return sorted(i for i, c in self.mapas[tipo].items() if i != c)

##-- BUNDITA DE URSO #{3} -- Reverter A-B deixava B-C ativo com vinculos inconsistentes; recalcular o grafo restante. ##
def reconstruir_vinculos(conn):
    """Reconstroi apenas os vinculos derivados, dentro da transacao do chamador."""
    visao = VisaoCanonica(conn)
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
