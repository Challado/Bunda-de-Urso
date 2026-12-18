"""Contrato de uma instrução para os dados completos de cada resposta."""
import unittest

from core import consultas, db, governanca, painel_status
from tests.test_equipamentos_lote import cadastrar_ponto_agrupado
from web import nucleo


class TestLeituraSQL(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect_sqlite(":memory:")
        self.addCleanup(self.conn.close)
        governanca.garantir_esquema(self.conn)
        membros, _ = cadastrar_ponto_agrupado(self.conn, 4)
        self.pid, self.eid = membros[0][:2]

    def unica(self, funcao, *args, **kwargs):
        comandos = []
        self.conn.set_trace_callback(comandos.append)
        try:
            resultado = funcao(self.conn, *args, **kwargs)
        finally:
            self.conn.set_trace_callback(None)
        self.assertEqual(len(comandos), 1, [s[:90] for s in comandos])
        self.assertTrue(comandos[0].lstrip().upper().startswith(("WITH", "SELECT")))
        return resultado, comandos[0]

    def test_busca_por_uf_recorta_municipios_e_preserva_fonte_sem_municipio(self):
        resposta, sql = self.unica(nucleo._busca, {"uf": "SP", "limite": "0"}, "json", "|")
        self.assertEqual(resposta[0], 200)
        self.assertIn("WHERE m.uf_sigla='SP'", sql)
        self.assertIn("WHERE p.municipio_id IS NULL AND", sql)

    def test_respostas_incluem_metadata_sem_reconsulta(self):
        for rota, argumento in (
            (nucleo._busca, {"uf": "SP", "limite": "0"}),
            (nucleo._radares, {"lat": "-25", "lon": "-54", "raio": "500", "incluir_trechos": "1"}),
            (nucleo._ponto, f"P-{self.pid}"), (nucleo._equipamento, f"E-{self.eid}"),
            (nucleo._trafego, {}), (nucleo._trechos, {}), (nucleo._operacoes, {}),
            (nucleo._atualizacoes, {}), (nucleo._fonte_id, "S-1"),
        ):
            with self.subTest(rota=rota.__name__):
                resposta, _ = self.unica(rota, argumento, "json", "|")
                self.assertEqual(resposta[0], 200)
        for funcao, args in (
            (consultas.status_base, ()), (consultas.listar_fontes, ()),
            (painel_status.cobertura, ()), (painel_status.cobertura, ("SP",)),
            (painel_status.coletores, ()), (governanca.listar_pendentes, ()),
            (governanca.obter_radar, (self.pid,)), (governanca.tem_governanca, ()),
            (governanca.listar_tokens, ()), (governanca.listar_usuarios, ()),
            (governanca.listar_bloqueios, ()), (governanca.bloqueios_ativos, ()),
            (governanca.historico, (self.pid,)), (governanca.obter_usuario_por_login, ("teste",)),
        ):
            with self.subTest(funcao=funcao.__name__, args=args):
                self.unica(funcao, *args)

    def test_limite_offset_e_sem_teto(self):
        self.conn.executemany("INSERT INTO PONTO_FISCALIZACAO (id) VALUES (?)",
                              ((n,) for n in range(10000,11005)))
        (todos, meta), sql = self.unica(consultas.buscar_cadastral, limite=0)
        self.assertGreater(len(todos), 1000)
        self.assertEqual(len(todos), meta["total_pontos"])
        self.assertNotIn("FROM pagina_total ORDER BY id LIMIT", sql)
        (pagina, _), sql = self.unica(consultas.buscar_cadastral, limite=17, cursor="500")
        self.assertIn("FROM pagina_total ORDER BY id LIMIT 17 OFFSET 500", sql)
        self.assertEqual(pagina, todos[500:517])
        (resto, _), _ = self.unica(consultas.buscar_cadastral, limite=0, cursor="517")
        self.assertEqual(resto, todos[517:])
        (vazia, contagem), _ = self.unica(consultas.buscar_cadastral, limite=20, cursor="5000")
        self.assertEqual(vazia, [])
        self.assertEqual(contagem["total_pontos"], len(todos))
