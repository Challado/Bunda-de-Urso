"""Regressões do contrato de proveniência e cobertura materializada."""
from core import consultas, db, governanca
from tests.test_dedup import BaseDedup


class TestFontesRecentes(BaseDedup):
    def confirmar(self, artefato, recurso, quando, situacao="sem_mudanca"):
        eid = db.insert(self.con, "EXECUCAO_COLETA", {
            "recurso_id": recurso, "iniciada_em": quando, "terminada_em": quando,
            "status": situacao, "tentativas": 1,
        })
        self.con.execute("INSERT INTO EXECUCAO_ARTEFATO VALUES (?,?)", (eid, artefato))

    def test_recoletas_de_um_artefato_nao_multiplicam_fontes(self):
        governanca.garantir_esquema(self.con)
        ponto = self.ponto()
        fonte = self.fonte("ANTT")
        rec = self.recurso(fonte)
        primeiro = self.artefato(rec)
        recente = self.artefato(rec)
        self.con.execute("UPDATE ARTEFATO_COLETA SET baixado_em='2026-11-01' WHERE id=?", (recente,))
        registro_antigo = self.registro(primeiro, {"id": 1})
        self.ligar_ponto(registro_antigo, ponto)
        for ordem in (2, 3):
            self.ligar_ponto(self.registro(recente, {"id": ordem}), ponto)
        outro_rec = self.recurso(fonte, "outro")
        outro = self.artefato(outro_rec)
        self.ligar_ponto(self.registro(outro, {"id": 4}), ponto)
        self.confirmar(primeiro, rec, "2026-12-08T10:00:00+00:00")
        self.confirmar(outro, outro_rec, "2026-12-10T10:00:00+00:00")
        for dia in range(1, 25):
            data = f"2026-11-{dia:02}T10:00:00+00:00"
            self.confirmar(recente, rec, data)
        self.confirmar(recente, rec, "2026-12-11T10:00:00+00:00", "erro")
        self.confirmar(recente, rec, "2026-11-02T10:00:00+00:00")
        esperado = [(outro_rec, "2026-12-10T10:00:00+00:00"), (rec, "2026-11-24T10:00:00+00:00")]
        [cadastro], _ = consultas.buscar_cadastral(self.con)
        detalhe = consultas.buscar_ponto_por_id(self.con, f"P-{ponto}")
        for item in (cadastro, detalhe):
            self.assertEqual([(f["recurso_id"], f["coletado_em"]) for f in item["fontes"]], esperado)
            self.assertEqual(item["ultima_coleta"], esperado[0][1])
        evidencia = consultas._fontes_por_registro(self.con, registro_antigo)
        self.assertEqual(len(evidencia), 1)
        self.assertEqual(evidencia[0]["coletado_em"], "2026-12-08T10:00:00+00:00")

        # Se a confirmação vencedora for retirada, a anterior volta a valer.
        self.con.execute("UPDATE EXECUCAO_COLETA SET status='erro' WHERE iniciada_em=?",
                         ("2026-11-24T10:00:00+00:00",))
        self.assertEqual(consultas.buscar_ponto_por_id(self.con, f"P-{ponto}")["fontes"][1]["coletado_em"],
                         "2026-11-23T10:00:00+00:00")
