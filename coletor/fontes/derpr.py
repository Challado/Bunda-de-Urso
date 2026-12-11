# -*- coding: utf-8 -*-
"""Fonte F09 - DER-PR, fiscalizacao fixa e portatil.

Pagina institucional: https://www.der.pr.gov.br/Pagina/Fiscalizacao-de-velocidade
A pagina de equipamento FIXO publica um PDF por concessionaria (ex.: "EPR
Litoral Pioneiro"), cujo nome e datado; a URL e descoberta na propria pagina.
O planejamento de locais portáteis é coletado em um recurso separado.

O PDF e um relatorio tabular simples; o texto e extraido com a biblioteca
padrao (zlib) por `planilha.ler_pdf_texto` e as linhas sao reconhecidas por
padrao. Aceita arquivo LOCAL (PDF ou texto ja extraido) para testes.
"""
import os
import re
from urllib.parse import urljoin

from coletor import http
from coletor.base import ColetorBase
from coletor.fontes import normalizacao as nz
from coletor.fontes import planilha as pl

MIME_PDF = "application/pdf"

# Linha do relatorio: concessionaria, tipo, serie, identificacao, municipio,
# rodovia, km+metros, registro IPEM/PR, data verificacao, validade.
PADRAO_LINHA = re.compile(
    r"(?P<concessionaria>[A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9 .\-/&]*?)\s+"
    r"(?P<tipo>Controlador|Redutor|Medidor|Controladores)\s+"
    r"(?P<serie>[A-Z]{2,}\d[\w\-]*)\s+"
    r"(?P<identificacao>\d{3}\.\d{3}\.\d{3}\.\d{2})\s+"
    r"(?P<municipio>[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ .'\-]*?)\s+"
    r"(?P<rodovia>[A-Z]{2}-\s?\d{2,4})\s+"
    r"km\s*(?P<km>\d{1,4})\+(?P<metros>\d{1,3})\s+"
    r"(?P<ipem>\d{5,10})\s+"
    r"(?P<verificacao>\d{2}/\d{2}/\d{4})\s+"
    r"(?P<validade>\d{2}/\d{2}/\d{4})")


class ColetorDERPR(ColetorBase):

    FONTE = {
        "nome": "DER-PR - Fiscalizacao de velocidade (fixa e portatil)",
        "organizacao": ("Departamento de Estradas de Rodagem do Parana"),
        "tipo_organizacao": "orgao_publico",
        "esfera": "estadual",
        "natureza": "oficial",
        "url_institucional": "https://www.der.pr.gov.br/",
        "documentacao_url": ("https://www.der.pr.gov.br/Pagina/"
                             "Fiscalizacao-de-velocidade"),
        "licenca": "documento oficial publicado",
        "periodicidade_declarada": "irregular",
        "situacao": "ativa",
    }
    RECURSO = {
        "nome": "Relacao de medidores de velocidade tipo fixo (PDF)",
        "url_recurso": ("https://www.der.pr.gov.br/Pagina/"
                        "Fiscalizacao-por-Equipamento-Fixo"),
        "formato_origem": "pdf",
        "periodicidade_segundos": 2592000,
        "status_integracao": "ok",
    }

    PAGINA_FIXO = ("https://www.der.pr.gov.br/Pagina/"
                   "Fiscalizacao-por-Equipamento-Fixo")
    URL_FALLBACK = ("https://www.der.pr.gov.br/sites/der/arquivos_restritos/"
                    "files/documento/2026-03/EPRLP_radares_fixos_240326.pdf")

    @classmethod
    def resolver_url(cls):
        """URL do PDF de equipamento fixo descoberta na pagina; fallback fixo."""
        try:
            conteudo, _, url_final = http.baixar(cls.PAGINA_FIXO)
            html = conteudo.decode("utf-8", "replace")
            for m in re.finditer(r'href="([^"]+\.pdf)"', html, re.I):
                if "radar" in m.group(1).lower() or "fixo" in m.group(1).lower():
                    return urljoin(url_final, m.group(1))
            for m in re.finditer(r'href="([^"]+\.pdf)"', html, re.I):
                return m.group(1)
        except Exception:                                  # noqa: BLE001
            pass
        return cls.URL_FALLBACK

    def carregar(self, origem):
        if origem and os.path.exists(origem):
            with open(origem, "rb") as f:
                conteudo = f.read()
            ext = os.path.splitext(origem)[1].lower()
        else:
            url = origem or self.resolver_url()
            conteudo, _headers, _url_final = http.baixar(url)
            ext = os.path.splitext(url.split("?")[0])[1].lower()
        if ext in (".txt", ".text"):
            texto = conteudo.decode("utf-8", "replace")
            mime = "text/plain"
        else:
            texto = pl.ler_pdf_texto(conteudo)
            mime = MIME_PDF
        registros = self.extrair_registros(texto)
        return conteudo, (ext or ".pdf"), mime, registros

    @classmethod
    def extrair_registros(cls, texto):
        """Reconhece as linhas do relatorio a partir do texto extraido."""
        if not texto:
            return []
        corte = texto.find("ESTUDO TÉCNICO")
        if corte >= 0:
            texto = texto[corte + len("ESTUDO TÉCNICO"):]
        registros = []
        for m in PADRAO_LINHA.finditer(texto):
            d = m.groupdict()
            d["rodovia"] = re.sub(r"-\s+", "-", d["rodovia"])
            d["km_completo"] = "%s+%s" % (d["km"], d["metros"])
            registros.append(d)
        return registros

    # -- normalizar -------------------------------------------------------
    def identificador(self, raw):
        return nz.pick(raw, "identificacao", "identificador", "serie")

    def normalizar(self, idx, raw):
        lat, lon = pl.parse_coordenadas(
            nz.pick(raw, "Coordenadas", "coordenadas", "geometria"))
        # o relatorio NAO traz coordenada: guardado SEM posicao (preservado).
        km = None
        if raw.get("km") is not None:
            try:
                km = float(str(raw["km"]).replace(",", ".")) + \
                    float(str(raw.get("metros") or 0)) / 1000.0
            except ValueError:
                km = None
        return {
            "identificador": self.identificador(raw),
            "latitude": lat,
            "longitude": lon,
            "qualidade": "oficial",
            "metodo_obtencao": "publicacao DER-PR (PDF de medidores fixos)",
            "uf": "PR",
            "municipio_nome": nz.pick(raw, "municipio", "Município"),
            "via_codigo": nz.pick(raw, "rodovia", "Rodovia"),
            "via_tipo": "estadual",
            "km": km,
            "tipo_radar": "fixo",
            "numero_serie": nz.pick(raw, "serie", "numero_serie"),
            "fabricante": None,
            "modelo": None,
            "observacoes": "; ".join(x for x in (
                ("Tipo: %s" % raw.get("tipo")) if raw.get("tipo") else None,
                ("Concessionaria: %s" % raw.get("concessionaria"))
                if raw.get("concessionaria") else None,
                ("Registro IPEM/PR: %s" % raw.get("ipem"))
                if raw.get("ipem") else None,
                ("Verificacao: %s" % raw.get("verificacao"))
                if raw.get("verificacao") else None,
                ("Validade: %s" % raw.get("validade"))
                if raw.get("validade") else None,
            ) if x) or None,
        }


class ColetorDERPRLocais(ColetorDERPR):
    """Planejamento de fiscalização portátil publicado pelo DER-PR."""

    PAGINA = "https://www.der.pr.gov.br/Pagina/Fiscalizacao-de-velocidade-Locais-de-fiscalizacao"
    RECURSO = {
        "nome": "DER-PR - Locais planejados de fiscalização portátil (PDF)",
        "url_recurso": PAGINA,
        "formato_origem": "pdf",
        "uf_publicacao_sigla": "PR",
        "periodicidade_segundos": 604800,
        "status_integracao": "ok",
    }

    _COMPANHIA = re.compile(r"\b(\d{1,2})\s*[ªº]\s+CIA\b", re.I)
    _ORDEM = re.compile(r"\b(\d{1,3})\s+(SR\s+(?:Campos Gerais|Noroeste|Norte|Oeste|Leste))\s+", re.I)
    _MARCO = r"\d{1,4}(?:\s*\+\s*\d{1,3}\s*m?|[,.]\d{1,3})?"
    _LOCAL = re.compile(
        rf"(?P<cidade>.+?)\s+(?P<via>PRC?-\d{{3}})\s+km\s*(?P<inicio>{_MARCO})"
        rf"(?:\s+(?:ao|a|até)\s+(?:km\s*)?(?P<fim>{_MARCO}))?"
        r"\s*(?:\((?P<sentido>[^)]+)\)\s*)?(?P<velocidade>\d{2,3}(?:\s*/\s*\d{2,3})?)\s*km(?:\s*/\s*h)?\b",
        re.I)

    @classmethod
    def resolver_url(cls):
        return cls.PAGINA

    @classmethod
    def _descobrir_pdf(cls):
        from datetime import date
        from urllib.parse import urlsplit

        corpo, _, destino = http.baixar(cls.PAGINA)
        candidatos = []
        for href in re.findall(r'href="([^"]+\.pdf)"', corpo.decode("utf-8", "replace"), re.I):
            url = urljoin(destino, href)
            partes = urlsplit(url)
            if partes.scheme != "https" or partes.netloc != "www.der.pr.gov.br":
                continue
            nome = partes.path.rsplit("/", 1)[-1]
            edicao = re.fullmatch(r"Planejamento_?Operacional_?Radar_?BPRv(\d{2})(\d{2})(\d{4})\.pdf", nome, re.I)
            if edicao:
                dia, mes, ano = map(int, edicao.groups())
                try:
                    candidatos.append((date(ano, mes, dia), url))
                except ValueError:
                    continue
        if not candidatos:
            raise http.ErroFonte("A página do DER-PR não publicou um PDF datado de planejamento portátil")
        return max(candidatos)[1]

    def carregar(self, origem):
        if not origem or origem == self.PAGINA:
            origem = self._descobrir_pdf()
        if hasattr(self, "_diario_coleta"):
            self._diario_coleta["origem"] = origem
        return super().carregar(origem)

    @classmethod
    def extrair_registros(cls, texto):
        partes = cls._COMPANHIA.split(texto)
        registros = []
        for companhia, grupo in zip(partes[1::2], partes[2::2]):
            linhas = cls._ORDEM.split(grupo)
            for ordem, regional, linha in zip(linhas[1::3], linhas[2::3], linhas[3::3]):
                linha = linha.replace(r"\(", "(").replace(r"\)", ")")
                m = cls._LOCAL.match(linha.strip())
                registros.append({
                    "identificador": f"{companhia}-{ordem}", "companhia": companhia,
                    "regional": regional, "uf": "PR",
                    **(m.groupdict() if m else {"texto_publicado": linha.strip()}),
                })
        return registros

    def validar_coleta(self, conteudo, registros):
        if not registros or not any("via" in r for r in registros):
            raise http.ErroFonte("O documento do DER-PR não contém trechos reconhecíveis")

    @staticmethod
    def _km(marco):
        partes = marco.lower().rstrip(" m").split("+")
        if len(partes) == 2:
            return (int(partes[0]) * 1000 + int(partes[1])) / 1000
        return float(partes[0].replace(",", "."))

    def normalizar(self, idx, raw):
        if "via" not in raw:
            raise ValueError("Trecho portátil do DER-PR sem marco quilométrico reconhecível")
        inicio = self._km(raw["inicio"])
        fim = self._km(raw["fim"]) if raw["fim"] else inicio
        orientacao = raw.get("sentido") or ""
        sentido = nz.normalizar_sentido(orientacao) if not orientacao.lower().startswith("lado ") else None
        return {
            "tipo_registro": "trecho_elegivel", "uf": "PR", "via_codigo": raw["via"].upper(),
            "via_tipo": "estadual", "municipio_nome": raw["cidade"],
            "km_inicio": min(inicio, fim), "km_fim": max(inicio, fim),
            "sentido": sentido, "situacao": "planejado",
            "indicador": "pode_haver_fiscalizacao", "radar_instalado_confirmado": None,
            "criterio_inclusao": "Planejamento oficial do DER-PR para medidores portáteis",
        }
