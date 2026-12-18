"""Uma instrução e uma fotografia para relações de cardinalidades distintas.

Cada ramo devolve uma linha por fato. UNION ALL evita multiplicar, por
exemplo, cada faixa por cada documento. Os nomes são constantes do código.
"""
from collections import defaultdict

from . import db


class Leitura:
    def __init__(self, conn):
        self.conn = conn
        self.postgres = db.e_postgres(conn)
        self.ctes = []
        self.ramos = []
        self.parametros = []
        self.valores = []

    def definir(self, nome, sql, params=()):
        self.ctes.append(f"{nome} AS MATERIALIZED ({sql})")
        self.parametros.extend(params)

    def incluir(self, nome, sql, campos, params=()):
        self.ramos.append((nome, sql, campos.split()))
        self.valores.extend(params)

    def pagina(self, sql, params, ordem, limite, offset, nome="pagina"):
        self.definir(nome + "_total", sql, params)
        recorte = f"SELECT * FROM {nome}_total ORDER BY {ordem}"
        valores = []
        if limite:
            recorte += " LIMIT ?"
            valores.append(limite)
        elif offset and not self.postgres:
            recorte += " LIMIT -1"
        if offset:
            recorte += " OFFSET ?"
            valores.append(offset)
        self.definir(nome, recorte, valores)
        self.incluir(nome + "_contagem", f"SELECT count(*) AS n FROM {nome}_total", "n")

    def executar(self):
        linhas = defaultdict(list)
        for nome, linha in self.iterar():
            linhas[nome].append(linha)
        return linhas

    def iterar(self):
        """Permita consumir relatórios grandes sem acumular outra cópia em Python."""
        prefixo = "WITH RECURSIVE " + ",\n".join(self.ctes) + "\n" if self.ctes else ""
        largura = max(len(campos) for _, _, campos in self.ramos)
        ramos = []
        for i, (_, sql, campos) in enumerate(self.ramos):
            colunas = ",".join("r." + c for c in campos)
            if self.postgres:
                # O PostgreSQL exige tipos compatíveis nas colunas do UNION.
                colunas = f"ROW({colunas})"
            else:
                # Preserve a precisão binária das coordenadas no SQLite.
                colunas += ",NULL" * (largura - len(campos))
            ramos.append(f"SELECT {i} AS secao,{colunas} FROM ({sql}) r")
        sql = prefixo + "\nUNION ALL\n".join(ramos)
        # RECORD em modo binário conserva o tipo nativo de cada coluna,
        # mesmo quando as seções têm formas diferentes.
        opcoes = {"binary": True} if self.postgres else {}
        for row in self.conn.execute(sql, self.parametros + self.valores, **opcoes):
            nome, _, campos = self.ramos[row[0]]
            yield nome, dict(zip(campos, row[1] if self.postgres else row[1:]))


def agrupar(linhas, coluna):
    saida = defaultdict(list)
    for linha in linhas:
        saida[linha[coluna]].append(linha)
    return saida
