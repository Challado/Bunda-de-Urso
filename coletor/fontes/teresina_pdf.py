"""Extrai a tabela da STRANS, cujo PDF é composto de traçados sem texto."""
import csv
import io
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from coletor import http
from core import caminhos

_MAX_PAGINAS = 16
_LIMIAR = bytes([1] * 150 + [0] * 106)


def _comando(args, entrada=None):
    try:
        return subprocess.run(
            args, input=entrada, capture_output=True, check=True, timeout=30,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        ).stdout
    except FileNotFoundError as exc:
        raise http.ErroFonte(f"Coleta da STRANS requer {args[0]} no servidor.") from exc
    except subprocess.TimeoutExpired as exc:
        raise http.ErroFonte(f"Tempo excedido em {args[0]} ao ler o PDF da STRANS.") from exc
    except subprocess.CalledProcessError as exc:
        erro = exc.stderr.decode("utf-8", "replace").strip()
        raise http.ErroFonte(f"{args[0]} falhou ao ler o PDF da STRANS: {erro}") from exc


def _segmentos(indices):
    segmentos = []
    for indice in indices:
        if segmentos and indice == segmentos[-1][1]:
            segmentos[-1] = (segmentos[-1][0], indice + 1)
        else:
            segmentos.append((indice, indice + 1))
    return segmentos


def _grade(pgm):
    cabecalho = re.match(rb"P5\s+(\d+)\s+(\d+)\s+255\n", pgm)
    if not cabecalho:
        raise ValueError("imagem de página inválida")
    largura, altura = map(int, cabecalho.groups())
    pixels = pgm[cabecalho.end():]
    if len(pixels) != largura * altura:
        raise ValueError("imagem de página incompleta")
    escuros = pixels.translate(_LIMIAR)
    horizontais = _segmentos(
        y for y in range(altura)
        if escuros[y * largura:(y + 1) * largura].count(1) > largura * 0.55
    )
    if len(horizontais) < 2:
        raise ValueError("linhas da tabela não encontradas")
    topo, fim = horizontais[0][0], horizontais[-1][1]
    tabela = escuros[topo * largura:fim * largura]
    verticais = _segmentos(
        x for x in range(largura)
        if tabela[x::largura].count(1) > (fim - topo) * 0.9
    )
    if len(verticais) != 8:
        raise ValueError("esperadas sete colunas na tabela da STRANS")
    return pixels, largura, horizontais, verticais


def _ler_coluna(pixels, largura, horizontais, esquerda, direita, caracteres=None):
    # Recorta as bordas e intercala espaços em branco para que o OCR leia
    # cada faixa como uma linha. A posição vertical associa a palavra à célula.
    linhas = [(a[1] + 1, b[0] - 1) for a, b in zip(horizontais, horizontais[1:])]
    margem = 10
    largura_coluna = direita - esquerda + 2 * margem
    passo = max(fim - topo for topo, fim in linhas) + margem
    altura_coluna = passo * len(linhas)
    imagem = bytearray(b"\xff" * (largura_coluna * altura_coluna))
    for indice, (topo, fim) in enumerate(linhas):
        for dy in range(fim - topo):
            origem = (topo + dy) * largura + esquerda
            destino = (indice * passo + dy + margem // 2) * largura_coluna + margem
            imagem[destino:destino + direita - esquerda] = pixels[origem:origem + direita - esquerda]
    pgm = f"P5\n{largura_coluna} {altura_coluna}\n255\n".encode("ascii") + imagem
    args = ["tesseract", "stdin", "stdout", "--psm", "6", "-l", "eng"]
    if caracteres:
        args.extend(["-c", f"tessedit_char_whitelist={caracteres}"])
    tsv = _comando([*args, "tsv"], pgm).decode("utf-8")
    palavras = [[] for _ in linhas]
    for palavra in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if palavra["level"] == "5":
            centro = int(palavra["top"]) + int(palavra["height"]) // 2
            palavras[centro // passo].append(palavra["text"])
    return [" ".join(celula) for celula in palavras]


def _ler_pagina(pgm):
    pixels, largura, horizontais, verticais = _grade(pgm)
    restricoes = {1: "THE0123456789RM", 6: "-.,0123456789"}
    colunas = [
        _ler_coluna(pixels, largura, horizontais, a[1] + 1, b[0] - 1, restricoes.get(indice))
        for indice, (a, b) in enumerate(zip(verticais, verticais[1:]))
    ]
    return zip(*colunas)


def linhas_pdf(conteudo):
    if not conteudo.startswith(b"%PDF-"):
        raise http.ErroFonte("A STRANS não retornou um arquivo PDF.")
    with TemporaryDirectory(prefix="strans-", dir=caminhos.temporarios()) as pasta:
        origem = Path(pasta, "strans.pdf")
        origem.write_bytes(conteudo)
        _comando(["pdftoppm", "-l", str(_MAX_PAGINAS + 1), "-scale-to", "3859",
                  "-gray", str(origem), str(Path(pasta, "pagina"))])
        paginas = sorted(Path(pasta).glob("pagina-*.pgm"))
        if not paginas or len(paginas) > _MAX_PAGINAS:
            raise http.ErroFonte("Quantidade de páginas inválida no PDF da STRANS.")
        for numero, pagina in enumerate(paginas, 1):
            try:
                for linha, celulas in enumerate(_ler_pagina(pagina.read_bytes()), 1):
                    yield numero, linha, celulas
            except (ValueError, IndexError, KeyError) as exc:
                raise http.ErroFonte(f"Falha na tabela da STRANS, página {numero}: {exc}") from exc
