"""Entrada real CGI/local, clientes legados e regressao dos atalhos ao banco."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from core import db, operacoes
from core.manutencao import radar_admin
from coletor import sync, tick

ROOT = Path(__file__).resolve().parents[1]


class TestEntradaApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="radar-api-unica-")
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name)
        self.banco = self.pasta / "radar.sqlite3"
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("GATEWAY_INTERFACE", "REQUEST_METHOD", "PATH_INFO", "QUERY_STRING")}
        conf = self.pasta / "radar.conf"
        conf.write_text("[instalacao]\nhome = %s\n[dados]\ndir = %s\nbanco = %s\n" % (ROOT, self.pasta, self.banco.name))
        self.env["RADAR_CONF"] = str(conf)

    def executar(self, *args, entrada="web/api.pse", env=None, stdin=None):
        return subprocess.run([sys.executable, str(ROOT / entrada), *args], cwd=ROOT,
                              env=env or self.env, input=stdin, capture_output=True,
                              text=True, timeout=20)

    def test_cliente_sync_passa_pela_api_e_cgi_consulta_o_resultado(self):
        fixture = self.pasta / "antt.json"
        fixture.write_bytes((ROOT / "tests/fixtures/antt_radares_fixture.json").read_bytes())
        result = self.executar("--fonte", "antt", "--arquivo", str(fixture),
                               entrada="coletor/sync.py")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreater(json.loads(result.stdout)["criados"], 0)
        env = {**self.env, "RADAR_BRASIL_HOME": str(ROOT),
               "REQUEST_METHOD": "GET", "SCRIPT_NAME": "/api.pse",
               "QUERY_STRING": "rota=/api/v1/radares/P-1&formato=json"}
        for entrada in ("web/api.pse", "deploy/api.pse"):
            with self.subTest(entrada=entrada):
                response = self.executar(entrada=entrada, env=env)
                self.assertEqual(response.returncode, 0, response.stderr)
                headers, body = response.stdout.replace("\r\n", "\n").split("\n\n", 1)
                self.assertIn("200", headers)
                self.assertEqual(json.loads(body)["resultado"]["pontos"][0]["id"], "P-1")

    def test_configuracao_selecionada_ausente_nao_usa_outra_base(self):
        env=dict(self.env,RADAR_CONF=str(self.pasta/'inexistente.conf'))
        r=subprocess.run([sys.executable,str(ROOT/'web/api.pse'),'pendentes'],env=env,capture_output=True,text=True,timeout=15)
        self.assertEqual(r.returncode,2)
        self.assertIn('configuracao nao encontrada',r.stderr)
        self.assertFalse(self.banco.exists())

    def test_admin_legado_e_console_usam_a_mesma_api(self):
        result = self.executar("criar-admin", "admin-teste", entrada="tools/radar_admin.py",
                               stdin="SenhaDeTesteTemporaria123\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        users = self.executar("usuarios")
        self.assertEqual(users.returncode, 0, users.stderr)
        self.assertIn("admin-teste", users.stdout)
        with closing(db.connect_readonly(self.banco)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM USUARIO").fetchone()[0], 1)

    def test_http_nao_despacha_operacoes_locais_mesmo_com_argumentos_cli(self):
        initialized = self.executar("ferramenta", "inicializar_banco")
        self.assertEqual(initialized.returncode, 0, initialized.stderr)
        env = {**self.env, "REQUEST_METHOD": "GET", "SCRIPT_NAME": "/api.pse",
               "QUERY_STRING": "rota=/api/v1/ferramenta/radar_admin"}
        result = self.executar("ferramenta", "radar_admin", "criar-admin", "intruso",
                               env=env, stdin="SenhaDeTesteTemporaria123\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("404", result.stdout.split("\n\n", 1)[0])
        self.assertNotIn("admin intruso criado", result.stdout)
        with closing(db.connect_readonly(self.banco)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM USUARIO").fetchone()[0], 0)

    def test_pausa_aguarda_operacao_ativa_bloqueia_novas_e_libera_apos_erro(self):
        dados = self.pasta / 'dados'
        dados.mkdir()
        conf = Path(self.env['RADAR_CONF'])
        conf.write_text(conf.read_text().replace(f'dir = {self.pasta}\n', 'dir = dados\n'))
        self.assertEqual(self.executar('ferramenta', 'inicializar_banco').returncode, 0)
        web = dict(self.env, REQUEST_METHOD='GET', QUERY_STRING='rota=/health/ready')
        iniciou = threading.Event()
        encerrar = threading.Event()

        def migrar():
            with operacoes.pausar():
                iniciou.set()
                if not encerrar.wait(10):
                    raise TimeoutError('O teste não liberou a migração.')
                raise RuntimeError('falha simulada na migração')

        with patch.dict(os.environ, {'RADAR_CONF': str(conf)}), ThreadPoolExecutor(max_workers=1) as executor:
            try:
                with operacoes.acompanhar():
                    futuro = executor.submit(migrar)
                    fd = os.open(self.pasta, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        limite = time.monotonic() + 5
                        while time.monotonic() < limite:
                            try:
                                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                            except BlockingIOError:
                                break
                            fcntl.flock(fd, fcntl.LOCK_UN)
                            time.sleep(0.05)
                        else:
                            self.fail('O migrador não bloqueou a entrada de novas operações.')
                    finally:
                        os.close(fd)
                    self.assertFalse(iniciou.is_set())
                    bloqueado = self.executar(env=web)
                    self.assertIn('Status: 503', bloqueado.stdout)
                    self.assertIn('Retry-After: 30', bloqueado.stdout)
                    self.assertEqual(self.executar('ferramenta', 'inicializar_banco').returncode, 75)
                    self.assertEqual(self.executar('cron', 'fila').returncode, 0)
                    self.assertFalse((dados / 'fila-cadastros').exists())
                self.assertTrue(iniciou.wait(5))
                self.assertIn('Status: 503', self.executar(env=web).stdout)
            finally:
                encerrar.set()
            with self.assertRaisesRegex(RuntimeError, 'falha simulada'):
                futuro.result(timeout=5)
        self.assertIn('Status: 200', self.executar(env=web).stdout)

    def test_operacoes_locais_recusam_entrada_direta(self):
        for main in (radar_admin.main, sync._main_servico, tick._main_servico):
            with self.subTest(main=main):
                with self.assertRaisesRegex(RuntimeError, "api.pse"):
                    main(["--help"])

    def test_despachante_recusa_modulo_fora_da_lista(self):
        result = self.executar("ferramenta", "../../qualquer_modulo")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.banco.exists())

    def test_bootstrap_copia_snapshot_e_preserva_base_existente(self):
        source = self.pasta / "snapshot.sqlite3"
        with closing(db.connect(source)) as conn:
            db.init_db(conn)
            conn.execute("CREATE TABLE TESTE_PRESERVACAO (valor INTEGER)")
            conn.execute("INSERT INTO TESTE_PRESERVACAO VALUES (1)")
            conn.commit()
        args = ("ferramenta", "inicializar_banco", "--origem", str(source))
        result = self.executar(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(db.connect(self.banco)) as conn:
            conn.execute("INSERT INTO TESTE_PRESERVACAO VALUES (2)")
            conn.commit()
        result = self.executar(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(db.connect_readonly(self.banco)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM TESTE_PRESERVACAO").fetchone()[0], 2)
        with closing(db.connect_readonly(source)) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM TESTE_PRESERVACAO").fetchone()[0], 1)

    def test_conexao_somente_leitura_nao_cria_banco_nem_permite_escrita(self):
        with self.assertRaises(FileNotFoundError):
            db.connect_readonly(self.banco)
        self.assertFalse(self.banco.exists())
        with closing(db.connect(self.banco)) as writer:
            writer.execute("CREATE TABLE TESTE (valor INTEGER)")
            writer.execute("INSERT INTO TESTE VALUES (1)")
            writer.commit()
            with closing(db.connect_readonly(self.banco)) as reader:
                self.assertEqual(reader.execute("SELECT valor FROM TESTE").fetchone()[0], 1)
                with self.assertRaises(sqlite3.OperationalError):
                    reader.execute("INSERT INTO TESTE VALUES (2)")


class TestFiscalizacaoApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scripts = ROOT / ".github/scripts"
        spec = importlib.util.spec_from_file_location("verificar_banco_test", scripts / "verificar_banco.py")
        cls.checker = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", [str(scripts), *sys.path]):
            spec.loader.exec_module(cls.checker)
            spec = importlib.util.spec_from_file_location("leituras_test", scripts / "verificar_leituras.py")
            cls.leituras = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.leituras)

    def test_contrato_rejeita_leituras_repetidas_e_paginacao_no_cliente(self):
        for trecho in (
            'for i in ids: db.query_one(conn, "SELECT id FROM ponto WHERE id=?", [i])',
            'while condicao: conn.execute(sql)',
            'a = [db.scalar(conn, sql) for i in ids]',
            'a = [e for i in ids for e in conn.execute(sql, [i])]',
            'a = [consultas.buscar_equipamento_por_id(conn, i) for i in ids]',
            'for i in ids: q.iterar()',
            'consulta = Leitura(conn)\nfor i in ids: consulta.executar()',
            'from core.db import query_all as ler\nfor i in ids: ler(conn, sql)',
            'a = db.query_all(conn, sql)\nb = db.scalar(conn, total)',
            'a = q.executar()\nb = conn.execute(outros)',
            'a = conn.execute("SELECT 1; SELECT 2")',
            'a = conn.execute(sql).fetchall()[10:30]',
            'linhas = db.query_all(conn, sql)\na = linhas[cursor:limite]',
        ):
            with self.subTest(trecho=trecho):
                self.assertTrue(self.leituras.verificar("core/novo.py", trecho))
                self.assertTrue(self.leituras.verificar("core/postgres_backup.py", trecho))

    def test_contrato_permite_iterar_resultado_unico_e_gravar(self):
        for trecho in (
            'linhas = [dict(r) for r in conn.execute(sql, args)]',
            'for r in db.consultar_ids(conn, sql, ids): montar(r)',
            'for r in lote: conn.execute("INSERT INTO t VALUES (?)", [r])',
            'if pg: a = conn.execute(sql_pg)\nelse: a = conn.execute(sql_local)',
        ):
            with self.subTest(trecho=trecho):
                self.assertEqual(self.leituras.verificar("core/novo.py", trecho), [])

    def test_contrato_serializacao_e_conexao(self):
        for fn in ("json_build_object", "jsonb_agg", "array_to_json", "xmlforest", "group_concat", "STRING_AGG"):
            sql = f"SELECT {fn}(x) FROM t"
            self.assertTrue(self.leituras.verificar("sql/novo.sql", sql))
            self.assertTrue(self.checker.verificar_arquivo("core/novo.py", f"sql={sql!r}"))
        self.assertEqual(self.leituras.verificar("sql/entrada.sql", "SELECT * FROM json_each(?)"), [])
        for driver in ("psycopg", "psycopg2", "sqlite3"):
            self.assertTrue(self.checker.verificar_arquivo("core/novo.py", f"import {driver} as d\nd.connect()"))
        self.assertTrue(self.checker.verificar_arquivo("web/novo.js", "sqlite3.connect()"))


    def test_serializacao_pertence_a_aplicacao(self):
        for funcao in ("json_build_array", "jsonb_agg", "json_object", "json_group_array", "row_to_json",
                       "xmlagg", "XMLELEMENT", "query_to_xml"):
            with self.subTest(funcao=funcao):
                self.assertTrue(self.checker.verificar_arquivo("core/consulta.py", f'sql = "SELECT {funcao} (x)"'))
        self.assertEqual(self.checker.verificar_arquivo("core/consulta.py", 'sql = "SELECT * FROM json_each(?)"'), [])

    def test_detecta_aliases_e_atalhos_em_ferramentas_e_console(self):
        for rel, codigo in [
            ("tools/atalho.py", "import sqlite3 as banco\nbanco.connect('radar.db')"),
            ("core/atalho.py", "from sqlite3 import connect as abrir\nabrir('radar.db')"),
            ("tools/atalho.py", "from core import db\ndb.connect()"),
            ("web/terminal.py", "from core import governanca\ngovernanca.criar_usuario(None)"),
            ("tools/atalho.py", "conn.execute('DELETE FROM USUARIO')"),
            ("deploy/cron.sh", "exec python3 coletor/tick.py"),
            ("core/manutencao/atalho.py", "def main(): pass"),
        ]:
            with self.subTest(rel=rel, codigo=codigo):
                self.assertTrue(self.checker.verificar_arquivo(rel, codigo))

    def test_checkout_inclui_arquivos_novos_sem_isencao_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp, "tools/nao_versionado.py")
            arquivo.parent.mkdir()
            arquivo.write_text("from sqlite3 import connect\nconnect('radar.db')")
            self.assertIn(arquivo, list(self.checker.arquivos(Path(tmp))))
        codigo = "from core.cliente_api import executar\ndef main(argv=None):\n    return executar(['ferramenta', 'radar_admin'], argv)"
        self.assertEqual(self.checker.verificar_arquivo("tools/radar_admin.py", codigo), [])
