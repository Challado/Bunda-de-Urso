"""Verifica a descoberta e a interpretação dos marcadores de cada UF."""
from contextlib import redirect_stdout
import io
import json
import unittest
from unittest.mock import patch

from coletor import http
from core.contexto_api import atendimento_local
from core.manutencao import extrair_maparadar as mapa


class TestExtrairMapaRadar(unittest.TestCase):
    def test_descobre_arquivo_da_uf_e_distingue_categorias(self):
        pagina = b"<div id='map' data-alerts='alerts/atual.json' data-zoom='8'></div>"
        dados = json.dumps({
            "points": [
                [15, -22.5, -47.1, 1, 70, 270, 20261201],
                [18, -22.4, -47.2, 5, 60, 90, 20261202, 1],
                [20, -22.3, -47.3, 9, 0, None, 20261203, 2],
                [21, -22.2, -47.4, 6, 120, 40, 0],
                [23, -22.0, -47.5, 7, 0, None, None],
                [24, None, -47.5, 1, 0, None, None],
            ],
            "roads": {"15": ["SP-123", 12.4]},
        }).encode()
        with patch.object(http, "baixar", side_effect=[(pagina, {}, ""), (dados, {}, "")]) as baixar:
            uf = mapa.extrair("SP", somente_radares=True)
        self.assertEqual([c.args[0] for c in baixar.call_args_list], [
            "https://maparadar.com/sp/", "https://maparadar.com/sp/alerts/atual.json",
        ])
        self.assertEqual(uf["estado"], "parcial")
        self.assertEqual(uf["total_marcadores"], 6)
        self.assertEqual(uf["total_por_tipo"]["lombada"], 1)
        self.assertEqual(uf["total_por_tipo"]["policia_rodoviaria"], 1)
        self.assertEqual(uf["rejeitados"], [{"linha": 6, "erro": "coordenadas inválidas"}])
        fixo, semaforo = uf["pontos"]
        self.assertEqual((fixo["id_maparadar"], fixo["tipo"], fixo["via_publicada"], fixo["km_publicado"],
                          fixo["azimute_graus"], fixo["atualizado_em"]),
                         (15, "radar_fixo", "SP-123", 12.4, 270, "2026-12-01"))
        self.assertEqual((semaforo["id_maparadar"], semaforo["tipo"], semaforo["sentido"], semaforo["azimute_graus"]),
                         (18, "semaforo_com_radar", "ambos", None))

    def test_nao_carrega_url_externa_ou_de_outra_uf(self):
        for url in ("https://outro.example/ac/alerts/a.json", "../sp/alerts/a.json"):
            with self.subTest(url=url):
                pagina = f'<div id="map" data-alerts="{url}"></div>'.encode()
                with patch.object(http, "baixar", return_value=(pagina, {}, "")) as baixar:
                    with self.assertRaisesRegex(ValueError, "Endereço inesperado"):
                        mapa.extrair("AC")
                self.assertEqual(baixar.call_count, 1)

    def test_cli_reporta_falha_e_encerra_apos_429(self):
        erro = http.ErroRetentavel("HTTP 429 em https://maparadar.com/al/")
        saida = io.StringIO()
        with (atendimento_local(), redirect_stdout(saida),
              patch.object(mapa, "extrair", side_effect=[{"uf_pagina": "AC", "estado": "ok"}, erro]) as extrair):
            codigo = mapa.main(["--uf", "ac", "--uf", "al", "--uf", "am"])
        self.assertEqual(codigo, 1)
        self.assertEqual(extrair.call_count, 2)
        self.assertEqual([(r["uf_pagina"], r["estado"]) for r in json.loads(saida.getvalue())["estados"]],
                         [("AC", "ok"), ("AL", "erro"), ("AM", "nao_consultada")])
