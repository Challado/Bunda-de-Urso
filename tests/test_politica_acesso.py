from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from core import caminhos, config, db, configuracao, governanca, politica_acesso
from web import nucleo


class PoliticaAcessoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raiz = Path(tmp.name)
        self.conf = self.raiz / "radar.conf"
        self.banco = self.raiz / "radar.sqlite3"
        self.gravar()
        env = patch.dict(os.environ, RADAR_CONF=str(self.conf))
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(caminhos.recarregar)
        patch_banco = patch.object(config, "DB_PATH", str(self.banco))
        patch_banco.start()
        self.addCleanup(patch_banco.stop)

    def gravar(self, extras=""):
        self.conf.write_text(f"[dados]\ndir = {self.raiz}\n[web]\nurl = /radar/\n" + extras)
        caminhos.recarregar()

    def req(self, rota="/api/v1/radares/busca", query="", metodo="GET", **headers):
        headers.setdefault("REMOTE_ADDR", "192.0.2.4")
        return nucleo.handle_request(dict(REQUEST_METHOD=metodo, PATH_INFO=rota,
                                           QUERY_STRING=query, **headers))

    def test_guia_e_ajuda_publicam_limites_sem_regras_privadas(self):
        self.gravar('[abuso]\ncursor_publico_max = 60\njanela_segundos = 120\n'
                    'bloqueios = [{"user_agent_regex":"privado"}]\n')
        with patch.object(nucleo, "_conn", side_effect=AssertionError("abriu o banco")):
            interface = self.req("/api/v1/interface")[2]["resultado"]
            ajuda = json.loads(self.req("/api/v1/ajuda", "formato=json")[2])
            texto = self.req("/api/v1/ajuda", "formato=txt")[2]
        self.assertEqual(interface["cursor_publico_max"], 60)
        for publico in (interface, ajuda, texto):
            for retirado in ("download", "radares.json.gz", "ETag", "arquivo diário"):
                self.assertNotIn(retirado, str(publico))
        self.assertEqual(interface["desenvolvedores_url"], "/radar/desenvolvedores.html")
        uso = ajuda["uso_publico"]
        for campo in ("politica_url", "desenvolvedores_url"):
            self.assertEqual(uso[campo], interface[campo])
        self.assertIn("baixo volume diário", uso["orientacao"])
        self.assertIn("provedores dos IPs de origem", uso["orientacao"])
        self.assertIn("Se os abusos continuarem", uso["orientacao"])
        self.assertIn("instância própria", uso["orientacao"])
        for valor in uso.values():
            self.assertIn(valor, texto)
        self.assertNotIn("privado", json.dumps(interface))
        self.assertNotIn("privado", json.dumps(uso))

    def test_recusa_limites_e_rotas_internas_sem_abrir_banco(self):
        with patch.object(nucleo, "_conn", side_effect=AssertionError("abriu o banco")):
            for rota in ("/api/v1/status/coletores", "/api/v1/intercambio/identidade",
                         "/api/v1/intercambio/trocar", "/api/v1/gestao/nao-existe",
                         "/api/v1/atualizacoes/status", "/api/v1/radares/envios/inexistente"):
                with self.subTest(rota=rota):
                    self.assertEqual(self.req(rota)[0], 401)
            for limite in (201, 4000, 5000):
                self.assertEqual(self.req(query=f"limite={limite}")[0], 422)
            status, _, corpo = self.req(query="limite=200&cursor=2001")
            self.assertEqual(status, 422)
            self.assertEqual(corpo["erro"]["codigo"], "cursor_invalido")
            self.assertEqual(self.req("/api/v1/interface")[2]["resultado"]["limite_consulta"], 200)

    def test_chave_de_leitura_habilita_cursor_sem_dar_acesso_interno(self):
        with closing(db.connect(self.banco)) as conn:
            governanca.garantir_esquema(conn)
        chave = "chave-local-de-validacao-" + "x" * 24
        (self.raiz / "chaves_leitura.sha256").write_text(hashlib.sha256(chave.encode()).hexdigest()+"\n")
        self.gravar("[abuso]\ncursor_publico_max = 0\nchave_curta = 36\n")
        with closing(db.connect(self.banco)) as conn:
            conn.executemany("INSERT INTO PONTO_FISCALIZACAO(id) VALUES (?)", [(1,), (2,)])
            conn.commit()
        pagina = json.loads(self.req(query="limite=1")[2])["resultado"]
        self.assertTrue(pagina["exige_chave"])
        query = "limite=1&cursor=" + pagina["proximo_cursor"]
        status, headers, corpo = self.req(query=query, HTTP_X_RADAR_LEITURA="incorreta")
        self.assertEqual(status, 401)
        self.assertNotIn("Link", headers)
        self.assertNotIn("download", str(corpo))
        self.assertEqual(self.req(query=query, HTTP_X_RADAR_LEITURA=chave)[0], 200)
        self.assertEqual(self.req(query="cursor=1", HTTP_X_RADAR_LEITURA=chave)[0], 422)
        self.assertEqual(self.req(HTTP_X_RADAR_LEITURA=chave, REMOTE_ADDR="203.0.113.5")[0], 429)
        self.assertEqual(self.req("/api/v1/status/coletores", HTTP_X_RADAR_LEITURA=chave)[0], 401)

    def test_liberacoes_e_bloqueios_com_regex_cidr_e_intervalo(self):
        self.gravar('''[abuso]
bloqueios = [
    [{"user_agent_regex":"(?i)coletor"}],
    [{"user_agent_regex":"^bot=v2$","status":429}]
    ]
liberacoes =
    [
    [{"rota":"/api/v1/radares/busca","user_agent_regex":"^Coletor aprovado$","redes":["192.0.2.10-192.0.2.20"]}],
    [{"rota":"/api/v1/radares/envios","redes":["2001:db8::/64"]},
    {"rota":"/api/v1/radares/envios","user_agent_regex":"^ClienteApp/[1-9]$"}]
    ]
janela_segundos = 900
[api]
limite_consulta = 100
''')
        self.assertEqual(caminhos.problemas(), [])
        self.assertEqual(caminhos.inteiro("abuso", "janela_segundos"), 900)
        self.assertEqual(politica_acesso.limite(), 100)
        with closing(db.connect(self.banco)) as conn:
            governanca.garantir_esquema(conn)
        self.assertEqual(self.req(HTTP_USER_AGENT="Coletor aprovado", REMOTE_ADDR="192.0.2.21")[0], 403)
        self.assertEqual(self.req(HTTP_USER_AGENT="bot=v2")[0], 429)
        self.assertEqual(self.req(HTTP_USER_AGENT="Coletor aprovado", REMOTE_ADDR="192.0.2.20")[0], 200)
        self.assertEqual(self.req(query="cursor=2001", HTTP_USER_AGENT="Coletor aprovado",
                                  REMOTE_ADDR="192.0.2.20")[0], 422)
        envio = "/api/v1/radares/envios/identificador"
        self.assertEqual(self.req(envio, REMOTE_ADDR="2001:db8::1")[0], 404)
        self.assertEqual(self.req(envio, HTTP_USER_AGENT="ClienteApp/2")[0], 404)
        self.assertEqual(self.req(envio, REMOTE_ADDR="192.0.2.20", HTTP_USER_AGENT="Coletor aprovado")[0], 401)
        self.assertEqual(self.req(envio, REMOTE_ADDR="192.0.2.21", HTTP_X_FORWARDED_FOR="2001:db8::1")[0], 401)

    def test_listas_agrupadas_e_listas_simples_de_uma_linha(self):
        grupo = '[{"user_agent_regex":"bot","status":429},{"redes":["192.0.2.0/24"]}]'
        terceira = '[{"user_agent_regex":"robo"}]'
        regras = politica_acesso.ler_bloqueios(f'[{grupo},{terceira}]')
        self.assertEqual([regra.status for regra in regras], [429, 403, 403])
        self.assertEqual(politica_acesso.ler_bloqueios(grupo), regras[:2])
        with self.assertRaisesRegex(ValueError, "até 100 regras"):
            politica_acesso.ler_bloqueios(json.dumps([[{"user_agent_regex": "bot"}] * 101]))

    def test_cota_resiste_a_troca_de_agente_e_ip_na_mesma_rede(self):
        self.gravar("[abuso]\nrede_curta = 44\n")
        self.preparar()
        with patch('core.orcamento.time.time', return_value=640):
            for ip in ("192.0.2.4", "192.0.2.5"):
                self.assertEqual(self.req(query="limite=200", REMOTE_ADDR=ip)[0], 200)
            status, headers, _ = self.req(query="limite=200",
                                          REMOTE_ADDR="192.0.2.6", HTTP_USER_AGENT="outro agente")
            self.assertEqual(status, 429)
            self.assertEqual(headers["Retry-After"], "600")
            self.assertEqual(self.req(query="limite=100", REMOTE_ADDR="192.0.3.7")[0], 200)
        with patch('core.orcamento.time.time', return_value=1241):
            self.assertEqual(self.req(query="limite=200", REMOTE_ADDR="192.0.2.4")[0], 200)

    def test_limite_zero_retorna_mais_de_200_pontos(self):
        with closing(db.connect(self.banco)) as conn:
            governanca.garantir_esquema(conn)
            conn.executemany("INSERT INTO PONTO_FISCALIZACAO (id) VALUES (?)",
                             [(pid,) for pid in range(1, 206)])
            conn.commit()
        token = json.loads(self.req(query="limite=1")[2])["resultado"]["proximo_cursor"]
        status, _, corpo = self.req(query="limite=0&cursor=" + token)
        self.assertEqual(status, 200)
        resultado = json.loads(corpo)["resultado"]
        self.assertEqual([p["id"] for p in resultado["pontos"]], [f"P-{i}" for i in range(2, 206)])
        self.assertIsNone(resultado["proximo_cursor"])

    def test_consulta_sem_limite_usa_a_cota_de_paginas_grandes(self):
        self.gravar("[abuso]\ngenerico_curta = 22\n")
        with closing(db.connect(self.banco)) as conn:
            governanca.garantir_esquema(conn)
        self.assertEqual(self.req(query="limite=0", REMOTE_ADDR="192.0.2.4")[0], 200)
        self.assertEqual(self.req(query="limite=0", REMOTE_ADDR="192.0.2.4")[0], 429)

    def preparar(self, pontos=0):
        with closing(db.connect(self.banco)) as conn:
            governanca.garantir_esquema(conn)
            conn.executemany("INSERT INTO PONTO_FISCALIZACAO(id) VALUES (?)",
                             [(n + 1,) for n in range(pontos)])
            conn.commit()

    def test_arquivo_descontinuado_mesmo_se_ainda_existir(self):
        arq = self.raiz / "exportacao/radares.json.gz"
        arq.parent.mkdir()
        arq.write_bytes(b"antigo")
        with patch.object(nucleo, "_conn", side_effect=AssertionError("abriu banco")):
            for metodo in ("GET", "POST", "HEAD"):
                status, headers, doc = self.req("/api/v1/radares/download", metodo=metodo)
                self.assertEqual(status, 410)
                self.assertIn("application/json", headers["Content-Type"])
                self.assertEqual(doc["erro"]["codigo"], "arquivo_descontinuado")

    def test_orcamento_concorrente_e_resultados(self):
        from concurrent.futures import ThreadPoolExecutor
        self.preparar(21)
        self.gravar("[abuso]\ngenerico_curta = 24\n")
        # 10 de base e dois pontos pelos 21 resultados.
        self.assertEqual(self.req()[0], 200)
        self.assertEqual(self.req()[0], 200)
        self.assertEqual(self.req()[0], 429)
        self.gravar("[abuso]\ngenerico_curta = 30\n")
        with ThreadPoolExecutor(max_workers=6) as executor:
            codigos = list(executor.map(lambda _: self.req(REMOTE_ADDR="203.0.113.6",
                                                           query="rodovia=BR-101")[0], range(6)))
        self.assertEqual(sorted(codigos), [200, 200, 200, 403, 403, 429])

    def test_consulta_pontual_e_assistente(self):
        self.preparar()
        for _ in range(20):
            self.assertEqual(self.req("/api/v1/radares", "lat=-24.95&lon=-53.45&raio=5000",
                                      HTTP_USER_AGENT="Mozilla/5.0")[0], 200)
        for n in range(15):
            filtro = "rodovia=BR-101" if n % 2 else "municipio_ibge=4104808"
            self.assertEqual(self.req(query="uf=PR&"+filtro, REMOTE_ADDR="198.51.100.4",
                                      HTTP_USER_AGENT="python-requests/2.0")[0], 200)
        self.assertEqual(self.req(query="uf=PR")[0], 422)
        self.assertEqual(self.req("/api/v1/radares", "lat=-24&lon=-53&raio=1000000")[0], 422)
        self.assertEqual(self.req("/api/v1/status/estados/SP", "limite=1000")[0], 422)
        self.assertEqual(self.req("/api/v1/status/estados/SP", "limite=0")[0], 200)
        self.assertEqual(self.req("/api/v1/status/estados/SP", "depois=23")[0], 422)

    def test_grade_e_agentes(self):
        self.preparar()
        with patch('core.orcamento.time.time', return_value=1000):
            resultados = [self.req("/api/v1/radares", f"lat={-20-n/50}&lon=-53&raio=5000",
                                   HTTP_USER_AGENT="NavegadorTeste")[0] for n in range(200)]
        self.assertTrue(all(c == 200 for c in resultados[:29]))
        self.assertIn(429, resultados[29:36])
        self.assertEqual(resultados[-1], 403)
        self.gravar("[abuso]\nip_curta = 150\n")
        codigos = [self.req(REMOTE_ADDR="203.0.113.15", HTTP_USER_AGENT=ua)[0]
                   for ua in ("alpha", "beta", "gama", "delta", "epsilon")]
        self.assertEqual(codigos, [200, 200, 200, 200, 429])

    def test_nuvem_rotativa_e_ua_normalizado(self):
        self.preparar()
        resultados = [self.req(REMOTE_ADDR=f"2a04:4e41:{n:x}::1", HTTP_USER_AGENT=f"App/{n}.0")[0]
                      for n in range(50)]
        self.assertEqual(resultados[:48], [200]*48)
        self.assertEqual(resultados[48:], [429, 403])
        log = (self.raiz / "logs/abuso.log").read_text()
        self.assertIn("agente:", log)
        self.assertIn("nuvem:2a04:4e41::/32", log)

    def test_sessao_e_navegador_simulado(self):
        self.preparar()
        self.gravar("[abuso]\ngenerico_curta = 10\nip_curta = 10\n")
        navegador = dict(HTTP_USER_AGENT="Mozilla/5.0", HTTP_ACCEPT_LANGUAGE="pt-BR",
                         HTTP_SEC_FETCH_SITE="same-origin", HTTP_SEC_FETCH_MODE="cors", HTTPS="on")
        headers = self.req("/api/v1/interface", **navegador)[1]
        cookie = headers["Set-Cookie"]
        for marca in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/radar/"):
            self.assertIn(marca, cookie)
        self.assertEqual(self.req(**navegador, HTTP_COOKIE=cookie.split(";")[0])[0], 200)
        self.assertEqual(self.req(**navegador, HTTP_COOKIE="radar_visita=falso")[0], 429)
        for n in range(2):
            status, headers, _ = self.req(REMOTE_ADDR="203.0.113.1", HTTP_USER_AGENT="Mozilla/5.0")
            self.assertNotIn("Set-Cookie", headers)
            self.assertEqual(status, (200, 429)[n])

    def test_cursor_vinculado_expira_e_nao_aceita_numero(self):
        self.preparar(3)
        with patch("core.orcamento.time.time", return_value=200):
            token = json.loads(self.req(query="limite=1")[2])["resultado"]["proximo_cursor"]
            consulta = "limite=1&cursor=" + token
            self.assertEqual(self.req(query=consulta, metodo="POST")[0], 200)
            for q in (consulta+"&rodovia=BR-101", consulta+"&lat=0", consulta+"&raio=500",
                      consulta[:-2]+"**", "cursor=1", "cursor=0"):
                self.assertEqual(self.req(query=q)[0], 422)
            for h in (dict(REMOTE_ADDR="192.0.3.1"), dict(HTTP_USER_AGENT="diferente")):
                self.assertEqual(self.req(query=consulta, **h)[0], 422)
        self.assertEqual(self.req(query=consulta)[0], 422)

    def test_janela_longa_bloqueio_expiracao_e_configuracao(self):
        self.preparar()
        self.gravar("[abuso]\ngenerico_longa = 10\n")
        for agora, esperado, espera in [(100, 200, None), (800, 429, 85700), (801, 403, 3600),
                                        (802, 403, 3599), (4402, 403, 86400), (90803, 200, None),
                                        (90804, 403, 604800), (800000, 200, None)]:
            with patch("core.orcamento.time.time", return_value=agora):
                status, headers, corpo = self.req()
                self.assertEqual(status, esperado)
                if espera:
                    self.assertEqual(int(headers["Retry-After"]), espera)
                    self.assertIn("politica_url", corpo["erro"])
        for nome, valor in (("custo_base", "0"), ("janela_longa_segundos", "100"),
                            ("redes_nuvem", "1.2.3.4/8"), ("bloqueio_3_s", "12")):
            with self.assertRaises(governanca.GovernancaError):
                configuracao._validar({("abuso", nome): valor})

    def test_isentos_sobrepoem_regras_sem_conceder_gestao(self):
        self.preparar()
        self.gravar('[abuso]\nbloqueios = [{"user_agent_regex":"teste"}]\nip_curta = 1\n')
        for ip in ("127.0.1.1", "::1", "10.242.0.1", "192.168.123.4", "::ffff:127.0.0.1"):
            self.assertEqual(self.req(REMOTE_ADDR=ip, HTTP_USER_AGENT="teste")[0], 200)
            self.assertEqual(self.req("/api/v1/gestao", REMOTE_ADDR=ip)[0], 401)

    def test_teto_por_particao_expira_sem_crescer(self):
        self.preparar()
        self.gravar("[abuso]\nentradas_por_particao = 1\n")
        # Pré-carregue apenas a partição do IP com uma entrada que vence em t=101.
        pasta = self.raiz / "abuso/orcamento"
        pasta.mkdir(parents=True)
        indice = hashlib.sha256(b"ip:192.0.2.4").hexdigest()
        arquivo = pasta / (indice[:2] + ".json")
        arquivo.write_text(json.dumps({"outro": {"expira": 101}}))
        with patch("core.orcamento.time.time", return_value=100):
            self.assertEqual(self.req()[0], 429)
        with patch("core.orcamento.time.time", return_value=102):
            self.assertEqual(self.req()[0], 200)
        self.assertEqual(list(json.loads(arquivo.read_text())), [indice])

    def test_prefixos_ipv6_e_agentes_alternados(self):
        self.preparar()
        self.gravar("[abuso]\nrede_curta = 21\n")
        for n in range(3):
            status = self.req(REMOTE_ADDR=f"2001:db8:1:{n}::1", HTTP_USER_AGENT=f"cliente/{n}")[0]
            self.assertEqual(status, 429 if n == 2 else 200)
        self.assertIn("2001:db8:1::/48", (self.raiz / "logs/abuso.log").read_text())
        self.gravar("[abuso]\nrede_curta = 150\n")
        codigos = [self.req(REMOTE_ADDR=f"2001:db8:2:3::{n}", HTTP_USER_AGENT=f"outro/{n}")[0]
                   for n in range(5)]
        self.assertEqual(codigos, [200, 200, 200, 200, 429])
        self.assertIn("2001:db8:2:3::/64", (self.raiz / "logs/abuso.log").read_text())

    def test_prazo_cgi_interrompe_processo_de_consulta(self):
        self.gravar("[api]\ntimeout_consulta = 1\n")
        script = ("import time; from web import nucleo; "
                  "nucleo.handle_request=lambda *a: time.sleep(20); nucleo.main({})")
        resp = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=5, check=True)
        self.assertIn(b"Status: 504", resp.stdout)
        self.assertIn(b"prazo_excedido", resp.stdout)
