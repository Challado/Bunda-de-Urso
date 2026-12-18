# -*- coding: utf-8 -*-
"""Visao canonica derivada das decisoes aplicadas, sem alterar a origem.

Pontos e instrumentos formam grafos separados. A reconstrução sempre parte
do grafo inteiro, pois remover uma aresta pode dividir um grupo. As leituras
usam as CTEs recursivas de identidade_sql.
"""
import json

from . import db
from .decisoes_identidade import ESCOPOS, TIPOS


def objeto(texto):
    try:
        valor = json.loads(texto or "{}")
    except (TypeError, ValueError):
        return {}
    return valor if isinstance(valor, dict) else {}


class VisaoCanonica:
    """Reconstrói o grafo completo em operações de escrita e validação."""

    @staticmethod
    def incluir(q, *, auditoria=False):
        if auditoria:
            q.incluir("auditoria", """
                SELECT d.id,d.observacoes,a.aplicada_em,a.aplicada_por,c.evidencias_resumo
                FROM DECISAO_DUPLICIDADE_VIGENTE d JOIN DECISAO_DUPLICIDADE_APLICACAO a ON a.decisao_id=d.id
                JOIN CANDIDATO_DUPLICIDADE c ON c.id=d.candidato_id WHERE d.decisao='unificar'
            """, "id observacoes aplicada_em aplicada_por evidencias_resumo")
        for tipo, (_, coluna) in TIPOS.items():
            q.incluir("decisoes_" + tipo, f"""
                SELECT d.id,d.candidato_id,p.registro_id,p.{coluna} AS entidade
                FROM DECISAO_DUPLICIDADE_VIGENTE d
                JOIN DECISAO_DUPLICIDADE_APLICACAO ap ON ap.decisao_id=d.id
                JOIN DECISAO_DUPLICIDADE_{tipo.upper()} p ON p.decisao_id=d.id
                WHERE d.decisao='unificar' ORDER BY d.id,p.registro_id,p.{coluna}
            """, "id candidato_id registro_id entidade")
            q.incluir("identidade_" + tipo,
                      f"SELECT entidade_id,canonico_id FROM IDENTIDADE_{tipo} ORDER BY entidade_id",
                      "entidade_id canonico_id")
            q.incluir("separados_" + tipo, f"SELECT entidade_a,entidade_b FROM SEPARACAO_{tipo}",
                      "entidade_a entidade_b")
        if q.postgres or (q.conn.aliases if isinstance(q.conn, db._SQLite) else db.tabela_existe(q.conn, "EQUIPAMENTO_ALIAS")):
            q.incluir("legados", "SELECT alias_id,equipamento_id FROM EQUIPAMENTO_ALIAS ORDER BY alias_id",
                      "alias_id equipamento_id")

    def __init__(self, conn, *, linhas=None):
        if linhas is None:
            from .leitura_sql import Leitura
            q = Leitura(conn)
            self.incluir(q)
            linhas = q.executar()
        self.mapas = {tipo: {} for tipo in TIPOS}
        self.grupos = {tipo: {} for tipo in TIPOS}
        self.separacoes = {tipo: set() for tipo in TIPOS}
        decisoes = {}
        for tipo in TIPOS:
            for r in linhas["decisoes_" + tipo]:
                d = decisoes.setdefault(r["id"], {"id": r["id"], "candidato_id": r["candidato_id"], "entidades": {}})
                d["entidades"].setdefault(tipo, {}).setdefault(str(r["registro_id"]), []).append(r["entidade"])
            for r in linhas["identidade_" + tipo]:
                self.mapas[tipo][r["entidade_id"]] = r["canonico_id"]
                self.grupos[tipo].setdefault(r["canonico_id"], []).append(r["entidade_id"])
            for r in linhas["separados_" + tipo]:
                a, b = self.canonico(tipo, r["entidade_a"]), self.canonico(tipo, r["entidade_b"])
                if a == b:
                    raise ValueError("unificacao conflita com decisao ativa de manter separados")
                self.separacoes[tipo].add(tuple(sorted((a, b))))
        self.decisoes = [dict(d, tipos=tuple(d["entidades"])) for _, d in sorted(decisoes.items())]
        for r in linhas["legados"]:
            self.mapas["equipamento"][r["alias_id"]] = self.canonico("equipamento", r["equipamento_id"])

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
    from .leitura_sql import Leitura
    from collections import defaultdict
    q = Leitura(conn)
    VisaoCanonica.incluir(q, auditoria=True)
    linhas = q.executar()
    visao = VisaoCanonica(conn, linhas=linhas)
    auditoria = {r["id"]: r for r in linhas["auditoria"]}
    visao.vinculos = defaultdict(list)
    for decisao in visao.decisoes:
        decisao.update(auditoria[decisao["id"]])
    for tipo, (tabela, coluna) in TIPOS.items():
        conn.execute("DELETE FROM %s WHERE decisao_id IN "
                     "(SELECT id FROM DECISAO_DUPLICIDADE)" % tabela)
        for decisao in visao.decisoes:
            if tipo not in decisao["tipos"]:
                continue
            for rid, entidades in decisao["entidades"].get(tipo, {}).items():
                for entidade in entidades:
                    alvo = visao.canonico(tipo, entidade)
                    inserido = conn.execute(
                        "INSERT OR IGNORE INTO %s (registro_id, %s, decisao_id) "
                        "VALUES (?,?,?)" % (tabela, coluna),
                        (int(rid), alvo, decisao["id"]))
                    if inserido.rowcount:
                        visao.vinculos[decisao["id"]].append((tipo, int(rid), alvo))
    return visao
