# -*- coding: utf-8 -*-
"""Governanca da ingestao do Radar Brasil (camada colaborativa).

Regra dura do dono: NADA escreve direto no banco por fora do app — toda
escrita passa pela API. Este modulo e o unico lugar que grava as tabelas de
governanca (USUARIO, API_TOKEN, SESSAO, RADAR_ALTERACAO, BLOQUEIO_GEOGRAFICO,
CORRESPONDENCIA_PONTO, SUBMISSAO_PUBLICA) e marca o estado do radar
(procedencia / verificacao_status / tombstone) em PONTO_FISCALIZACAO.

Camadas de confianca (especificacao aprovada 13/10/2026):
  - leitura aberta;
  - submissao publica entra como ``colaborativo`` NAO verificado e publica na
    hora; proximidade de ponto OFICIAL apenas sugere correspondencia para
    revisao; verificacao e substituicao exigem moderacao;
  - verificacao / edicao / remocao exigem sessao ou X-Api-Token de gestao;
  - remocao e TOMBSTONE (soft delete): a linha nunca e apagada.

O esquema desta camada vive em sql/migracoes/0001_governanca.*.sql e e
aplicado por ``aplicar_migracoes`` (aditivo e idempotente). Nao altera o
esquema canonico T01..T77 nem o init_db do projeto.
"""
import datetime
import hashlib
import hmac
import json
import math
import os
import secrets
import sqlite3
import urllib.parse

from . import config
from . import db as dbmod
from . import geo

# Nivel de privilegio por escopo/papel. contribuidor le a gestao mas nao
# altera; moderador verifica/edita/remove; admin gerencia usuarios, tokens e
# bloqueios.
NIVEL = {"contribuidor": 1, "moderador": 2, "admin": 3}
PAPEIS = ("admin", "moderador")
ESCOPOS = ("contribuidor", "moderador", "admin")
GOVERNANCA_VERSION = "0001"

COOKIE_SESSAO = "radar_sessao"

_TIPOS_ALTERACAO = ("criado", "editado", "verificado", "desabilitado",
                    "removido", "bloqueio_criado", "bloqueio_removido")


class GovernancaError(Exception):
    """Erro de dominio com codigo HTTP/codigo de erro para a API."""

    def __init__(self, status, codigo, mensagem, campo=None, detalhes=None):
        super().__init__(mensagem)
        self.status = status
        self.codigo = codigo
        self.mensagem = mensagem
        self.campo = campo
        self.detalhes = detalhes or []


def _agora():
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S+00:00")


def _agora_mais(segundos):
    return (datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(seconds=int(segundos))).strftime(
        "%Y-%m-%dT%H:%M:%S+00:00")


def _agora_menos(segundos):
    return (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(seconds=int(segundos))).strftime(
        "%Y-%m-%dT%H:%M:%S+00:00")


def _json(valor):
    return json.dumps(valor, ensure_ascii=False, separators=(",", ":"),
                      default=str)


# ---------------------------------------------------------------------------
# Esquema / migracoes versionadas
# ---------------------------------------------------------------------------
def _dir_migracoes():
    return os.path.join(config.SQL_DIR, "migracoes")


def migracoes_disponiveis():
    """Lista (versao, caminho) das migracoes SQLite, em ordem."""
    d = _dir_migracoes()
    if not os.path.isdir(d):
        return []
    saida = []
    for nome in sorted(os.listdir(d)):
        if not nome.endswith(".sqlite.sql"):
            continue
        versao = nome.split("_", 1)[0]
        saida.append((versao, os.path.join(d, nome)))
    return saida


def _colunas(conn, tabela):
    try:
        return set(dbmod.colunas(conn, tabela))
    except sqlite3.Error:
        return set()


def _aplicar_diretiva_coluna(conn, linha):
    """Aplica ``-- +COLUNA tabela coluna definicao`` (ALTER se faltar)."""
    partes = linha[len("-- +COLUNA"):].strip().split(None, 2)
    if len(partes) < 3:
        return
    tabela, coluna, definicao = partes
    if not tabela.isidentifier() or not coluna.isidentifier():
        return
    if coluna in _colunas(conn, tabela):
        return
    conn.execute("ALTER TABLE %s ADD COLUMN %s %s"
                 % (tabela, coluna, definicao))


def preparar_migracao(conn, texto):
    """Diretivas de coluna para bases novas e antigas; devolve SQL aplicavel."""
    linhas_sql = []
    incluir = True
    for linha in texto.splitlines():
        if linha.strip().startswith("-- +SE_COLUNA"):
            tabela, coluna = linha.strip().split()[2:]
            incluir = coluna in _colunas(conn, tabela)
        elif linha.strip() == "-- +FIM":
            incluir = True
        elif not incluir:
            continue
        elif linha.strip().startswith("-- +COLUNA"):
            _aplicar_diretiva_coluna(conn, linha.strip())
        else:
            linhas_sql.append(linha)
    return "\n".join(linhas_sql)


def aplicar_migracoes(conn):
    """Aplica as migracoes de governanca ainda nao executadas. Idempotente."""
    if dbmod.e_postgres(conn):
        if not dbmod.tabela_existe(conn, "MIGRACAO_GOVERNANCA"):
            raise RuntimeError("Migrações PostgreSQL ausentes. Execute o migrador.")
        aplicadas = {r[0] for r in conn.execute("SELECT versao FROM MIGRACAO_GOVERNANCA")}
        if aplicadas != {versao for versao, _ in migracoes_disponiveis()}:
            raise RuntimeError("O esquema PostgreSQL precisa ser atualizado antes do uso.")
        return conn
    if not dbmod.tabela_existe(conn, "MIGRACAO_GOVERNANCA"):
        conn.execute(
            "CREATE TABLE IF NOT EXISTS MIGRACAO_GOVERNANCA ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "versao TEXT NOT NULL UNIQUE, aplicada_em TEXT NOT NULL)")
    aplicadas = {r[0] for r in conn.execute(
        "SELECT versao FROM MIGRACAO_GOVERNANCA")}
    for versao, caminho in migracoes_disponiveis():
        if versao in aplicadas:
            continue
        with open(caminho, "r", encoding="utf-8") as f:
            texto = f.read()
        sql = preparar_migracao(conn, texto)
        recria_tabela = texto.startswith("-- +RECRIAR_TABELA\n")
        if recria_tabela:
            conn.commit()
            conn.execute("PRAGMA foreign_keys=OFF")
            if versao == "0027":
                # A tabela de tráfego volta ao nome original na mesma transação.
                # Não reescreva as referências nem recompile as views recursivas.
                conn.execute("PRAGMA legacy_alter_table=ON")
        try:
            conn.executescript("BEGIN;\n" + sql)
            if recria_tabela and conn.execute("PRAGMA foreign_key_check").fetchone():
                raise dbmod.ErroIntegridade("A migração deixaria uma referência inválida.")
            conn.execute(
                "INSERT INTO MIGRACAO_GOVERNANCA (versao, aplicada_em) "
                "VALUES (?, ?)", (versao, _agora()))
            if versao == "0026":
                from .decisoes_identidade import migrar_historico
                migrar_historico(conn)
            if versao == "0027":
                from .decisoes_identidade import normalizar_regras
                normalizar_regras(conn)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            if recria_tabela:
                conn.execute("PRAGMA legacy_alter_table=OFF")
                conn.execute("PRAGMA foreign_keys=ON")
    if isinstance(conn, dbmod._SQLite):
        conn.reconhecer_esquema()
    return conn


def atualizar_esquema_postgres(conn):
    """Aplique alterações do esquema numa transação de manutenção."""
    from pathlib import Path

    conn.execute("SELECT pg_advisory_xact_lock(792078961)")
    if not dbmod.tabela_existe(conn, "MIGRACAO_GOVERNANCA"):
        raise RuntimeError("Esquema sem histórico PostgreSQL. Execute o migrador.")
    aplicadas = {r[0] for r in conn.execute("SELECT versao FROM MIGRACAO_GOVERNANCA")}
    arquivos = sorted(Path(_dir_migracoes()).glob("*.postgres.sql"))
    conhecidas = {p.name.split("_", 1)[0] for p in arquivos}
    if aplicadas - conhecidas:
        raise RuntimeError("Esquema PostgreSQL mais recente que o código.")
    for caminho in arquivos:
        versao = caminho.name.split("_", 1)[0]
        if versao not in aplicadas:
            conn.execute(caminho.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO MIGRACAO_GOVERNANCA(versao,aplicada_em) VALUES (?,?)",
                         (versao, _agora()))
            if versao == "0026":
                from .decisoes_identidade import migrar_historico
                migrar_historico(conn)
                conn.execute("REFRESH MATERIALIZED VIEW COBERTURA_PONTO_PUBLICADA")
            if versao == "0027":
                from .decisoes_identidade import normalizar_regras
                normalizar_regras(conn)
    garantir_esquema(conn)
    dbmod.verificar_integridade(conn)
    conn.commit()
    return conn


def garantir_esquema(conn):
    """Garante o esquema canonico (T01..T77) + a camada de governanca."""
    if not dbmod.confirmacao_pendente(conn):
        dbmod.init_db(conn)
        aplicar_migracoes(conn)
    return conn


def tem_governanca(conn):
    origem = ("pg_class WHERE relnamespace=current_schema()::regnamespace AND relkind='r' AND upper(relname)"
              if dbmod.e_postgres(conn) else "sqlite_master WHERE type='table' AND upper(name)")
    return dbmod.scalar(conn, f"""SELECT COUNT(*) FROM {origem}
        IN ('USUARIO','API_TOKEN','RADAR_ALTERACAO','BLOQUEIO_GEOGRAFICO')""") == 4


def colunas_ponto_governanca(conn):
    return _colunas(conn, "PONTO_FISCALIZACAO")


# ---------------------------------------------------------------------------
# Senha — PBKDF2-HMAC-SHA256 (stdlib), salt por usuario, comparacao constante
# ---------------------------------------------------------------------------
def hash_senha(senha, salt=None, iteracoes=None):
    """Devolve (hash_hex, salt_hex, iteracoes). NUNCA guarda a senha."""
    salt = salt or secrets.token_hex(16)
    n = int(iteracoes or config.GOV_ITERACOES)
    if n < 200000:
        n = 200000
    h = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"),
                            bytes.fromhex(salt), n).hex()
    return h, salt, n


def verificar_senha(senha, senha_hash, salt, iteracoes):
    calc = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"),
                               bytes.fromhex(salt), int(iteracoes)).hex()
    return hmac.compare_digest(calc, senha_hash or "")


_SALT_DUMMY = "00" * 16


def _hash_dummy(senha):
    """Hash descartavel para gastar o mesmo tempo quando o usuario nao existe."""
    hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"),
                        bytes.fromhex(_SALT_DUMMY), config.GOV_ITERACOES)


# ---------------------------------------------------------------------------
# Tokens de API — guarda o HASH; o valor aparece UMA vez na emissao
# ---------------------------------------------------------------------------
def gerar_token_valor():
    return "rb_" + secrets.token_urlsafe(32)


def hash_token(valor):
    return hashlib.sha256(valor.encode("utf-8")).hexdigest()


def prefixo_token(valor):
    return valor[:10]


def emitir_token(conn, nome, escopo, dono=None, expira_em=None,
                 observacoes=None, criado_por=None):
    garantir_esquema(conn)
    if escopo not in ESCOPOS:
        raise GovernancaError(422, "escopo_invalido",
                              "escopo deve ser um de: %s" % ", ".join(ESCOPOS),
                              campo="escopo")
    if not (nome or "").strip():
        raise GovernancaError(422, "nome_obrigatorio", "informe o nome do token",
                              campo="nome")
    valor = gerar_token_valor()
    tid = dbmod.insert(conn, "API_TOKEN", {
        "nome": nome.strip(), "dono": dono, "escopo": escopo,
        "valor_hash": hash_token(valor), "prefixo": prefixo_token(valor),
        "criado_em": _agora(), "expira_em": expira_em, "observacoes":
        observacoes})
    conn.commit()
    return tid, valor


def _token_por_valor(conn, valor):
    if not valor:
        return None
    row = conn.execute("SELECT * FROM API_TOKEN WHERE valor_hash = ?",
                       (hash_token(valor),)).fetchone()
    if row is None or row["revogado_em"]:
        return None
    if row["expira_em"] and row["expira_em"] <= _agora():
        return None
    return row


def listar_tokens(conn):
    if not dbmod.publicacao(conn):
        garantir_esquema(conn)
    out = []
    for r in conn.execute(
            "SELECT id, nome, dono, escopo, prefixo, criado_em, expira_em, "
            "revogado_em, ultimo_uso, observacoes FROM API_TOKEN ORDER BY id"):
        out.append(dict(r))
    return out


def revogar_token(conn, token_id):
    garantir_esquema(conn)
    row = conn.execute("SELECT id FROM API_TOKEN WHERE id=?",
                       (token_id,)).fetchone()
    if row is None:
        raise GovernancaError(404, "token_nao_encontrado",
                              "token %s nao encontrado" % token_id)
    conn.execute("UPDATE API_TOKEN SET revogado_em=? WHERE id=? AND "
                 "revogado_em IS NULL", (_agora(), token_id))
    conn.commit()


# ---------------------------------------------------------------------------
# Usuarios
# ---------------------------------------------------------------------------
def criar_usuario(conn, login, senha, nome=None, email=None, papel="admin",
                  deve_trocar_senha=True, ativo=True, iteracoes=None):
    garantir_esquema(conn)
    login = (login or "").strip()
    if not login:
        raise GovernancaError(422, "login_obrigatorio", "informe o login",
                              campo="login")
    if not senha:
        raise GovernancaError(422, "senha_obrigatoria", "informe a senha",
                              campo="senha")
    if papel not in PAPEIS:
        raise GovernancaError(422, "papel_invalido",
                              "papel deve ser admin ou moderador",
                              campo="papel")
    if conn.execute("SELECT 1 FROM USUARIO WHERE login=?", (login,)).fetchone():
        raise GovernancaError(409, "login_existente",
                              "ja existe usuario com esse login",
                              campo="login")
    h, salt, n = hash_senha(senha, iteracoes=iteracoes)
    uid = dbmod.insert(conn, "USUARIO", {
        "login": login, "nome": nome, "email": email, "senha_hash": h,
        "senha_salt": salt, "iteracoes": n, "papel": papel,
        "ativo": 1 if ativo else 0, "criado_em": _agora(),
        "deve_trocar_senha": 1 if deve_trocar_senha else 0})
    conn.commit()
    return uid


def obter_usuario_por_login(conn, login):
    if not dbmod.publicacao(conn):
        garantir_esquema(conn)
    return conn.execute("SELECT * FROM USUARIO WHERE login=?",
                        ((login or "").strip(),)).fetchone()


def obter_usuario(conn, usuario_id):
    return conn.execute("SELECT * FROM USUARIO WHERE id=?",
                        (usuario_id,)).fetchone()


def listar_usuarios(conn):
    if not dbmod.publicacao(conn):
        garantir_esquema(conn)
    out = []
    for r in conn.execute(
            "SELECT id, login, nome, email, papel, ativo, criado_em, "
            "ultimo_login, deve_trocar_senha FROM USUARIO ORDER BY id"):
        out.append(dict(r))
    return out


def autenticar_senha(conn, login, senha):
    """Devolve a linha do usuario autenticado, ou None (falha generica)."""
    row = obter_usuario_por_login(conn, login)
    if row is None or not row["ativo"]:
        _hash_dummy(senha or "")           # tempo constante (anti-enumeracao)
        return None
    if not verificar_senha(senha or "", row["senha_hash"], row["senha_salt"],
                           row["iteracoes"]):
        return None
    return row


def gerar_senha_temporaria():
    return secrets.token_urlsafe(9)


def definir_papel_ativo(conn, usuario_id, papel=None, ativo=None):
    row = obter_usuario(conn, usuario_id)
    if row is None:
        raise GovernancaError(404, "usuario_nao_encontrado",
                              "usuario %s nao encontrado" % usuario_id)
    if papel is not None:
        if papel not in PAPEIS:
            raise GovernancaError(422, "papel_invalido",
                                  "papel deve ser admin ou moderador",
                                  campo="papel")
        conn.execute("UPDATE USUARIO SET papel=? WHERE id=?",
                     (papel, usuario_id))
    if ativo is not None:
        conn.execute("UPDATE USUARIO SET ativo=? WHERE id=?",
                     (1 if ativo else 0, usuario_id))
    conn.commit()


def resetar_senha(conn, login, nova_senha=None, deve_trocar=True):
    """Define nova senha (temporaria por padrao). Devolve (usuario, senha)."""
    row = obter_usuario_por_login(conn, login)
    if row is None:
        raise GovernancaError(404, "usuario_nao_encontrado",
                              "usuario %s nao encontrado" % login)
    senha = nova_senha or gerar_senha_temporaria()
    h, salt, n = hash_senha(senha)
    conn.execute("UPDATE USUARIO SET senha_hash=?, senha_salt=?, iteracoes=?, "
                 "deve_trocar_senha=? WHERE id=?",
                 (h, salt, n, 1 if deve_trocar else 0, row["id"]))
    # derruba sessoes antigas do usuario
    conn.execute("DELETE FROM SESSAO WHERE usuario_id=?", (row["id"],))
    conn.commit()
    return row, senha


def trocar_propria_senha(conn, usuario_id, senha_atual, senha_nova):
    row = obter_usuario(conn, usuario_id)
    if row is None:
        raise GovernancaError(404, "usuario_nao_encontrado", "usuario invalido")
    if not senha_atual or not verificar_senha(senha_atual, row["senha_hash"],
                                              row["senha_salt"],
                                              row["iteracoes"]):
        raise GovernancaError(401, "senha_atual_invalida",
                              "senha atual invalida", campo="senha_atual")
    if not senha_nova or len(senha_nova) < 8:
        raise GovernancaError(422, "senha_fraca",
                              "a nova senha deve ter ao menos 8 caracteres",
                              campo="senha_nova")
    h, salt, n = hash_senha(senha_nova)
    conn.execute("UPDATE USUARIO SET senha_hash=?, senha_salt=?, iteracoes=?, "
                 "deve_trocar_senha=0 WHERE id=?", (h, salt, n, usuario_id))
    conn.commit()


def _ultimo_admin(conn, usuario_id):
    """True se o usuario for o ultimo admin ATIVO (nao pode ser tirado)."""
    row = obter_usuario(conn, usuario_id)
    if row is None or row["papel"] != "admin" or not row["ativo"]:
        return False
    restantes = conn.execute(
        "SELECT COUNT(*) FROM USUARIO WHERE papel='admin' AND ativo=1 "
        "AND id<>?", (usuario_id,)).fetchone()[0]
    return restantes == 0


def desativar_usuario(conn, login):
    """Desativa (ativo=0) um usuario. Recusa desativar o ultimo admin ativo."""
    row = obter_usuario_por_login(conn, login)
    if row is None:
        raise GovernancaError(404, "usuario_nao_encontrado",
                              "usuario %s nao encontrado" % login)
    if _ultimo_admin(conn, row["id"]):
        raise GovernancaError(409, "ultimo_admin",
                              "nao posso desativar o ultimo admin ativo")
    definir_papel_ativo(conn, row["id"], ativo=0)
    return row


def reativar_usuario(conn, login):
    """Reativa (ativo=1) um usuario."""
    row = obter_usuario_por_login(conn, login)
    if row is None:
        raise GovernancaError(404, "usuario_nao_encontrado",
                              "usuario %s nao encontrado" % login)
    definir_papel_ativo(conn, row["id"], ativo=1)
    return row


def excluir_usuario(conn, login):
    """Exclui um usuario em definitivo.

    Preserva a AUDITORIA: as referencias em RADAR_ALTERACAO e
    BLOQUEIO_GEOGRAFICO viram NULL (resta o rotulo textual); as sessoes sao
    apagadas. Guarda anti-lockout: recusa excluir o ultimo admin ativo.
    """
    row = obter_usuario_por_login(conn, login)
    if row is None:
        raise GovernancaError(404, "usuario_nao_encontrado",
                              "usuario %s nao encontrado" % login)
    if _ultimo_admin(conn, row["id"]):
        raise GovernancaError(409, "ultimo_admin",
                              "nao posso excluir o ultimo admin ativo")
    uid = row["id"]
    conn.execute("DELETE FROM SESSAO WHERE usuario_id=?", (uid,))
    conn.execute("UPDATE RADAR_ALTERACAO SET quem_usuario_id=NULL "
                 "WHERE quem_usuario_id=?", (uid,))
    conn.execute("UPDATE BLOQUEIO_GEOGRAFICO SET criado_por_usuario_id=NULL "
                 "WHERE criado_por_usuario_id=?", (uid,))
    conn.execute("DELETE FROM USUARIO WHERE id=?", (uid,))
    conn.commit()
    return row


# ---------------------------------------------------------------------------
# Sessao do painel
# ---------------------------------------------------------------------------
def criar_sessao(conn, usuario_id, ip=None, user_agent=None, ttl=None):
    garantir_esquema(conn)
    ttl = int(ttl or config.SESSAO_TTL_SEGUNDOS)
    valor = "s_" + secrets.token_urlsafe(32)
    dbmod.insert(conn, "SESSAO", {
        "token_hash": hash_token(valor), "usuario_id": usuario_id,
        "criado_em": _agora(), "expira_em": _agora_mais(ttl),
        "ultimo_uso": _agora(), "ip": ip, "user_agent": user_agent})
    conn.commit()
    return valor, ttl


def validar_sessao(conn, valor):
    if not valor:
        return None
    row = conn.execute(
        "SELECT s.id AS sessao_id, s.usuario_id, s.expira_em, u.login, "
        "u.papel, u.ativo, u.deve_trocar_senha FROM SESSAO s "
        "JOIN USUARIO u ON u.id=s.usuario_id WHERE s.token_hash=?",
        (hash_token(valor),)).fetchone()
    if row is None:
        return None
    if row["expira_em"] <= _agora():
        conn.execute("DELETE FROM SESSAO WHERE id=?", (row["sessao_id"],))
        conn.commit()
        return None
    if not row["ativo"]:
        return None
    conn.execute("UPDATE SESSAO SET ultimo_uso=? WHERE id=?",
                 (_agora(), row["sessao_id"]))
    conn.commit()
    return dict(row)


def encerrar_sessao(conn, valor):
    if not valor:
        return
    conn.execute("DELETE FROM SESSAO WHERE token_hash=?",
                 (hash_token(valor),))
    conn.commit()


def _cookie(environ, nome):
    raw = environ.get("HTTP_COOKIE") or ""
    for parte in raw.split(";"):
        parte = parte.strip()
        if "=" in parte:
            k, v = parte.split("=", 1)
            if k == nome:
                return urllib.parse.unquote(v)
    return None


def contexto_autenticacao(conn, environ):
    """Resolve o contexto de gestao a partir do pedido, ou None.

    Aceita ``X-Api-Token`` (escopo do token) OU a sessao do painel (cookie
    ``radar_sessao`` ou cabecalho ``X-Sessao``). Token invalido/revogado e
    sessao expirada levantam 401 (falha generica).
    """
    valor = (environ.get("HTTP_X_API_TOKEN") or "").strip()
    if valor:
        row = _token_por_valor(conn, valor)
        if row is None:
            raise GovernancaError(401, "token_invalido",
                                  "token ausente, invalido, expirado ou "
                                  "revogado")
        conn.execute("UPDATE API_TOKEN SET ultimo_uso=? WHERE id=?",
                     (_agora(), row["id"]))
        conn.commit()
        return {"tipo": "token", "token_id": row["id"],
                "usuario_id": None, "escopo": row["escopo"],
                "rotulo": row["nome"]}
    sess = _cookie(environ, COOKIE_SESSAO) or environ.get("HTTP_X_SESSAO")
    if sess:
        d = validar_sessao(conn, sess)
        if d is None:
            raise GovernancaError(401, "sessao_invalida",
                                  "sessao ausente ou expirada")
        return {"tipo": "usuario", "usuario_id": d["usuario_id"],
                "token_id": None, "escopo": d["papel"],
                "rotulo": d["login"]}
    return None


def nivel(ctx):
    if ctx is None:
        return 0
    return NIVEL.get(ctx.get("escopo"), 0)


def exigir(ctx, minimo):
    if ctx is None:
        raise GovernancaError(401, "autenticacao_obrigatoria",
                              "informe a sessao do painel ou o cabecalho "
                              "X-Api-Token")
    if nivel(ctx) < NIVEL[minimo]:
        raise GovernancaError(403, "permissao_negada",
                              "escopo insuficiente (exige %s)" % minimo)


# ---------------------------------------------------------------------------
# Auditoria (RADAR_ALTERACAO) — imutavel
# ---------------------------------------------------------------------------
def registrar_alteracao(conn, ponto_id, ctx, tipo, motivo=None, campos=None,
                        ip=None):
    if tipo not in _TIPOS_ALTERACAO:
        raise ValueError("tipo de alteracao invalido: %s" % tipo)
    ctx = ctx or {}
    dbmod.insert(conn, "RADAR_ALTERACAO", {
        "ponto_id": ponto_id,
        "quem_usuario_id": ctx.get("usuario_id"),
        "quem_token_id": ctx.get("token_id"),
        "quem_rotulo": ctx.get("rotulo"),
        "quando": _agora(),
        "tipo": tipo,
        "motivo": motivo,
        "campos_json": _json(campos) if campos is not None else None,
        "ip": ip})
    dbmod.confirmar(conn)


def historico(conn, ponto_id, publico=False, *, preparar=True, visao=None):
    if preparar and not dbmod.publicacao(conn):
        garantir_esquema(conn)
    if not dbmod.publicacao(conn):
        return []
    from .identidade_sql import mapa_recortado
    mapa = mapa_recortado("ponto", "SELECT id FROM solicitado", postgres=dbmod.e_postgres(conn))
    linhas = conn.execute(f"""
        WITH solicitado AS (SELECT CAST(? AS BIGINT) AS id),
        mapa AS MATERIALIZED ({mapa}),
        membros AS (
            SELECT COALESCE(m.entidade_id,e.id) AS id FROM solicitado e
            LEFT JOIN mapa a ON a.entidade_id=e.id LEFT JOIN mapa m ON m.canonico_id=a.canonico_id
        )
        SELECT id,ponto_id,quem_usuario_id,quem_token_id,quem_rotulo,quando,tipo,motivo,campos_json,ip
        FROM RADAR_ALTERACAO WHERE ponto_id IN (SELECT id FROM membros) ORDER BY quando,id
    """, (ponto_id,))
    return formatar_historico(linhas, publico)


def formatar_historico(linhas, publico):
    out = []
    for r in linhas:
        item = {"id": r["id"], "quando": r["quando"], "tipo": r["tipo"],
                "quem": r["quem_rotulo"] or "(sistema)", "motivo": r["motivo"]}
        try:
            item["campos"] = json.loads(r["campos_json"]) if r["campos_json"] else None
        except (ValueError, TypeError):
            item["campos"] = None
        if not publico:
            item["quem_usuario_id"] = r["quem_usuario_id"]
            item["quem_token_id"] = r["quem_token_id"]
            item["ip"] = r["ip"]
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# Bloqueios geograficos (anti-sabotagem)
# ---------------------------------------------------------------------------
def bloqueios_ativos(conn):
    if not dbmod.publicacao(conn):
        garantir_esquema(conn)
    return [dict(r) for r in conn.execute(
        "SELECT * FROM BLOQUEIO_GEOGRAFICO WHERE ativo=1 ORDER BY id")]


def listar_bloqueios(conn, incluir_inativos=False):
    if not dbmod.publicacao(conn):
        garantir_esquema(conn)
    sql = ("SELECT * FROM BLOQUEIO_GEOGRAFICO"
           if incluir_inativos else
           "SELECT * FROM BLOQUEIO_GEOGRAFICO WHERE ativo=1")
    return [dict(r) for r in conn.execute(sql + " ORDER BY id")]


def _bloqueios_do_lote(conn, coordenadas):
    from .consultas import _distancia
    if not coordenadas:
        return {}
    if not dbmod.publicacao(conn):
        garantir_esquema(conn)
    entrada = ("SELECT * FROM json_to_recordset(CAST(? AS json)) AS t(indice int,lat float8,lon float8)"
               if dbmod.e_postgres(conn) else """
        SELECT json_extract(value,'$.indice') AS indice, json_extract(value,'$.lat') AS lat,
               json_extract(value,'$.lon') AS lon FROM json_each(?)
    """)
    distancia = _distancia("b.latitude", "b.longitude", "p.lat", "p.lon")
    rows = conn.execute(f"""
        WITH enviados AS ({entrada}), zonas AS (
            SELECT b.*,CASE WHEN b.tipo='zona_sombra' THEN COALESCE(NULLIF(b.raio_metros,0),?)
                            ELSE b.raio_metros END AS raio FROM BLOQUEIO_GEOGRAFICO b WHERE b.ativo=1
        ), bloqueados AS (
            SELECT p.indice,MIN(b.id) AS id FROM enviados p JOIN zonas b
              ON ABS(b.latitude-p.lat) <= degrees(b.raio / {float(geo.EARTH_RADIUS_M)})
            WHERE {distancia}<=b.raio GROUP BY p.indice
        )
        SELECT b.*,p.indice FROM bloqueados p JOIN BLOQUEIO_GEOGRAFICO b ON b.id=p.id ORDER BY p.indice
    """, [json.dumps(coordenadas), config.RAIO_ZONA_SOMBRA_M])
    bloqueios = {}
    for row in rows:
        b = dict(row)
        bloqueios[b.pop("indice")] = b
    return bloqueios


def bloqueio_que_contem(conn, lat, lon):
    return _bloqueios_do_lote(conn, [{"indice": 0, "lat": lat, "lon": lon}]).get(0)


def criar_bloqueio(conn, tipo, latitude, longitude, raio_metros, motivo,
                   ctx, origem_ponto_id=None):
    garantir_esquema(conn)
    if tipo not in ("marcacao_falsa", "zona_sombra"):
        raise GovernancaError(422, "tipo_invalido",
                              "tipo deve ser marcacao_falsa ou zona_sombra",
                              campo="tipo")
    try:
        lat = float(latitude)
        lon = float(longitude)
        raio = int(raio_metros)
    except (TypeError, ValueError):
        raise GovernancaError(422, "parametro_invalido",
                              "latitude, longitude e raio_metros sao "
                              "obrigatorios e numericos")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise GovernancaError(422, "coordenada_invalida",
                              "lat -90..90 e lon -180..180")
    if raio <= 0:
        raise GovernancaError(422, "raio_invalido",
                              "raio_metros deve ser positivo",
                              campo="raio_metros")
    bid = dbmod.insert(conn, "BLOQUEIO_GEOGRAFICO", {
        "tipo": tipo, "latitude": lat, "longitude": lon, "raio_metros": raio,
        "motivo": motivo, "criado_por_usuario_id": (ctx or {}).get("usuario_id"),
        "criado_em": _agora(), "ativo": 1, "origem_ponto_id": origem_ponto_id})
    registrar_alteracao(conn, origem_ponto_id, ctx, "bloqueio_criado",
                        motivo=motivo, campos={"bloqueio_id": bid, "tipo": tipo,
                                               "raio_metros": raio})
    return bid


def desativar_bloqueio(conn, bloqueio_id, ctx, motivo=None):
    garantir_esquema(conn)
    row = conn.execute("SELECT * FROM BLOQUEIO_GEOGRAFICO WHERE id=?",
                       (bloqueio_id,)).fetchone()
    if row is None:
        raise GovernancaError(404, "bloqueio_nao_encontrado",
                              "bloqueio %s nao encontrado" % bloqueio_id)
    conn.execute("UPDATE BLOQUEIO_GEOGRAFICO SET ativo=0 WHERE id=?",
                 (bloqueio_id,))
    conn.commit()
    registrar_alteracao(conn, row["origem_ponto_id"], ctx,
                        "bloqueio_removido", motivo=motivo,
                        campos={"bloqueio_id": bloqueio_id})


# ---------------------------------------------------------------------------
# Correspondencia colaborativo <-> oficial
# ---------------------------------------------------------------------------
def _ler_submissao(conn, resumo):
    """Uma foto do reenvio, erros e candidatos, inclusive pontos sem GPS."""
    from .cruzamentos import incluir_pares
    from .leitura_sql import Leitura
    q = Leitura(conn)
    q.definir("envios", """
        SELECT r.numero_ordem AS indice, r.id AS registro_id, vp.ponto_id
        FROM REGISTRO_FONTE r JOIN VINCULO_REGISTRO_PONTO vp
            ON vp.registro_id=r.id AND vp.decisao_id IS NULL WHERE r.artefato_id=?
    """, [resumo["artefato_id"]])
    q.incluir("envios", "SELECT * FROM envios ORDER BY indice,ponto_id", "indice registro_id ponto_id")
    q.incluir("erros", """
        SELECT r.numero_ordem AS indice,e.descricao FROM ERRO_VALIDACAO e
        JOIN REGISTRO_FONTE r ON r.id=e.registro_id WHERE e.execucao_id=? AND e.severidade='erro'
        ORDER BY r.numero_ordem,e.id
    """, "indice descricao", [resumo["execucao_id"]])
    q.definir("centros", """
        SELECT p.id,p.municipio_id,p.via_id,p.km,p.tipo_pista,pos.latitude,pos.longitude
        FROM PONTO_FISCALIZACAO p LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id
        WHERE p.id IN (SELECT ponto_id FROM envios)
    """)
    q.incluir("centros", "SELECT * FROM centros", "id municipio_id via_id km tipo_pista latitude longitude")
    incluir_pares(q, config.RAIO_CORRESPONDENCIA_M)
    q.incluir("pares", """
        SELECT c.origem,c.distancia,p.id AS ponto_id,p.municipio_id,p.via_id,p.km,p.tipo_pista,
               v.codigo AS via,m.nome AS municipio,m.uf_sigla AS uf
        FROM pares c JOIN PONTO_FISCALIZACAO p ON p.id=c.oficial
        LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id LEFT JOIN VIA v ON v.id=p.via_id
        WHERE p.id<>c.origem ORDER BY c.origem,c.distancia,p.id
    """, "origem distancia ponto_id municipio_id via_id km tipo_pista via municipio uf")
    return q.executar()


##-- BUNDITA DE URSO #{8} -- Rotulo padrao de procedencia nao comprova origem oficial; verificar a cadeia documental. ##
def _oficiais_proximos(conn, lat, lon, raio):
    """Candidatos oficiais, ordenados por distancia; proximidade nao e identidade."""
    from .consultas import _distancia, _clausula_bbox_posicao
    bbox, params = _clausula_bbox_posicao(geo.bounding_box(lat, lon, raio))
    rows = conn.execute(
        "WITH distancias AS MATERIALIZED ("
        "SELECT " + _distancia("pos.latitude", "pos.longitude") + " AS distancia, "
        "p.id AS ponto_id, pos.latitude AS latitude, "
        "pos.longitude AS longitude, p.municipio_id, p.via_id, p.km, p.tipo_pista, "
        "m.nome AS municipio, m.uf_sigla AS uf, v.codigo AS via "
        "FROM PONTO_FISCALIZACAO p "
        "JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id "
        "LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id "
        "LEFT JOIN VIA v ON v.id=p.via_id "
        "WHERE " + bbox + " "
        "AND (p.procedencia IS NULL OR p.procedencia <> 'colaborativo') "
        "AND p.removido_em IS NULL "
        "AND (p.verificacao_status IS NULL OR p.verificacao_status <> 'desabilitado') "
        # Calcula a origem oficial uma vez. EXISTS correlacionado sem indice
        # por ponto varria os vinculos para cada ponto, travando bases grandes.
        "AND p.id IN (SELECT vp.ponto_id FROM VINCULO_REGISTRO_PONTO vp "
        "JOIN REGISTRO_FONTE r ON r.id=vp.registro_id "
        "JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id "
        "JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id "
        "JOIN FONTE f ON f.id=rf.fonte_id "
        "JOIN NATUREZA_FONTE nf ON nf.id=f.natureza_id "
        "WHERE vp.decisao_id IS NULL AND nf.codigo='oficial'))"
        " SELECT * FROM distancias WHERE distancia<=? ORDER BY distancia,ponto_id",
        [lat,lat,lon,*params,raio])
    candidatos = [dict(r) for r in rows]
    for candidato in candidatos:
        candidato["distancia_metros"] = round(candidato.pop("distancia"), 3)
    return candidatos


def _oficial_perto(conn, lat, lon, raio):
    candidatos = _oficiais_proximos(conn, lat, lon, raio)
    return ((candidatos[0]["ponto_id"], candidatos[0]["distancia_metros"])
            if candidatos else (None, None))


def _complementar_por_proximidade(conn, ponto_id, candidatos, atual):
    """Preenche somente lacunas do NOVO colaborativo com origem auditavel.

    Nao copia coordenada, velocidade, identidade, situacao ou verificacao.
    Mais de um candidato ou divergencia de municipio/via exige revisao.
    """
    if len(candidatos) != 1:
        return {}
    origem = candidatos[0]
    if any(atual[campo] is not None and origem[campo] is not None
           and atual[campo] != origem[campo] for campo in ("municipio_id", "via_id")):
        return {}
    campos = {campo: origem[campo] for campo in ("municipio_id", "via_id", "tipo_pista")
              if atual[campo] is None and origem[campo] is not None}
    if atual["km"] is None and origem["via_id"] is not None and origem["km"] is not None:
        campos["km"] = origem["km"]
    if not campos:
        return {}
    conn.execute("UPDATE PONTO_FISCALIZACAO SET " +
                 ", ".join(campo + "=?" for campo in campos) + " WHERE id=?",
                 [*campos.values(), ponto_id])
    publicos = {"municipio": origem["municipio"], "via": origem["via"],
                "km": origem["km"], "tipo_pista": origem["tipo_pista"]}
    preenchidos = {campo.removesuffix("_id"): publicos[campo.removesuffix("_id")]
                   for campo in campos}
    registrar_alteracao(conn, ponto_id, None, "editado",
                        motivo="Complemento sugerido por proximidade; identidade nao verificada",
                        campos={"complemento_proximidade": {
                            "ponto_origem_id": "P-%d" % origem["ponto_id"],
                            "distancia_metros": origem["distancia_metros"],
                            "campos": preenchidos}})
    return preenchidos


def _inserir_correspondencia(conn, colaborativo_id, oficial_id, distancia,
                            status):
    # Duas chamadas CGI podem conferir o mesmo par simultaneamente.
    # A restricao unica protege tanto o cadastro quanto o recruzamento.
    row = conn.execute(
        "INSERT INTO CORRESPONDENCIA_PONTO (ponto_colaborativo_id, ponto_oficial_id, "
        "distancia_metros, status, criado_em) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (ponto_colaborativo_id, ponto_oficial_id) DO NOTHING RETURNING id",
        (colaborativo_id, oficial_id, round(distancia, 3), status, _agora())).fetchone()
    return row[0] if row else None


def correspondencias_do_ponto(conn, ponto_id):
    if not dbmod.publicacao(conn):
        garantir_esquema(conn)
    out = []
    for r in conn.execute(
            "SELECT * FROM CORRESPONDENCIA_PONTO WHERE ponto_colaborativo_id=? "
            "OR ponto_oficial_id=? ORDER BY id", (ponto_id, ponto_id)):
        out.append(dict(r))
    return out


# ---------------------------------------------------------------------------
# Validacao minima da submissao (mesma regra da ingestao autenticada)
# ---------------------------------------------------------------------------
def validar_minimo(item):
    """Exige coordenada plausivel OU municipio+via. Devolve (campo, msg) ou None."""
    if not isinstance(item, dict):
        return None, "cada item deve ser um objeto JSON"
    from coletor.fontes import normalizacao as nz
    for campo, aliases in (("velocidade_geral", ("velocidade_geral", "velocidade")),
                           ("velocidade_leves", ("velocidade_leves",)),
                           ("velocidade_pesados", ("velocidade_pesados",)),
                           ("km", ("km", "quilometro"))):
        valor = nz.pick(item, *aliases)
        if valor is not None:
            numero = nz.to_float(valor)
            valido = (numero is not None and math.isfinite(numero)
                      and (numero >= 0 if campo == "km" else 0 < numero <= 350))
            if isinstance(valor, bool) or not valido:
                return campo, ("informe um quilometro valido, maior ou igual a zero"
                               if campo == "km" else "informe uma velocidade maior que zero e ate 350 km/h")
    lat_raw = nz.pick(item, "latitude", "lat")
    lon_raw = nz.pick(item, "longitude", "lon", "lng")
    lat, lon = nz.to_float(lat_raw), nz.to_float(lon_raw)
    if lat_raw is not None or lon_raw is not None:
        if lat is None or lon is None or isinstance(lat_raw, bool) or isinstance(lon_raw, bool):
            return "latitude", "informe latitude E longitude juntas"
        if not (-90 <= lat <= 90):
            return "latitude", "latitude fora de -90..90"
        if not (-180 <= lon <= 180):
            return "longitude", "longitude fora de -180..180"
        if lat == 0 and lon == 0:
            return "latitude", "a coordenada 0,0 nao identifica um radar"
        return None
    municipio = nz.pick(item, "municipio", "municipio_nome", "cidade",
                        "municipio_ibge", "codigo_ibge", "ibge")
    via = nz.pick(item, "via", "via_codigo", "rodovia", "br")
    if not municipio:
        return "municipio", "informe latitude/longitude ou municipio+via"
    if not via:
        return "via", "informe latitude/longitude ou municipio+via"
    return None


def _coord_item(item):
    from coletor.fontes import normalizacao as nz
    return (nz.to_float(nz.pick(item, "latitude", "lat")),
            nz.to_float(nz.pick(item, "longitude", "lon", "lng")))


# ---------------------------------------------------------------------------
# Rate limit da submissao publica (por IP, por janela)
# ---------------------------------------------------------------------------
def _registrar_submissao(conn, procedencia, total, aceitos, rejeitados):
    procedencia = procedencia or {}
    dbmod.insert(conn, "SUBMISSAO_PUBLICA", {
        "ip": procedencia.get("ip"), "user_agent": procedencia.get("user_agent"),
        "quando": procedencia.get("quando") or _agora(),
        "contato": procedencia.get("contato"), "total": total,
        "aceitos": aceitos, "rejeitados": rejeitados})
    conn.commit()


def _checar_rate_limit(conn, ip):
    limite = int(config.SUBMISSAO_LIMITE)
    janela = int(config.SUBMISSAO_JANELA_SEGUNDOS)
    if not ip or limite <= 0:
        return
    n = dbmod.scalar(
        conn, "SELECT COUNT(*) FROM SUBMISSAO_PUBLICA WHERE ip=? AND quando>=?",
        (ip, _agora_menos(janela)))
    if n >= limite:
        raise GovernancaError(
            429, "limite_submissao",
            "limite de %d submissoes por IP a cada %d s atingido; tente mais "
            "tarde" % (limite, janela))


# ---------------------------------------------------------------------------
# Submissao PUBLICA
# ---------------------------------------------------------------------------
##-- BUNDITA DE URSO #{8} -- Proximidade de contribuicao publica nao comprova identidade nem verifica seus campos. ##
def submeter(conn, dados, procedencia=None, *, checar_limite=True, hash_artefato_legado=None):
    """POST /api/v1/radares/submeter — criacao aberta (sem token).

    Publica NA HORA como ``colaborativo``/``nao_verificado``; se houver ponto
    OFICIAL no raio de correspondencia, sugere revisao e, com candidato unico
    sem divergencia de municipio/via, complementa lacunas com auditoria. Reusa a
    MESMA normalizacao/upsert do coletor (ColetorBaseLWB sobre a mesma
    conexao). Recusa (409) o lote inteiro se alguma coordenada cair em
    BLOQUEIO_GEOGRAFICO ativo.
    """
    garantir_esquema(conn)
    procedencia = procedencia or {}
    ip = procedencia.get("ip")
    if checar_limite:
        _checar_rate_limit(conn, ip)

    if isinstance(dados, dict):
        itens = [dados]
    elif isinstance(dados, list):
        itens = dados
    else:
        raise GovernancaError(422, "payload_invalido",
                              "envie um objeto JSON ou um array de objetos")
    if not itens:
        raise GovernancaError(422, "payload_vazio", "nenhum radar enviado")

    validos, erros = [], []
    for i, item in enumerate(itens):
        erro = validar_minimo(item)
        if erro is None:
            validos.append((i, item))
        else:
            campo, msg = erro
            erros.append({"indice": i, "campo": campo, "mensagem": msg})

    # BLOQUEIO_GEOGRAFICO ativo: recusa o lote inteiro, com motivo.
    coordenadas = []
    for i, item in validos:
        lat, lon = _coord_item(item)
        if lat is not None and lon is not None:
            coordenadas.append({"indice": i, "lat": lat, "lon": lon})
    bloqueados = [{"indice": i, "campo": "coordenada",
                   "mensagem": "submissao recusada: area bloqueada (%s)" % b["tipo"],
                   "bloqueio_id": b["id"], "tipo": b["tipo"], "motivo": b["motivo"]}
                  for i, b in _bloqueios_do_lote(conn, coordenadas).items()]
    if bloqueados:
        _registrar_submissao(conn, procedencia, len(itens), 0,
                             len(bloqueados) + len(erros))
        raise GovernancaError(
            409, "area_bloqueada",
            "submissao recusada: uma ou mais coordenadas caem em area "
            "bloqueada", detalhes=bloqueados)

    if not validos:
        _registrar_submissao(conn, procedencia, len(itens), 0, len(erros))
        raise GovernancaError(422, "payload_invalido",
                              "nenhum registro valido no envio",
                              detalhes=erros)

    # Mesma normalizacao/upsert do coletor, na MESMA conexao.
    ##-- BUNDITA DE URSO #{19} -- Escrita publica nao pode compartilhar a identidade da base autenticada. ##
    from coletor.fontes.submissao_publica import ColetorSubmissaoPublica
    from . import identidade_coleta
    from .privacidade import sem_dados_pessoais

    conector = ColetorSubmissaoPublica(conn=conn)
    originais = [it for _, it in validos]
    limpos = sem_dados_pessoais(originais)
    if hash_artefato_legado is None and originais != limpos:
        hash_artefato_legado = identidade_coleta.hash_artefato_envio(originais)
    if hash_artefato_legado:
        artefato = identidade_coleta.reenvio_legado(
            conn, conector.FONTE["nome"], conector.RECURSO["nome"], hash_artefato_legado, len(limpos))
    else:
        artefato = None
    resumo = ({"artefato_id": artefato, "execucao_id": None, "ignorados": len(limpos)} if artefato
              else conector.ingerir_registros(limpos, publicar=False))
    detalhes = resumo.get("detalhes") or []

    # O pipeline ignora corretamente um artefato ja ingerido. Reconstroi os
    # IDs para confirmar o reenvio sem apresentar erro ou criar duplicatas.
    detalhes_por_indice = {det["indice"]: det for det in detalhes}
    from .leitura_sql import agrupar
    dados_envio = _ler_submissao(conn, resumo)
    centros = {r["id"]: r for r in dados_envio["centros"]}
    pares = agrupar(dados_envio["pares"], "origem")
    for candidato in dados_envio["pares"]:
        candidato["distancia_metros"] = round(candidato.pop("distancia"), 3)
    for det in dados_envio["envios"]:
        detalhes_por_indice.setdefault(det["indice"], det)
    sugeridos_ids, cadastros = [], []
    for erro in dados_envio["erros"]:
        erros.append({"indice": validos[erro["indice"]][0],
                      "mensagem": erro["descricao"]})
    for indice, det in sorted(detalhes_por_indice.items()):
        pid = det.get("ponto_id")
        if pid is None:
            continue
        novo = det.get("ponto_criado", False)
        if novo:
            conn.execute(
                "UPDATE PONTO_FISCALIZACAO SET procedencia='colaborativo', "
                "verificacao_status='nao_verificado' WHERE id=?", (pid,))
            registrar_alteracao(conn, pid, None, "criado",
                                campos={"origem": "submissao_publica",
                                        "procedencia": {
                                            "ip": ip,
                                            "user_agent": procedencia.get("user_agent"),
                                            "quando": procedencia.get("quando"),
                                            "contato": procedencia.get("contato")}},
                                ip=ip)
        proximidade = {"raio_metros": config.RAIO_CORRESPONDENCIA_M,
                       "candidatos": [], "campos_complementados": {},
                       "status": "sem_coordenadas"}
        cadastros.append({"indice": validos[indice][0], "id": "P-%d" % pid,
                          "proximidade": proximidade})
        if pid not in centros or centros[pid]["latitude"] is None:
            continue
        candidatos = pares[pid]
        proximidade["status"] = ("sem_candidatos" if not candidatos else
                                  "candidato" if len(candidatos) == 1 else "ambiguo")
        proximidade["candidatos"] = [{"id": "P-%d" % p["ponto_id"],
                                      "distancia_metros": p["distancia_metros"],
                                      "via": p["via"], "municipio": p["municipio"],
                                      "uf": p["uf"]} for p in candidatos]
        if novo:
            proximidade["campos_complementados"] = _complementar_por_proximidade(conn, pid, candidatos, centros[pid])
        if candidatos:
            for candidato in candidatos:
                _inserir_correspondencia(conn, pid, candidato["ponto_id"],
                                        candidato["distancia_metros"], "corroborado")
            # Proximidade sugere revisao; nao verifica identidade ou campos.
            sugeridos_ids.append(pid)
    conn.commit()

    ignorados = resumo.get("ignorados", 0)
    aceitos = resumo.get("criados", 0) + resumo.get("atualizados", 0) + ignorados
    rejeitados = len(itens) - aceitos
    _registrar_submissao(conn, procedencia, len(itens), aceitos, rejeitados)
    if not aceitos:
        raise GovernancaError(422, "payload_invalido", "nenhum registro valido no envio",
                              detalhes=erros)
    return {
        "ok": aceitos > 0,
        "aceitos": aceitos,
        "criados": resumo.get("criados", 0),
        "atualizados": resumo.get("atualizados", 0),
        "ja_cadastrados": ignorados,
        "cadastros": cadastros,
        "corroborados": 0,
        "corroborados_ids": [],
        "correspondencias_sugeridas": len(sugeridos_ids),
        "correspondencias_sugeridas_ids": sugeridos_ids,
        "rejeitados": rejeitados,
        "erros": erros,
    }


# ---------------------------------------------------------------------------
# Gestao — leitura
# ---------------------------------------------------------------------------
# O vínculo direto distingue envios do formulário de fontes externas e
# evidências anexadas por decisões de identidade.
_ORIGEM_BUNDITA_SQL = """
    EXISTS (
        SELECT 1
        FROM VINCULO_REGISTRO_PONTO vp
        JOIN REGISTRO_FONTE r ON r.id=vp.registro_id
        JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
        JOIN FONTE f ON f.id=rf.fonte_id
        WHERE vp.ponto_id=p.id AND vp.decisao_id IS NULL
          AND f.nome='Contribuicoes publicas do Bunda de Urso'
    )
"""

_RESUMO_PONTO_SQL = """
    SELECT p.id, p.procedencia, p.verificacao_status, p.removido_em,
           p.motivo_remocao, p.km, p.tipo_pista, p.observacoes, pos.latitude,
           pos.longitude, m.nome AS municipio, m.uf_sigla AS uf, v.codigo AS via
    FROM PONTO_FISCALIZACAO p
    LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id
    LEFT JOIN MUNICIPIO m ON m.codigo_ibge=p.municipio_id
    LEFT JOIN VIA v ON v.id=p.via_id
"""


def _formatar_resumo_ponto(row):
    d = dict(row)
    d["id"] = "P-%d" % d["id"]
    return d


def _resumo_ponto(conn, ponto_id):
    row = dbmod.query_one(conn, _RESUMO_PONTO_SQL + " WHERE p.id=?", (ponto_id,))
    return _formatar_resumo_ponto(row) if row is not None else None


def listar_pendentes(conn, limite=100, cursor=None, status=None):
    """Fila de envios do Bundita. status filtra a verificação."""
    from . import consultas

    if not dbmod.publicacao(conn):
        garantir_esquema(conn)
    where = ["p.procedencia='colaborativo'", "p.removido_em IS NULL", _ORIGEM_BUNDITA_SQL]
    params = []
    if status:
        where.append("p.verificacao_status=?")
        params.append(status)
    from .leitura_sql import Leitura
    offset = consultas._offset_cursor(cursor)
    q = Leitura(conn)
    q.pagina(_RESUMO_PONTO_SQL + " WHERE " + " AND ".join(where), params, "id", limite, offset)
    q.incluir("registros", "SELECT * FROM pagina ORDER BY id",
              "id procedencia verificacao_status removido_em motivo_remocao km tipo_pista observacoes "
              "latitude longitude municipio uf via")
    linhas = q.executar()
    total = linhas["pagina_contagem"][0]["n"]
    proximo = str(offset + limite) if limite and offset + limite < total else None
    pontos = [_formatar_resumo_ponto(row) for row in linhas["registros"]]
    return pontos, {"total": total, "retornados": len(pontos),
                    "proximo_cursor": proximo}


def obter_radar(conn, ponto_id):
    from . import consultas
    reg = consultas.buscar_ponto_por_id(conn, "P-%d" % ponto_id, incluir_ocultos=True)
    if reg is None:
        raise GovernancaError(404, "ponto_nao_encontrado",
                              "ponto P-%d nao encontrado" % ponto_id)
    return reg


def incluir_gestao(q, ponto_id):
    from . import cruzamentos
    q.incluir("governanca", """SELECT procedencia,verificacao_status,removido_em,removido_por,motivo_remocao
        FROM PONTO_FISCALIZACAO WHERE id=?""",
        "procedencia verificacao_status removido_em removido_por motivo_remocao", [ponto_id])
    q.definir("correspondencias", """SELECT * FROM CORRESPONDENCIA_PONTO
        WHERE ponto_colaborativo_id=? OR ponto_oficial_id=?""", [ponto_id, ponto_id])
    q.incluir("correspondencias", "SELECT * FROM correspondencias ORDER BY id",
              "id ponto_colaborativo_id ponto_oficial_id distancia_metros status criado_em resolvido_por resolvido_em motivo")
    cruzamentos.incluir_evidencias(q, """SELECT ponto_colaborativo_id AS id FROM correspondencias
        UNION SELECT ponto_oficial_id FROM correspondencias""")


def montar_gestao(reg, linhas):
    from . import cruzamentos
    reg["governanca"] = linhas["governanca"][0]
    reg["correspondencias"] = linhas["correspondencias"]
    dados = cruzamentos.organizar(linhas)
    for c in reg["correspondencias"]:
        c["oficial"] = cruzamentos.comparar(dados, c["ponto_colaborativo_id"], c["ponto_oficial_id"])


# ---------------------------------------------------------------------------
# Gestao — escrita
# ---------------------------------------------------------------------------
def _existe_ponto(conn, ponto_id):
    return conn.execute("SELECT 1 FROM PONTO_FISCALIZACAO WHERE id=?",
                        (ponto_id,)).fetchone() is not None


def editar_radar(conn, ponto_id, campos, ctx, ip=None):
    """Edita campos permitidos do ponto; registra diff em RADAR_ALTERACAO."""
    garantir_esquema(conn)
    if not _existe_ponto(conn, ponto_id):
        raise GovernancaError(404, "ponto_nao_encontrado",
                              "ponto P-%d nao encontrado" % ponto_id)
    from coletor.fontes import normalizacao as nz
    campos = campos or {}
    antes, depois = {}, {}

    sets_ponto = {}
    if "observacoes" in campos:
        sets_ponto["observacoes"] = campos["observacoes"]
    if "km" in campos:
        sets_ponto["km"] = nz.to_float(campos["km"])
    if "tipo_pista" in campos:
        sets_ponto["tipo_pista"] = campos["tipo_pista"]
    if any(k in campos for k in ("uf", "municipio", "municipio_nome",
                                 "municipio_ibge", "codigo_ibge")):
        lat = nz.to_float(campos.get("latitude"))
        lon = nz.to_float(campos.get("longitude"))
        uf, mun = nz.resolver_uf_municipio(
            conn, campos.get("uf"), campos.get("municipio")
            or campos.get("municipio_nome"),
            campos.get("municipio_ibge") or campos.get("codigo_ibge"),
            latitude=lat, longitude=lon)
        sets_ponto["municipio_id"] = mun
    if any(k in campos for k in ("via", "via_codigo", "rodovia")):
        vid = nz.obter_via(conn, campos.get("via") or campos.get("via_codigo")
                           or campos.get("rodovia"), campos.get("via_tipo"))
        sets_ponto["via_id"] = vid
    if "situacao" in campos and campos["situacao"]:
        sets_ponto["situacao_operacional_id"] = dbmod.domain_id(
            conn, "SITUACAO_OPERACIONAL", campos["situacao"])

    if sets_ponto:
        _snapshot(conn, ponto_id, antes)
        sets = ", ".join("%s=?" % k for k in sets_ponto)
        conn.execute("UPDATE PONTO_FISCALIZACAO SET %s WHERE id=?" % sets,
                     list(sets_ponto.values()) + [ponto_id])
        depois.update(sets_ponto)

    # coordenada -> POSICAO_GEOGRAFICA (cria se faltar)
    if "latitude" in campos or "longitude" in campos:
        lat = nz.to_float(campos.get("latitude"))
        lon = nz.to_float(campos.get("longitude"))
        if lat is None or lon is None:
            raise GovernancaError(422, "coordenada_invalida",
                                  "informe latitude E longitude juntas")
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise GovernancaError(422, "coordenada_invalida",
                                  "lat -90..90 e lon -180..180")
        pid_pos = dbmod.scalar(conn,
                               "SELECT posicao_id FROM PONTO_FISCALIZACAO "
                               "WHERE id=?", (ponto_id,))
        if pid_pos is None:
            pos_id = dbmod.insert(conn, "POSICAO_GEOGRAFICA", {
                "latitude": lat, "longitude": lon,
                "qualidade_posicao_id": dbmod.domain_id(
                    conn, "QUALIDADE_POSICAO", "colaborativa"),
                "precisao_metros": nz.to_float(
                    campos.get("precisao_metros"))})
            conn.execute("UPDATE PONTO_FISCALIZACAO SET posicao_id=? "
                         "WHERE id=?", (pos_id, ponto_id))
        else:
            conn.execute("UPDATE POSICAO_GEOGRAFICA SET latitude=?, "
                         "longitude=? WHERE id=?", (lat, lon, pid_pos))
        depois["latitude"], depois["longitude"] = lat, lon

    # Preserve a primeira vigência de cada categoria em uma única leitura.
    velocidades = {}
    if any(k.startswith("velocidade_") for k in campos):
        velocidades = {r["codigo"]: r for r in conn.execute("""
            SELECT c.codigo,c.id AS categoria,MIN(v.id) AS limite FROM CATEGORIA_VEICULO c
            LEFT JOIN LIMITE_VELOCIDADE v ON v.categoria_veiculo_id=c.id AND v.ponto_id=?
            WHERE c.codigo IN ('geral','leves','pesados') GROUP BY c.codigo,c.id
        """, (ponto_id,))}
    for chave, categoria in (("velocidade_geral", "geral"),
                             ("velocidade_leves", "leves"),
                             ("velocidade_pesados", "pesados")):
        if chave not in campos:
            continue
        val = nz.to_velocidade(campos[chave])
        if val is not None and not nz.velocidade_regulamentada(val):
            raise GovernancaError(422, "velocidade_invalida",
                                  "Informe um múltiplo de 10 entre 20 e 120 km/h.", campo=chave)
        cat_id = velocidades[categoria]["categoria"]
        limite_id = velocidades[categoria]["limite"]
        if limite_id is not None:
            conn.execute("UPDATE LIMITE_VELOCIDADE SET velocidade_kmh=? WHERE id=?", (val, limite_id))
        elif val is not None:
            dbmod.insert(conn, "LIMITE_VELOCIDADE", {
                "ponto_id": ponto_id, "categoria_veiculo_id": cat_id,
                "velocidade_kmh": val})
        depois[chave] = val

    if not depois:
        raise GovernancaError(422, "nada_a_editar",
                              "nenhum campo reconhecido para editar")
    conn.commit()
    registrar_alteracao(conn, ponto_id, ctx, "editado", motivo=None,
                        campos={"antes": antes, "depois": depois}, ip=ip)
    return depois


def _snapshot(conn, ponto_id, destino):
    row = conn.execute(
        "SELECT km, tipo_pista, observacoes, municipio_id, via_id, "
        "situacao_operacional_id FROM PONTO_FISCALIZACAO WHERE id=?",
        (ponto_id,)).fetchone()
    if row is not None:
        destino.update(dict(row))


def verificar_radar(conn, ponto_id, ctx, motivo=None, ip=None):
    garantir_esquema(conn)
    if not _existe_ponto(conn, ponto_id):
        raise GovernancaError(404, "ponto_nao_encontrado",
                              "ponto P-%d nao encontrado" % ponto_id)
    conn.execute("UPDATE PONTO_FISCALIZACAO SET verificacao_status='verificado' "
                 "WHERE id=?", (ponto_id,))
    conn.commit()
    registrar_alteracao(conn, ponto_id, ctx, "verificado", motivo=motivo,
                        ip=ip)


def desabilitar_radar(conn, ponto_id, ctx, motivo, ip=None):
    garantir_esquema(conn)
    if not (motivo or "").strip():
        raise GovernancaError(422, "motivo_obrigatorio",
                              "informe o motivo", campo="motivo")
    if not _existe_ponto(conn, ponto_id):
        raise GovernancaError(404, "ponto_nao_encontrado",
                              "ponto P-%d nao encontrado" % ponto_id)
    conn.execute(
        "UPDATE PONTO_FISCALIZACAO SET verificacao_status='desabilitado' "
        "WHERE id=?", (ponto_id,))
    conn.commit()
    registrar_alteracao(conn, ponto_id, ctx, "desabilitado", motivo=motivo,
                        ip=ip)


def remover_radar(conn, ponto_id, ctx, motivo, ip=None):
    """Tombstone: marca removido_em/motivo; NUNCA apaga a linha."""
    garantir_esquema(conn)
    if not (motivo or "").strip():
        raise GovernancaError(422, "motivo_obrigatorio",
                              "informe o motivo da remocao", campo="motivo")
    if not _existe_ponto(conn, ponto_id):
        raise GovernancaError(404, "ponto_nao_encontrado",
                              "ponto P-%d nao encontrado" % ponto_id)
    rotulo = (ctx or {}).get("rotulo") or "sistema"
    conn.execute(
        "UPDATE PONTO_FISCALIZACAO SET removido_em=?, removido_por=?, "
        "motivo_remocao=? WHERE id=?", (_agora(), rotulo, motivo, ponto_id))
    dbmod.confirmar(conn)
    registrar_alteracao(conn, ponto_id, ctx, "removido", motivo=motivo,
                        ip=ip)


##-- BUNDITA DE URSO #{8} -- Substituir o oficial exige decisao de moderacao fundamentada. ##
def resolver_correspondencia(conn, correspondencia_id, status, ctx, motivo=None):
    """Resolve o vinculo (oficial_vence|colaborativo_vence)."""
    if status not in ("oficial_vence", "colaborativo_vence"):
        raise GovernancaError(422, "status_invalido",
                              "status deve ser oficial_vence ou "
                              "colaborativo_vence")
    from .cruzamentos import incluir_evidencias, organizar, comparar
    from .leitura_sql import Leitura
    q = Leitura(conn)
    q.definir("vinculo", "SELECT * FROM CORRESPONDENCIA_PONTO WHERE id=?", [correspondencia_id])
    q.incluir("vinculo", "SELECT * FROM vinculo", "ponto_colaborativo_id ponto_oficial_id resolvido_em status")
    incluir_evidencias(q, "SELECT ponto_colaborativo_id AS id FROM vinculo UNION SELECT ponto_oficial_id FROM vinculo")
    linhas = q.executar()
    row = next(iter(linhas["vinculo"]), None)
    if row is None:
        raise GovernancaError(404, "correspondencia_nao_encontrada",
                              "correspondencia %s nao encontrada"
                              % correspondencia_id)
    if row["resolvido_em"]:
        if row["status"] == status:
            return
        raise GovernancaError(409, "correspondencia_resolvida",
                              "Esta correspondência já foi decidida; a decisão foi preservada.")
    evidencias = organizar(linhas)
    atual = evidencias[0].get(row["ponto_colaborativo_id"])
    fonte = comparar(evidencias, row["ponto_colaborativo_id"], row["ponto_oficial_id"])
    if (not atual or atual["removido_em"] or atual["verificacao_status"] == "desabilitado"
            or not fonte or not fonte["disponivel"]):
        raise GovernancaError(409, "correspondencia_indisponivel",
                              "O cadastro ou a fonte oficial não está mais disponível; refaça o cruzamento.")
    if status == "colaborativo_vence" and not (motivo or "").strip():
        raise GovernancaError(422, "motivo_obrigatorio",
                              "fundamente a substituicao do ponto oficial", campo="motivo")
    conn.execute("UPDATE CORRESPONDENCIA_PONTO SET status=?, resolvido_por=?, "
                 "resolvido_em=?, motivo=? WHERE id=?",
                 (status, (ctx or {}).get("rotulo"), _agora(), motivo,
                  correspondencia_id))
    conn.commit()
    if status == "colaborativo_vence":
        verificar_radar(conn, row["ponto_colaborativo_id"], ctx, motivo=motivo)
    if status == "oficial_vence":
        remover_radar(conn, row["ponto_colaborativo_id"], ctx,
                      motivo=motivo or "oficial vence a correspondencia")


# ---------------------------------------------------------------------------
# Usuarios/tokens via API de gestao
# ---------------------------------------------------------------------------
def criar_usuario_api(conn, dados, ctx):
    senha = dados.get("senha")
    temporaria = False
    if not senha:
        senha = gerar_senha_temporaria()
        temporaria = True
    uid = criar_usuario(
        conn, dados.get("login"), senha, nome=dados.get("nome"),
        email=dados.get("email"), papel=dados.get("papel") or "moderador",
        deve_trocar_senha=True if (temporaria or dados.get(
            "deve_trocar_senha")) else False)
    resposta = {"id": uid, "login": dados.get("login")}
    if temporaria:
        resposta["senha_temporaria"] = senha
    return resposta


# ---------------------------------------------------------------------------
# Estado do radar na CONSULTA publica (preferir colaborativo; esconder
# removidos/desabilitados). Usado por core.consultas.
# ---------------------------------------------------------------------------
##-- BUNDITA DE URSO #{8} -- Correspondencia automatica estava ocultando o ponto oficial sem revisao. ##
def clausulas_consulta(conn):
    """Clausulas SQL que escondem removidos/desabilitados e o oficial
    'perdedor' quando ha um colaborativo ativo correspondente.

    Devolve (clausulas, params) seguros: se a camada de governanca ainda nao
    existe na base (esquema antigo), devolve ([], []).
    """
    from .consultas import _visibilidade
    return _visibilidade(dbmod.publicacao(conn)), []
