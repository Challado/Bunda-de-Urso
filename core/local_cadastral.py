"""Extracao estrita de rodovia/km publicados, sem estimar coordenadas."""
import json
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from . import caminhos
from .dedup import normalizar_texto
from .domains import UFS

_UFS = 'AC|AL|AP|AM|BA|CE|DF|ES|GO|MA|MT|MS|MG|PA|PB|PR|PE|PI|RJ|RN|RS|RO|RR|SC|SP|SE|TO'
_VIA = re.compile(r'\b(BR|' + _UFS + r')\s*[-–]?\s*(\d{2,3})\b', re.I)
_KM = re.compile(r'\bKM\s*(\d{1,4})(?:(?:\s*\+\s*(\d{3}))|[.,](\d{3}))(?!\d|[.,+]\d)', re.I)
_KM_COM_MUNICIPIO = re.compile(
    rf'^(?P<via>BR|{_UFS})\s*-?\s*(?P<numero>\d{{2,3}})[\s,-]+'
    r'KM\s*(?P<km>\d{1,4})(?:[,.](?P<fracao>\d{1,3})|\s*\+\s*(?P<metros>\d{3}))?'
    r'\s*(?:M\b)?(?:\s*[-–,;/]\s*|\s+)(?P<local>.+)$')


@lru_cache(maxsize=1)
def _municipios_ibge():
    arquivo = Path(caminhos.ROOT) / 'config' / 'municipios_ibge.json'
    dados = json.loads(arquivo.read_text(encoding='utf-8'))
    return {(normalizar_texto(item['nome']), item['uf_sigla']): item
            for item in dados['municipios']}


def local_explicito(endereco, municipio, uf_publicada):
    """Confirma via, km e município quando o endereço nomeia a UF por extenso."""
    nome = normalizar_texto(municipio)
    if not nome:
        return None
    marco = _KM_COM_MUNICIPIO.fullmatch(normalizar_texto(endereco) or '')
    if not marco:
        return None
    sufixo = re.sub(r'\s*[-–,;/]\s*', ' ', marco['local']).strip(' .')
    uf = next((sigla for sigla, estado in UFS if sufixo == f'{nome} {normalizar_texto(estado)}'), None)
    municipio_oficial = _municipios_ibge().get((nome, uf)) if uf else None
    publicada = normalizar_texto(uf_publicada)
    if municipio_oficial is None or (publicada != uf and (nome, publicada) in _municipios_ibge()):
        return None
    if marco['via'] not in ('BR', uf):
        return None
    km = Decimal(marco['km'])
    if marco['fracao']:
        km += Decimal('0.' + marco['fracao'])
    elif marco['metros']:
        km += Decimal(marco['metros']) / 1000
    return {'uf': uf, 'municipio_nome': municipio_oficial['nome'],
            'municipio_ibge': municipio_oficial['codigo_ibge'],
            'via_codigo': f"{marco['via']}-{marco['numero'].zfill(3)}", 'km': float(km)}


def extrair(valor):
    """Uma rodovia e um marco com metros explicitos; ambiguos devolvem None."""
    texto = str(valor or '')
    vias, kms = list(_VIA.finditer(texto)), list(_KM.finditer(texto))
    if len(vias) != 1 or len(kms) != 1:
        return None
    # Intervalos e referencia a outro km nao representam uma unica instalacao.
    if len(re.findall(r'\bKM\b|\bKM(?=\d)', texto, re.I)) != 1:
        return None
    fim = texto[kms[0].end():]
    if re.match(r'\s*(?:M\b)?\s*(?:A\b|AT[EÉ]\b|[-–])\s*\d', fim, re.I):
        return None
    via = vias[0].group(1).upper() + '-' + vias[0].group(2).zfill(3)
    km = Decimal(kms[0].group(1)) + Decimal(kms[0].group(2) or kms[0].group(3)) / 1000
    return via, float(km)
