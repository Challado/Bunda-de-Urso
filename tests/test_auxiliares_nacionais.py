"""As fontes externas fornecem pistas sem modificar decisões nem radares."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from coletor import http
from coletor.agenda import carregar_agenda
from coletor.fontes.osm import ColetorOSMNacional
from coletor.fontes.recurso_multa import ColetorRecursoMulta
from core import caminhos, config, governanca, painel_status
from tests.test_dedup import BaseDedup


def osm(lat=-24.9556):
    return json.dumps({"elements": [
        {"type": "node", "id": 31, "lat": lat, "lon": -53.4552,
         "tags": {"highway": "speed_camera", "maxspeed": "50"}},
        {"type": "node", "id": 32, "lat": lat, "lon": -53.4552,
         "tags": {"highway": "speed_camera", "enforcement": "red_light_camera"}},
    ]}).encode()


MAPA = json.dumps({"tipos": ["policia_rodoviaria", "semaforo_radar", "radar_movel",
                           "radar_fixo", "semaforo_camera"],
                   "pontos": [[-24.9556, -53.4552, i, 0] for i in range(5)]}).encode()


def conferir_cruzamento(teste, conn, pasta):
    with (patch.object(config, "RAW_DIR", str(pasta / "raw")),
          patch.object(caminhos, "data_dir", return_value=str(pasta)),
          patch.object(http, "baixar", side_effect=[
              (osm(), {}, ""), (MAPA, {"ETag": '"v1"', "Last-Modified": "data"}, ""),
              http.NaoModificado("304")]) as baixar):
        a = ColetorOSMNacional(conn=conn)
        b = ColetorRecursoMulta(conn=conn)
        anterior = conn.execute("SELECT count(*) FROM PONTO_FISCALIZACAO").fetchone()[0]
        r = a.sincronizar(None)
        teste.assertEqual(r["evidencias_documentais"], 1)
        teste.assertIn("area.br", baixar.call_args.args[0])
        teste.assertEqual(b.sincronizar(None)["evidencias_documentais"], 2)
        teste.assertTrue(b.sincronizar(None)["sem_mudanca"])
        teste.assertEqual(baixar.call_args.kwargs, {"etag": '"v1"', "last_modified": "data"})
        teste.assertEqual(conn.execute("SELECT http_status FROM EXECUCAO_COLETA ORDER BY id DESC LIMIT 1").fetchone()[0], 304)
        teste.assertEqual(conn.execute("SELECT count(*) FROM PONTO_FISCALIZACAO").fetchone()[0], anterior)
        teste.assertEqual(conn.execute("SELECT count(*) FROM POSICAO_GEOGRAFICA").fetchone()[0], 3)
        dados = json.loads(b.arquivo("candidatos.json").read_text())
        teste.assertEqual(dados["osm_id"], r["artefato_id"])
        teste.assertEqual([p["proximo"] for p in dados["candidatos"]], ["osm:node/31"] * 2)


class TestAuxiliaresNacionais(BaseDedup):
    def setUp(self):
        super().setUp()
        governanca.garantir_esquema(self.con)
        self.pasta = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(config, "RAW_DIR", str(self.pasta / "raw")))
        self.enterContext(patch.object(caminhos, "data_dir", return_value=str(self.pasta)))

    def test_prioridade_e_revalidacao(self):
        conferir_cruzamento(self, self.con, self.pasta)
        self.assertFalse(self.con.execute("PRAGMA foreign_key_check").fetchall())

    def test_oficial_vence_mesmo_com_colaborativo_mais_perto(self):
        cadastrado = self.ponto(self.posicao(-24.9556, -53.4552))
        oficial = self.ponto(self.posicao(-24.956, -53.4552))
        registro = self.registro(self.artefato(self.recurso(self.fonte("Órgão"))), {"codigo": 1})
        self.ligar_ponto(registro, oficial)
        # O outro ponto tem o rótulo legado oficial, sem publicação comprobatória.
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET procedencia='oficial' WHERE id=?", (oficial,))
        c = ColetorOSMNacional(conn=self.con)
        with patch.object(http, "baixar", return_value=(osm(), {}, "")):
            c.sincronizar(None)
            arq = c.arquivo("candidatos.json")
            self.assertEqual(json.loads(arq.read_text())["candidatos"][0]["proximo"], f"P-{oficial}")
            self.con.execute("UPDATE PONTO_FISCALIZACAO SET removido_em='2026-01-01' WHERE id=?", (oficial,))
            self.assertTrue(c.sincronizar(None)["sem_mudanca"])
            self.assertEqual(json.loads(arq.read_text())["candidatos"][0]["proximo"], f"P-{cadastrado}")
        self.assertEqual(self.contar("PONTO_FISCALIZACAO"), 2)
        self.assertEqual(self.contar("VINCULO_REGISTRO_PONTO"), 1)
        self.assertEqual(self.contar("SNAPSHOT_PUBLICADO"), 0)

    def test_falha_preserva_ultimo_relatorio(self):
        c = ColetorOSMNacional(conn=self.con)
        with patch.object(http, "baixar", return_value=(osm(), {}, "")):
            c.sincronizar(None)
        arq = c.arquivo("candidatos.json")
        antes = arq.read_bytes()
        for falha in (b'{"elements":[]}', b'{"remark":"timeout","elements":[]}'):
            with patch.object(http, "baixar", return_value=(falha, {}, "")), self.assertRaises(ValueError):
                c.sincronizar(None)
            self.assertEqual(arq.read_bytes(), antes)

    def test_semanais_e_separados_do_painel_oficial(self):
        for chave in ("osm", "recurso_multa"):
            item = carregar_agenda()[chave]
            self.assertTrue(item["ativo"])
            self.assertEqual(item["intervalo_s"], 604800)
        painel = painel_status.coletores(self.con, diagnostico=False)
        nacionais = [f for f in painel["fontes_auxiliares"] if "nacional" in f]
        self.assertEqual([f["secundaria"] for f in nacionais], [False, True])
        for f in nacionais:
            self.assertTrue(f["nacional"]["ativo"])
            self.assertEqual(f["ufs"], [])
            self.assertEqual(f["intervalo_segundos"], 604800)
            self.assertNotIn(f["nome"], {r["fonte"] for r in painel["coletores"]})
