"""Servidor de laboratorio: arquivos reais e CGI api.pse com SQLite temporario.

Nao abre o banco. Inicializacao e cada requisicao passam pela entrada da API.
Nao se conecta ao servidor de producao nem precisa de credenciais.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / 'web' / 'api.pse'
PREFIXO = '/openclaw/radar'


def main():
    with tempfile.TemporaryDirectory(prefix='radar-browser-') as pasta:
        base = Path(pasta)
        conf = base / 'radar.conf'
        conf.write_text('[instalacao]\nhome = %s\n[dados]\ndir = %s\nbanco = %s\n[governanca]\nsubmissao_limite = 100\n' %
                        (ROOT, base, base / 'radar.sqlite3'))
        with conf.open('a') as f:
            liberado = {"rota": "/api/v1/radares/envios", "redes": ["127.0.0.1"]}
            f.write("[abuso]\nliberacoes = " + json.dumps([liberado]) + "\n")
        if '--com-gestao' in sys.argv or '--com-traseiro' in sys.argv:
            with conf.open('a') as f:
                f.write('[web]\n')
                if '--com-gestao' in sys.argv:
                    f.write('raiz = %s\n' % base)
                if '--com-traseiro' in sys.argv:
                    f.write('origem = https://local.example.org\nurl = /openclaw/radar/\n'
                            '[traseiro]\nhabilitado = 1\nacesso = tokens\nintervalo_segundos = 1\n'
                            'tokens_arquivo = traseiro_tokens.json\n')
        if '--com-traseiro' in sys.argv:
            (base / 'traseiro_tokens.json').write_text(
                json.dumps({'entrada': [os.environ['RADAR_TEST_TRASEIRO_TOKEN']]}))
        ambiente = {k:v for k,v in os.environ.items() if not k.startswith(('RADAR_', 'OLLAMA_')) and
                    k not in ('REQUEST_METHOD','GATEWAY_INTERFACE','QUERY_STRING','PATH_INFO')}
        ambiente.update(RADAR_CONF=str(conf), PYTHONDONTWRITEBYTECODE='1')
        com_metrologia = '--com-metrologia' in sys.argv
        fixture = base / 'oficial.json'
        oficial = {'Codigo':'E2E-OFICIAL', 'UF':'PR', 'Municipio':'Cascavel', 'CodigoIBGE':'4104808', 'Latitude':-24.9556,
            'Longitude':-53.4552, 'Rodovia':'BR-277', 'Km':580.5, 'VelocidadeLeves':80}
        if '--correspondencia-cadastral' in sys.argv:
            dados_reais=json.loads((ROOT/'tests'/'fixtures'/'novos'/'correspondencia_e604.json').read_text())
            oficial=dict(dados_reais['antt'], CodigoIBGE='4104808')
        elif com_metrologia:
            oficial.update(UF='PR', Municipio='Cascavel', CodigoIBGE='4104808',
                           NumeroSerie='E2E118690160', Tipo='Fixo')
        fixture.write_text(json.dumps([oficial]))
        # A metrologia exercita a reconciliação de dois cadastros legados.
        # Nesse cenário, o instalador precisa encontrar os dois pontos na base.
        if not com_metrologia:
            subprocess.run([sys.executable, str(API), 'ferramenta', 'inicializar_banco'],
                           env=ambiente, check=True, capture_output=True, timeout=15)
        subprocess.run([sys.executable, str(API), 'sync', '--fonte','antt', '--arquivo',str(fixture),
                        '--sem-publicar'], env=ambiente, check=True, capture_output=True, timeout=15)
        if com_metrologia:
            fixture_inmetro = base / 'inmetro.json'
            fixture_inmetro.write_text(json.dumps([{'SiglaUf':'PR', 'Estado':'Paraná',
                'Municipio':'CASCAVEL', 'LocalVerificacao':'BR-277, KM 580+500M',
                'NumeroSerie':'E2E118690160', 'TipoMedidor':'Fixo',
                'DataUltimaVerificacao':'25/06/2026', 'DataValidade':'24/06/2027',
                'UltimoResultado':'Aprovado', 'Faixas':[{'NumeroFaixa':'1',
                    'NumeroSerie':'E2E118690160', 'VelocidadeNominal':'40'}], 'Historico':[]}]))
            if '--correspondencia-cadastral' in sys.argv:
                fixture_inmetro.write_text(json.dumps([dados_reais['inmetro']]))
            for args in (
                ['sync','--fonte','inmetro','--arquivo',str(fixture_inmetro),'--sem-publicar'],
                ['ferramenta','inicializar_banco'],
                ['ferramenta','carregar_verificacao_metrologica'],
            ):
                subprocess.run([sys.executable,str(API),*args],env=ambiente,
                               check=True,capture_output=True,timeout=15)

        if '--com-documentacao' in sys.argv:
            documento = base / 'natal.html'
            documento.write_bytes((ROOT/'tests/fixtures/natal_rn/pagina_fixture.html').read_bytes())
            subprocess.run([sys.executable,str(API),'sync','--fonte','natal_rn',
                            '--arquivo',str(documento)],
                           env=ambiente,check=True,capture_output=True,timeout=15)

        if '--com-gestao' in sys.argv:
            subprocess.run([sys.executable,str(API),'ferramenta','radar_admin',
                            'criar-admin','gestao-e2e'],env=dict(ambiente,
                            RADAR_ADMIN_SENHA=os.environ['RADAR_TEST_ADMIN_SENHA']),
                           check=True,capture_output=True,timeout=15)

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,directory=str(ROOT / 'web'),**kwargs)

            def log_message(self,*args):
                pass

            def api(self):
                url=urlsplit(self.path)
                body=self.rfile.read(int(self.headers.get('Content-Length','0')))
                env=dict(ambiente, REQUEST_METHOD=self.command, QUERY_STRING=url.query,
                         SCRIPT_NAME=PREFIXO+'/api.pse', CONTENT_LENGTH=str(len(body)),
                         CONTENT_TYPE=self.headers.get('Content-Type',''), REMOTE_ADDR='127.0.0.1')
                env.update({'HTTP_'+k.upper().replace('-','_'):v for k,v in self.headers.items()})
                try:
                    r=subprocess.run([sys.executable,str(API)],env=env,input=body,
                                     capture_output=True,check=True,timeout=10)
                    head,payload=r.stdout.split(b'\r\n\r\n',1)
                    linhas=head.decode().split('\r\n')
                    status=int(linhas[0].split()[1])
                    self.send_response(status)
                    for linha in linhas[1:]:
                        k,v=linha.split(':',1)
                        self.send_header(k,v.strip())
                    self.end_headers()
                    self.wfile.write(payload)
                except (subprocess.SubprocessError, ValueError) as erro:
                    print('Erro no CGI de teste: '+str(erro),file=sys.stderr,flush=True)
                    self.send_error(502)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                url=urlsplit(self.path)
                if url.path == PREFIXO+'/api.pse':
                    return self.api()
                if not url.path.startswith(PREFIXO+'/'):
                    return self.send_error(404)
                nome=url.path[len(PREFIXO)+1:]
                if nome == '':
                    self.path=PREFIXO+'/index.html'+('?' + url.query if url.query else '')
                    nome='index.html'
                if not nome.startswith('resources/') and nome not in {p.name for p in (ROOT/'web').glob('*.html')}:
                    return self.send_error(404)
                self.path=self.path[len(PREFIXO):]
                return super().do_GET()

            def do_POST(self):
                if urlsplit(self.path).path != PREFIXO+'/api.pse':
                    return self.send_error(404)
                return self.api()

            do_PATCH = do_POST
            do_PUT = do_POST

        parar = threading.Event()
        def consumir_fila():
            while not parar.wait(0.2):
                try:
                    subprocess.run([sys.executable,str(API),'fila','processar'],env=ambiente,
                                   capture_output=True,check=True,timeout=10)
                except subprocess.SubprocessError as erro:
                    print('Erro no processador de teste: '+str(erro),file=sys.stderr,flush=True)
        worker = threading.Thread(target=consumir_fila,daemon=True)
        if '--sem-fila' not in sys.argv:
            worker.start()

        def interromper(*_):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM,interromper)
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as servidor:
            print(json.dumps({'url':'http://127.0.0.1:%d%s/' % (servidor.server_port,PREFIXO)}),flush=True)
            try:
                servidor.serve_forever(poll_interval=0.05)
            except KeyboardInterrupt:
                pass
            finally:
                parar.set()
                if worker.is_alive():
                    worker.join(timeout=12)


if __name__=='__main__':
    main()
