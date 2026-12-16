"""Leitura secundária do arquivo público usado pelo mapa nacional."""
import json
from pathlib import Path

from coletor import http
from coletor.base import sha256_bytes
from core import atualizacoes
from .auxiliares import ColetorCandidatos


class ColetorRecursoMulta(ColetorCandidatos):
    CHAVE = "recurso_multa"
    SECUNDARIO = True
    URL = "https://recursodemulta.com.br/data/radares-map.json"
    FONTE = {
        "nome": "Recurso de Multa", "organizacao": "Recurso de Multa",
        "tipo_organizacao": "outro", "natureza": "comunitaria", "esfera": "outra",
        "url_institucional": "https://recursodemulta.com.br/radares",
    }
    RECURSO = {
        "nome": "Mapa nacional de radares fixos e semáforos com radar",
        "url_recurso": URL, "formato_origem": "json", "periodicidade_segundos": 604800,
    }

    @staticmethod
    def coordenadas(raw):
        return raw["latitude"], raw["longitude"]

    def identificador(self, raw):
        # Não há ID estável do instrumento no mapa. Só identifica a observação.
        return f'{raw["tipo"]}:{raw["latitude"]:.7f},{raw["longitude"]:.7f}'

    def _baixar(self):
        try:
            anterior = json.loads(self.arquivo("http.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            anterior = {}
        digest = anterior.get("sha256", "")
        if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
            arquivo = Path(self.cache.base, digest[:2], digest + ".json")
            if arquivo.is_file():
                bruto = arquivo.read_bytes()
                if sha256_bytes(bruto) == digest:
                    try:
                        return http.baixar(self.URL, etag=anterior.get("etag"),
                                          last_modified=anterior.get("last-modified"))[:2]
                    except http.NaoModificado:
                        self._revalidado = True
                        return bruto, anterior
        return http.baixar(self.URL)[:2]

    def carregar(self, origem):
        self._revalidado = False
        if not origem or origem == self.URL:
            bruto, headers = self._baixar()
        else:
            bruto, headers = Path(origem).read_bytes(), None
        dados = json.loads(bruto.decode("utf-8-sig"))
        tipos, pontos = dados["tipos"], dados["pontos"]
        if not isinstance(tipos, list) or not isinstance(pontos, list) or "radar_fixo" not in tipos:
            raise ValueError("Formato de mapa desconhecido.")
        registros = []
        for linha in pontos:
            lat, lon, indice, velocidade = linha
            if (type(indice) is not int or not 0 <= indice < len(tipos)
                    or type(lat) not in (float, int) or type(lon) not in (float, int)
                    or not -34 <= lat <= 6 or not -74 <= lon <= -28
                    or type(velocidade) not in (float, int) or not 0 <= velocidade <= 300):
                raise ValueError("Marcador inválido no mapa nacional.")
            tipo = tipos[indice]
            if tipo in ("radar_fixo", "semaforo_radar"):
                registros.append(dict(tipo=tipo, latitude=lat, longitude=lon,
                                      velocidade_informada=velocidade or None))
        if headers and registros and not self._revalidado:
            meta = {k.lower(): v for k, v in headers.items() if k.lower() in ("etag", "last-modified")}
            if meta:
                digest = self.cache.guardar(bruto, ".json")[1]
                atualizacoes._atomico(self.arquivo("http.json"), dict(meta, sha256=digest))
        return bruto, ".json", "application/json", registros

    def encerrar_execucao(self, exec_id, status, artefato_id=None, **contadores):
        if getattr(self, "_revalidado", False) and status == "sem_mudanca":
            contadores["http_status"] = 304
        super().encerrar_execucao(exec_id, status, artefato_id, **contadores)
