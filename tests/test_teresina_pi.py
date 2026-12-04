# -*- coding: utf-8 -*-
"""Testes offline do PDF da STRANS e da publicação histórica de 2019.

Nenhum teste acessa a rede: usam a fixture HTML local e, quando verificam a
camada HTTP, substituem ``coletor.http.baixar`` por um duble.
"""
import os
import unittest
from unittest import mock

from coletor import http
from coletor.fontes.teresina_pi import ColetorTeresinaHistorico, ColetorTeresinaPI
from coletor.fontes.teresina_pdf import _grade
from core import config
from core import db as dbmod
from core import governanca
import tests.common as common

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
RAIZ = os.path.join(FIXTURES, "teresina_pi")


def fx(nome):
    return os.path.join(RAIZ, nome)


def _resp(texto, url="https://x/"):
    dados = texto if isinstance(texto, bytes) else texto.encode("utf-8")
    return (dados, {}, url)


class TestTeresinaHistorico(unittest.TestCase):

    def test_evidencia_declara_data_e_tipos(self):
        c = ColetorTeresinaHistorico()
        _, ext, mime, regs = c.carregar(fx("pagina_fixture.html"))
        self.assertEqual(ext, ".html")
        self.assertIn("html", mime)
        self.assertEqual(len(regs), 1)
        r = regs[0]
        self.assertEqual(r["data_publicacao"], "2019-04-10")
        self.assertEqual(r["tipos_radares_citados"], ["estatico", "fixo"])
        self.assertTrue(r["anuncia_divulgacao_mensal"])
        self.assertTrue(r["aponta_aba_localizacao_radares"])
        self.assertFalse(r["publica_lista_na_pagina"])
        self.assertFalse(r["tem_dataset_estruturado"])
        self.assertEqual(r["motivo"], "pendente_lai")

    def test_noticia_historica_nao_vira_radar(self):
        c = ColetorTeresinaHistorico()
        _, _, _, regs = c.carregar(fx("pagina_fixture.html"))
        self.assertIsNone(c.normalizar(0, regs[0]))

    def test_resolver_url_pagina_oficial(self):
        url = ColetorTeresinaHistorico.resolver_url()
        self.assertEqual(url, ColetorTeresinaHistorico.PAGINA)
        self.assertIn("pmt.pi.gov.br", url)

    def test_carregar_remoto_passa_por_http_baixar(self):
        with open(fx("pagina_fixture.html"), "rb") as f:
            html = f.read()
        with mock.patch.object(http, "baixar",
                               return_value=_resp(html)) as m:
            _, _, _, regs = ColetorTeresinaHistorico().carregar(
                ColetorTeresinaHistorico.PAGINA)
        self.assertTrue(m.called)
        self.assertEqual(len(regs), 1)

    def test_sincronizar_offline_nao_cria_pontos(self):
        common.ambiente_temporario()
        c = ColetorTeresinaHistorico(db_path=config.DB_PATH)
        try:
            res = c.sincronizar(fx("pagina_fixture.html"))
            self.assertEqual(res["linhas_recebidas"], 1)
            self.assertEqual(res["criados"], 0)
            self.assertEqual(res["rejeitados"], 0)
            self.assertEqual(res["status"], "documentado")
            self.assertEqual(res["evidencias_documentais"], res["linhas_recebidas"])
            self.assertEqual(
                dbmod.scalar(c.conn, "SELECT COUNT(*) FROM PONTO_FISCALIZACAO"),
                0)
            self.assertEqual(
                dbmod.scalar(c.conn, "SELECT COUNT(*) FROM REGISTRO_FONTE"), 1)
        finally:
            c.conn.close()


_LINHAS = [
    (1, 1, ("CONTRATO", "", "", "MUNICIPIO", "ENDERECO", "SENTIDO", "")),
    (1, 2, ("STRANS-PI", "T1001", "RADAR FIXO", "TERESINA", "AV. IPES", "SUL - NORTE", "-5.093872")),
    (1, 3, ("STRANS-PI", "T1001", "RADAR FIXO", "TERESINA", "AV. IPES", "NORTE - SUL", "-5.093872")),
    (2, 1, ("STRANS-PI", "71111", "RADAR FIXO", "TERESINA", "ALAMEDA PARNAIBA", "OESTE - LESTE FAIXA 1", "-5,071200")),
]
_PDF = b"%PDF-1.7\n"


class TestTeresinaPI(unittest.TestCase):
    def test_baixa_pdf_municipal_e_agrupa_faixas_pelo_codigo(self):
        c = ColetorTeresinaPI()
        url = c.resolver_url()
        self.assertTrue(url.endswith("/CONTROLE-DE-EQUIPAMENTOS-RADAR-STRANS.pdf"))
        with (mock.patch.object(http, "baixar", return_value=_resp(_PDF, url)) as baixar,
              mock.patch("coletor.fontes.teresina_pi.linhas_pdf", return_value=_LINHAS) as extrair):
            conteudo, ext, mime, registros = c.carregar(None)
        baixar.assert_called_once_with(url, timeout=60)
        extrair.assert_called_once_with(_PDF)
        self.assertEqual((conteudo, ext, mime), (_PDF, ".pdf", "application/pdf"))
        self.assertEqual([r["codigo"] for r in registros], ["T1001", "T1111"])
        self.assertEqual(registros[1]["latitude_publicada"], -5.0712)
        self.assertEqual(len(registros[0]["linhas"]), 2)
        t1001 = c.normalizar(0, registros[0])
        self.assertIn("SUL - NORTE / NORTE - SUL", t1001["sentido_original"])
        self.assertIn("RADAR FIXO", t1001["observacoes"])
        self.assertEqual(t1001["municipio_ibge"], "2211001")
        for campo in ("latitude", "longitude", "velocidade_geral", "situacao"):
            self.assertIsNone(t1001.get(campo))

    def test_detecta_bordas_da_tabela_em_imagem_cinza(self):
        largura, altura = 90, 50
        pixels = bytes(
            0 if (5 <= x <= 75 and 5 <= y <= 45
                  and (x % 10 == 5 or y in (5, 25, 45))) else 255
            for y in range(altura) for x in range(largura)
        )
        _, _, linhas, colunas = _grade(b"P5\n90 50\n255\n" + pixels)
        self.assertEqual(linhas, [(5, 6), (25, 26), (45, 46)])
        self.assertEqual([x for x, _ in colunas], list(range(5, 76, 10)))

    def test_arquivo_invalido_e_linha_incompleta_apontam_erro(self):
        c = ColetorTeresinaPI()
        with mock.patch.object(http, "baixar", return_value=_resp(b"<html>Erro</html>")):
            with self.assertRaisesRegex(http.ErroFonte, "não retornou um arquivo PDF"):
                c.carregar(None)
        _, _, celulas = _LINHAS[1]
        with self.assertRaisesRegex(http.ErroFonte, "página 2, linha 4"):
            c._registros(_LINHAS + [(2, 4, (*celulas[:-1], ""))])
        with self.assertRaisesRegex(http.ErroFonte, "Dados conflitantes para T1001"):
            c._registros(_LINHAS + [(3, 4, (*celulas[:-1], "-5.12345"))])

    def test_migra_recurso_sem_perder_historico_posicao_ou_id(self):
        common.ambiente_temporario()
        novo = ColetorTeresinaPI(db_path=config.DB_PATH)
        conn = novo.conn
        try:
            versoes_anteriores = [v for v in governanca.migracoes_disponiveis() if v[0] < "0018"]
            with mock.patch.object(governanca, "migracoes_disponiveis", return_value=versoes_anteriores):
                governanca.garantir_esquema(conn)
                mapa = ColetorTeresinaPI(conn=conn)
                mapa.RECURSO = {
                    **mapa.RECURSO,
                    "nome": "Mapa de fiscalizacao eletronica (KML)",
                    "url_recurso": mapa.PAGINA,
                    "formato_origem": "kml",
                }
                t1001 = mapa._registros(_LINHAS)[0]
                normalizado = {**mapa.normalizar(0, t1001), "latitude": -5.093872, "longitude": -42.765953}
                with (mock.patch.object(mapa, "carregar", return_value=(b"mapa", ".kml", "application/xml", [t1001])),
                      mock.patch.object(mapa, "normalizar", return_value=normalizado)):
                    antigo = mapa.sincronizar(mapa.PAGINA)
            id_antigo = dbmod.scalar(conn, "SELECT id FROM PONTO_FISCALIZACAO")
            governanca.garantir_esquema(conn)
            with (mock.patch.object(http, "baixar", return_value=_resp(_PDF)),
                  mock.patch("coletor.fontes.teresina_pi.linhas_pdf", return_value=_LINHAS)):
                resultado = novo.sincronizar(None)
                self.assertTrue(novo.sincronizar(None)["sem_mudanca"])
            self.assertNotEqual(resultado["recurso_id"], antigo["recurso_id"])
            self.assertEqual(resultado["status"], "ok")
            self.assertEqual((resultado["criados"], resultado["atualizados"], resultado["rejeitados"]), (1, 1, 0))
            self.assertEqual(dbmod.scalar(conn, "SELECT COUNT(*) FROM FONTE"), 1)
            self.assertEqual(dbmod.scalar(conn, "SELECT COUNT(*) FROM EXECUCAO_COLETA"), 3)
            self.assertEqual(
                dbmod.scalar(conn, "SELECT ativo FROM RECURSO_FONTE WHERE id=?", (antigo["recurso_id"],)), 0
            )
            posicoes = conn.execute("""
                SELECT p.id, g.latitude, g.longitude
                FROM PONTO_FISCALIZACAO p
                LEFT JOIN POSICAO_GEOGRAFICA g ON g.id = p.posicao_id
                ORDER BY p.id
            """).fetchall()
            self.assertEqual(len(posicoes), 2)
            self.assertEqual(tuple(posicoes[0]), (id_antigo, -5.093872, -42.765953))
            self.assertEqual(tuple(posicoes[1])[1:], (None, None))
            self.assertEqual(dbmod.scalar(conn, "SELECT COUNT(*) FROM EQUIPAMENTO"), 2)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
