"""Cenários de leitura executados nos dois motores, pelo driver da aplicação."""
import json
import unittest
from unittest.mock import Mock

from coletor.fontes import normalizacao as nz
from core import assistencia, correcoes_municipio, cruzamentos, db, dedup, governanca, identidade_coleta, traseiro, traseiro_sync
from core.manutencao import (
    auditar_coleta, auditar_deduplicacao, auditar_geografia_municipios, carregar_verificacao_metrologica,
    casar_municipios_fuzzy, corrigir_coordenadas_brasil, espelho_dados,
    gerar_correcoes_municipio, georreferenciar_psie, preencher_municipio,
    reprocessar_fontes_corrigidas,
)
from tests.test_equipamentos_lote import cadastrar_ponto_agrupado
from tests.test_dedup import BaseDedup


def preparar(conn, quantidade):
    membros, _ = cadastrar_ponto_agrupado(conn, quantidade)
    dados = BaseDedup()
    dados.con, dados._seq = conn, 5000
    for i in range(quantidade):
        nome = ("Contribuicoes publicas do Bunda de Urso" if not i else f"Oficial {i}")
        fonte = dados.fonte(nome)
        artefato = dados.artefato(dados.recurso(fonte))
        registro = dados.registro(artefato, {"UF": "MG", "indice": i})
        posicao = dados.posicao(-20.1, -44.1 - i / 1_000_000, registro_id=registro)
        pid = dados.ponto(posicao)
        dados.ligar_ponto(registro, pid)
        if not i:
            alvo = pid
            conn.execute("UPDATE PONTO_FISCALIZACAO SET procedencia='colaborativo' WHERE id=?", (pid,))
    conn.commit()
    return membros[0][:2], alvo, artefato


def cenarios(ids):
    (pid, eid), alvo, artefato = ids
    return (
        (espelho_dados.consultar, (), {}),
        (traseiro.pagina, (), {"limite": 0, "orcamento_catalogo": 8192, "par": "teste"}),
        (traseiro._estado_eventos, ([dict(uuid="a", tipo="radar.v1", origem="b", chave="c")],), {}),
        (traseiro_sync._fontes_vencidas, (), {}),
        (traseiro_sync._pares_vencidos, (20,), {}),
        (governanca._bloqueios_do_lote, ([dict(indice=i, lat=0, lon=1) for i in range(40)],), {}),
        (auditar_deduplicacao._fotografia, (), {"depois": True}),
        (dedup.pagina_candidatos, ("ponto", 0, 200, False), {}),
        (auditar_coleta.medir, (), {}),
        (auditar_geografia_municipios.auditar, (Mock(localizar=lambda *a: None),), {}),
        (gerar_correcoes_municipio.gerar, (), {"malha": []}),
        (carregar_verificacao_metrologica.carregar_do_banco, (), {"aplicar": False}),
        (preencher_municipio.backfill, (), {"aplicar": False}),
        (casar_municipios_fuzzy.processar, (), {"aplicar": False}),
        (correcoes_municipio.aplicar_correcoes, ([{"ponto_id": str(pid), "codigo_ibge": "3106200"}],),
         {"dry_run": True}),
        (georreferenciar_psie.executar, ("3106200",), {}),
        (reprocessar_fontes_corrigidas.reprocessar, (), {}),
        (dedup.verificacoes_duplicadas, ([eid],), {}),
        (dedup._para_aplicar, (), {"candidato_id": None}),
        (nz.resolver_uf_municipio, ("MG", "Belo Horizonte", None), {}),
        (identidade_coleta._ultimos_historicos, ("teste", {pid, alvo}), {}),
        (identidade_coleta.referencias_ingestao, (1, ["x"]), {}),
        (identidade_coleta._ler_recuperacao, ({"DER Teste": None}, False), {}),
        (nz._equipamento_do_ponto, (pid, 1, "serie"), {}),
        (cruzamentos._ler_cruzamento, (), {"limite": 0}),
        (cruzamentos._ler_cruzamento, (), {"ponto_id": alvo}),
        (governanca._ler_submissao, ({"artefato_id": artefato, "execucao_id": None},), {}),
        (assistencia._correspondencias, (alvo,), {}),
    )


def conferir(caso, conn, ids, quantidade, medir):
    for funcao, args, kwargs in cenarios(ids):
        with caso.subTest(funcao=funcao.__qualname__, quantidade=quantidade, kwargs=kwargs):
            resultado = medir(funcao, args, kwargs)
            if funcao is espelho_dados.consultar:
                caso.assertGreaterEqual(resultado["retrato"]["PONTO_FISCALIZACAO"], quantidade)
                caso.assertGreaterEqual(len(resultado["brutos"]), quantidade - 1)
                caso.assertIn("execucoes", resultado)
            elif funcao is auditar_coleta.medir:
                for i in range(1, quantidade):
                    caso.assertEqual(resultado[f"Oficial {i}"]["pontos"], 1)
                    caso.assertEqual(resultado[f"Oficial {i}"]["posicao"], 1)
            elif funcao is cruzamentos._ler_cruzamento:
                caso.assertEqual(len(resultado["pares"]), quantidade - 1)
                caso.assertEqual([r["id"] for r in resultado["pagina"]], [ids[1]])
            elif funcao is assistencia._correspondencias:
                caso.assertEqual(len(resultado["candidatos"]), min(20, quantidade - 1))
                caso.assertTrue(all(r["fontes"] and r["evidencia"] for r in resultado["candidatos"]))
            elif funcao is correcoes_municipio.aplicar_correcoes:
                caso.assertEqual(resultado["ja_corretos"], 1)


class TestAuditoriaSQL(unittest.TestCase):
    def test_leituras_sqlite(self):
        for quantidade in (2, 24):
            conn = db.connect_sqlite(":memory:")
            self.addCleanup(conn.close)
            governanca.garantir_esquema(conn)
            ids = preparar(conn, quantidade)

            def medir(funcao, args, kwargs):
                comandos = []
                conn.set_trace_callback(comandos.append)
                try:
                    resultado = funcao(conn, *args, **kwargs)
                finally:
                    conn.set_trace_callback(None)
                self.assertEqual(len(comandos), 1, [s[:100] for s in comandos])
                self.assertTrue(conn.execute("EXPLAIN QUERY PLAN " + comandos[0]).fetchall())
                return resultado

            conferir(self, conn, ids, quantidade, medir)

    def test_historico_sequencial_sem_reler_o_mesmo_ponto(self):
        conn = db.connect_sqlite(":memory:")
        self.addCleanup(conn.close)
        governanca.garantir_esquema(conn)
        (_, _), pid, _ = preparar(conn, 2)
        conn.execute("BEGIN")
        eventos = [(pid, n, {"km": km}) for n, km in enumerate([1, 2, 2, 3, 3, 4])]
        for lote in (eventos[:4], eventos[4:]):
            comandos = []
            conn.set_trace_callback(comandos.append)
            identidade_coleta.registrar_atualizacoes(conn, "teste", lote)
            conn.set_trace_callback(None)
            self.assertEqual(len(comandos), 2, comandos)
        linhas = conn.execute("SELECT campos_json FROM RADAR_ALTERACAO WHERE ponto_id=? ORDER BY id", (pid,))
        mudancas = [json.loads(r[0]) for r in linhas]
        self.assertEqual([m["registro_fonte_id"] for m in mudancas], [0, 1, 3, 5])
        self.assertEqual([m["antes"] for m in mudancas], [None, {"km": 1}, {"km": 2}, {"km": 3}])
        self.assertEqual(mudancas[-1]["depois"], {"km": 4})

    def test_cobertura_uma_origem_por_ponto_e_sem_vinculo(self):
        conn = db.connect_sqlite(":memory:")
        self.addCleanup(conn.close)
        governanca.garantir_esquema(conn)
        dados = BaseDedup()
        dados.con, dados._seq = conn, 0
        registros = [dados.registro(dados.artefato(dados.recurso(dados.fonte(nome))), {"nome": nome})
                     for nome in ("primeira", "segunda")]
        for pid in range(1, 1003):
            conn.execute("INSERT INTO PONTO_FISCALIZACAO(id) VALUES (?)", (pid,))
            if pid != 1:
                for rid in reversed(registros):
                    dados.ligar_ponto(rid, pid)
        comandos = []
        conn.set_trace_callback(comandos.append)
        resultado = auditar_coleta.medir(conn)
        conn.set_trace_callback(None)
        self.assertEqual(len(comandos), 1)
        self.assertEqual({k: v["pontos"] for k, v in resultado.items()},
                         {"primeira": 1001, "(sem fonte)": 1})

    def test_inventario_inclui_colunas_atuais(self):
        conn = db.connect_sqlite(":memory:")
        self.addCleanup(conn.close)
        db.init_db(conn)
        for migrado in (False, True):
            if migrado:
                governanca.garantir_esquema(conn)
            for tabela, campos in auditar_deduplicacao._campos(migrado).items():
                self.assertEqual(campos.split(), list(db.colunas(conn, tabela)), tabela)

    def test_coordenadas_e_uf_sem_consulta_por_posicao(self):
        conn = db.connect_sqlite(":memory:")
        self.addCleanup(conn.close)
        governanca.garantir_esquema(conn)
        dados = BaseDedup()
        dados.con, dados._seq = conn, 0
        for i in range(30):
            dados.posicao(-20, 44)
        comandos = []
        conn.set_trace_callback(comandos.append)
        planos = corrigir_coordenadas_brasil.coletar(conn.cursor(), localizar=lambda *args: None)
        self.assertEqual(len(planos), 30)
        self.assertEqual(len(comandos), 1)
