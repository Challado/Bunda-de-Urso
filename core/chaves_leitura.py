"""Credenciais Bearer de leitura. Um arquivo privado por integração, sem varrer o diretório."""
import configparser
import hashlib
import hmac
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import caminhos, config, politica_acesso as politica
from .serializers import FORMATOS

ESTADO = "/api/v1/status/estados/{uf}"
ROTAS = politica.ROTAS_REGRAS | {"/api/v1/interface"}
LOCAL = {"uf", "municipio_ibge", "rodovia"}
COORD = {"lat", "lon", "raio"}
CADASTRO = LOCAL | {"tipo_radar", "modalidade", "incluir_inativos"}
# Um filtro obrigatório nunca pode ir para uma rota que o ignoraria.
FILTROS = {
    "/api/v1/radares": CADASTRO | COORD | {"sentido", "fiscalizacao_pontual",
                                          "incluir_operacoes", "incluir_trechos"},
    "/api/v1/radares/busca": CADASTRO,
    "/api/v1/trechos": LOCAL | COORD | {"sentido"},
    "/api/v1/operacoes": LOCAL | COORD | {"modalidade", "em"},
    "/api/v1/trafego": {"ponto_id"},
    "/api/v1/atualizacoes": {"fonte", "fonte_id", "recurso", "status"},
    ESTADO: {"uf"},
}
CAMPOS = set().union(*FILTROS.values())
ORCAMENTO = {
    "janela_segundos", "janela_longa_segundos", "chave_curta", "chave_longa",
    "cursor_ttl", "pagina_grande_min", "custo_base", "resultados_por_ponto",
    "custo_pagina_grande", "custo_cursor", "custo_uf", "raio_por_ponto_m",
    "bloqueio_1_s", "bloqueio_2_s", "bloqueio_3_s", "repetir_apos_s",
}
OPCOES = {
    "bearer", "ativo", "inicio_em", "expira_em", "redes", "user_agent_regex",
    "metodos", "rotas", "formatos", "parametros", "obrigatorios", "uf_inteira",
    "sem_cota", "ignorar_bloqueios", "limite_max", "permitir_limite_zero",
    "timeout_consulta", "raio_max_m", "cursor_max", "leituras_curta", "leituras_longa", "intervalo_s",
}


class Invalida(Exception):
    """Credencial ausente no servidor, incorreta ou fora da validade."""


class Negada(Exception):
    """A chave é válida, mas não autoriza esta consulta."""


@dataclass(frozen=True)
class Perfil:
    identidade: str
    sem_cota: bool = True
    ignorar_bloqueios: bool = True
    timeout_consulta: int = 60
    cursor_max: int | None = None
    leituras_curta: int = 0
    leituras_longa: int = 0
    intervalo_s: int = 0
    orcamento: dict = field(default_factory=dict)


def _arquivo(nome):
    # Não siga links nem abra dispositivos ou bloqueie o CGI numa FIFO.
    try:
        pasta = os.open(os.path.join(caminhos.data_dir(), "chaves"),
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open(nome + ".conf", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=pasta)
        finally:
            os.close(pasta)
        with os.fdopen(fd, "rb") as entrada:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Invalida()
            dados = entrada.read(32769)
    except OSError:
        raise Invalida() from None
    if len(dados) > 32768:
        raise ValueError()
    leitor = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    try:
        leitor.read_string(dados.decode("utf-8"))
    except configparser.Error:
        raise ValueError() from None
    if leitor.defaults() or "chave" not in leitor or set(leitor.sections()) - {"chave", "filtros", "abuso"}:
        raise ValueError()
    return leitor


def _lista(texto, permitidos=None):
    itens = {item.strip() for item in texto.split(",")}
    if "" in itens or (permitidos is not None and not itens <= permitidos):
        raise ValueError()
    return itens


def _numero(op, campo, minimo, maximo, padrao=None):
    if campo not in op:
        return padrao
    valor = op[campo]
    if not valor.isdecimal() or not minimo <= int(valor) <= maximo:
        raise ValueError()
    return int(valor)


def _data(texto):
    data = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    return data if data.tzinfo else data.replace(tzinfo=timezone.utc)


def _formato(nome):
    return "edifact" if nome == "edi" else nome


def _restringir(op, filtros, categoria, rota, params, limite):
    suportados = FILTROS.get(categoria, set())
    if "parametros" in op:
        permitidos = _lista(op["parametros"], CAMPOS | {"limite", "cursor", "depois", "formato", "delimitador"})
        if set(params) - {"rota"} - permitidos:
            raise Negada()
    exigidos = _lista(op["obrigatorios"], CAMPOS) if "obrigatorios" in op else set()
    if not (exigidos | set(filtros)) <= suportados:
        raise Negada()
    for campo in exigidos | set(filtros):
        if categoria == ESTADO:
            valor = rota.rsplit("/", 1)[1]
        else:
            valor = params.get(campo)
        valores = _lista(filtros[campo]) if campo in filtros else None
        if campo not in params and categoria != ESTADO and valores and len(valores) == 1:
            valor = params[campo] = next(iter(valores))
        if not isinstance(valor, (str, int, float)) or not str(valor).strip():
            raise Negada()
        if valores and str(valor) not in valores:
            raise Negada()
        # Alguns filtros opcionais são ignorados pelo endpoint quando recebem 0 ou false.
        if not valor and campo not in COORD and not campo.startswith("incluir_") and campo != "fiscalizacao_pontual":
            raise Negada()
        if campo == "fonte_id" and not re.fullmatch(r"(?:[sS]-)?[1-9][0-9]*", str(valor)):
            raise Negada()
    if not op.getboolean("uf_inteira", fallback=True):
        if categoria == ESTADO or (categoria == "/api/v1/radares/busca" and not any(
                str(params.get(k) or "").strip() for k in ("municipio_ibge", "rodovia"))):
            raise Negada()
    teto = _numero(op, "limite_max", 1, config.MAX_LIMITE, politica.limite())
    if limite is not None:
        if "limite" not in params:
            params["limite"] = str(min(limite, teto))
        elif limite > teto or (limite == 0 and not op.getboolean("permitir_limite_zero", fallback=False)):
            raise Negada()
    raio = _numero(op, "raio_max_m", config.MIN_RAIO, config.MAX_RAIO)
    if raio is not None and "raio" in suportados:
        try:
            pedido = int(params.get("raio", config.DEFAULT_RAIO))
        except (ValueError, TypeError, OverflowError):
            raise Negada() from None
        if not (params.get("lat") or params.get("lon")) or pedido > raio:
            raise Negada()


def autorizar(ambiente, ip, agente, categoria, rota, params, limite):
    cabecalho = (ambiente.get("HTTP_AUTHORIZATION") or "").strip().split(None, 1)
    if not cabecalho or cabecalho[0].lower() != "bearer":
        return None
    if len(cabecalho) != 2 or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", cabecalho[1]):
        raise Invalida()
    token = cabecalho[1]
    identidade = "bearer|" + hashlib.sha256(token.encode()).hexdigest()
    simples = caminhos.valor("api", "bearer_leitura")[0]
    if "." not in token and simples and hmac.compare_digest(token.encode(), simples.encode()):
        return Perfil(identidade)
    nome, _, segredo = token.partition(".")
    if not segredo or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", nome):
        raise Invalida()
    leitor = _arquivo(nome)
    op = leitor["chave"]
    if not hmac.compare_digest(token.encode(), op.get("bearer", "").encode()):
        raise Invalida()
    filtros = leitor["filtros"] if "filtros" in leitor else {}
    abuso = dict(leitor["abuso"]) if "abuso" in leitor else {}
    if set(op) - OPCOES or set(filtros) - CAMPOS or set(abuso) - ORCAMENTO:
        raise ValueError()
    agora = datetime.now(timezone.utc)
    if (not op.getboolean("ativo", fallback=True)
            or ("inicio_em" in op and agora < _data(op["inicio_em"]))
            or ("expira_em" in op and agora >= _data(op["expira_em"]))):
        raise Invalida()
    origem = {"redes": list(_lista(op["redes"]))} if "redes" in op else {}
    if "user_agent_regex" in op:
        origem["user_agent_regex"] = op["user_agent_regex"]
    regra = politica.Regra(*politica._seletor(origem, 1, ROTAS, rota_obrigatoria=False))
    if not regra.corresponde(categoria, ip, agente, 0, 0):
        raise Negada()
    if "rotas" in op and categoria not in _lista(op["rotas"], ROTAS):
        raise Negada()
    if ambiente.get("REQUEST_METHOD", "GET").upper() not in _lista(op.get("metodos", "GET,POST"), {"GET", "POST"}):
        raise Negada()
    formato = _formato(str(params.get("formato") or "json").lower())
    if "formatos" in op and formato not in {_formato(f) for f in _lista(op["formatos"], set(FORMATOS))}:
        raise Negada()
    _restringir(op, filtros, categoria, rota, params, limite)
    perfil = Perfil(identidade, sem_cota=op.getboolean("sem_cota", fallback=False),
                    ignorar_bloqueios=op.getboolean("ignorar_bloqueios", fallback=False),
                    timeout_consulta=_numero(op, "timeout_consulta", 1, 60, 60),
                    cursor_max=_numero(op, "cursor_max", 0, 2**31 - 1),
                    leituras_curta=_numero(op, "leituras_curta", 1, 10**9, 0),
                    leituras_longa=_numero(op, "leituras_longa", 1, 10**9, 0),
                    intervalo_s=_numero(op, "intervalo_s", 1, 86400, 0),
                    orcamento={("abuso", k): v for k, v in abuso.items()})
    if perfil.sem_cota and (perfil.leituras_curta or perfil.leituras_longa or perfil.intervalo_s
                            or set(abuso) - {"cursor_ttl"}):
        raise ValueError()
    return perfil
