"""Rodízio, persistência e estado das coletas auxiliares."""
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from coletor import http, tick
from core import caminhos, fontes_auxiliares as aux
from core.contexto_api import atendimento_local


class TestFontesAuxiliares(unittest.TestCase):
    def setUp(self):
        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        dados = patch.object(caminhos, "data_dir", return_value=pasta.name)
        dados.start()
        self.addCleanup(dados.stop)
        habilitado = patch.object(aux, "habilitado", return_value=True)
        self.habilitado = habilitado.start()
        self.addCleanup(habilitado.stop)
        ingestao = patch.object(aux, "_ingerir", return_value={"estado": "ok"})
        self.ingestao = ingestao.start()
        self.addCleanup(ingestao.stop)
        self.inicio = 1_800_000_000

    def coletar(self, uf, *, ao_descobrir, ao_baixar):
        url = f"https://maparadar.com/{uf.lower()}/alerts/atual.json"
        ao_descobrir(url)
        ao_baixar(b'{"points": []}')
        return {"estado": "ok", "url_dados": url, "total_marcadores": 1,
                "total_por_tipo": {"radar_fixo": 1}, "rejeitados": [],
                "pontos": [{"id_maparadar": 1, "latitude": -10.01, "longitude": -67.79}]}

    def estados(self):
        return {estado["uf"]: estado for estado in aux.status()[0]["ufs"]}

    def test_desativado_nao_coleta_nem_ingere(self):
        self.habilitado.return_value = False
        with patch.object(aux.extrair_maparadar, "extrair") as extrair:
            self.assertEqual(aux.executar(self.inicio)["estado"], "desativado")
            extrair.assert_not_called()
        self.assertFalse((self.raiz / aux.PASTA).exists())

    def test_roda_uma_uf_por_vez_e_retorna_ao_inicio_em_23h51(self):
        self.assertEqual(len(self.estados()), 27)
        self.assertEqual(self.estados()["AC"]["estado"], "nunca_coletado")
        intervalo = 53 * 60
        with patch.object(aux.extrair_maparadar, "extrair", side_effect=self.coletar) as extrair:
            for i, uf in enumerate(aux.SIGLAS):
                inicio = self.inicio + i * intervalo
                self.assertEqual(aux.executar(inicio)["uf"], uf)
                self.assertEqual(aux.executar(inicio + intervalo - 1)["estado"], "aguardando")
                self.assertEqual(extrair.call_count, i + 1)
            ac = self.estados()["AC"]
            proxima = dt.datetime.fromisoformat(ac["proxima_coleta"]).timestamp()
            self.assertEqual(proxima - self.inicio, (23 * 60 + 51) * 60)
            self.assertEqual(aux.executar(int(proxima))["uf"], "AC")
        self.assertEqual(len(self.estados()["AC"]["historico"]), 2)
        self.assertNotIn("pontos", self.estados()["AC"]["ultimo_sucesso"])

    def test_erro_de_uma_uf_preserva_resultado_e_o_rodizio_avanca(self):
        with patch.object(aux.extrair_maparadar, "extrair", side_effect=self.coletar):
            aux.executar(self.inicio)
        ultimo = self.estados()["AC"]["ultimo_sucesso"]
        arquivo = self.raiz / aux.PASTA / "AC.json"
        conteudo = arquivo.read_bytes()
        self.assertEqual(json.loads(conteudo)["pontos"][0]["id_maparadar"], 1)
        caminho_estado = self.raiz / aux.PASTA / "estado.json"
        estado = json.loads(caminho_estado.read_bytes())
        estado["indice"] = 0
        caminho_estado.write_text(json.dumps(estado))

        def falhar(uf, *, ao_descobrir, ao_baixar):
            ao_descobrir("https://maparadar.com/ac/alerts/erro.json")
            raise http.ErroFonte("HTTP 503 em https://maparadar.com/ac/alerts/erro.json")

        with patch.object(aux.extrair_maparadar, "extrair", side_effect=falhar):
            self.assertEqual(aux.executar(self.inicio + aux.INTERVALO)["estado"], "erro")
        ac = self.estados()["AC"]
        self.assertEqual(ac["ultimo_sucesso"], ultimo)
        self.assertTrue(ac["ultima_tentativa"]["url_dados"].endswith("erro.json"))
        self.assertEqual([l["estado"] for l in ac["historico"]], ["erro", "ok"])
        self.assertEqual(arquivo.read_bytes(), conteudo)
        with patch.object(aux.extrair_maparadar, "extrair", side_effect=self.coletar):
            self.assertEqual(aux.executar(self.inicio + 2 * aux.INTERVALO)["uf"], "AL")

    def test_trava_evitar_sobreposicao_e_recupera_tentativa_interrompida(self):
        diretorio = self.raiz / aux.PASTA
        diretorio.mkdir(parents=True)
        trava = os.open(diretorio, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(trava, fcntl.LOCK_EX)
            with patch.object(aux.extrair_maparadar, "extrair") as extrair:
                self.assertEqual(aux.executar(self.inicio)["estado"], "ocupado")
                extrair.assert_not_called()
        finally:
            os.close(trava)
        with patch.object(aux.extrair_maparadar, "extrair", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                aux.executar(self.inicio)
        self.assertEqual(self.estados()["AC"]["estado"], "em_andamento")
        self.assertEqual(aux.executar(self.inicio + 60)["estado"], "aguardando")
        self.assertEqual(self.estados()["AC"]["estado"], "interrompido")

    def test_ingere_ate_cinco_por_cento_de_rejeitados(self):
        bruto = b'{"points": []}'
        for total, uf in ((20, "AC"), (19, "AL")):
            with self.subTest(total=total):
                pontos = [dict(id_maparadar=n, tipo_codigo=1) for n in range(total - 1)]

                def parcial(sigla, *, ao_descobrir, ao_baixar):
                    ao_baixar(bruto)
                    return {"estado": "parcial", "url_dados": "https://example.test/marcadores",
                            "total_marcadores": total, "total_por_tipo": {"fixo": len(pontos)},
                            "rejeitados": [{"linha": total}], "pontos": pontos}

                with patch.object(aux.extrair_maparadar, "extrair", side_effect=parcial):
                    resultado = aux.executar(self.inicio + (0 if uf == "AC" else aux.INTERVALO))
                self.assertEqual(resultado["estado"], "parcial")
                self.assertEqual(self.estados()[uf]["total_rejeitados"], 1)
                self.assertEqual(self.estados()[uf]["historico"][0]["total_rejeitados"], 1)
                if uf == "AC":
                    self.ingestao.assert_called_once_with(uf, pontos, bruto)
                    self.assertTrue((self.raiz / aux.PASTA / "AC.json").exists())
                else:
                    self.assertEqual(self.ingestao.call_count, 1)
                    self.assertIn("mais de 5%", resultado["erro"])
                    self.assertFalse((self.raiz / aux.PASTA / "AL.json").exists())

    def test_tick_agendado_roda_auxiliares_e_simulacao_pula(self):
        with (atendimento_local(),
              patch.object(tick.config, "DATA_DIR", str(self.raiz)),
              patch.object(tick.config, "ensure_dirs"),
              patch.object(tick, "executar", return_value=[]) as oficiais,
              patch.object(aux, "executar", return_value={"uf": "AC", "estado": "erro"}) as auxiliar):
            self.assertEqual(tick._main_servico([], incluir_auxiliares=True), 0)
            auxiliar.assert_called_once()
            oficiais.assert_called_once()
            self.assertEqual(tick._main_servico(["--dry-run"], incluir_auxiliares=True), 0)
            auxiliar.assert_called_once()
            self.assertEqual(oficiais.call_count, 2)
            with patch.object(tick, "_travar", return_value=None):
                self.assertEqual(tick._main_servico([], incluir_auxiliares=True), 0)
            self.assertEqual(auxiliar.call_count, 2)
            self.assertEqual(oficiais.call_count, 2)
