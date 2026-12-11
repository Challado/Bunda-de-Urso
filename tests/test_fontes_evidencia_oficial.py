"""Sinalização e geocodificação documental preservam a origem do ponto."""
import io
import json
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from coletor.fontes.antt_sinalizacao import ColetorANTTSinalizacao
from coletor.fontes import cnefe
from coletor.fontes.derpr import ColetorDERPRLocais
from coletor.fontes.inmetro import ColetorINMETRO
from core import consultas, db, governanca, painel_status
from core.manutencao import georreferenciar_psie
from tests.common import ambiente_temporario
from tests.test_dedup import BaseDedup


def pacote(nome, texto):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as z:
        z.writestr(nome, texto)
    return buffer.getvalue()


class TestFontesEvidenciaOficial(BaseDedup):
    def test_sinalizacao_registra_documento_e_aparece_no_painel_sem_criar_radar(self):
        pasta = Path(ambiente_temporario())
        arquivo = pasta / "sinalizacao.kmz"
        arquivo.write_bytes(pacote("doc.kml", """<kml xmlns="http://www.opengis.net/kml/2.2">
        <Document><Placemark id="placa-1"><description><![CDATA[<table>
        <tr><td>rodovia</td><td>BR-277</td></tr><tr><td>uf</td><td>PR</td></tr>
        <tr><td>sentido</td><td>Decrescente</td></tr><tr><td>situacao</td><td>Ativo</td></tr>
        <tr><td>velocidade</td><td>80 km/h</td></tr><tr><td>velocidade pesado</td><td>60</td></tr>
        </table>]]></description><Point><coordinates>-53.4,-24.9,0</coordinates></Point>
        </Placemark></Document></kml>"""))
        coletor = ColetorANTTSinalizacao(conn=self.con)
        resultado = coletor.sincronizar(str(arquivo))
        self.assertEqual(resultado["status"], "documentado")
        self.assertEqual(resultado["evidencias_documentais"], 1)
        dados = json.loads(db.scalar(self.con, "SELECT payload_original FROM PAYLOAD_FONTE"))
        self.assertEqual((dados["sentido"], dados["velocidade_leves_kmh"],
                          dados["velocidade_pesados_kmh"], dados["longitude"]),
                         ("decrescente", 80, 60, -53.4))
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM PONTO_FISCALIZACAO"), 0)
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM LIMITE_VELOCIDADE"), 0)
        self.assertTrue(coletor.sincronizar(str(arquivo))["sem_mudanca"])
        painel = painel_status.coletores(self.con)
        self.assertIn("antt_sinalizacao", json.dumps(painel))

    def test_planejamento_derpr_vincula_municipio_sem_criar_radar(self):
        pasta = Path(ambiente_temporario())
        arquivo = pasta / "planejamento.txt"
        arquivo.write_text(
            "3ª CIA 1 SR Oeste Cascavel PR-180 km 336 ao 339 80 km/h "
            "2 SR Oeste Cascavel PR-180 km 344+500m 60km/h "
            "3 SR Oeste Cascavel PR-180 km 345m ao km 348 60 km/h", encoding="utf-8")
        db.insert(self.con, "MUNICIPIO", {"codigo_ibge": "4104808", "uf_sigla": "PR", "nome": "Cascavel"})
        resultado = ColetorDERPRLocais(conn=self.con).sincronizar(str(arquivo))
        self.assertEqual((resultado["linhas_recebidas"], resultado["criados"], resultado["rejeitados"]), (3, 2, 1))
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM PONTO_FISCALIZACAO"), 0)
        self.assertEqual([tuple(r) for r in self.con.execute(
            "SELECT t.km_inicio, t.km_fim, t.situacao, m.municipio_id FROM TRECHO_ELEGIVEL t "
            "JOIN TRECHO_MUNICIPIO m ON m.trecho_id=t.id ORDER BY t.km_inicio")],
            [(336, 339, "planejado", "4104808"), (344.5, 344.5, "planejado", "4104808")])

    def test_cnefe_atualiza_apenas_posicao_e_expoe_referencia_no_detalhe(self):
        ambiente_temporario()
        governanca.garantir_esquema(self.con)
        ibge = "4104808"
        db.insert(self.con, "MUNICIPIO", {"codigo_ibge": ibge, "uf_sigla": "PR", "nome": "Cascavel"})
        fonte = self.fonte(ColetorINMETRO.FONTE["nome"])
        artefato = self.artefato(self.recurso(fonte))
        ponto = self.ponto()
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id=? WHERE id=?", (ibge, ponto))
        self.ligar_ponto(self.registro(artefato, {"LocalVerificacao": "Av. Papagaios, Nº 860",
                         "TipoMedidor": "Fixo", "Municipio": "Cascavel", "SiglaUf": "PR"}), ponto)
        self.con.commit()
        conteudo = pacote("4104808_CASCAVEL.csv",
                          "COD_MUNICIPIO;NOM_TIPO_SEGLOGR;NOM_TITULO_SEGLOGR;NOM_SEGLOGR;"
                          "NUM_ENDERECO;LATITUDE;LONGITUDE;NV_GEO_COORD\n"
                          "4104808;AVENIDA;;PAPAGAIOS;860;-24.94;-53.48;1\n"
                          "4104808;AVENIDA;;PAPAGAIOS;860;-24.98;-53.51;5\n")
        url = cnefe.CATALOGO + "41_PR/4104808_CASCAVEL.zip"
        with patch.object(cnefe, "baixar_municipio", return_value=(conteudo, url)):
            self.assertEqual(georreferenciar_psie.executar(self.con, ibge)["estimados"], 1)
            self.assertIsNone(db.scalar(self.con, "SELECT posicao_id FROM PONTO_FISCALIZACAO"))
            self.assertEqual(georreferenciar_psie.executar(self.con, ibge, aplicar=True)["gravados"], 1)
            self.assertEqual(georreferenciar_psie.executar(self.con, ibge, aplicar=True)["gravados"], 0)
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM VINCULO_REGISTRO_PONTO"), 1)
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM PONTO_FISCALIZACAO"), 1)
        detalhe = consultas.buscar_ponto_por_id(self.con, f"P-{ponto}")
        local = detalhe["localizacao"]
        self.assertEqual(local["qualidade"], "inferida")
        self.assertEqual(local["fonte_posicao"]["recurso_url"], url)
        pr = painel_status.cobertura(self.con, "PR")["estado"]
        self.assertEqual((pr["coordenadas_oficiais"], pr["coordenadas_inferidas"], pr["federal"]), (0, 1, 0))
