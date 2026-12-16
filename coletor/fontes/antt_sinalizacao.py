"""Placas de velocidade publicadas pela ANTT no catálogo de sinalização."""
import csv
import io
import json
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from coletor import http
from coletor.base import ColetorBase
from coletor.fontes import ckan, normalizacao as nz, planilha
from coletor.fontes.antt import ColetorANTT
from core import atualizacoes, config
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


def _placa(campos, elemento=None):
    leves = _velocidade(nz.pick(campos, "velocidade", "velocidade leve", "velocidade leves",
                                 "velocidade_regulamentada_veiculos_leves"))
    pesados = _velocidade(nz.pick(campos, "velocidade pesada", "velocidade pesados",
                                 "velocidade pesado", "velocidade_pesados", "velocidade2",
                                 "velocidade_regulamentada_veiculos_pesados"))
    if leves is None and pesados is None:
        return None
    via = str(campos.get("RODOVIA") or "").strip()
    uf = normalizar_texto(campos.get("UF"))
    sentido = normalizar_texto(campos.get("SENTIDO"))
    if not via or uf not in _UFS or sentido not in ("CRESCENTE", "DECRESCENTE"):
        return None
    lat, lon = nz.to_float(campos.get("LATITUDE")), nz.to_float(campos.get("LONGITUDE"))
    if lat is None or lon is None:
        if elemento is None:
            return None
        ponto = elemento.findtext(f"{_KML}Point/{_KML}coordinates", default="")
        partes = ponto.strip().split(",")
        if len(partes) < 2:
            return None
        lon, lat = nz.to_float(partes[0]), nz.to_float(partes[1])
    if lat is None or lon is None or not (-34 <= lat <= 6 and -74 <= lon <= -28):
        return None
    return {
        "id_kml": elemento.get("id") if elemento is not None else None,
        "nome": elemento.findtext(_KML + "name") if elemento is not None else None,
        "rodovia": via,
        "uf": uf,
        "km_publicado": nz.pick(campos, "KM", "KM_M"),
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
            registro = _placa(_campos(elemento), elemento)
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
        "formato_origem": "csv|json|kmz",
        "periodicidade_segundos": 604800,
        "status_integracao": "ok",
    }
    MODO_COLETA = "documental"
    DOCUMENTOS_PRE_VALIDADOS = True  # _placa já validou cada evidência.

    def iniciar_execucao(self, recurso_id):
        self.conn.execute("UPDATE RECURSO_FONTE SET formato_origem=? WHERE id=? AND formato_origem='kmz'",
                          (self.RECURSO["formato_origem"], recurso_id))
        return super().iniciar_execucao(recurso_id)

    @classmethod
    def resolver_url(cls):
        return cls.URL_CATALOGO

    @classmethod
    def _opcoes(cls, recursos):
        # O CKAN chega a rotular o JSON de velocidade como HTML. A mesma
        # página publica também placas de proibição de ultrapassagem.
        arquivos = []
        for recurso in recursos:
            url = ColetorANTT._url_oficial(recurso.get("url"), cls.URL_CATALOGO)
            if not url:
                continue
            nome = unquote(urlsplit(url).path).split("/")[-1].lower()
            ext = Path(nome).suffix
            if ext not in (".csv", ".json", ".kmz"):
                continue
            titulo = normalizar_texto(recurso.get("name")) or ""
            if "VELOCIDADE" not in titulo and "velocidade" not in nome and ext != ".kmz":
                continue
            if "ULTRAPASS" in titulo or "ultrapass" in nome:
                continue
            data = str(recurso.get("last_modified") or recurso.get("created") or "")
            arquivos.append((data, ext, url))
        if not arquivos:
            return []
        dia = max(a[0][:10] for a in arquivos)
        # CSV e JSON da mesma publicação costumam diferir por alguns segundos.
        return [max(urls)[1] for ext in (".csv", ".json", ".kmz")
                if (urls := [(d, u) for d, tipo, u in arquivos if tipo == ext and d[:10] == dia])]

    @classmethod
    def _urls(cls):
        try:
            recursos = ckan.package_show(ColetorANTT.CKAN_BASE, "sinalizacao",
                                         timeout=max(60, config.DEFAULT_TIMEOUT))
            urls = cls._opcoes(recursos)
            if urls:
                return urls
        except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError) as exc:
            atualizacoes.evento("antt_sinalizacao.catalogo_erro", erro=str(exc))
        urls = cls._opcoes({"url": u} for u in ColetorANTT._links_da_pagina(cls.URL_CATALOGO))
        if not urls:
            raise http.ErroFonte("A ANTT não publicou arquivos de placas de velocidade no catálogo recebido")
        return urls

    def carregar(self, origem):
        if origem and not str(origem).startswith(("http:", "https:")):
            return self._ler(Path(origem).read_bytes(), Path(origem).suffix.lower())
        urls = self._urls() if not origem or origem.rstrip("/") == self.URL_CATALOGO else [origem]
        falhas = []
        for url in urls:
            if ColetorANTT._url_oficial(url, self.URL_CATALOGO) != url:
                raise http.ErroFonte("A sinalização deve vir do domínio oficial da ANTT")
            try:
                corpo, _, destino = http.baixar(url, timeout=max(120, config.DEFAULT_TIMEOUT))
                if ColetorANTT._url_oficial(destino, self.URL_CATALOGO) != destino:
                    raise http.ErroFonte("O download de sinalização saiu do domínio oficial da ANTT")
                if hasattr(self, "_diario_coleta"):
                    self._diario_coleta["origem"] = destino
                return self._ler(corpo, Path(urlsplit(url).path).suffix.lower())
            except (http.ErroFonte, ValueError, csv.Error) as exc:
                atualizacoes.evento("antt_sinalizacao.download_erro", url=url, erro=str(exc))
                falhas.append(str(exc))
        raise http.ErroFonte("Sinalização da ANTT: " + " | ".join(falhas))

    @staticmethod
    def _ler(corpo, ext):
        if ext == ".kmz" or corpo.startswith(b"PK"):
            return ColetorANTTSinalizacao._ler_kmz(corpo)
        if corpo.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
            raise http.ErroFonte("A ANTT devolveu HTML no lugar dos dados de velocidade")
        if ext == ".json":
            dados = json.loads(corpo.decode("utf-8-sig"))
            linhas = dados.get("velocidade_maxima") if isinstance(dados, dict) else dados
            mime = "application/json"
        elif ext == ".csv":
            try:
                linhas = planilha.ler_csv(corpo)
            except UnicodeDecodeError:
                linhas = planilha.ler_csv(corpo.decode("latin-1"))
            mime = "text/csv"
        else:
            raise http.ErroFonte("Formato de sinalização desconhecido")
        if not isinstance(linhas, list) or not all(isinstance(l, dict) for l in linhas):
            raise http.ErroFonte("Estrutura de placas de velocidade inválida")
        registros = []
        for linha in linhas:
            campos = {normalizar_texto(k): v for k, v in linha.items() if k and v not in ("", None)}
            placa = _placa(campos)
            if placa:
                registros.append(placa)
        if not registros:
            raise http.ErroFonte("Arquivo sem placas de velocidade válidas")
        return corpo, ext, mime, registros

    @staticmethod
    def _ler_kmz(corpo):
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
