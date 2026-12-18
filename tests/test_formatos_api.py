"""Contrato de representação de todas as famílias de resposta CGI."""
import csv
import datetime
import json
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

from core import db, governanca, serializers
from core.serializers import campos, dif_ser, edifact_ser
from tests.common import banco_com_antt
from tests.test_endpoints import _popular
from web import nucleo


class TestFormatosAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path, _ = banco_com_antt()
        _popular(path)
        conn = db.connect(path)
        try:
            governanca.garantir_esquema(conn)
            conn.execute("""INSERT INTO OBSERVACAO_TRAFEGO(registro_fonte_id,ponto_id)
                            SELECT MIN(id),1 FROM REGISTRO_FONTE""")
            conn.commit()
        finally:
            conn.close()

    def conferir(self, resposta, formato, esperado):
        status, headers, corpo = resposta
        self.assertEqual(status, esperado, str(corpo)[:120])
        self.assertEqual(headers["Content-Type"], serializers.content_type(formato))
        if formato == "json":
            return json.loads(nucleo._codificar(corpo))
        self.assertIsInstance(corpo, str)
        if formato == "xml":
            raiz = ET.fromstring(corpo)
            self.assertEqual(raiz.tag, "radar_brasil")
            return raiz
        if formato == "ndjson":
            self.assertTrue(corpo.endswith("\n"))
            return [json.loads(linha) for linha in corpo.splitlines()]
        if formato in ("edi", "edifact"):
            self.assertIn("UNH+", corpo)
            self.assertIn("UNZ+1+", corpo)
            return edifact_ser.loads(corpo)
        if formato == "dif":
            return dif_ser.loads(corpo)[1]
        return list(csv.reader(corpo.splitlines(), delimiter="|"))

    def test_layout_de_resposta_independe_do_sql(self):
        conectar = nucleo._conn
        comandos = []

        def instrumentada(**opcoes):
            conn = conectar(**opcoes)
            conn.set_trace_callback(comandos.append)
            return conn

        relogio = self.enterContext(patch("core.painel_status.dt", wraps=datetime))
        relogio.datetime.now.return_value = datetime.datetime.now(datetime.timezone.utc)
        for rota, query in (
            ("radares", "lat=-24.9555&lon=-53.4552&raio=5000"),
            ("radares/P-1", ""), ("radares/busca", "uf=PR&limite=0"),
            ("equipamentos/E-1", ""), ("trechos", ""), ("trafego", ""),
            ("operacoes", ""), ("fontes", ""), ("fontes/S-1", ""),
            ("atualizacoes", ""), ("status", ""), ("status/estados/PR", ""),
            ("radares/P-1/historico", ""),
        ):
            for formato in serializers.FORMATOS:
                with self.subTest(rota=rota, formato=formato), patch.object(nucleo, "_conn", instrumentada):
                    comandos.clear()
                    resultado = self.conferir(nucleo.handle_request({
                        "PATH_INFO": "/api/v1/" + rota, "QUERY_STRING": query + "&formato=" + formato,
                    }), formato, 200)
                    self.assertEqual(len(comandos), 1)
                    if formato == "json":
                        sql = comandos[0]
                        if rota.startswith("radares") and not rota.endswith("historico"):
                            pontos = resultado["resultado"]["pontos"]
                            self.assertTrue(pontos)
                    else:
                        self.assertEqual(comandos[0], sql)
                    if rota == "radares/busca" and formato in ("txt", "edi", "edifact", "dif"):
                        self.assertEqual(len(resultado), len(pontos))
                        for linha, ponto in zip(resultado, pontos):
                            self.assertEqual(len(linha), len(campos.TXT_COLUMNS))
                            self.assertEqual(linha[0], ponto["id"])
                            loc = ponto["localizacao"]
                            self.assertEqual((float(linha[3]), float(linha[4])), (loc["latitude"], loc["longitude"]))
                            self.assertEqual(linha[7], "PR")
                            self.assertEqual(linha[10], loc["via"]["codigo"])
                            self.assertEqual(json.loads(linha[18]), ponto["equipamentos"])

    def test_gestao_exige_credencial_em_todas_as_representacoes(self):
        for modelo in nucleo.ENDPOINTS_ADMINISTRATIVOS:
            rota = modelo.format(id=1, uuid="par")
            for fmt in serializers.FORMATOS:
                with self.subTest(rota=rota, formato=fmt):
                    resposta = nucleo.handle_request({"PATH_INFO": rota, "QUERY_STRING": "formato=" + fmt})
                    self.conferir(resposta, fmt, 401)
                    self.assertIn("autenticacao_obrigatoria", nucleo._codificar(resposta[2]).decode())

    def test_controle_ajuda_e_recusas(self):
        for rota, status in (("ajuda", 200), ("health/live", 200), ("health/ready", 200),
                             ("interface", 200), ("gestao/usuarios", 401),
                             ("status/coletores", 401), ("atualizacoes/status", 401),
                             ("radares/envios/abc", 401), ("intercambio/trocar", 401),
                             ("radares/download", 410), ("intercambio/identidade", 401)):
            for fmt in serializers.FORMATOS:
                with self.subTest(rota=rota, formato=fmt):
                    resposta = nucleo.handle_request({"PATH_INFO": "/api/v1/" + rota,
                                                      "QUERY_STRING": "formato=" + fmt})
                    valor = self.conferir(resposta, fmt, status)
                    if rota == "ajuda" and fmt == "xml":
                        self.assertIsNotNone(valor.find(".//campo[@chave='/api/v1/radares']"))

    def test_contrato_e_escrita(self):
        ajuda = nucleo.ajuda_estrutura()
        self.assertEqual(set(ajuda["parametros_por_endpoint"]), set(nucleo._METODOS_POR_ROTA))
        for parametros in ajuda["parametros_por_endpoint"].values():
            self.assertIn("formato", parametros)
        env = {"PATH_INFO": "/api/v1/radares/submeter", "REQUEST_METHOD": "POST",
               "HTTP_PREFER": "respond-async", "CONTENT_TYPE": "application/json"}
        for fmt in serializers.FORMATOS:
            with self.subTest(formato=fmt), patch("core.fila_cadastros.receber",
                    return_value={"consulta_url": "/acompanhar"}) as receber:
                corpo = json.dumps({"formato": fmt, "itens": []}).encode()
                resposta = nucleo.handle_request(env, corpo)
                self.conferir(resposta, fmt, 202)
                self.assertEqual(resposta[1]["Location"], "/acompanhar")
                self.assertEqual(receber.call_args.args[0], {"itens": []})
        with patch("core.fila_cadastros.receber") as receber:
            self.assertEqual(nucleo.handle_request(env, b'{"formato":"invalido"}')[0], 400)
            receber.assert_not_called()
