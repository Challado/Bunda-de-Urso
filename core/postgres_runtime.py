"""Adaptação do contrato de acesso do Radar para PostgreSQL."""

from datetime import date, datetime, time
from decimal import Decimal
from functools import lru_cache
import re

from . import caminhos


class Linha(tuple):
    """Uma linha consultável por posição ou pelo nome da coluna."""

    def __new__(cls, valores, nomes):
        linha = super().__new__(cls, valores)
        linha._nomes = nomes
        return linha

    def keys(self):
        return self._nomes

    def __getitem__(self, item):
        if isinstance(item, str):
            try:
                item = self._nomes.index(item)
            except ValueError as exc:
                raise IndexError(item) from exc
        return super().__getitem__(item)


def _valor(valor):
    if isinstance(valor, tuple):
        return tuple(map(_valor, valor))
    if isinstance(valor, (date, datetime, time)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return float(valor)
    return valor


def _linhas(cur):
    nomes = tuple(col.name for col in cur.description or ())
    return lambda valores: Linha(map(_valor, valores), nomes)


@lru_cache(maxsize=1024)
def _parametros(comando):
    texto = comando.replace("%", "%%")
    return re.sub(r"""'(?:''|[^'])*'|"(?:""|[^"])*"|\?""",
                  lambda m: "%s" if m[0] == "?" else m[0], texto)


def conectar(conector, leitura=False, opcoes=None, timeout_ms=None):
    """Abra a base configurada. Falhas não selecionam outro banco."""
    from psycopg import ClientCursor, Cursor as CursorServidor, IntegrityError
    from .db import ErroIntegridade

    class Cursor(ClientCursor):
        def execute(self, query, params=None, **kwargs):
            if isinstance(query, str):
                if re.match(r"\s*INSERT OR IGNORE INTO\b", query, re.I):
                    query = re.sub(r"\bINSERT OR IGNORE INTO\b", "INSERT INTO", query,
                                   count=1, flags=re.I).rstrip().rstrip(";")
                    partes = re.split(r"\s+RETURNING\s+", query, maxsplit=1, flags=re.I)
                    query = partes[0] + " ON CONFLICT DO NOTHING"
                    if len(partes) == 2:
                        query += " RETURNING " + partes[1]
                if params:
                    query = _parametros(query)
            try:
                if self.format:
                    # ClientCursor só lê texto. Preserve o mesmo vínculo seguro
                    # de parâmetros e peça ao driver as colunas binárias.
                    comando = self.mogrify(query, params) if params else query
                    return CursorServidor(self.connection).execute(comando, binary=True, **kwargs)
                return super().execute(query, params or None, **kwargs)
            except IntegrityError as exc:
                # Os chamadores desfazem a unidade de trabalho ou o savepoint.
                raise ErroIntegridade(f"Restrição PostgreSQL ({exc.sqlstate}).") from None

    parametros = dict(caminhos.postgres() if opcoes is None else opcoes)
    esquema = parametros.pop("esquema")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", esquema):
        raise ValueError("Nome de esquema PostgreSQL inválido.")
    options = [parametros.pop("options", ""), f"-c search_path={esquema}", "-c TimeZone=UTC"]
    if timeout_ms is not None:
        options.append(f"-c statement_timeout={int(timeout_ms)}")
    if leitura:
        options += ["-c default_transaction_read_only=on",
                    r"-c default_transaction_isolation=repeatable\ read"]
    conn = conector(**parametros, cursor_factory=Cursor, row_factory=_linhas,
                    options=" ".join(filter(None, options)), autocommit=False)
    conn._radar_esquema_leitura = esquema if leitura else None
    return conn
