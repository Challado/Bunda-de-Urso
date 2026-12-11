# -*- coding: utf-8 -*-
"""Acesso ao banco configurado, inicializacao do esquema e
helpers de consulta parametrizada (spec 3.2, 15).

Nenhum SQL e montado por concatenacao de valores do usuario: sempre
parametrizado.
"""
import json
import os
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, unquote

from . import config, caminhos
from .contexto_api import _LOCAL
from . import domains as _domains


ErroIntegridade = sqlite3.IntegrityError


def postgres_ativo():
    return caminhos.motor_banco() == "postgres"


@contextmanager
def transacao(conn):
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


_ATOMICA = ContextVar("transacao_atomica", default=None)


def confirmacao_pendente(conn):
    return _ATOMICA.get() is conn


@contextmanager
def operacao_atomica(conn):
    """Concentra a confirmação de uma operação que usa várias rotinas de escrita."""
    token = _ATOMICA.set(conn)
    try:
        with transacao(conn):
            if not e_postgres(conn) and not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            yield
    finally:
        _ATOMICA.reset(token)


def confirmar(conn):
    if not confirmacao_pendente(conn):
        conn.commit()


def _servico_postgres(path, *, leitura=False, timeout_ms=None):
    from .postgres_runtime import conectar

    if path is not None:
        raise ValueError("Uma instalação PostgreSQL usa o banco de radar.conf, sem arquivo --db.")
    return conectar(connect_postgres, leitura=leitura, timeout_ms=timeout_ms)


def connect(path=None, *, uri=False, leitura=False, timeout_ms=None):
    if postgres_ativo():
        return _servico_postgres(path, leitura=leitura, timeout_ms=timeout_ms)
    if leitura:
        conn = connect_sqlite_readonly(path or caminhos.banco())
        conn.execute("BEGIN")
        return conn
    return connect_sqlite(path, uri=uri)


def connect_sqlite(path=None, *, uri=False):
    """Abre conexao SQLite com foreign_keys=ON e Row factory."""
    path = path or config.DB_PATH
    path = os.fspath(path)
    if _LOCAL.get() and not caminhos._LEGADO.get() and path != ":memory:":
        if uri:
            partes = urlsplit(path)
            if partes.scheme != "file" or partes.netloc not in ("", "localhost"):
                raise ValueError("O banco deve ser um arquivo local dentro de dados.dir.")
            destino = caminhos.dentro_dados(unquote(partes.path), "banco", base=config.DATA_DIR)
            path = Path(destino).as_uri() + ("?" + partes.query if partes.query else "")
        else:
            path = caminhos.dentro_dados(path, "banco", base=config.DATA_DIR)
    readonly = uri and parse_qs(urlsplit(path).query).get("mode") == ["ro"]
    if path != ":memory:" and not uri:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    con = sqlite3.connect(path, uri=uri)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    # Leitor (web) e escritor (coletor) ao mesmo tempo: WAL deixa a leitura
    # nao travar na escrita e o busy_timeout evita "database is locked".
    if not readonly:
        try:
            con.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:                              # pragma: no cover
            pass
    con.execute("PRAGMA busy_timeout = 5000")
    return con


def connect_existing(path=None):
    """Escrita no banco existente; nunca cria uma base vazia por engano."""
    if postgres_ativo():
        return _servico_postgres(path)
    return connect_sqlite(Path(path or caminhos.banco()).resolve(strict=True).as_uri() + "?mode=rw", uri=True)


def connect_readonly(path=None):
    """Leitura sem criar arquivos, alterar journal ou aceitar fallback de escrita."""
    if postgres_ativo():
        return _servico_postgres(path, leitura=True)
    return connect_sqlite_readonly(path or caminhos.banco())


def connect_sqlite_readonly(path):
    return connect_sqlite(Path(path).resolve(strict=True).as_uri() + "?mode=ro", uri=True)


def connect_postgres(**parametros):
    """Abra PostgreSQL com o Psycopg 3 instalado."""
    import psycopg

    if parametros.get("sslrootcert") == "system":
        parametros["sslrootcert"] = caminhos.certificado_postgres()
    return psycopg.connect(**parametros)


def e_postgres(conn):
    return not isinstance(conn, sqlite3.Connection)


def limite_sql(conn, limite):
    """Representação SQL de um limite de linhas, com zero para todos."""
    return limite or (None if e_postgres(conn) else -1)


def _catalogo_leitura(conn):
    esquema = getattr(conn, "_radar_esquema_leitura", None)
    if esquema is None:
        return None
    catalogo = getattr(conn, "_radar_catalogo", None)
    if catalogo is None:
        # Uma vez por conexão de leitura. O catálogo e as consultas veem o
        # mesmo snapshot. Conexões de DDL continuam consultando o estado atual.
        linhas = list(conn.execute("""
            SELECT c.relname, array_agg(a.attname::text ORDER BY a.attnum)
            FROM pg_namespace n
            LEFT JOIN pg_class c ON c.relnamespace=n.oid AND c.relkind IN ('r','p')
            LEFT JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
            WHERE n.nspname=? AND has_schema_privilege(n.oid, 'USAGE')
            GROUP BY c.relname
        """, (esquema,)))
        if not linhas:
            raise RuntimeError("Esquema PostgreSQL ausente ou inacessível. Execute o migrador primeiro.")
        catalogo = {nome: tuple(colunas) for nome, colunas in linhas if nome is not None}
        conn._radar_catalogo = catalogo
    return catalogo


def tabela_existe(conn, tabela):
    if e_postgres(conn):
        catalogo = _catalogo_leitura(conn)
        if catalogo is not None:
            return tabela.lower() in catalogo
        return bool(scalar(conn, "SELECT to_regclass(?) IS NOT NULL", (tabela.lower(),)))
    return bool(scalar(conn, "SELECT 1 FROM sqlite_master WHERE type='table' AND upper(name)=?", (tabela.upper(),)))


def colunas(conn, tabela):
    if e_postgres(conn):
        catalogo = _catalogo_leitura(conn)
        if catalogo is not None:
            return list(catalogo.get(tabela.lower(), ()))
        return [r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema=current_schema() AND table_name=? ORDER BY ordinal_position",
            (tabela.lower(),))]
    return [r[0] for r in conn.execute("SELECT name FROM pragma_table_info(?)", (tabela,))]


def esquema_carregado(conn):
    return all(tabela_existe(conn, t) for t in ("UF", "PONTO_FISCALIZACAO", "RECURSO_LICENCA"))


def init_db(conn, schema_path=None):
    """Cria o esquema canonico (se ainda nao existir) e carrega dominios.

    Idempotente: pode ser chamada a cada passada do coletor sem recriar nada.
    """
    if confirmacao_pendente(conn):
        return
    if e_postgres(conn):
        if not esquema_carregado(conn):
            raise RuntimeError("Banco PostgreSQL ainda não preparado pelo migrador.")
        seed_dominios(conn)
        return
    schema_path = schema_path or config.SCHEMA_SQLITE
    if not esquema_carregado(conn):
        with open(schema_path, "r", encoding="utf-8") as f:
            script = f.read()
        # Uma transacao so: sem isso cada CREATE TABLE vira um COMMIT/fsync
        # proprio e a carga do esquema passa de ~9 s para ~0,1 s.
        conn.executescript("BEGIN;\n" + script + "\nCOMMIT;")
    seed_dominios(conn)
    conn.commit()


def seed_dominios(conn):
    """Carga idempotente dos catalogos e das UFs."""
    catalogos = [("UF", "sigla", "nome", _domains.UFS)]
    catalogos.extend((tabela, "codigo", COLUNA_TEXTO_DOMINIO.get(tabela, "descricao"), itens)
                    for tabela, itens in _domains.DOMINIOS.items())
    for tabela, chave, texto, itens in catalogos:
        existentes = {linha[0] for linha in conn.execute(f"SELECT {chave} FROM {tabela}")}
        for codigo, descricao in itens:
            if codigo not in existentes:
                conn.execute(f"INSERT INTO {tabela} ({chave}, {texto}) VALUES (?, ?) ON CONFLICT DO NOTHING",
                             (codigo, descricao))
    conn.commit()


# Catalogos cujo texto descritivo mora em `nome` (nao em `descricao`).
COLUNA_TEXTO_DOMINIO = {
    "LICENCA_DADOS": "nome",
    "NATUREZA_FONTE": "nome",
}


def domain_id(conn, tabela, codigo, criar=True):
    """Resolve PK de um dominio por codigo (opcionalmente cria)."""
    cur = conn.execute("SELECT id FROM %s WHERE codigo = ?" % tabela, (codigo,))
    row = cur.fetchone()
    if row is not None:
        return row[0]
    if not criar:
        return None
    col = COLUNA_TEXTO_DOMINIO.get(tabela, "descricao")
    return insert(conn, tabela, {"codigo": codigo, col: codigo})


# --- helpers de consulta -------------------------------------------------

def query_all(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def consultar_ids(conn, sql, ids, params=()):
    """Executa um SELECT em lotes, inclusive em SQLite com limite de 999 parâmetros."""
    ids = sorted(set(ids))
    for inicio in range(0, len(ids), 500):
        lote = ids[inicio:inicio + 500]
        yield from conn.execute(sql.format(ids=','.join('?' for _ in lote)), (*lote, *params))


def query_one(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()


def scalar(conn, sql, params=()):
    row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


def insert(conn, tabela, dados):
    """INSERT parametrizado a partir de dict coluna->valor. Retorna PK."""
    cols = list(dados.keys())
    placeholders = ", ".join("?" for _ in cols)
    sql = "INSERT INTO %s (%s) VALUES (%s)" % (tabela, ", ".join(cols),
                                               placeholders)
    valores = [dados[c] for c in cols]
    if not e_postgres(conn):
        return conn.execute(sql, valores).lastrowid
    chave = {"TRASEIRO_EVENTO": "seq", "MUNICIPIO": "codigo_ibge"}.get(tabela.upper(), "id")
    return inserir_id(conn, sql, valores, chave)


def inserir_id(conn, sql, params, chave="id"):
    row = conn.execute(sql + " RETURNING " + chave, params).fetchone()
    return row[0] if row is not None else None


def upsert_lookup(conn, tabela, chave_cols, chave_vals, extra=None):
    """Retorna PK existente ou insere (usado para entidades sem PK surrogate
    natural, ex.: VIA por (tipo_via_id, codigo))."""
    partes = [(f"{c} IS NULL" if v is None else f"{c} = ?") for c, v in zip(chave_cols, chave_vals)]
    where = " AND ".join(partes)
    row = conn.execute("SELECT id FROM %s WHERE %s" % (tabela, where),
                       [v for v in chave_vals if v is not None]).fetchone()
    if row is not None:
        return row[0]
    dados = dict(zip(chave_cols, chave_vals))
    if extra:
        dados.update(extra)
    return insert(conn, tabela, dados)


def verificar_integridade(conn):
    if e_postgres(conn):
        if not esquema_carregado(conn):
            raise RuntimeError("Esquema PostgreSQL ausente.")
        nao_validadas = scalar(conn, """
            SELECT count(*) FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
            WHERE t.relnamespace=current_schema()::regnamespace AND NOT c.convalidated
        """)
        if nao_validadas:
            raise RuntimeError("O banco tem restrições ainda não validadas.")
    elif scalar(conn, "PRAGMA integrity_check") != "ok" or conn.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("Banco SQLite com problemas de integridade.")


# Expressões SQL portáveis, usadas na cópia SQLite e na projeção PostgreSQL.
# IDs ficam disponíveis para preservar chaves estrangeiras de auditoria.
CAMPOS_PRIVADOS_ESPELHO = {
    "usuario": {"login": "'usuario-' || CAST(id AS TEXT)", "nome": "NULL", "email": "NULL",
                "senha_hash": "'anonimizado'", "senha_salt": "'anonimizado'", "ativo": "0",
                "ultimo_login": "NULL"},
    "api_token": {"nome": "'token-' || CAST(id AS TEXT)", "dono": "NULL", "prefixo": "'omitido'",
                  "valor_hash": "'anonimizado-' || CAST(id AS TEXT)", "revogado_em": "criado_em",
                  "ultimo_uso": "NULL", "observacoes": "NULL"},
    "submissao_publica": {"ip": "NULL", "user_agent": "NULL", "contato": "NULL"},
    "radar_alteracao": {"ip": "NULL", "quem_rotulo": "NULL", "campos_json":
                      "CASE WHEN campos_json LIKE '%submissao_publica%' THEN NULL ELSE campos_json END"},
}
SEM_LINHAS_ESPELHO = frozenset({"sessao"})


# Alias p identifica o documento corrente nos dois motores. Se houver
# qualquer vínculo não oficial, proteja o documento compartilhado também.
PAYLOAD_PRIVADO_ESPELHO = """
EXISTS (
    SELECT 1 FROM {prefixo}registro_fonte r
    JOIN {prefixo}artefato_coleta a ON a.id=r.artefato_id
    JOIN {prefixo}recurso_fonte rf ON rf.id=a.recurso_id
    JOIN {prefixo}fonte f ON f.id=rf.fonte_id
    JOIN {prefixo}natureza_fonte n ON n.id=f.natureza_id
    WHERE r.hash_registro=p.hash_registro AND n.codigo<>'oficial'
)
"""


def anonimizar_espelho_sqlite(conn):
    from .privacidade import anonimizar_payload

    conn.create_function("anonimizar_payload", 1, anonimizar_payload, deterministic=True)
    with transacao(conn):
        if tabela_existe(conn, "PAYLOAD_FONTE"):
            conn.execute("UPDATE PAYLOAD_FONTE AS p SET payload_original=anonimizar_payload(payload_original) WHERE "
                         + PAYLOAD_PRIVADO_ESPELHO.format(prefixo=""))
        for tabela in SEM_LINHAS_ESPELHO:
            if tabela_existe(conn, tabela):
                conn.execute(f"DELETE FROM {tabela}")
        for tabela, campos in CAMPOS_PRIVADOS_ESPELHO.items():
            if tabela_existe(conn, tabela):
                atribuicoes = ", ".join(f"{campo}={valor}" for campo, valor in campos.items())
                conn.execute(f"UPDATE {tabela} SET {atribuicoes}")
        verificar_integridade(conn)
    conn.execute("VACUUM")


def backup_operacional(pasta, nome, origem=None, *, espelho=False):
    """Backup do motor configurado com publicação atômica."""
    from contextlib import closing
    from tempfile import NamedTemporaryFile

    pasta = Path(pasta)
    postgres = postgres_ativo()
    if postgres:
        from . import postgres_backup

    saida = pasta / (nome + (postgres_backup.SUFIXO if postgres else ".sqlite3"))
    with NamedTemporaryFile(dir=pasta, delete=False) as arq:
        temporario = Path(arq.name)
    try:
        with closing(connect_readonly(origem)) as fonte:
            if postgres:
                fonte.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            verificar_integridade(fonte)
            if postgres:
                postgres_backup.exportar(fonte, caminhos.postgres()["esquema"], temporario, espelho=espelho)
            else:
                with closing(connect_sqlite(temporario)) as copia:
                    fonte.backup(copia)
                    copia.execute("PRAGMA journal_mode=DELETE")
                    if espelho:
                        anonimizar_espelho_sqlite(copia)
        os.link(temporario, saida)
        return saida
    finally:
        temporario.unlink(missing_ok=True)


def backup_manutencao(origem, tarefa):
    from datetime import datetime, timezone

    pasta = Path(caminhos.dentro_dados("backups/manutencao", "backup de manutenção"))
    pasta.mkdir(parents=True, mode=0o700, exist_ok=True)
    agora = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return backup_operacional(pasta, f"{tarefa}-{agora}", origem)


_SIGLAS_UF = frozenset(sigla for sigla, _ in _domains.UFS)


def _metadados_payload(texto):
    try:
        dados = json.loads(texto)
    except (TypeError, ValueError, RecursionError):
        return None, None
    if not isinstance(dados, dict):
        return None, None
    siglas = {}
    for chave, valor in dados.items():
        sigla = valor.strip().upper() if isinstance(valor, str) else None
        if sigla in _SIGLAS_UF:
            siglas[chave.strip().lower()] = sigla
    uf = next((siglas[chave] for chave in ("uf", "sigla uf", "siglauf", "estado uf", "uf_sigla")
               if chave in siglas), None)
    serie = dados.get("NumeroSerie")
    if type(serie) not in (str, int, float) or not serie:
        serie = dados.get("EQUIPAMENTO")
    return uf, (str(serie).strip().upper() or None) if type(serie) in (str, int, float) else None


def inserir_registro_fonte(conn, dados):
    """Guarda o documento pelo hash e liga o registro ao documento original."""
    dados = dict(dados)
    texto = dados.pop("payload_original")
    hash_registro = dados["hash_registro"]
    uf, serie = _metadados_payload(texto)
    gravado = scalar(conn, "INSERT INTO PAYLOAD_FONTE "
                     "(hash_registro, payload_original, uf_publicada_sigla, serie_cadastral) "
                     "VALUES (?,?,?,?) ON CONFLICT (hash_registro) DO NOTHING RETURNING hash_registro",
                     (hash_registro, texto, uf, serie))
    if gravado is None and scalar(conn, "SELECT payload_original FROM PAYLOAD_FONTE WHERE hash_registro=?",
                                  (hash_registro,)) != texto:
        raise ErroIntegridade("Um hash de registro aponta para dois documentos diferentes.")
    return insert(conn, "REGISTRO_FONTE", dados)


def registrar_erro_validacao(conn, registro_id, execucao_id, codigo, descricao, *, campo=None, severidade="erro"):
    from datetime import datetime, timezone

    insert(conn, "ERRO_VALIDACAO", {
        "registro_id": registro_id, "execucao_id": execucao_id, "campo_origem": campo,
        "codigo_erro": codigo, "descricao": descricao[:500], "severidade": severidade,
        "registrado_em": datetime.now(timezone.utc).isoformat(),
    })


def registrar_velocidades_nominais(conn, registro_id, velocidades):
    for velocidade in velocidades:
        if velocidade > 0:
            conn.execute("INSERT INTO VELOCIDADE_NOMINAL_INSTRUMENTO (registro_id,velocidade_kmh) "
                         "VALUES (?,?) ON CONFLICT DO NOTHING", (registro_id, velocidade))


def guardar_conteudo_artefato(conn, digest, tamanho):
    gravado = scalar(conn, "INSERT INTO CONTEUDO_ARTEFATO (hash_sha256,bytes_arquivo) VALUES (?,?) "
                     "ON CONFLICT (hash_sha256) DO NOTHING RETURNING bytes_arquivo", (digest, tamanho))
    if gravado is None and scalar(conn, "SELECT bytes_arquivo FROM CONTEUDO_ARTEFATO WHERE hash_sha256=?",
                                  (digest,)) != tamanho:
        raise ErroIntegridade("Um hash de artefato aponta para dois tamanhos diferentes.")


def inserir_artefato(conn, dados):
    dados = dict(dados)
    guardar_conteudo_artefato(conn, dados["hash_sha256"], dados.pop("bytes_arquivo"))
    return insert(conn, "ARTEFATO_COLETA", dados)


def preparar_resumo_cobertura(conn):
    # SQLite já serializa a publicação com os demais escritores. No PostgreSQL
    # o gatilho de invalidação toma o lock compartilhado antes de cada escrita.
    # Uma publicação concorrente deixa o resumo ausente para a leitura ao vivo.
    if not tabela_existe(conn, "MIGRACAO_GOVERNANCA") or not scalar(conn,
            "SELECT 1 FROM MIGRACAO_GOVERNANCA WHERE versao='0024'"):
        return False
    return travar_projecoes(conn)


def travar_projecoes(conn):
    return not e_postgres(conn) or scalar(conn, "SELECT pg_try_advisory_xact_lock(792078962)")


def projecoes_validas(conn):
    if not tabela_existe(conn, "PROJECAO_CONSULTA_INVALIDA"):
        return set()
    invalidas = {r[0] for r in conn.execute("""
        SELECT 'identidade' WHERE EXISTS (
            SELECT 1 FROM PROJECAO_CONSULTA_INVALIDA WHERE nome='identidade'
        )
        UNION ALL
        SELECT 'uf_cadastral' WHERE EXISTS (
            SELECT 1 FROM PROJECAO_CONSULTA_INVALIDA WHERE nome='uf_cadastral'
        )
    """)}
    return {"identidade", "uf_cadastral"} - invalidas


def gravar_projecao_identidade(conn, grupos, aliases_legados, separacoes):
    def substituir(tabela, colunas, tipos, linhas):
        conn.execute(f"DELETE FROM {tabela}")
        if not linhas:
            return
        prefixo = f"INSERT INTO {tabela} ({colunas})"
        if e_postgres(conn):
            arrays = ", ".join(f"CAST(? AS {tipo}[])" for tipo in tipos)
            conn.execute(f"{prefixo} SELECT * FROM unnest({arrays})", [list(c) for c in zip(*linhas)])
        else:
            params = ", ".join("?" for _ in tipos)
            conn.executemany(f"{prefixo} VALUES ({params})", linhas)

    substituir("CANONICO_ENTIDADE", "tipo, entidade_id, canonico_id", ("text", "bigint", "bigint"),
               [(tipo, eid, cid) for tipo, por_cid in grupos.items()
                for cid, membros in por_cid.items() for eid in membros])
    substituir("CANONICO_ALIAS_EQUIPAMENTO", "alias_id, canonico_id", ("bigint", "bigint"),
               list(aliases_legados.items()))
    substituir("SEPARACAO_CANONICA", "tipo, canonico_a, canonico_b", ("text", "bigint", "bigint"),
               [(tipo, a, b) for tipo, pares in separacoes.items() for a, b in pares])
    marcar_projecao_valida(conn, "identidade")


def marcar_projecao_valida(conn, nome):
    conn.execute("DELETE FROM PROJECAO_CONSULTA_INVALIDA WHERE nome=?", (nome,))


def limpar_invalidacoes_projecoes(conn):
    conn.execute("DELETE FROM PROJECAO_CONSULTA_INVALIDA")


def gravar_uf_cadastral(conn, sql):
    conn.execute("DELETE FROM UF_CADASTRAL_PUBLICADA")
    conn.execute(sql)
    marcar_projecao_valida(conn, "uf_cadastral")


def gravar_resumo_cobertura(conn, snapshot_id, resumo, calculado_em):
    conn.execute("""
        INSERT INTO COBERTURA_RESUMO (singleton, snapshot_id, valido_ate, resumo)
        VALUES (1, ?, (SELECT MIN(instante) FROM (
            SELECT MIN(inicio_em) AS instante FROM PONTO_ORGANIZACAO WHERE inicio_em>?
            UNION ALL
            SELECT MIN(fim_em) FROM PONTO_ORGANIZACAO WHERE fim_em>?
        ) transicoes), ?)
        ON CONFLICT (singleton) DO UPDATE SET snapshot_id=excluded.snapshot_id,
            valido_ate=excluded.valido_ate, resumo=excluded.resumo
    """, (snapshot_id, calculado_em, calculado_em, json.dumps(resumo, ensure_ascii=False)))



def ultimo_snapshot_cobertura(conn):
    return scalar(conn, """SELECT id FROM SNAPSHOT_PUBLICADO WHERE status='publicado'
                           ORDER BY publicado_em DESC,id DESC LIMIT 1""")

def ler_resumo_cobertura(conn, agora):
    resultado = query_one(conn, """
        SELECT snapshot_id, resumo FROM COBERTURA_RESUMO
        WHERE snapshot_id=(SELECT id FROM SNAPSHOT_PUBLICADO WHERE status='publicado'
                           ORDER BY publicado_em DESC, id DESC LIMIT 1)
          AND (valido_ate IS NULL OR valido_ate>?)
    """, (agora,))
    return (resultado[0], json.loads(resultado[1])) if resultado is not None else None


def gravar_pontos_cobertura(conn, sql, params):
    conn.execute("DELETE FROM COBERTURA_PONTO_RESUMO")
    conn.execute(sql + """
        INSERT INTO COBERTURA_PONTO_RESUMO (ponto_id, uf, municipio_id, esfera, classificacao)
        SELECT id, uf, municipio_id, esfera, classificacao FROM pontos
    """, params)


def limpar_resumo_cobertura(conn):
    conn.execute("DELETE FROM COBERTURA_RESUMO")
    conn.execute("DELETE FROM COBERTURA_PONTO_RESUMO")
    conn.commit()
