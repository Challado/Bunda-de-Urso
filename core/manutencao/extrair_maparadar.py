"""Extrai os marcadores das páginas públicas do MapaRadar para conferência."""
import argparse
from collections import Counter
from datetime import date
from html.parser import HTMLParser
import json
import math
import re
from urllib.parse import urljoin, urlsplit

from coletor import http, politica_http
from core.contexto_api import operacao_local
from core.domains import UFS

ORIGEM = "https://maparadar.com"
TERMOS = ORIGEM + "/termos.html"
TIPOS = {
    1: "radar_fixo",
    2: "radar_movel",
    4: "semaforo_com_camera",
    5: "semaforo_com_radar",
    6: "policia_rodoviaria",
    7: "pedagio",
    9: "lombada",
}
TIPOS_RADAR = {1, 2, 5}


class _Mapa(HTMLParser):
    def __init__(self):
        super().__init__()
        self.referencias = []

    def handle_starttag(self, tag, attrs):
        atributos = dict(attrs)
        if atributos.get("id") == "map" and atributos.get("data-alerts"):
            self.referencias.append(atributos["data-alerts"])


def _url_alertas(pagina, html):
    mapa = _Mapa()
    mapa.feed(html.decode("utf-8-sig", "replace"))
    if len(mapa.referencias) != 1:
        raise ValueError("A página não apresentou um único arquivo de marcadores.")
    url = urljoin(pagina, mapa.referencias[0])
    partes = urlsplit(url)
    prefixo = re.escape(urlsplit(pagina).path)
    if (partes.scheme != "https" or partes.netloc != "maparadar.com"
            or not re.fullmatch(prefixo + r"alerts/[\w.-]+\.json", partes.path)
            or partes.query or partes.fragment):
        raise ValueError("Endereço inesperado para o arquivo de marcadores desta UF.")
    return url


def _marcador(linha, vias):
    if not isinstance(linha, list) or len(linha) not in (7, 8):
        raise ValueError("formato de marcador inesperado")
    identificador, lat, lon, tipo, velocidade, direcao, atualizado, *extras = linha
    if type(identificador) is not int or identificador <= 0:
        raise ValueError("ID inválido")
    if (type(lat) not in (int, float) or type(lon) not in (int, float)
            or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat, lon) == (0, 0)):
        raise ValueError("coordenadas inválidas")
    if type(tipo) is not int:
        raise ValueError("código de categoria inválido")
    if velocidade is not None and (type(velocidade) not in (int, float) or not 0 <= velocidade <= 350):
        raise ValueError("limite de velocidade inválido")
    if direcao is not None and (type(direcao) not in (int, float) or not math.isfinite(direcao)):
        raise ValueError("azimute inválido")
    flags = extras[0] if extras else 0
    if type(flags) is not int or flags < 0:
        raise ValueError("indicador de sentidos inválido")
    data = None
    if atualizado not in (None, 0, ""):
        texto = str(atualizado)
        if not re.fullmatch(r"[0-9]{8}", texto):
            raise ValueError("data de atualização inválida")
        data = date.fromisoformat(texto).isoformat()
    via, km = None, None
    if str(identificador) in vias:
        endereco = vias[str(identificador)]
        if not isinstance(endereco, list) or not 1 <= len(endereco) <= 2:
            raise ValueError("referência de via inválida")
        via = endereco[0] or None
        km = endereco[1] if len(endereco) == 2 else None
    return {
        "id_maparadar": identificador,
        "tipo": TIPOS.get(tipo, "desconhecido"),
        "tipo_codigo": tipo,
        "latitude": lat,
        "longitude": lon,
        "velocidade_kmh": velocidade or None,
        "sentido": "todos" if flags & 2 else "ambos" if flags & 1 else "azimute" if direcao is not None else None,
        "azimute_graus": direcao if not flags & 3 else None,
        "flags_publicadas": flags,
        "atualizado_em": data,
        "via_publicada": via,
        "km_publicado": km,
    }


def extrair(uf, *, somente_radares=False, ao_descobrir=None, ao_baixar=None):
    pagina = f"{ORIGEM}/{uf.lower()}/"
    opcoes = {"headers": {"Accept": "*/*"}, "timeout": 20, "max_bytes": 8 * 1024 * 1024,
              "tentativas": 1, "seguir_redirects": False}
    html, _, _ = http.baixar(pagina, **opcoes)
    url = _url_alertas(pagina, html)
    if ao_descobrir is not None:
        ao_descobrir(url)
    corpo, _, _ = http.baixar(url, **opcoes)
    if ao_baixar is not None:
        ao_baixar(corpo)
    dados = json.loads(corpo)
    if not isinstance(dados, dict) or not isinstance(dados.get("points"), list):
        raise ValueError("O arquivo JSON não contém a lista de marcadores.")
    vias = dados.get("roads", {})
    if not isinstance(vias, dict):
        raise ValueError("O índice de vias não está no formato esperado.")

    pontos, rejeitados, ids = [], [], set()
    totais = Counter()
    for indice, linha in enumerate(dados["points"], 1):
        try:
            ponto = _marcador(linha, vias)
            identificador = ponto["id_maparadar"]
            if identificador in ids:
                raise ValueError("ID repetido na mesma UF")
        except ValueError as exc:
            rejeitados.append({"linha": indice, "erro": str(exc)})
            continue
        ids.add(identificador)
        totais[ponto["tipo"]] += 1
        if not somente_radares or ponto["tipo_codigo"] in TIPOS_RADAR:
            pontos.append(ponto)
    return {
        "uf_pagina": uf,
        "pagina": pagina,
        "url_dados": url,
        "estado": "parcial" if rejeitados else "ok",
        "total_marcadores": len(dados["points"]),
        "total_por_tipo": dict(totais),
        "pontos": pontos,
        "rejeitados": rejeitados,
    }


@operacao_local
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    grupo = parser.add_mutually_exclusive_group(required=True)
    siglas = sorted(dict(UFS))
    grupo.add_argument("--uf", action="append", type=str.upper, choices=siglas,
                       help="Sigla da UF. Pode repetir para consultar várias.")
    grupo.add_argument("--todas", action="store_true", help="Consultar as 27 UFs em sequência.")
    parser.add_argument("--somente-radares", action="store_true",
                        help="Listar pontos de radar fixo, móvel e semáforo com radar.")
    args = parser.parse_args(argv)
    ufs = siglas if args.todas else list(dict.fromkeys(args.uf))
    estados = []
    interrompido = False
    with politica_http.fonte("maparadar"):
        for uf in ufs:
            if interrompido:
                estados.append({"uf_pagina": uf, "estado": "nao_consultada"})
                continue
            try:
                estados.append(extrair(uf, somente_radares=args.somente_radares))
            except (http.ErroFonte, ValueError) as exc:
                estados.append({"uf_pagina": uf, "estado": "erro", "erro": str(exc)})
                interrompido = str(exc.__cause__ or exc).startswith("HTTP 429 em ")
    print(json.dumps({"fonte": "MapaRadar", "natureza": "comunitaria", "termos": TERMOS,
                      "estados": estados}, ensure_ascii=False, indent=2, allow_nan=False))
    return int(any(estado["estado"] != "ok" for estado in estados))
