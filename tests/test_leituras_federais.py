"""Catálogos oficiais, documentos em lote e contingência sem trocar a origem."""
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from coletor import http, tick
from coletor.agenda import AGENDA_PADRAO
from coletor.fontes.antt_sinalizacao import ColetorANTTSinalizacao as Sinalizacao
from coletor.fontes.dnit import ColetorDNIT as PNCV, ColetorDNITEquipamentos as Multas
from core import caminhos, config, db, painel_status

FIX = Path(__file__).parent / "fixtures"
CSV = "https://dados.antt.gov.br/dataset/sinalizacao/resource/1/download/placas-de-velocidade-maxima.csv"
JSON = CSV.replace("maxima.csv", "mxima.json")
PLACA = {
    "rodovia": "BR-101", "km_m": "293,330", "uf": "RJ", "municipio": "Itaboraí",
    "sentido": "Crescente", "latitude": "-22,756367", "longitude": "-42,892527",
    "velocidade_regulamentada_veiculos_leves": "80", "velocidade_regulamentada_veiculos_pesados": "60",
}
TABELA = (";".join(PLACA) + "\n" + ";".join(PLACA.values())).encode("latin-1")
DADOS = json.dumps({"velocidade_maxima": [PLACA]}).encode()


class TestLeiturasFederais(unittest.TestCase):
    def setUp(self):
        pasta = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(config, DATA_DIR=pasta, RAW_DIR=pasta + "/raw"))
        self.enterContext(patch.object(caminhos, "data_dir", return_value=pasta))
        self.con = self.enterContext(closing(db.connect(":memory:")))
        db.init_db(self.con)

    def test_antt_csv_latin1_e_json_rotulado_html_mesma_evidencia(self):
        recursos = [{"format": "HTML", "url": JSON, "last_modified": "2026-11-03T17:35"},
                    {"format": "CSV", "url": CSV, "last_modified": "2026-11-03T17:34"},
                    {"url": CSV.replace("velocidade-maxima", "proibido-ultrapassar"), "created": "2026-12-01"},
                    {"url": CSV.replace("dados.antt.gov.br", "outro.example"), "created": "2026-12-01"}]
        c = Sinalizacao(conn=self.con)
        _, recurso = c.garantir_referencias()
        self.con.execute("UPDATE RECURSO_FONTE SET formato_origem='kmz' WHERE id=?", (recurso,))
        with patch("coletor.fontes.ckan.package_show", return_value=recursos), patch.object(
                http, "baixar", side_effect=[(TABELA, {}, CSV), (b"<html>Erro</html>", {}, CSV),
                                            (DADOS, {}, JSON)]) as baixar:
            self.assertEqual(c.sincronizar(c.URL_CATALOGO)["evidencias_documentais"], 1)
            self.assertTrue(c.sincronizar(None)["sem_mudanca"])
            self.assertEqual([x.args[0] for x in baixar.call_args_list], [CSV, CSV, JSON])
        dado = json.loads(db.scalar(self.con, "SELECT payload_original FROM PAYLOAD_FONTE"))
        self.assertEqual(dado["campos_publicados"]["MUNICIPIO"], "Itaboraí")
        self.assertEqual((dado["velocidade_leves_kmh"], dado["velocidade_pesados_kmh"]), (80, 60))
        self.assertEqual((dado["latitude"], dado["longitude"], dado["km_publicado"]),
                         (-22.756367, -42.892527, "293,330"))
        self.assertEqual(db.scalar(self.con, "SELECT formato_origem FROM RECURSO_FONTE"), "csv|json|kmz")
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM PONTO_FISCALIZACAO"), 0)

    def test_antt_catalogo_html_so_aceita_velocidade_do_dominio_oficial(self):
        pagina = f'<a href="{JSON}">Baixar</a>'.encode()
        c = Sinalizacao(conn=self.con)
        with patch("coletor.fontes.ckan.package_show", side_effect=ValueError("HTML")), patch.object(
                http, "baixar", side_effect=[(pagina, {}, c.URL_CATALOGO), (DADOS, {}, JSON)]):
            self.assertEqual(c.carregar(None)[1], ".json")
        with patch.object(http, "baixar", return_value=(DADOS, {}, "https://outro.example/arquivo.json")):
            with self.assertRaisesRegex(http.ErroFonte, "domínio"):
                c.carregar(JSON)
        for conteudo in (b'{"proibido_ultrapassar":[]}', b'<html>Request Rejected</html>',
                         json.dumps([dict(PLACA, latitude="99")]).encode()):
            with self.assertRaises(http.ErroFonte):
                c._ler(conteudo, ".json")

    def test_documentos_em_lote_preservam_ordem_e_nao_duplicam_payload(self):
        c = Sinalizacao(conn=self.con)
        dados = json.dumps({"velocidade_maxima": [PLACA] * 500 + [dict(PLACA, uf="SP")]}).encode()
        with patch.object(http, "baixar", return_value=(dados, {}, JSON)):
            self.assertEqual(c.sincronizar(JSON)["evidencias_documentais"], 501)
            self.assertTrue(c.sincronizar(JSON)["sem_mudanca"])
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM PAYLOAD_FONTE"), 2)
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM REGISTRO_FONTE"), 501)
        self.assertEqual(db.scalar(self.con, """SELECT p.uf_publicada_sigla FROM REGISTRO_FONTE r
            JOIN PAYLOAD_FONTE p ON p.hash_registro=r.hash_registro WHERE r.numero_ordem=500"""), "SP")

    def test_dnit_contingencia_preserva_planilha_e_retorna_automaticamente(self):
        c = PNCV(conn=self.con)
        url = PNCV.CKAN_BASE + "/download/pncv_12_2026.xlsx"
        original = (FIX / "dnit_pncv_fixture.xlsx").read_bytes()
        geo = (FIX / "dnit/equipamentos_api.geojson").read_bytes()
        chamadas = []

        def baixar(alvo, **kw):
            chamadas.append(alvo)
            if alvo == Multas.URL_API:
                return geo, {}, alvo
            raise http.ErroFonte("HTTP 503", http_status=503)

        with patch.object(http, "baixar", side_effect=baixar):
            r = c.sincronizar(AGENDA_PADRAO["dnit"]["url_direta"])
            self.assertEqual(r["status"], "contingencia")
            self.assertEqual(r["alternativa"]["linhas_recebidas"], 3)
            self.assertNotEqual(r["recurso_id"], r["alternativa"]["recurso_id"])
            self.assertEqual(c.sincronizar(None)["alternativa"], r["alternativa"])
            self.assertEqual(chamadas.count(Multas.URL_API), 1)
        painel = painel_status.coletores(self.con, diagnostico=False)
        leitor = next(f for f in painel["coletores"] if f["id"] == r["recurso_id"])
        self.assertEqual(leitor["estado"], "contingencia")
        self.assertIsNone(leitor["ultimo_sucesso"])
        self.assertEqual(leitor["ultima_tentativa"]["http_status"], 503)
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM ARTEFATO_COLETA WHERE recurso_id=?",
                                   (r["recurso_id"],)), 0)
        self.assertEqual(tick.espera_s(604800, [{"status": "contingencia"}]), 3600)
        with patch("coletor.fontes.ckan.package_show", return_value=[{"url": url}]), patch.object(
                http, "baixar", return_value=(original, {}, url)) as download:
            recuperada = c.sincronizar(None)
            self.assertEqual(recuperada["status"], "ok")
            self.assertEqual(recuperada["recurso_id"], r["recurso_id"])
            download.assert_called_once_with(url)

    def test_dnit_recusa_dupla_falha_e_nao_substitui_arquivo_explicito(self):
        c = PNCV(conn=self.con)
        with patch.object(http, "baixar", side_effect=http.ErroFonte("HTTP 503")) as baixar:
            with self.assertRaisesRegex(http.ErroFonte, "503"):
                c.sincronizar(None)
            self.assertEqual(baixar.call_args.args[0], Multas.URL_API)
            self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM EXECUCAO_COLETA WHERE status='erro'"), 2)
        with patch.object(http, "baixar", return_value=(b"<html>Erro</html>", {}, "https://example.org/")) as baixar:
            with self.assertRaisesRegex(http.ErroFonte, "HTML"):
                c.sincronizar("https://example.org/arquivo.xlsx")
            self.assertEqual(baixar.call_count, 1)
        with patch.object(http, "baixar", side_effect=http.ErroFonte("HTTP 503")) as baixar, patch(
                "coletor.agenda.carregar_agenda", return_value={"dnit_equipamentos": {"ativo": False}}):
            with self.assertRaisesRegex(http.ErroFonte, "503"):
                c.sincronizar(None)
            self.assertNotIn(Multas.URL_API, [x.args[0] for x in baixar.call_args_list])
