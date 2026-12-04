# -*- coding: utf-8 -*-
"""Controle oficial da STRANS Teresina e notícia histórica de 2019."""
from pathlib import Path
import os
import re
import urllib.parse

from coletor import http
from coletor.base import ColetorBase
from coletor.fontes import normalizacao as nz
from coletor.fontes.documental import ColetorDocumental
from coletor.fontes.teresina_pdf import linhas_pdf

MIME_HTML = "text/html; charset=utf-8"

PAGINA = ("https://antigo.pmt.pi.gov.br/2019/04/10/"
          "localizacao-dos-radares-sera-divulgada-mensalmente-no-site-da-"
          "prefeitura/")
DER_PI = "https://www.der.pi.gov.br/"
PMT_ATUAL = "https://www.teresina.pi.gov.br/"

MOTIVO = "pendente_lai"

_CHAVE_TIPO = (("estatic", "estatico"), ("fix", "fixo"))

_MESES = {
    "janeiro": "01", "fevereiro": "02", "marco": "03", "março": "03",
    "abril": "04", "maio": "05", "junho": "06", "julho": "07",
    "agosto": "08", "setembro": "09", "outubro": "10", "novembro": "11",
    "dezembro": "12",
}

_RE_DATA = re.compile(
    r"\b(\d{1,2})\s+de\s+([A-Za-z\u00c0-\u00ff]+)\s+de\s+(\d{4})\b")


def _texto(html):
    if isinstance(html, bytes):
        html = html.decode("utf-8", "replace")
    txt = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html or "",
                 flags=re.S | re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = (txt.replace("&nbsp;", " ").replace("&amp;", "&")
              .replace("&quot;", '"').replace("&#39;", "'"))
    return " ".join(txt.split())


class ColetorTeresinaHistorico(ColetorDocumental):

    MARCADORES_DOCUMENTAIS = ('teresina', 'radar')
    DESCRICAO_COLETA = 'Notícia histórica da STRANS Teresina; cadastro atual pendente.'

    FONTE = {
        "nome": "STRANS Teresina - Localizacao de radares (noticia 2019)",
        "organizacao": "STRANS Teresina / DER-PI",
        "tipo_organizacao": "orgao_publico",
        "esfera": "municipal",
        "natureza": "oficial",
        "url_institucional": PMT_ATUAL,
        "documentacao_url": PAGINA,
        "licenca": "pagina institucional publica",
        "periodicidade_declarada": "irregular",
        "situacao": "ativa",
    }
    RECURSO = {
        "nome": "noticia historica anunciando divulgacao da lista (2019)",
        "url_recurso": PAGINA,
        "formato_origem": "html",
        "periodicidade_segundos": 2592000,    # ~30 dias (verificacao)
        # noticia historica; dado atual depende de LAI (STRANS/DER-PI)
        "status_integracao": "pendente",
    }

    PAGINA = PAGINA
    DER_PI = DER_PI
    PMT_ATUAL = PMT_ATUAL
    MOTIVO = MOTIVO

    @classmethod
    def resolver_url(cls):
        return cls.PAGINA

    # -- descoberta (offline-testavel) ------------------------------------
    @classmethod
    def descobrir_recursos(cls, html):
        """Lista recursos linkados (PDFs/imagens), com papel heurístico.

        A noticia NAO publica a lista de locais nem dataset; apenas anuncia que
        ela ficara no site. No maximo ha imagens/links institucionais.
        """
        if isinstance(html, bytes):
            html = html.decode("utf-8", "replace")
        out = []
        vistos = set()
        pad = r'(?:src|href)="([^"]+\.(?:pdf|png|jpg|jpeg|csv|json|geojson|' \
              r'kml|kmz|xls|xlsx|ods))"'
        for m in re.finditer(pad, html or "", re.I):
            href = m.group(1)
            url = urllib.parse.urljoin(cls.PAGINA, href)
            if url in vistos:
                continue
            vistos.add(url)
            tipo = _tipo_recurso(url)
            out.append({
                "url": url,
                "tipo": tipo,
                "legivel_por_stdlib": not tipo.startswith(
                    ("imagem", "planilha", "binario")),
            })
        return out

    @classmethod
    def evidencia(cls, html):
        """Resumo verificavel do que a noticia declara (sem inventar GPS)."""
        texto = _texto(html)
        md = _RE_DATA.search(texto)
        data = None
        if md:
            mes = _MESES.get(md.group(2).lower(), "00")
            data = "%s-%s-%s" % (md.group(3), mes, md.group(1).zfill(2))
        tipos = []
        for prefixo, canonico in _CHAVE_TIPO:
            if re.search(r"\b%s" % prefixo, texto, re.I):
                tipos.append(canonico)
        return {
            "url_pagina": cls.PAGINA,
            "data_publicacao": data,
            "tipos_radares_citados": tipos or None,
            "anuncia_divulgacao_mensal": bool(
                re.search(r"divulga[^.]{0,40}mensal", texto, re.I)),
            "aponta_aba_localizacao_radares": bool(
                re.search(r"localiza[çc][aã]o\s+de\s+radares", texto, re.I)),
            "publica_lista_na_pagina": bool(
                re.search(r"(?:lista|rela[çc][aã]o)[^.]{0,30}radar[^.]{0,30}"
                          r"(?:rua|avenida|km|rodovia|bairro)", texto, re.I)),
            "tem_dataset_estruturado": bool(
                re.search(r'href="[^"]+\.(?:csv|json|geojson|kml|kmz|ods|'
                          r'xlsx?)"', html or "", re.I)),
            "motivo": cls.MOTIVO,
        }

    # -- carregar ---------------------------------------------------------
    def _ler(self, ref):
        if ref and os.path.exists(str(ref)):
            with open(ref, "rb") as f:
                return f.read()
        return http.baixar(ref)[0]

    def carregar(self, origem):
        alvo = origem or self.PAGINA
        conteudo = self._ler(alvo)
        html = conteudo.decode("utf-8", "replace") \
            if isinstance(conteudo, bytes) else conteudo
        ev = self.evidencia(html)
        registro = {
            "url_pagina": ev["url_pagina"],
            "data_publicacao": ev["data_publicacao"],
            "tipos_radares_citados": ev["tipos_radares_citados"],
            "anuncia_divulgacao_mensal": ev["anuncia_divulgacao_mensal"],
            "aponta_aba_localizacao_radares":
                ev["aponta_aba_localizacao_radares"],
            "publica_lista_na_pagina": ev["publica_lista_na_pagina"],
            "tem_dataset_estruturado": ev["tem_dataset_estruturado"],
            "motivo": ev["motivo"],
            "recursos": self.descobrir_recursos(html),
        }
        return (conteudo, ".html", MIME_HTML, [registro])

    def identificador(self, raw):
        return raw.get("url_pagina")

    # -- normalizar -------------------------------------------------------
    def normalizar(self, idx, raw):
        """Noticia historica que ANUNCIA a lista NAO vira radar.

        A pagina nao contem a relacao de equipamentos (apenas anuncia que ela
        ficara no site), sem coordenadas, identificadores nem vigencia
        confirmada. Converter "local de operacao"/anuncio em radar instalado
        violaria a regra de ouro. Nada e inventado: None.
        """
        return None


def _tipo_recurso(url):
    s = (url or "").lower()
    if s.endswith(".pdf"):
        return "documento_pdf"
    if re.search(r"\.(?:png|jpg|jpeg)$", s):
        return "imagem"
    if re.search(r"\.(?:csv|json|geojson|kml|kmz|xlsx?|ods)$", s):
        return "planilha"
    return "binario"


class ColetorTeresinaPI(ColetorBase):
    """Lê o controle de equipamentos publicado pela STRANS."""

    PAGINA = "https://www.teresina.pi.gov.br/strans/localizacao-de-radares/"
    PDF = ("https://www.teresina.pi.gov.br/strans/wp-content/uploads/sites/23/"
           "2026/06/CONTROLE-DE-EQUIPAMENTOS-RADAR-STRANS.pdf")
    FONTE = {
        "nome": "STRANS Teresina - Localizacao de radares",
        "organizacao": "STRANS Teresina",
        "tipo_organizacao": "orgao_publico",
        "esfera": "municipal",
        "natureza": "oficial",
        "url_institucional": "https://www.teresina.pi.gov.br/strans/",
        "documentacao_url": PAGINA,
        "licenca": "pagina institucional publica",
        "periodicidade_declarada": "irregular",
        "situacao": "ativa",
    }
    RECURSO = {
        "nome": "Controle de equipamentos de radar (PDF)",
        "url_recurso": PDF,
        "formato_origem": "pdf",
        "periodicidade_segundos": 604800,
        "status_integracao": "ok",
    }

    @classmethod
    def resolver_url(cls):
        return cls.PDF

    @staticmethod
    def _registros(linhas):
        registros = {}
        for pagina, linha, celulas in linhas:
            contrato, codigo, tipo, municipio, endereco, sentido, latitude = celulas
            if (pagina, linha) == (1, 1) and municipio == "MUNICIPIO" and endereco == "ENDERECO":
                continue
            # Nas células estreitas o OCR pode ler a inicial T como 7.
            if re.fullmatch(r"7\d{4}", codigo):
                codigo = "T" + codigo[1:]
            latitude = latitude.replace(",", ".")
            if (contrato != "STRANS-PI" or municipio != "TERESINA"
                    or not re.fullmatch(r"T\d{4}|THE\d{3}[RM]", codigo)
                    or not tipo or not endereco or not sentido
                    or not re.fullmatch(r"-\d{1,2}\.\d{3,8}", latitude)
                    or not -6 < float(latitude) < -4):
                raise http.ErroFonte(
                    f"Linha da STRANS não reconhecida (página {pagina}, linha {linha})."
                )
            registro = registros.setdefault(codigo, {
                "codigo": codigo, "contrato": contrato, "municipio": municipio,
                "tipo": tipo, "latitude_publicada": float(latitude), "linhas": [],
            })
            if tipo != registro["tipo"] or float(latitude) != registro["latitude_publicada"]:
                raise http.ErroFonte(
                    f"Dados conflitantes para {codigo} (página {pagina}, linha {linha})."
                )
            registro["linhas"].append({"endereco": endereco, "sentido": sentido})
        if not registros:
            raise http.ErroFonte("O PDF da STRANS não trouxe equipamentos.")
        return list(registros.values())

    def carregar(self, origem):
        if origem and Path(origem).is_file():
            conteudo = Path(origem).read_bytes()
        else:
            conteudo = http.baixar(origem or self.PDF, timeout=60)[0]
        return conteudo, ".pdf", "application/pdf", self._registros(linhas_pdf(conteudo))

    def sincronizar(self, origem, publicar=True):
        resumo = super().sincronizar(origem, publicar=publicar)
        if resumo.get("status") == "ok" or resumo.get("sem_mudanca"):
            from coletor.fontes.teresina_osm import georreferenciar

            resumo["georreferenciamento"] = georreferenciar(
                self.conn, resumo["recurso_id"], publicar=publicar)
        return resumo

    def identificador(self, raw):
        return raw["codigo"]

    def normalizar(self, idx, raw):
        detalhes = raw["linhas"]
        sentidos = " / ".join(dict.fromkeys(linha["sentido"] for linha in detalhes))
        # O PDF publica apenas a latitude. Ela fica na evidência, sem substituir
        # a posição completa que possa existir para este código de equipamento.
        return {
            "procedencia": "oficial",
            "natureza_fonte": "oficial",
            "confiabilidade": "oficial",
            "tipo_registro": "ponto_fiscalizacao",
            "identificador": raw["codigo"],
            "tipo_identificador": "codigo_equipamento",
            "uf": "PI",
            "municipio_nome": "Teresina",
            "municipio_ibge": "2211001",
            "via_codigo": detalhes[0]["endereco"],
            "via_tipo": "municipal",
            "sentido": nz.normalizar_sentido(sentidos),
            "sentido_original": sentidos,
            "observacoes": f"Tipo publicado pela STRANS: {raw['tipo']}",
        }
