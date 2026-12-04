"""Estima a posição da STRANS pela latitude publicada e pelas vias do OSM."""
from collections import defaultdict
from io import BytesIO
import json
import math
import re
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from coletor import http
from coletor.base import ColetorBase
from coletor.fontes.normalizacao import normalizar_nome_texto
from core import atualizacoes, db, geo_municipio
from core.geo import haversine_m

URL_OSM = "https://api.openstreetmap.org/api/0.6/map"
METODO = "Latitude da STRANS cruzada com a malha viária © OpenStreetMap contributors"
# Faixas estreitas da zona urbana evitam baixar a malha de todo o município.
_OESTE, _LESTE = -42.865, -42.695
_ALTURA = 0.012
_MARGEM = 0.001
_CRUZAMENTO_M = 80
_SIGLAS = {
    "AV": "AVENIDA", "R": "RUA", "PROF": "PROFESSOR", "PRES": "PRESIDENTE",
    "DEP": "DEPUTADO", "GOV": "GOVERNADOR",
}
_DIRECOES = {
    ("NORTE", "SUL"): (0, -1), ("SUL", "NORTE"): (0, 1),
    ("OESTE", "LESTE"): (1, 1), ("LESTE", "OESTE"): (1, -1),
}


class _MalhaTeresina(ColetorBase):
    FONTE = {
        "nome": "OpenStreetMap - Malha viária de Teresina",
        "organizacao": "OpenStreetMap contributors",
        "tipo_organizacao": "outro",
        "esfera": "outra",
        "natureza": "comunitaria",
        "url_institucional": "https://www.openstreetmap.org/",
        "documentacao_url": "https://www.openstreetmap.org/copyright",
        "licenca": "ODbL - © OpenStreetMap contributors",
        "situacao": "ativa",
    }
    RECURSO = {
        "nome": "Vias de Teresina usadas na estimativa de posições da STRANS",
        "url_recurso": URL_OSM,
        "formato_origem": "zip",
        "status_integracao": "ok",
    }


def _nome(texto):
    palavras = re.findall(r"[A-Z0-9]+", normalizar_nome_texto(texto).replace("'", ""))
    return " ".join(_SIGLAS.get(p, p) for p in palavras)


def _endereco(texto):
    ruas = re.split(r"\s+X\s+|(?<=\w)X\s+(?=R\.|RUA\s|AV\.)", normalizar_nome_texto(texto))
    if len(ruas) > 2:
        return ()
    return tuple(_nome(re.split(
        r"[,\(]|\s*-\s*|\s+(?:PROX\w*|EM FRENTE)\b", rua, maxsplit=1
    )[0]) for rua in ruas)


def _referencia(raw):
    enderecos = {_endereco(linha["endereco"]) for linha in raw["linhas"]}
    sentidos = set()
    for linha in raw["linhas"]:
        sentido = re.match(
            r"(NORTE|SUL|LESTE|OESTE)\s*[-/]\s*(NORTE|SUL|LESTE|OESTE)\b",
            linha["sentido"],
        )
        if sentido is None or sentido.groups() not in _DIRECOES:
            return None
        sentidos.add(_DIRECOES[sentido.groups()])
    if len(enderecos) != 1:
        return None
    ruas = enderecos.pop()
    return (ruas, sentidos) if ruas and all(ruas) and sentidos else None


def _malha(conteudo, nomes):
    if b"<!DOCTYPE" in conteudo.upper():
        raise http.ErroFonte("XML de vias do OpenStreetMap contém DOCTYPE.")
    try:
        raiz = ET.fromstring(conteudo)
        if raiz.tag != "osm":
            raise ValueError("elemento osm ausente")
        nos = {n.attrib["id"]: (float(n.attrib["lat"]), float(n.attrib["lon"]))
               for n in raiz.findall("node")}
        vias = defaultdict(list)
        for via in raiz.findall("way"):
            tags = {tag.get("k"): tag.get("v") for tag in via.findall("tag")}
            if tags.get("highway") in (
                None, "footway", "cycleway", "path", "pedestrian", "steps", "construction", "proposed",
            ):
                continue
            nomes_via = {_nome(nome) for campo in ("name", "alt_name", "official_name")
                         for nome in (tags.get(campo) or "").split(";")}
            solicitados = nomes & nomes_via
            if not solicitados:
                continue
            refs = tuple(ref.attrib["ref"] for ref in via.findall("nd"))
            if any(ref not in nos for ref in refs):
                raise ValueError("via de interesse com nós ausentes")
            mao = tags.get("oneway")
            if mao is None and (tags.get("highway") == "motorway" or tags.get("junction") == "roundabout"):
                mao = "yes"
            for nome in solicitados:
                vias[nome].append((refs, mao))
        return nos, vias
    except (ET.ParseError, KeyError, ValueError) as exc:
        raise http.ErroFonte(f"Malha do OpenStreetMap inválida: {exc}") from exc


def _compativel(a, b, mao, sentidos):
    # Em mão dupla a geometria é a mesma para os dois sentidos. O sinal
    # do vetor só identifica o fluxo onde o OSM informa uma mão única.
    if mao in (None, "no", "0", "false"):
        return True
    if mao not in ("yes", "1", "true", "-1"):
        return False
    sinal = -1 if mao == "-1" else 1
    return all((b[eixo] - a[eixo]) * direcao * sinal > 0 for eixo, direcao in sentidos)


def _estimar(lat, ruas, sentidos, nos, vias):
    primaria = vias.get(ruas[0], [])
    cruzamento = set()
    if len(ruas) == 2:
        primaria_nos = {ref for refs, _ in primaria for ref in refs}
        cruzamento = {ref for refs, _ in vias.get(ruas[1], []) for ref in refs if ref in primaria_nos}
        if not cruzamento:
            return None

    candidatas = set()
    for refs, mao in primaria:
        for ref_a, ref_b in zip(refs, refs[1:]):
            a, b = nos[ref_a], nos[ref_b]
            if not _compativel(a, b, mao, sentidos):
                continue
            if a[0] == lat == b[0]:
                # A latitude percorre um segmento inteiro, sem longitude única.
                if not cruzamento or any(
                    min(haversine_m(*a, *nos[ref]), haversine_m(*b, *nos[ref])) <= _CRUZAMENTO_M
                    for ref in cruzamento
                ):
                    return None
                continue
            if not min(a[0], b[0]) <= lat <= max(a[0], b[0]):
                continue
            lon = a[1] + (b[1] - a[1]) * (lat - a[0]) / (b[0] - a[0])
            if not _OESTE <= lon <= _LESTE:
                continue
            if cruzamento and not any(haversine_m(lat, lon, *nos[ref]) <= _CRUZAMENTO_M
                                       for ref in cruzamento):
                continue
            candidatas.add(round(lon, 7))
    if len(candidatas) != 1:
        return None
    lon = candidatas.pop()
    if geo_municipio.municipio_por_coordenada(lat, lon) not in (None, "2211001"):
        return None
    return lat, lon


def _lote_pendente(conn, recurso):
    """Só considera pontos sem posição no último PDF aceito deste recurso."""
    return db.query_all(conn, """
        SELECT p.id AS ponto_id, r.payload_original
        FROM REGISTRO_FONTE_DETALHE r
        JOIN VINCULO_REGISTRO_PONTO vp ON vp.registro_id=r.id AND vp.decisao_id IS NULL
        JOIN PONTO_FISCALIZACAO p ON p.id=vp.ponto_id
        WHERE r.artefato_id=(
            SELECT e.artefato_id FROM EXECUCAO_COLETA_DETALHE e
            WHERE e.recurso_id=? AND e.status='ok' AND e.artefato_id IS NOT NULL
            ORDER BY e.id DESC LIMIT 1
        ) AND r.status_validacao='ok'
          AND p.posicao_id IS NULL AND p.removido_em IS NULL
        ORDER BY p.id
    """, (recurso,))


def _faixas(pendentes):
    faixas = defaultdict(list)
    for linha in pendentes:
        raw = json.loads(linha["payload_original"])
        lat = raw["latitude_publicada"]
        ref = _referencia(raw)
        if ref and -5.25 <= lat <= -4.94:
            faixas[math.floor(lat / _ALTURA)].append((linha["ponto_id"], lat, *ref))
    return faixas


def _baixar_faixa(sul, norte, oeste=_OESTE, leste=_LESTE):
    url = f"{URL_OSM}?bbox={oeste:.4f},{sul:.4f},{leste:.4f},{norte:.4f}"
    xml, _, _ = http.baixar(url, timeout=20, max_bytes=16 * 1024 * 1024, tentativas=2)
    return url, xml


def _malha_faixa(sul, norte, nomes):
    try:
        partes = [_baixar_faixa(sul, norte)]
    except http.ErroFonte as exc:
        # A API limita o número de nós por consulta. Partes inseparáveis
        # para o cálculo: ambas precisam ser lidas antes de testar unicidade.
        if not str(exc).startswith("HTTP 400 em "):
            raise
        meio = (_OESTE + _LESTE) / 2
        partes = [_baixar_faixa(sul, norte, leste=meio), _baixar_faixa(sul, norte, oeste=meio)]
    nos = {}
    vias = defaultdict(list)
    for _, xml in partes:
        nos_parte, vias_parte = _malha(xml, nomes)
        nos.update(nos_parte)
        for nome, trechos in vias_parte.items():
            vias[nome].extend(trechos)
    return partes, nos, vias


def _estimar_faixas(faixas, resultado):
    arquivo = BytesIO()
    fontes = []
    with ZipFile(arquivo, "w") as pacote:
        for faixa, pontos in sorted(faixas.items()):
            sul, norte = faixa * _ALTURA - _MARGEM, (faixa + 1) * _ALTURA + _MARGEM
            nomes = {nome for _, _, ruas, _ in pontos for nome in ruas}
            try:
                partes, nos, vias = _malha_faixa(sul, norte, nomes)
            except http.ErroFonte as exc:
                resultado["erros_osm"].append({"latitudes": [sul, norte], "erro": str(exc), "pontos": len(pontos)})
                if str(exc.__cause__ or exc).startswith("HTTP 429 em "):
                    # O downloader já tentou novamente. Adia as demais
                    # faixas para respeitar o limite da fonte cartográfica.
                    resultado["limitado_osm"] = True
                    break
                continue
            encontrados = [(ponto, posicao) for ponto, lat, ruas, sentidos in pontos
                           if (posicao := _estimar(lat, ruas, sentidos, nos, vias)) is not None]
            if encontrados:
                arquivos = []
                for indice, (url, xml) in enumerate(partes, 1):
                    nome = f"faixa-{faixa}-{indice}.osm"
                    pacote.writestr(ZipInfo(nome), xml, compress_type=ZIP_DEFLATED)
                    arquivos.append({"url": url, "arquivo": nome})
                fontes.append((str(faixa), arquivos, encontrados))
    return arquivo.getvalue(), fontes


def georreferenciar(conn, recurso_pdf, publicar=True):
    pendentes = _lote_pendente(conn, recurso_pdf)
    conn.commit()
    resultado = {"sem_posicao": len(pendentes), "estimados": 0, "erros_osm": []}
    arquivo, fontes = _estimar_faixas(_faixas(pendentes), resultado)
    if fontes:
        from core.manutencao.georreferenciar_oficiais import _aplicar_pontos

        malha = _MalhaTeresina(conn=conn)
        _, recurso = malha.garantir_referencias()
        artefato, _, _ = malha.registrar_artefato(recurso, arquivo, ".zip", "application/zip")
        execucao = malha.iniciar_execucao(recurso)
        try:
            with db.transacao(conn):
                qualidade = db.domain_id(conn, "QUALIDADE_POSICAO", "estimada")
                for ordem, (faixa, arquivos, encontrados) in enumerate(fontes):
                    registro = malha.registrar_registro(artefato, ordem, faixa, {"arquivos": arquivos})
                    resultado["estimados"] += _aplicar_pontos(conn, encontrados, qualidade, registro, METODO)
                if publicar and resultado["estimados"]:
                    snapshot, versao = malha.publicar_snapshot(
                        [(recurso, artefato)], resumo=f"{resultado['estimados']} posições estimadas da STRANS")
                    resultado.update(snapshot_id=snapshot, versao=versao)
        except Exception as exc:
            malha.encerrar_execucao(execucao, "erro", erro_codigo=type(exc).__name__, erro_detalhe=str(exc)[:500])
            raise
        malha.encerrar_execucao(execucao, "ok", artefato_id=artefato,
                                linhas_recebidas=len(pendentes), linhas_validas=resultado["estimados"],
                                registros_alterados=resultado["estimados"])
    resultado["sem_posicao"] -= resultado["estimados"]
    atualizacoes.evento("teresina.georreferenciamento", **resultado)
    return resultado
