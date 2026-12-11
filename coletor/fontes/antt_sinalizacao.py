"""Placas de velocidade publicadas pela ANTT no catálogo de sinalização."""
import io
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from coletor import http
from coletor.base import ColetorBase
from coletor.fontes import ckan, normalizacao as nz
from coletor.fontes.antt import ColetorANTT
from core import config
from core.dedup import normalizar_texto
from core.domains import UFS


_KML = "{http://www.opengis.net/kml/2.2}"
_UFS = {sigla for sigla, _ in UFS}


class _Celulas(HTMLParser):
    def __init__(self):
        super().__init__()
        self.linhas = []
        self.celulas = None
        self.texto = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.celulas = []
        elif tag in ("td", "th"):
            self.texto = []

    def handle_data(self, data):
        if self.texto is not None:
            self.texto.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.texto is not None:
            if self.celulas is not None:
                self.celulas.append("".join(self.texto).strip())
            self.texto = None
        elif tag == "tr" and self.celulas is not None:
            if len(self.celulas) == 2:
                self.linhas.append(self.celulas)
            self.celulas = None


def _campos(placa):
    celulas = _Celulas()
    celulas.feed(placa.findtext(_KML + "description", default=""))
    linhas = dict(celulas.linhas)
    for campo in placa.iter(_KML + "SimpleData"):
        if campo.get("name"):
            linhas[campo.get("name")] = campo.text
    for campo in placa.iter(_KML + "Data"):
        if campo.get("name"):
            linhas[campo.get("name")] = campo.findtext(_KML + "value")
    return {normalizar_texto(k): v for k, v in linhas.items() if v}


def _velocidade(valor):
    m = re.fullmatch(r"([1-9]\d{1,2})(?:[,.]0+)?\s*(?:km/h)?", str(valor or "").strip(), re.I)
    return int(m[1]) if m and 20 <= int(m[1]) <= 130 else None


def _placa(elemento):
    campos = _campos(elemento)
    leves = _velocidade(nz.pick(campos, "velocidade", "velocidade leve", "velocidade leves"))
    pesados = _velocidade(nz.pick(campos, "velocidade pesada", "velocidade pesados",
                                 "velocidade pesado", "velocidade_pesados", "velocidade2"))
    if leves is None and pesados is None:
        return None
    via = str(campos.get("RODOVIA") or "").strip()
    uf = normalizar_texto(campos.get("UF"))
    sentido = normalizar_texto(campos.get("SENTIDO"))
    if not via or uf not in _UFS or sentido not in ("CRESCENTE", "DECRESCENTE"):
        return None
    lat, lon = nz.to_float(campos.get("LATITUDE")), nz.to_float(campos.get("LONGITUDE"))
    if lat is None or lon is None:
        ponto = elemento.findtext(f"{_KML}Point/{_KML}coordinates", default="")
        partes = ponto.strip().split(",")
        if len(partes) < 2:
            return None
        lon, lat = nz.to_float(partes[0]), nz.to_float(partes[1])
    if lat is None or lon is None or not (-34 <= lat <= 6 and -74 <= lon <= -28):
        return None
    return {
        "id_kml": elemento.get("id"),
        "nome": elemento.findtext(_KML + "name"),
        "rodovia": via,
        "uf": uf,
        "km_publicado": campos.get("KM"),
        "sentido": sentido.lower(),
        "latitude": lat,
        "longitude": lon,
        "qualidade_posicao": "oficial",
        "situacao_publicada": campos.get("SITUACAO"),
        "velocidade_leves_kmh": leves,
        "velocidade_pesados_kmh": pesados,
        "campos_publicados": campos,
    }


def _ler_kml(arquivo):
    registros = []
    abertos = []
    for evento, elemento in ElementTree.iterparse(arquivo, events=("start", "end")):
        if evento == "start":
            abertos.append(elemento)
            continue
        if elemento.tag == _KML + "Placemark":
            registro = _placa(elemento)
            if registro is not None:
                registros.append(registro)
            if len(abertos) > 1:
                abertos[-2].remove(elemento)
        abertos.pop()
    return registros


class ColetorANTTSinalizacao(ColetorBase):
    FONTE = ColetorANTT.FONTE
    URL_CATALOGO = ColetorANTT.CKAN_BASE + "/dataset/sinalizacao"
    RECURSO = {
        "nome": "Sinalização das concessões (placas de velocidade por sentido)",
        "url_recurso": URL_CATALOGO,
        "formato_origem": "kmz",
        "periodicidade_segundos": 604800,
        "status_integracao": "ok",
    }
    MODO_COLETA = "documental"

    @classmethod
    def resolver_url(cls):
        return cls.URL_CATALOGO

    @classmethod
    def _url_arquivo(cls):
        try:
            recursos = ckan.package_show(ColetorANTT.CKAN_BASE, "sinalizacao",
                                         timeout=max(60, config.DEFAULT_TIMEOUT))
        except (ValueError, RuntimeError, OSError) as exc:
            raise http.ErroFonte("A ANTT não retornou o catálogo CKAN de sinalização") from exc
        opcoes = []
        for recurso in ckan.escolher_recursos(recursos, formato="kmz"):
            url = ColetorANTT._url_oficial(recurso.get("url"), cls.URL_CATALOGO)
            if url and unquote(urlsplit(url).path).lower().endswith(".kmz"):
                data = recurso.get("last_modified") or recurso.get("created") or ""
                opcoes.append((data, url))
        if not opcoes:
            raise http.ErroFonte("O catálogo de sinalização da ANTT não contém um KMZ oficial")
        return max(opcoes)[1]

    def carregar(self, origem):
        if origem and Path(origem).is_file():
            corpo = Path(origem).read_bytes()
        else:
            url = self._url_arquivo() if not origem or origem == self.URL_CATALOGO else origem
            if ColetorANTT._url_oficial(url, self.URL_CATALOGO) != url:
                raise http.ErroFonte("O KMZ de sinalização deve vir do domínio oficial da ANTT")
            corpo, _, destino = http.baixar(url, timeout=max(120, config.DEFAULT_TIMEOUT))
            if ColetorANTT._url_oficial(destino, self.URL_CATALOGO) != destino:
                raise http.ErroFonte("O download de sinalização saiu do domínio oficial da ANTT")
            if hasattr(self, "_diario_coleta"):
                self._diario_coleta["origem"] = destino

        try:
            with ZipFile(io.BytesIO(corpo)) as pacote:
                entradas = [entrada for entrada in pacote.infolist()
                            if entrada.filename.lower().endswith(".kml")]
                if (len(entradas) != 1 or
                        entradas[0].file_size > 4 * http.MAX_BYTES_PADRAO):
                    raise ValueError("O KMZ deve conter um KML de sinalização de tamanho aceitável")
                with pacote.open(entradas[0]) as arquivo:
                    registros = _ler_kml(arquivo)
        except (BadZipFile, ElementTree.ParseError) as exc:
            raise http.ErroFonte("Arquivo KMZ de sinalização inválido") from exc
        if not registros:
            raise http.ErroFonte("O KMZ não contém placas com velocidade, sentido e coordenadas válidos")
        return corpo, ".kmz", "application/vnd.google-earth.kmz", registros

    def identificador(self, raw):
        return raw["id_kml"]

    def normalizar(self, idx, raw):
        # A evidência documenta a placa no local publicado. Não cria radar nem
        # atribui o limite ao longo da via.
        return None
