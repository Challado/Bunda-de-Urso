# -*- coding: utf-8 -*-
"""Desempate automático entre o MapaRadar e o cadastro oficial."""
import contextlib
import io
import json
import tempfile
import unittest
from unittest.mock import patch

from coletor.fontes.antt import ColetorANTT
from coletor.fontes.maparadar import ColetorMapaRadar
from coletor.fontes.submissao_publica import ColetorSubmissaoPublica
from core import config, consultas, cruzamentos, db, fontes_auxiliares, governanca
from core.contexto_api import atendimento_local
from core.manutencao import desempatar_maparadar

LAT, LON = -23.55, -46.63
GRAU_M = 111_195.0   # metros por grau de latitude


def ao_sul(metros):
    return LAT - metros / GRAU_M


def montar_par(con, metros=14):
    """Um oficial e um marcador do MapaRadar com a sugestão pendente entre eles."""
    db.insert(con, "MUNICIPIO", dict(codigo_ibge="3550308", uf_sigla="SP", nome="São Paulo"))
    oficial = ColetorANTT(conn=con).ingerir_registros(
        [{"Latitude": LAT, "Longitude": LON, "Codigo": "OF-1", "Tipo": "Fixo"}],
        publicar=False)["detalhes"][0]["ponto_id"]
    marcador = ColetorMapaRadar("SP", conn=con).ingerir_registros(
        [{"id_maparadar": 1, "tipo_codigo": 1, "latitude": ao_sul(metros), "longitude": LON}],
        publicar=False)["detalhes"][0]["ponto_id"]
    con.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id='3550308'")
    cruzamentos.cruzar(con, marcador, {"rotulo": "MapaRadar"}, auditar=False)
    con.commit()
    return oficial, marcador


class TestDesempateMapaRadar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bundita-desempate-")
        self.addCleanup(self.tmp.cleanup)
        ajuste = patch.multiple(config, DATA_DIR=self.tmp.name, RAW_DIR=self.tmp.name + "/raw",
                                STAGING_DIR=self.tmp.name + "/staging",
                                DB_PATH=self.tmp.name + "/radar.sqlite3")
        ajuste.start()
        self.addCleanup(ajuste.stop)
        self.con = db.connect()
        self.addCleanup(self.con.close)
        governanca.garantir_esquema(self.con)
        for codigo, nome in (("3550308", "São Paulo"), ("3534401", "Osasco")):
            db.insert(self.con, "MUNICIPIO", dict(codigo_ibge=codigo, uf_sigla="SP", nome=nome))
        self.con.commit()
        self.seq = 0

    # -- montagem -----------------------------------------------------------
    def oficial(self, metros=0, *, tipo="Fixo", municipio="3550308", lon=LON):
        self.seq += 1
        coleta = ColetorANTT(conn=self.con).ingerir_registros(
            [{"Latitude": ao_sul(metros), "Longitude": lon, "Codigo": "OF-%d" % self.seq, "Tipo": tipo}],
            publicar=False)
        pid = coleta["detalhes"][0]["ponto_id"]
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id=? WHERE id=?", (municipio, pid))
        return pid

    def marcador(self, metros, *, tipo=1, municipio="3550308", lon=LON):
        self.seq += 1
        coleta = ColetorMapaRadar("SP", conn=self.con).ingerir_registros(
            [{"id_maparadar": self.seq, "tipo_codigo": tipo, "latitude": ao_sul(metros), "longitude": lon}],
            publicar=False)
        pid = coleta["detalhes"][0]["ponto_id"]
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id=? WHERE id=?", (municipio, pid))
        return pid

    def sugerir(self, *pontos):
        for pid in pontos:
            cruzamentos.cruzar(self.con, pid, {"rotulo": "MapaRadar"}, auditar=False)
        self.con.commit()

    def desempatar(self, *pontos, aplicar=True):
        self.sugerir(*pontos)
        return cruzamentos.desempatar(self.con, pontos, aplicar=aplicar)

    def estado(self, pid):
        return self.con.execute(
            "SELECT verificacao_status, removido_em FROM PONTO_FISCALIZACAO WHERE id=?", (pid,)).fetchone()

    def publicos(self):
        pontos, _ = consultas.buscar_pontos(self.con, LAT, LON, 500)
        return {p["id"] for p in pontos}

    def recusa(self, resumo, motivo, *pontos):
        self.assertEqual(resumo["unidos"], 0, resumo)
        self.assertEqual(resumo["motivos"], {motivo: len(pontos)})
        for pid in pontos:
            self.assertEqual(self.estado(pid)[0], "verificado")

    # -- a regra ------------------------------------------------------------
    def test_par_isolado_e_resolvido_a_favor_do_oficial(self):
        oficial, marcador = self.oficial(), self.marcador(14)
        resumo = self.desempatar(marcador)
        self.assertEqual((resumo["avaliados"], resumo["unidos"], resumo["motivos"]), (1, 1, {}))
        self.assertEqual(resumo["pares"], [{"contribuicao": "P-%d" % marcador, "oficial": "P-%d" % oficial,
                                           "distancia_metros": 14.0}])
        self.assertEqual(tuple(self.estado(marcador)), ("desabilitado", None))
        self.assertEqual(self.publicos(), {"P-%d" % oficial})
        vinculo = self.con.execute("SELECT status,resolvido_por,resolvido_em,motivo FROM CORRESPONDENCIA_PONTO").fetchone()
        self.assertEqual(vinculo["status"], "oficial_vence")
        self.assertEqual(vinculo["resolvido_por"], "Desempate automático")
        self.assertTrue(vinculo["resolvido_em"])
        self.assertIn("P-%d a 14,0 m" % oficial, vinculo["motivo"])
        historico = governanca.historico(self.con, marcador)
        self.assertEqual((historico[-1]["tipo"], historico[-1]["quem"]), ("desabilitado", "Desempate automático"))
        # Os registros de origem e o ponto continuam na base.
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM PONTO_FISCALIZACAO"), 2)
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM REGISTRO_FONTE"), 2)

    def test_simulacao_nao_grava(self):
        self.oficial()
        marcador = self.marcador(14)
        resumo = self.desempatar(marcador, aplicar=False)
        self.assertEqual(resumo["unidos"], 1)
        self.assertEqual(self.estado(marcador)[0], "verificado")
        self.assertIsNone(self.con.execute("SELECT resolvido_em FROM CORRESPONDENCIA_PONTO").fetchone()[0])

    def test_alem_de_trinta_metros_continua_sugestao(self):
        self.oficial()
        marcador = self.marcador(45)
        self.recusa(self.desempatar(marcador), "sem_oficial_no_raio", marcador)
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM CORRESPONDENCIA_PONTO WHERE resolvido_em IS NULL"), 1)

    def test_outro_oficial_por_perto_nao_impede(self):
        perto = self.oficial()
        self.oficial(120)
        self.oficial(25)
        marcador = self.marcador(10)
        resumo = self.desempatar(marcador)
        self.assertEqual((resumo["unidos"], resumo["motivos"]), (1, {}))
        self.assertEqual(resumo["pares"][0]["oficial"], "P-%d" % perto)
        self.assertEqual(self.estado(marcador)[0], "desabilitado")

    def test_cada_oficial_esconde_um_marcador_so(self):
        oficial = self.oficial()
        perto, longe = self.marcador(10), self.marcador(20)
        resumo = self.desempatar(perto, longe)
        self.assertEqual((resumo["unidos"], resumo["motivos"]), (1, {"oficial_com_outro_marcador": 1}))
        self.assertEqual(resumo["pares"][0]["contribuicao"], "P-%d" % perto)
        self.assertEqual((self.estado(perto)[0], self.estado(longe)[0]), ("desabilitado", "verificado"))
        self.assertEqual(self.publicos(), {"P-%d" % oficial, "P-%d" % longe})
        # Na execução seguinte o oficial já tem decisão e não esconde o outro.
        repetido = self.desempatar(longe)
        self.assertEqual((repetido["unidos"], repetido["motivos"]), (0, {"oficial_com_decisao_anterior": 1}))
        self.assertEqual(self.estado(longe)[0], "verificado")

    def test_dois_oficiais_escondem_dois_marcadores(self):
        a, b = self.oficial(), self.oficial(20)
        m1, m2 = self.marcador(4), self.marcador(12)
        resumo = self.desempatar(m1, m2)
        self.assertEqual((resumo["unidos"], resumo["motivos"]), (2, {}))
        self.assertEqual({(p["contribuicao"], p["oficial"]) for p in resumo["pares"]},
                         {("P-%d" % m1, "P-%d" % a), ("P-%d" % m2, "P-%d" % b)})

    def test_oficiais_unificados_contam_como_um(self):
        a, b = self.oficial(), self.oficial(20)
        m1, m2 = self.marcador(4), self.marcador(12)
        # A visão temporária faz as vezes de uma unificação aplicada entre a e b.
        self.con.execute("CREATE TEMP VIEW IDENTIDADE_PONTO AS SELECT %d AS entidade_id, %d AS canonico_id "
                         "UNION ALL SELECT %d, %d" % (a, a, b, a))
        resumo = self.desempatar(m1, m2)
        self.assertEqual((resumo["unidos"], resumo["motivos"]), (1, {"oficial_com_outro_marcador": 1}))
        self.assertEqual(resumo["pares"][0], {"contribuicao": "P-%d" % m1, "oficial": "P-%d" % a,
                                              "distancia_metros": 4.0})

    def test_marcador_que_nao_passa_nao_ocupa_o_oficial(self):
        oficial = self.oficial()
        movel, fixo = self.marcador(5, tipo=2), self.marcador(15)
        resumo = self.desempatar(movel, fixo)
        self.assertEqual((resumo["unidos"], resumo["motivos"]), (1, {"tipo_diferente": 1}))
        self.assertEqual(resumo["pares"][0], {"contribuicao": "P-%d" % fixo, "oficial": "P-%d" % oficial,
                                              "distancia_metros": 15.0})

    def test_o_resultado_nao_depende_do_lote(self):
        self.oficial()
        perto, longe = self.marcador(10), self.marcador(20)
        self.sugerir(perto, longe)
        # Só o mais distante foi pedido; o município inteiro é avaliado.
        resumo = cruzamentos.desempatar(self.con, [longe])
        self.assertEqual((resumo["avaliados"], resumo["unidos"]), (2, 1))
        self.assertEqual(resumo["pares"][0]["contribuicao"], "P-%d" % perto)
        self.assertEqual((self.estado(perto)[0], self.estado(longe)[0]), ("desabilitado", "verificado"))

    def test_contribuicao_do_formulario_junto_do_oficial_impede(self):
        self.oficial()
        marcador = self.marcador(10)
        ColetorSubmissaoPublica(conn=self.con).ingerir_registros(
            [{"latitude": ao_sul(90), "longitude": LON}], publicar=False)
        self.sugerir(marcador)
        self.assertEqual(cruzamentos.desempatar(self.con, [marcador], aplicar=False)["unidos"], 1)
        ColetorSubmissaoPublica(conn=self.con).ingerir_registros(
            [{"latitude": ao_sul(-20), "longitude": LON}], publicar=False)
        self.recusa(self.desempatar(marcador), "oficial_com_outra_contribuicao", marcador)

    def test_posicao_oficial_inferida_impede(self):
        oficial, marcador = self.oficial(), self.marcador(10)
        self.con.execute("""UPDATE POSICAO_GEOGRAFICA SET qualidade_posicao_id=
            (SELECT id FROM QUALIDADE_POSICAO WHERE codigo='inferida')
            WHERE id=(SELECT posicao_id FROM PONTO_FISCALIZACAO WHERE id=?)""", (oficial,))
        self.recusa(self.desempatar(marcador), "posicao_oficial_nao_publicada", marcador)

    def test_municipio_diferente_ou_ausente_impede(self):
        self.oficial()
        for municipio in ("3534401", None):
            with self.subTest(municipio=municipio):
                marcador = self.marcador(10, municipio=municipio)
                self.sugerir(marcador)
                resumo = cruzamentos.desempatar(self.con, [marcador], aplicar=False)
                self.assertEqual(resumo["motivos"], {"municipio_diferente": 1})
                governanca.remover_radar(self.con, marcador, {}, "limpeza do teste")

    def test_tipo_diferente_impede(self):
        self.oficial()
        marcador = self.marcador(10, tipo=2)   # móvel junto de um fixo
        self.recusa(self.desempatar(marcador), "tipo_diferente", marcador)

    def test_ponto_com_outra_fonte_alem_do_maparadar_fica_fora(self):
        self.oficial()
        marcador = self.marcador(10)
        formulario = ColetorSubmissaoPublica(conn=self.con).ingerir_registros(
            [{"latitude": 10.0, "longitude": 10.0}], publicar=False)["detalhes"][0]
        self.con.execute("INSERT INTO VINCULO_REGISTRO_PONTO (registro_id,ponto_id) VALUES (?,?)",
                         (formulario["registro_id"], marcador))
        resumo = self.desempatar(marcador)
        self.assertEqual((resumo["avaliados"], resumo["unidos"]), (0, 0))
        self.assertEqual(self.estado(marcador)[0], "verificado")

    # -- decisões humanas ---------------------------------------------------
    def test_decisao_humana_anterior_nao_e_reaberta(self):
        self.oficial()
        marcador = self.marcador(10)
        self.sugerir(marcador)
        cid = db.scalar(self.con, "SELECT id FROM CORRESPONDENCIA_PONTO")
        governanca.resolver_correspondencia(self.con, cid, "colaborativo_vence", {"rotulo": "moderadora"},
                                            motivo="Conferido em campo")
        self.recusa(cruzamentos.desempatar(self.con, [marcador]), "sem_sugestao_pendente", marcador)
        self.assertEqual(db.scalar(self.con, "SELECT status FROM CORRESPONDENCIA_PONTO"), "colaborativo_vence")

    def test_verificar_devolve_o_ponto_e_a_regra_nao_o_esconde_de_novo(self):
        oficial, marcador = self.oficial(), self.marcador(10)
        self.assertEqual(self.desempatar(marcador)["unidos"], 1)
        governanca.verificar_radar(self.con, marcador, {"rotulo": "moderadora"}, motivo="São dois radares")
        self.assertEqual(self.publicos(), {"P-%d" % oficial, "P-%d" % marcador})
        resumo = self.desempatar(marcador)
        self.assertEqual((resumo["unidos"], resumo["motivos"]), (0, {"sem_sugestao_pendente": 1}))
        self.assertEqual(self.estado(marcador)[0], "verificado")

    # -- ingestão -----------------------------------------------------------
    def test_ingestao_do_maparadar_aplica_o_desempate(self):
        oficial = self.oficial()
        self.con.commit()
        pontos = [{"id_maparadar": 900, "tipo_codigo": 1, "latitude": ao_sul(12), "longitude": LON},
                  {"id_maparadar": 901, "tipo_codigo": 1, "latitude": ao_sul(900), "longitude": LON}]
        preencher = patch.object(ColetorMapaRadar, "normalizar", autospec=True,
                                 side_effect=lambda coletor, idx, raw: dict(
                                     NORMALIZAR(coletor, idx, raw), municipio_ibge="3550308"))
        with preencher:
            resultado = fontes_auxiliares._ingerir("SP", pontos, json.dumps(pontos).encode())
        self.assertEqual((resultado["criados"], resultado["desempatados"]), (2, 1))
        self.assertNotIn("desempate_erro", resultado)
        visiveis = {tuple(r) for r in self.con.execute(
            "SELECT procedencia, verificacao_status FROM PONTO_FISCALIZACAO WHERE id<>?", (oficial,))}
        self.assertEqual(visiveis, {("colaborativo", "desabilitado"), ("colaborativo", "verificado")})
        with preencher:
            repetida = fontes_auxiliares._ingerir("SP", pontos, json.dumps(pontos).encode())
        self.assertEqual(repetida["desempatados"], 0)

    def test_falha_no_desempate_nao_desfaz_a_coleta(self):
        self.con.commit()
        pontos = [{"id_maparadar": 900, "tipo_codigo": 1, "latitude": ao_sul(12), "longitude": LON}]
        with patch.object(cruzamentos, "desempatar", side_effect=RuntimeError("falha simulada")), \
                patch.object(fontes_auxiliares.atualizacoes, "registrar") as registro:
            resultado = fontes_auxiliares._ingerir("SP", pontos, json.dumps(pontos).encode())
        self.assertEqual(resultado["criados"], 1)
        self.assertEqual(resultado["desempate_erro"], "Falha no desempate automático.")
        self.assertEqual(registro.call_args.args[1]["erro"], "falha simulada")
        self.assertNotIn("desempatados", resultado)
        self.assertEqual(registro.call_args.args[1]["etapa"], "desempate")
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM PONTO_FISCALIZACAO"), 1)

    # -- ferramenta ---------------------------------------------------------
    def ferramenta(self, *argumentos):
        with atendimento_local(), patch("core.caminhos.data_dir", return_value=self.tmp.name), \
                contextlib.redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(desempatar_maparadar.main(["--db", config.DB_PATH, *argumentos]), 0)
        return json.loads(saida.getvalue())

    def test_ferramenta_simula_sem_gravar_e_aplica_com_backup(self):
        oficial, perto, longe = self.oficial(), self.marcador(14), self.marcador(700)
        self.sugerir(perto, longe)
        simulacao = self.ferramenta("--pares")
        self.assertEqual((simulacao["modo"], simulacao["avaliados"], simulacao["unidos"], simulacao["backup"]),
                         ("simulacao", 2, 1, None))
        self.assertEqual(simulacao["pares"][0]["contribuicao"], "P-%d" % perto)
        self.assertEqual(simulacao["raio_metros"], 30)
        self.assertNotIn("isolamento_metros", simulacao)
        self.assertEqual(self.estado(perto)[0], "verificado")
        aplicado = self.ferramenta("--aplicar")
        self.assertEqual((aplicado["modo"], aplicado["unidos"]), ("aplicado", 1))
        self.assertNotIn("pares", aplicado)
        with contextlib.closing(db.connect_readonly(aplicado["backup"])) as copia:
            self.assertEqual(db.scalar(copia, "SELECT verificacao_status FROM PONTO_FISCALIZACAO WHERE id=?",
                                       (perto,)), "verificado")
        self.assertEqual(self.estado(perto)[0], "desabilitado")
        self.assertEqual(self.estado(longe)[0], "verificado")
        self.assertEqual(self.ferramenta()["avaliados"], 0)


NORMALIZAR = ColetorMapaRadar.normalizar


if __name__ == "__main__":
    unittest.main()
