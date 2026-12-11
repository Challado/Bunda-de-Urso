"""Referência espacial de endereços do Censo 2022, publicada pelo IBGE."""
import csv
from collections import defaultdict
import io
import re
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit
from zipfile import ZipFile

from coletor import http
from core import geo
from core.dedup import normalizar_texto

CATALOGO = ("https://ftp.ibge.gov.br/Cadastro_Nacional_de_Enderecos_para_Fins_Estatisticos/"
            "Censo_Demografico_2022/Arquivos_CNEFE/CSV/Municipio/")
_TIPOS = {"AV": "AVENIDA", "R": "RUA", "TV": "TRAVESSA"}
_LOGRADOURO = r"(?:AV(?:ENIDA)?|R(?:UA)?|TV|TRAVESSA|ALAMEDA|PRA[CÇ]A|ESTRADA)\.?\s+.+?"
_NUMERO = re.compile(rf"^({_LOGRADOURO})(?:\s*[,;]\s*|\s+)(?:N\s*[º°O.]\s*)?([\d.]+)$")
_CRUZAMENTO = re.compile(rf"^({_LOGRADOURO})\s+X\s+({_LOGRADOURO})$")
_REFERENCIA = re.compile(r"\b(KM|RODOVIA|ENTRE|PROXIMO|PROX|OPOS[T]?O|FRENTE|ESQUINA|ALTURA|SN)\b")


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == "a" and (href := dict(attrs).get("href")):
            self.hrefs.append(href)


def baixar_municipio(ibge, uf):
    pasta = f"{CATALOGO}{ibge[:2]}_{uf}/"
    pagina, _, _ = http.baixar(pasta)
    links = _Links()
    links.feed(pagina.decode("utf-8", "replace"))
    arquivos = {urljoin(pasta, href) for href in links.hrefs
                if re.fullmatch(rf"{ibge}_[^/]+\.zip", unquote(href), re.I)}
    if len(arquivos) != 1:
        raise http.ErroFonte(f"Arquivo único do CNEFE não encontrado para o município {ibge}")
    url = arquivos.pop()
    corpo, _, destino = http.baixar(url, timeout=120)
    if urlsplit(destino).netloc != urlsplit(CATALOGO).netloc or not destino.startswith("https://"):
        raise http.ErroFonte("O download do CNEFE saiu do domínio oficial do IBGE")
    return corpo, destino


def _rua(texto):
    tipo, _, nome = normalizar_texto(texto).partition(" ")
    tipo = tipo.rstrip(".")
    return _TIPOS.get(tipo, tipo) + " " + nome.replace(".", "")


def endereco(texto):
    """Reconhece rua e número explícito ou duas ruas ligadas por X."""
    texto = normalizar_texto(texto)
    if not texto or _REFERENCIA.search(texto):
        return None
    if cruzamento := _CRUZAMENTO.fullmatch(texto):
        ruas = tuple(sorted(_rua(s) for s in cruzamento.groups()))
        return ruas if ruas[0] != ruas[1] else None
    if numero := _NUMERO.fullmatch(texto):
        rua, valor = numero.groups()
        if re.fullmatch(r"[1-9]\d{0,4}|[1-9]\d?\.\d{3}", valor):
            return _rua(rua), int(valor.replace(".", ""))
    return None


def coordenadas(corpo, ibge, enderecos):
    """Lê somente os logradouros necessários e conserva as coordenadas de porta."""
    ruas = {rua for e in enderecos for rua in e if isinstance(rua, str)}
    portas = defaultdict(set)
    with ZipFile(io.BytesIO(corpo)) as pacote:
        entradas = [e for e in pacote.infolist()
                    if re.fullmatch(rf"{ibge}_[^/]+\.csv", e.filename, re.I)]
        if (len(entradas) != 1 or entradas[0].file_size > 16 * http.MAX_BYTES_PADRAO):
            raise ValueError("O ZIP do CNEFE deve conter um CSV do município de tamanho aceitável")
        with pacote.open(entradas[0]) as membro:
            leitor = csv.DictReader(io.TextIOWrapper(membro, encoding="utf-8-sig"), delimiter=";")
            campos = {"COD_MUNICIPIO", "NOM_TIPO_SEGLOGR", "NOM_TITULO_SEGLOGR", "NOM_SEGLOGR",
                      "NUM_ENDERECO", "LATITUDE", "LONGITUDE", "NV_GEO_COORD"}
            if not campos.issubset(leitor.fieldnames or []):
                raise ValueError("Colunas do CNEFE alteradas")
            for linha in leitor:
                if linha["COD_MUNICIPIO"] != ibge or linha["NV_GEO_COORD"] not in ("1", "2"):
                    continue
                tipo, titulo, nome = (linha[c] or "" for c in
                                     ("NOM_TIPO_SEGLOGR", "NOM_TITULO_SEGLOGR", "NOM_SEGLOGR"))
                if not tipo or not nome:
                    continue
                rua = _rua(" ".join(s for s in (tipo, titulo, nome) if s))
                numero = linha["NUM_ENDERECO"] or ""
                if rua not in ruas or not numero.isdecimal():
                    continue
                try:
                    lat, lon = float(linha["LATITUDE"]), float(linha["LONGITUDE"])
                except (ValueError, TypeError):
                    continue
                if -34 <= lat <= 6 and -74 <= lon <= -28:
                    portas[rua].add((int(numero), lat, lon))
    return {end: pos for end in enderecos if (pos := _local(end, portas)) is not None}


def _local(end, portas):
    rua, outro = end
    if isinstance(outro, int):
        pontos = sorted((lat, lon) for num, lat, lon in portas[rua] if num == outro)
        if pontos and all(geo.haversine_m(*pontos[0], *p) <= 40 for p in pontos[1:]):
            return pontos[0]
        return None

    # Consulta endereços das duas ruas em células de cerca de 100 m.
    # Pares distantes ou mais de um cruzamento plausível ficam sem posição.
    indice = defaultdict(list)
    for _, lat, lon in portas[outro]:
        indice[_celula(lat, lon)].append((lat, lon))
    candidatos = []
    for _, lat, lon in portas[rua]:
        y, x = _celula(lat, lon)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for a, b in indice.get((y + dy, x + dx), ()):
                    distancia = geo.haversine_m(lat, lon, a, b)
                    if distancia <= 55:
                        candidatos.append((distancia, (lat + a) / 2, (lon + b) / 2))
    if candidatos:
        _, lat, lon = min(candidatos)
        if all(geo.haversine_m(lat, lon, a, b) <= 80 for _, a, b in candidatos):
            return lat, lon
    return None


def _celula(lat, lon):
    return int(lat * 1000), int(lon * 1000)
