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
_PUBLICACOES = ContextVar("publicacoes_pendentes", default=None)


def confirmacao_pendente(conn):
    return _ATOMICA.get() is conn


@contextmanager
def operacao_atomica(conn):
    """Concentra a confirmação de uma operação que usa várias rotinas de escrita."""
    token = _ATOMICA.set(conn)
    publicacoes = set()
    pendentes = _PUBLICACOES.set(publicacoes)
    try:
        with transacao(conn):
            if not e_postgres(conn) and not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            yield
        if conn in publicacoes:
            _atualizar_projecoes_publicadas(conn)
    finally:
        _PUBLICACOES.reset(pendentes)
        _ATOMICA.reset(token)


def confirmar_publicacao(conn, publicada):
    confirmar(conn)
    if not publicada or not e_postgres(conn):
        return
    if confirmacao_pendente(conn):
        _PUBLICACOES.get().add(conn)
    else:
        _atualizar_projecoes_publicadas(conn)


def _atualizar_projecoes_publicadas(conn):
    from .atualizacoes import evento

    try:
        with transacao(conn):
            # Capture a revisão antes dos dados. Se uma decisão for confirmada
            # durante a atualização, a próxima leitura usará a origem ao vivo.
            conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY REVISAO_IDENTIDADE_PUBLICADA")
            conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY IDENTIDADE_PONTO_PUBLICADA")
            conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY IDENTIDADE_EQUIPAMENTO_PUBLICADA")
            conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY COBERTURA_PONTO_PUBLICADA")
    except Exception as exc:
        # A publicação já está confirmada. A consulta continua
        # usando as regras ao vivo se as revisões não coincidirem.
        evento("cobertura.atualizacao_erro", erro=str(exc))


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


class _SQLite(sqlite3.Connection):
    """Capacidades da base aberta, atualizadas também ao migrar nesta conexão."""

    def reconhecer_esquema(self):
        self.publicacao, self.cobertura, self.aliases = map(bool, self.execute("""
            SELECT EXISTS (SELECT 1 FROM pragma_table_info('PONTO_FISCALIZACAO')
                           WHERE name='procedencia'),
                   EXISTS (SELECT 1 FROM sqlite_master WHERE name='COBERTURA_PONTO_ATUAL'),
                   EXISTS (SELECT 1 FROM sqlite_master WHERE name='EQUIPAMENTO_ALIAS')
        """).fetchone())


def publicacao(conn):
    if isinstance(conn, _SQLite):
        return conn.publicacao
    return e_postgres(conn) or any(
        c[1] == "procedencia" for c in conn.execute("PRAGMA table_info(PONTO_FISCALIZACAO)"))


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
    con = sqlite3.connect(path, uri=uri, factory=_SQLite)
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
    con.reconhecer_esquema()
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


def esquema_carregado(conn, *, migracoes=None):
    if not e_postgres(conn):
        return scalar(conn, """SELECT COUNT(*) FROM sqlite_master WHERE type='table'
            AND upper(name) IN ('UF','PONTO_FISCALIZACAO','RECURSO_LICENCA')""") == 3
    sql = """SELECT count(*)=3 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=current_schema() AND c.relkind IN ('r','p')
        AND c.relname IN ('uf','ponto_fiscalizacao','recurso_licenca')"""
    if migracoes is None:
        return scalar(conn, sql)
    return scalar(conn, f"""SELECT ({sql}) AND
        ARRAY(SELECT versao FROM MIGRACAO_GOVERNANCA ORDER BY versao)=CAST(? AS TEXT[])""",
        [sorted(migracoes)])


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
    # Evite consumir a sequência de um domínio já cadastrado ao reaplicar.
    sql = " UNION ALL ".join(f"SELECT '{tabela}', {chave} FROM {tabela}" for tabela, chave, _, _ in catalogos)
    cadastrados = set(map(tuple, conn.execute(sql)))
    for tabela, chave, texto, itens in catalogos:
        for codigo, descricao in itens:
            if (tabela, codigo) not in cadastrados:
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


def entrada_ids(conn, ids):
    """Relação de entrada parametrizada, sem dividir a leitura em páginas."""
    valores = sorted(set(ids))
    if e_postgres(conn):
        tipo = "TEXT" if valores and isinstance(valores[0], str) else "BIGINT"
        return f"SELECT unnest(CAST(? AS {tipo}[])) AS id", (valores,)
    return "SELECT value AS id FROM json_each(?)", (json.dumps(valores),)


def consultar_ids(conn, sql, ids, params=()):
    if not ids:
        return
    entrada, valores = entrada_ids(conn, ids)
    yield from conn.execute(sql.format(ids=entrada), (*valores, *params))


def query_one(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()


def scalar(conn, sql, params=()):
    row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]


# Fora do padrão "id", use a PK declarada, inclusive em associações.
# O teste do catálogo confere a ordem contra os dois DDLs sem consultar
# o catálogo em tempo de execução a cada INSERT.
_CHAVES_ESPECIAIS = {
    "AVALIACAO_CANDIDATO": "candidato_id, escopo",
    "BLOQUEADOR_CANDIDATO": "candidato_id, escopo, codigo",
    "CONTEUDO_ARTEFATO": "hash_sha256",
    "DECISAO_DUPLICIDADE_APLICACAO": "decisao_id",
    "DECISAO_DUPLICIDADE_EQUIPAMENTO": "decisao_id, registro_id, equipamento_id",
    "DECISAO_DUPLICIDADE_PONTO": "decisao_id, registro_id, ponto_id",
    "DOCUMENTO_EQUIPAMENTO": "documento_id, equipamento_id",
    "DOCUMENTO_OPERACAO": "documento_id, operacao_id",
    "DOCUMENTO_PONTO": "documento_id, ponto_id",
    "DOCUMENTO_TRECHO": "documento_id, trecho_id",
    "DOCUMENTO_VERIFICACAO": "documento_id, verificacao_id",
    "EQUIPAMENTO_ALIAS": "alias_id",
    "EXECUCAO_ARTEFATO": "execucao_id",
    "IDENTIDADE_COLETA_PONTO": "fonte_id, chave",
    "IDENTIFICADOR_GRAFIA": "identificador_id",
    "INSTALACAO_FAIXA": "instalacao_id, faixa_id",
    "INTERCAMBIO_TIPO_INSTANCIA": "instancia_uuid, tipo",
    "LIMITE_VELOCIDADE_REVISAO": "limite_id",
    "MUNICIPIO": "codigo_ibge",
    "OPERACAO_EQUIPAMENTO": "operacao_id, equipamento_id",
    "OPERACAO_FAIXA": "operacao_id, faixa_id",
    "PAYLOAD_FONTE": "hash_registro",
    "RECORRENCIA_DIA": "recorrencia_id, dia_semana, hora_inicio",
    "SNAPSHOT_RECURSO": "snapshot_id, artefato_id",
    "TRASEIRO_EVENTO": "seq",
    "TRASEIRO_INSTANCIA": "uuid",
    "TRASEIRO_LOCAL": "singleton",
    "TRASEIRO_PONTO_PENDENTE": "ponto_id",
    "TRECHO_MUNICIPIO": "trecho_id, municipio_id",
    "TRECHO_VERTICE": "trecho_id, ordem",
    "TRIAGEM_CANDIDATO": "candidato_id",
    "UF": "sigla",
    "VELOCIDADE_NOMINAL_INSTRUMENTO": "registro_id, velocidade_kmh",
    "VIA_UF": "via_id, uf_sigla",
    "VINCULO_REGISTRO_EQUIPAMENTO": "registro_id, equipamento_id",
    "VINCULO_REGISTRO_OPERACAO": "registro_id, operacao_id",
    "VINCULO_REGISTRO_PONTO": "registro_id, ponto_id",
    "VINCULO_REGISTRO_TRECHO": "registro_id, trecho_id",
    "VINCULO_REGISTRO_VERIFICACAO": "registro_id, verificacao_id",
}


def insert(conn, tabela, dados):
    """Insira uma linha e retorne sua chave (tupla se composta)."""
    cols = list(dados.keys())
    placeholders = ", ".join("?" for _ in cols)
    sql = "INSERT INTO %s (%s) VALUES (%s)" % (tabela, ", ".join(cols), placeholders)
    valores = [dados[c] for c in cols]
    chave = _CHAVES_ESPECIAIS.get(tabela.upper(), "id")
    if chave == "id" and not e_postgres(conn):
        return conn.execute(sql, valores).lastrowid
    if "," in chave:
        row = conn.execute(sql + " RETURNING " + chave, valores).fetchone()
        return tuple(row) if row is not None else None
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
        tabelas = {r[0] for r in conn.execute("SELECT upper(name) FROM sqlite_master WHERE type='table'")}
        if "PAYLOAD_FONTE" in tabelas:
            conn.execute("UPDATE PAYLOAD_FONTE AS p SET payload_original=anonimizar_payload(payload_original) WHERE "
                         + PAYLOAD_PRIVADO_ESPELHO.format(prefixo=""))
        for tabela in SEM_LINHAS_ESPELHO:
            if tabela.upper() in tabelas:
                conn.execute(f"DELETE FROM {tabela}")
        for tabela, campos in CAMPOS_PRIVADOS_ESPELHO.items():
            if tabela.upper() in tabelas:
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


def inserir_lote_relacional(conn, tabela, colunas, tipos, linhas):
    """Grave fatos em lote sem duplicar chaves, nos dois motores."""
    if not linhas:
        return
    prefixo = f"INSERT INTO {tabela} ({', '.join(colunas)})"
    if e_postgres(conn):
        arrays = ", ".join(f"CAST(? AS {tipo}[])" for tipo in tipos)
        conn.execute(f"{prefixo} SELECT * FROM unnest({arrays}) ON CONFLICT DO NOTHING",
                     [list(c) for c in zip(*linhas)])
    else:
        params = ", ".join("?" for _ in colunas)
        conn.executemany(f"{prefixo} VALUES ({params}) ON CONFLICT DO NOTHING", linhas)


def inserir_documentos(conn, artefato_id, documentos):
    """Grave evidências já validadas, preservando a ordem e conferindo colisões."""
    for inicio in range(0, len(documentos), 500):
        lote = documentos[inicio:inicio + 500]
        inserir_lote_relacional(conn, "PAYLOAD_FONTE",
            ("hash_registro", "payload_original", "uf_publicada_sigla", "serie_cadastral"),
            ("text", "text", "text", "text"),
            [(h, texto, *_metadados_payload(texto)) for _, h, texto in lote])
        inserir_lote_relacional(conn, "REGISTRO_FONTE",
            ("artefato_id", "numero_ordem", "identificador_na_fonte", "hash_registro", "status_validacao"),
            ("bigint", "integer", "text", "text", "text"),
            [(artefato_id, i, identificador, h, "documental")
             for i, (identificador, h, _) in enumerate(lote, inicio)])
    gravados = conn.execute("""
        SELECT r.identificador_na_fonte, r.hash_registro, p.payload_original
        FROM REGISTRO_FONTE r JOIN PAYLOAD_FONTE p ON p.hash_registro=r.hash_registro
        WHERE r.artefato_id=? AND r.numero_ordem>=0 AND r.numero_ordem<?
          AND r.status_validacao='documental' ORDER BY r.numero_ordem
    """, (artefato_id, len(documentos)))
    from itertools import zip_longest
    if any(atual != esperado for atual, esperado in zip_longest(map(tuple, gravados), documentos)):
        raise ErroIntegridade("Os documentos gravados divergem dos registros da fonte.")
