"""Barre leituras em laços, recortes no cliente e múltiplas leituras diretas.

A análise é de sintaxe. O teste nos drivers cobre também chamadas indiretas,
consultas construídas em tempo de execução e as diferentes representações HTTP.
"""
import ast
import re
import sys
from collections import defaultdict
from hashlib import sha256

from comum import RAIZ, terminar
from verificar_banco import arquivos, SERIALIZACAO_SQL

# SQL histórico imutável. A 0010 usava json_build_array como entrada de
# hash de trava. A 0029 substituiu as duas funções. Qualquer edição invalida o hash.
TRAVA_LEGADA = "099077f7c124292a208c61c801013917b1681618210fb90f2aaf38ae5c0a2168"
FUNCOES = (ast.FunctionDef, ast.AsyncFunctionDef)
COMPREENSOES = (ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)
LEITORES = {"query_one", "query_all", "scalar", "consultar_ids"}
# As funções de consulta também não podem ser usadas como hidratadores em laços.
SERVICOS = {
    "buscar_pontos", "buscar_ponto_por_id", "buscar_trechos", "buscar_operacoes",
    "montar_equipamentos", "buscar_equipamento_por_id", "buscar_fonte_por_id",
    "listar_atualizacoes", "listar_snapshots", "buscar_trafego", "buscar_cadastral",
    "atributos_registro", "correspondencias_do_ponto",
}
ESCRITAS = re.compile(r"^(?:INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|BEGIN|SAVEPOINT|ROLLBACK|RELEASE|PRAGMA|ANALYZE|REFRESH)\b", re.I)


# Operações por versão do esquema, tabela, sequência ou vista, com leituras
# independentes de catálogo e DDL dinâmico. Limites por operação auditada,
# nunca por módulo. Paginação e serialização continuam sob fiscalização.
OPERACOES = {
    "core/governanca.py": {"atualizar_esquema_postgres": 2},
    "core/manutencao/migrar_postgres.py": {
        "apagar_esquema_anterior": 6, "criar_esquema": 6, "ajustar_sequencias": 4,
        "importar": 2, "catalogo_postgres": 2, "conferir_colunas": 1,
    },
    "core/postgres_backup.py": {
        "exportar": 8, "_restricoes_e_indices": 3, "_catalogo": 2, "_vistas": 2,
    },
}


def _texto(no):
    if isinstance(no, ast.Constant) and isinstance(no.value, str):
        return no.value
    if isinstance(no, ast.JoinedStr):
        return "".join(_texto(v) for v in no.values)
    if isinstance(no, ast.BinOp):
        return _texto(no.left)
    if isinstance(no, ast.Call) and isinstance(no.func, ast.Attribute):
        if no.func.attr == "format":
            return _texto(no.func.value)
        if no.func.attr == "SQL" and no.args:
            return _texto(no.args[0])
    return ""


def _leitura(no, aliases, leituras):
    if not isinstance(no, ast.Call):
        return False
    nome = no.func
    fn = nome.attr if isinstance(nome, ast.Attribute) else aliases.get(getattr(nome, "id", ""))
    if fn in ("executar", "iterar"):
        return isinstance(nome, ast.Attribute) and isinstance(nome.value, ast.Name) and nome.value.id in leituras
    if fn in SERVICOS:
        return True
    if fn not in LEITORES | {"execute"}:
        return False
    args = no.args[1:] if fn in LEITORES else no.args
    sql = _texto(args[0]).strip() if args else ""
    return not ESCRITAS.match(sql) and not sql.lower().startswith("select pg_advisory_xact_lock(")


def _contexto(no, pais):
    repete = False
    bloco = None
    while no in pais:
        pai = pais[no]
        if isinstance(pai, (ast.For, ast.AsyncFor)):
            repete |= no in pai.body
        if isinstance(pai, ast.While):
            repete |= no not in pai.orelse
        if isinstance(pai, COMPREENSOES):
            # O iterável externo é calculado uma vez. O segundo gerador e
            # todos os filtros são avaliados a cada passagem do anterior.
            repete |= no is not pai.generators[0]
        if isinstance(pai, ast.comprehension):
            repete |= no is not pai.iter
        if isinstance(no, ast.stmt) and bloco is None:
            bloco = (pai, next((k for k, v in ast.iter_fields(pai) if isinstance(v, list) and no in v), None))
        if isinstance(pai, FUNCOES):
            return pai.name, repete, bloco
        no = pai
    return "<módulo>", repete, bloco


def verificar(rel, texto):
    erros = []
    if rel.endswith(".sql"):
        if SERIALIZACAO_SQL.search(texto) and not (
            rel == "sql/migracoes/0010_normalizar_identidade_mesh.postgres.sql"
            and sha256(texto.encode()).hexdigest() == TRAVA_LEGADA
        ):
            erros.append(f"{rel}: serialização em SQL")
        return erros
    arvore = ast.parse(texto)
    pais = {n: pai for pai in ast.walk(arvore) for n in ast.iter_child_nodes(pai)}
    aliases = {item.asname or item.name: item.name for n in ast.walk(arvore)
               if isinstance(n, ast.ImportFrom) for item in n.names if item.name in LEITORES | SERVICOS}
    leituras = {"q", "leitura"}
    for no in ast.walk(arvore):
        if isinstance(no, ast.Assign) and isinstance(no.value, ast.Call):
            fn = no.value.func
            if getattr(fn, "attr", getattr(fn, "id", "")) == "Leitura":
                leituras.update(alvo.id for alvo in no.targets if isinstance(alvo, ast.Name))
    blocos = defaultdict(list)
    ocorrencias = defaultdict(int)
    limites = OPERACOES.get(rel, {})
    resultados = set()
    for no in ast.walk(arvore):
        if not _leitura(no, aliases, leituras):
            continue
        nome, repete, bloco = _contexto(no, pais)
        local = f"{rel}:{no.lineno}: {nome}"
        ocorrencias[nome] += 1
        if nome in limites:
            if ocorrencias[nome] > limites[nome]:
                erros.append(f"{local}: operação de esquema ganhou outra consulta")
        elif repete:
            erros.append(f"{local}: consulta dentro de laço")
        if bloco and nome not in limites:
            blocos[bloco].append((no.lineno, nome))
        pai = pais.get(no)
        while isinstance(pai, (ast.Attribute, ast.Call)):
            pai = pais.get(pai)
        if isinstance(pai, ast.Assign):
            resultados.update((bloco[0], alvo.id) for alvo in pai.targets if isinstance(alvo, ast.Name) and bloco)
        if isinstance(pai, ast.Subscript) and isinstance(pai.slice, ast.Slice):
            erros.append(f"{local}: recorte em Python, use LIMIT/OFFSET")
        if any(re.search(r";\s*(?:SELECT|WITH)\b", _texto(arg), re.I) for arg in no.args):
            erros.append(f"{local}: várias instruções na mesma execução")
    for no in ast.walk(arvore):
        if not (isinstance(no, ast.Subscript) and isinstance(no.slice, ast.Slice)
                and isinstance(no.value, ast.Name)):
            continue
        nome, _, bloco = _contexto(no, pais)
        if bloco and (bloco[0], no.value.id) in resultados:
            erros.append(f"{rel}:{no.lineno}: {nome}: recorte do resultado em Python, use LIMIT/OFFSET")
    for grupo in blocos.values():
        if len(grupo) > 1:
            erros.append(f"{rel}:{min(grupo)[0]}: {grupo[0][1]}: leituras no mesmo bloco {sorted(x[0] for x in grupo)}")
    return erros


def main():
    fontes = [p for p in arquivos(RAIZ) if p.suffix in (".py", ".pse")]
    fontes.extend((RAIZ / "sql").rglob("*.sql"))
    erros = []
    for path in sorted(fontes):
        erros.extend(verificar(path.relative_to(RAIZ).as_posix(), path.read_text(encoding="utf-8")))
    return terminar(erros, f"{len(fontes)} arquivos verificados para o contrato de leitura SQL.")


if __name__ == "__main__":
    sys.exit(main())
