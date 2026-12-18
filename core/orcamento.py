"""Orçamento entre processos CGI. Nenhuma trava permanece durante a consulta SQL."""
import base64
import fcntl
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import struct
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import caminhos, chaves_leitura, geo, parametros_abuso, politica_acesso as politica

ATUAL = ContextVar("orcamento_da_consulta", default=None)
COOKIE = "radar_visita"


def parametros(alteracoes=None):
    gravados = caminhos._ler_conf()[0]
    valores = {}
    for nome, padrao in parametros_abuso.PADROES.items():
        par = ("abuso", nome)
        bruto = (alteracoes or {}).get(par, gravados.get(par, padrao))
        if nome in parametros_abuso.NUMEROS:
            _, minimo, maximo = parametros_abuso.NUMEROS[nome]
            if not isinstance(bruto, str) or not bruto.isdecimal() or not minimo <= int(bruto) <= maximo:
                raise ValueError(f"abuso.{nome} deve estar entre {minimo} e {maximo}.")
            valores[nome] = int(bruto)
        else:
            valores[nome] = _redes(bruto)
    if valores["janela_segundos"] >= valores["janela_longa_segundos"]:
        raise ValueError("A janela longa deve superar a curta.")
    if not valores["bloqueio_1_s"] <= valores["bloqueio_2_s"] <= valores["bloqueio_3_s"]:
        raise ValueError("As durações de bloqueio devem ser crescentes.")
    return valores


@lru_cache(maxsize=16)
def _redes(texto):
    if len(texto) > 2048:
        raise ValueError("Lista de redes muito longa.")
    return tuple(ipaddress.ip_network(c.strip()) for c in texto.split(",") if c.strip())


def _hash(valor):
    return hashlib.sha256(valor.encode()).hexdigest()


def _normalizar(agente):
    return re.sub(r"\d+(?:[._-]\d+)*", "", " ".join(agente.casefold().split())) or "-"


class Recusa(Exception):
    def __init__(self, status, codigo, mensagem, espera=None):
        super().__init__(mensagem)
        if espera is None:
            espera = caminhos.inteiro("abuso", "repetir_apos_s")
        self.status, self.codigo, self.espera = status, codigo, max(1, int(espera))


@contextmanager
def _trava(pasta):
    fd = os.open(pasta / "controle.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o660)
    with os.fdopen(fd) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _gravar(caminho, dados):
    with NamedTemporaryFile(dir=caminho.parent, delete=False) as saida:
        temp = Path(saida.name)
        try:
            saida.write(dados)
            saida.close()
            os.replace(temp, caminho)
        finally:
            temp.unlink(missing_ok=True)


def _segredo(pasta):
    arquivo = pasta / "assinatura"
    if not arquivo.exists():
        with _trava(pasta):
            if not arquivo.exists():
                _gravar(arquivo, secrets.token_bytes(32))
    with os.fdopen(os.open(arquivo, os.O_RDONLY | os.O_NOFOLLOW), "rb") as entrada:
        chave = entrada.read(33)
    if len(chave) != 32:
        raise ValueError("Segredo inválido.")
    return chave


def _prefixo(ip, bits):
    return str(ipaddress.ip_network((ip, bits), strict=False))


def _posicao(params):
    try:
        lat, lon = float(params["lat"]), float(params["lon"])
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return [lat, lon]
    except (KeyError, ValueError, TypeError, OverflowError):
        pass


def _penalidades(estado, ponto, agente, cfg):
    extra = 0
    agentes = estado.setdefault("agentes", [])
    if agente not in agentes and len(agentes) <= cfg["agentes_por_ip"]:
        agentes.append(agente)
    if len(agentes) > cfg["agentes_por_ip"]:
        extra += cfg["custo_troca_agente"]
    if ponto:
        pontos = estado.setdefault("pontos", [])
        if not pontos:
            estado["origem"] = ponto
        if ponto not in pontos and len(pontos) < cfg["grade_pontos"]:
            pontos.append(ponto)
        if geo.haversine_m(*estado["origem"], *ponto) >= cfg["grade_extensao_m"]:
            estado["extensa"] = True
        if len(pontos) >= cfg["grade_pontos"] and estado.get("extensa"):
            extra += cfg["custo_grade"]
    return extra


class Controle:
    def __init__(self, rota, ambiente, endereco, params, limite):
        self.categoria = politica.categoria_rota(rota)
        self.estado = self.categoria == "/api/v1/status/estados/{uf}"
        self.pasta = Path(caminhos.dentro_dados("abuso/orcamento", "controle de consultas"))
        self.pasta.mkdir(mode=0o770, parents=True, exist_ok=True)
        self.segredo = _segredo(self.pasta)
        ip = politica._ip(endereco)
        ip = getattr(ip, "ipv4_mapped", None) or ip
        self.ip = str(ip) if ip else "desconhecido"
        prefixo = _prefixo(ip, 24 if ip.version == 4 else 64) if ip else self.ip
        agente = (ambiente.get("HTTP_USER_AGENT") or "")[:512]
        self.agente = _hash(_normalizar(agente))
        try:
            self.bearer = bearer = chaves_leitura.autorizar(
                ambiente, ip, agente, self.categoria, rota, params, limite)
        except chaves_leitura.Invalida:
            raise Recusa(401, "bearer_invalido", "Chave de leitura inválida.") from None
        except chaves_leitura.Negada:
            raise Recusa(403, "consulta_negada", "A chave não autoriza esta consulta.") from None
        self.cfg = cfg = parametros(bearer.orcamento if bearer else None)
        self.agente_exato = _hash(agente)
        self.cookie = None
        if bearer:
            self.identidade = bearer.identidade
            self.livre = bearer.ignorar_bloqueios
            self.ampla = True
            if limite is not None:
                limite = int(params.get("limite", limite))
        else:
            self.identidade = prefixo + "|" + self.agente_exato
            isento = ip and any(ip in rede for rede in cfg["redes_isentas"])
            chave = politica.chave_leitura_valida(ambiente)
            self.ampla = isento or chave
            self.livre = self.ampla or politica.liberado(self.categoria, self.ip, agente)
        self.campo = "depois" if self.estado else "cursor"
        filtros = {k: str(v) for k, v in params.items()
                   if k not in ("rota", self.campo, "limite", "formato", "delimitador")}
        self.consulta = _hash(json.dumps([rota, filtros], sort_keys=True))
        self.offset = self.profundidade = 0
        if self.estado and "cursor" in params:
            raise Recusa(422, "cursor_invalido", "Use o valor de proximo_depois no parâmetro depois.")
        if self.campo in params:
            self.offset, self.profundidade = self._ler_cursor(params[self.campo])
            params[self.campo] = str(self.offset)
        if bearer and bearer.cursor_max is not None and self.profundidade > bearer.cursor_max:
            raise Recusa(403, "consulta_negada", "A chave não autoriza esta profundidade de paginação.")
        if not self.livre:
            status = politica.bloqueio(self.categoria, self.ip, agente,
                                       float("inf") if limite == 0 else limite or 0, self.profundidade)
            if status:
                self._recusar(status, "regra", 0, cfg["repetir_apos_s"])
        if not self.ampla and self.profundidade > cfg["cursor_publico_max"]:
            raise Recusa(401, "chave_leitura_obrigatoria", "Solicite uma chave de leitura para continuar.")
        if not self.ampla and rota == "/api/v1/radares/busca" and params.get("uf") and not any(
                str(params.get(k) or "").strip() for k in ("rodovia", "municipio_ibge")):
            raise Recusa(422, "filtro_obrigatorio", "Informe rodovia ou município além da UF, ou use uma chave.")
        self.ponto = _posicao(params)
        custo = cfg["custo_base"]
        if "raio" in params and rota in politica.ROTAS_PAGINADAS:
            try:
                raio = int(params["raio"])
            except (ValueError, TypeError, OverflowError):
                raise Recusa(422, "raio_invalido", "Informe um raio em metros.") from None
            if not self.ampla and raio > cfg["raio_publico_m"]:
                raise Recusa(422, "raio_invalido", f"Raio público de até {cfg['raio_publico_m']} m.")
            custo += max(0, raio) // cfg["raio_por_ponto_m"]
        if self.profundidade:
            custo += cfg["custo_cursor"]
        if limite == 0 or (limite or 0) >= cfg["pagina_grande_min"]:
            custo += cfg["custo_pagina_grande"]
        if self.estado or (params.get("uf") and not (params.get("rodovia") or params.get("municipio_ibge"))):
            custo += cfg["custo_uf"]
        self.contas = []
        if bearer:
            if not bearer.sem_cota:
                self.contas.append(("chave", bearer.identidade, "chave"))
        elif chave and not isento:
            self.contas.append(("chave", ambiente["HTTP_X_RADAR_LEITURA"].strip(), "chave"))
        elif not self.livre:
            perfil = self._perfil(ambiente, agente)
            # A cota global de um cliente genérico não deve bloquear o site
            # inteiro quando ele imita o User-Agent de um navegador popular.
            site = perfil == "site" or self.cookie is not None
            grupo = ("site:" if site else "") + self.agente
            self.contas.extend([("ip", self.ip, perfil), ("rede", prefixo, "rede"),
                                ("agente", grupo, "rede" if site else "agente")])
            if ip and ip.version == 6:
                self.contas.append(("rede", _prefixo(ip, 48), "rede"))
            if ip:
                self.contas.extend(("nuvem", str(r), "nuvem") for r in cfg["redes_nuvem"] if ip in r)
        self._debitar(custo, inicio=True)

    def _assinar(self, uso, prazo, offset=0, profundidade=0):
        dados = struct.pack(">QQQ", prazo, offset, profundidade)
        escopo = (uso + "|" + self.identidade).encode()
        mac = hmac.digest(self.segredo, escopo + dados, "sha256")
        return base64.urlsafe_b64encode(dados + mac).rstrip(b"=").decode()

    def _validar(self, token, uso):
        if not isinstance(token, str) or not re.fullmatch("[a-zA-Z0-9_-]{75}", token):
            return None
        dados = base64.urlsafe_b64decode(token + "=")
        valores = struct.unpack(">QQQ", dados[:24])
        if hmac.compare_digest(token, self._assinar(uso, *valores)) and valores[0] > time.time():
            return valores[1:]

    def _ler_cursor(self, token):
        valor = self._validar(token, self.consulta)
        if valor is None:
            raise Recusa(422, "cursor_invalido", "Cursor inválido ou expirado. Reinicie a consulta.")
        return valor

    def _perfil(self, env, agente):
        navegador = re.search(r"Mozilla/|Chrome/|Safari/|Firefox/|Edg/", agente, re.I)
        if not navegador:
            if not agente.strip() or re.search(
                    r"curl|wget|python|urllib|requests|httpx|node|go-http-client|axios|okhttp|libwww|java/|aiohttp|undici",
                    agente, re.I):
                return "generico"
            return "ip"
        if not (env.get("HTTP_ACCEPT_LANGUAGE") and env.get("HTTP_SEC_FETCH_SITE") == "same-origin"
                and env.get("HTTP_SEC_FETCH_MODE") in ("cors", "same-origin")):
            return "generico"
        visita = re.search(r"(?:^|;\s*)" + COOKIE + "=([^;]+)", env.get("HTTP_COOKIE", ""))
        if visita and self._validar(visita[1], "visita"):
            return "site"
        ttl = self.cfg["sessao_ttl"]
        token = self._assinar("visita", int(time.time()) + ttl)
        seguro = "; Secure" if env.get("HTTPS") in ("on", "1") or env.get("SERVER_PORT") == "443" else ""
        self.cookie = (f"{COOKIE}={token}; Max-Age={ttl}; Path={caminhos.web_inicio()}; "
                       f"HttpOnly; SameSite=Strict{seguro}")
        return "ip"

    def resposta(self, resultado):
        campo = "proximo_" + self.campo
        proximo = resultado.get(campo)
        total = resultado.get("retornados")
        if total is None:
            total = sum(len(resultado.get(k) or []) for k in ("pontos", "coletores", "estados", "fontes"))
        if proximo is not None:
            profundidade = self.profundidade + len(resultado["pontos"]) if self.estado else int(proximo)
            resultado[campo] = self._assinar(self.consulta, int(time.time()) + self.cfg["cursor_ttl"],
                                             int(proximo), profundidade)
            if not self.ampla and profundidade > self.cfg["cursor_publico_max"]:
                resultado["exige_chave"] = True
        self._debitar(math.ceil(total / self.cfg["resultados_por_ponto"]), inicio=False)

    def _recusar(self, status, motivo, pontos, espera, identidade=None):
        pasta = Path(caminhos.log_dir())
        pasta.mkdir(mode=0o770, parents=True, exist_ok=True)
        evento = dict(quando=int(time.time()), ip=self.ip, rota=self.categoria, pontos=pontos,
                      motivo=motivo, identidade=identidade, status=status, repetir_apos=espera)
        fd = os.open(pasta / "abuso.log", os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o660)
        with os.fdopen(fd, "a") as log:
            log.write(json.dumps(evento) + "\n")
        raise Recusa(status, "acesso_limitado", "Limite de acesso atingido. Aguarde antes de consultar.", espera)

    def _debitar(self, custo, inicio):
        if not custo or not self.contas:
            return
        cfg, agora = self.cfg, int(time.time())
        with _trava(self.pasta):
            arquivos = {}
            recusas = []
            for tipo, valor, perfil in self.contas:
                indice = _hash(tipo + ":" + valor)
                caminho = self.pasta / (indice[:2] + ".json")
                if caminho not in arquivos:
                    try:
                        with os.fdopen(os.open(caminho, os.O_RDONLY | os.O_NOFOLLOW), "rb") as entrada:
                            anterior = json.load(entrada)
                    except FileNotFoundError:
                        anterior = {}
                    arquivos[caminho] = {k: v for k, v in anterior.items() if v["expira"] > agora}
                grupo = arquivos[caminho]
                if indice not in grupo and len(grupo) >= cfg["entradas_por_particao"]:
                    self._recusar(429, "particao_cheia", custo, cfg["repetir_apos_s"])
                conta = grupo.setdefault(indice, {})
                nome = tipo + ":" + (indice[:16] if tipo in ("chave", "agente") else valor)
                if conta.get("bloqueio", 0) > agora:
                    recusas.append((403, nome, custo, conta["bloqueio"] - agora))
                    continue
                if conta.get("curta", 0) <= agora:
                    conta.update(curta=agora + cfg["janela_segundos"], gasto=0, sinais={}, leituras=0)
                if conta.get("longa", 0) <= agora:
                    conta.update(longa=agora + cfg["janela_longa_segundos"], diario=0, leituras_longas=0)
                debito = custo
                if inicio and (tipo == "ip" or (tipo == "rede" and valor.endswith("/64"))):
                    debito += _penalidades(conta["sinais"], self.ponto, self.agente_exato, cfg)
                conta["gasto"] += debito
                conta["diario"] += debito
                espera = max(conta["curta"] if conta["gasto"] > cfg[perfil + "_curta"] else 0,
                             conta["longa"] if conta["diario"] > cfg[perfil + "_longa"] else 0)
                if inicio and self.bearer:
                    # O débito pelos resultados não conta como outra requisição.
                    conta["leituras"] = conta.get("leituras", 0) + 1
                    conta["leituras_longas"] = conta.get("leituras_longas", 0) + 1
                    if self.bearer.leituras_curta and conta["leituras"] > self.bearer.leituras_curta:
                        espera = max(espera, conta["curta"])
                    if self.bearer.leituras_longa and conta["leituras_longas"] > self.bearer.leituras_longa:
                        espera = max(espera, conta["longa"])
                    if not espera and self.bearer.intervalo_s:
                        if conta.get("proxima", 0) > agora:
                            recusas.append((429, nome, debito, conta["proxima"] - agora))
                        else:
                            conta["proxima"] = agora + self.bearer.intervalo_s
                if espera:
                    vezes = conta.get("vezes", 0) + 1 if conta.get("ultima", 0) > agora else 1
                    conta.update(vezes=vezes, ultima=agora + cfg["janela_longa_segundos"])
                    if vezes > 1:
                        conta["bloqueio"] = agora + cfg[f"bloqueio_{min(3, vezes-1)}_s"]
                        # A reincidência é observada também depois da suspensão.
                        conta["ultima"] = conta["bloqueio"] + cfg["janela_longa_segundos"]
                        recusas.append((403, nome, debito, conta["bloqueio"] - agora))
                    else:
                        recusas.append((429, nome, debito, espera - agora))
                conta["expira"] = max(conta["longa"], conta["curta"], conta.get("proxima", 0),
                                      conta.get("bloqueio", 0),
                                      conta.get("ultima", 0))
            for caminho, grupo in arquivos.items():
                _gravar(caminho, json.dumps(grupo, separators=(",", ":")).encode())
        if recusas:
            status, _, pontos, espera = max(recusas, key=lambda r: (r[0] == 403, r[3]))
            motivo = "suspensao" if status == 403 else "orcamento"
            self._recusar(status, motivo, pontos, espera, [r[1] for r in recusas])
