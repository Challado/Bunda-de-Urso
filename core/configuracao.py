"""Leitura e gravacao do radar.conf usadas exclusivamente pela entrada API.

Nao recebe nome de arquivo do cliente, nao revela tokens, nao move dados.
Gravacao exige revisao atual, trava entre processos e substituicao atomica.
"""
import datetime
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import stat
import tempfile
import urllib.parse

from . import caminhos, parametros_abuso
from .governanca import GovernancaError
from .contexto_api import operacao_local

CAMINHOS = {("instalacao", "home"), ("dados", "dir"), ("sqlite", "banco"),
            ("web", "raiz"), ("logs", "dir"), ("sincronizacao", "clone"),
            ("api", "token_arquivo"), ("api", "chaves_leitura_arquivo"), ("geografia", "malha")}
CAMINHOS.add(("assistente", "chave_arquivo"))
CAMINHOS.add(("traseiro", "tokens_arquivo"))
CAMINHOS.update({("postgres", "pgpass"), ("postgres", "certificado_ca")})
NUMEROS = {**{("governanca", k): (1, 1000000000)
              for k in caminhos.SECOES["governanca"]},
           ("api", "max_body"): (1024, 67108864),
           ("api", "limite_consulta"): (1, 200),
           ("api", "timeout_consulta"): (1, 60),
           **{("abuso", k): v[1:] for k, v in parametros_abuso.NUMEROS.items()},
           ("coleta", "max_bytes"): (1024, 1073741824),
           ("coleta", "timeout"): (1, 300),
           ("coleta", "tentativas"): (1, 10),
           ("coleta", "verificar_ssl"): (0, 1),
           ("maparadar", "habilitado"): (0, 1),
           ("coleta", "espera_atualizacao"): (1, 3600),
           ("postgres", "connect_timeout"): (1, 3600),
           ("governanca", "gov_iteracoes"): (200000, 2000000)}
NUMEROS.update({("interface", "mapa_min_percentual"): (10, 90),
                ("interface", "mapa_min_altura_px"): (120, 600)})
NUMEROS.update({('traseiro',k):limites for k,limites in {
    'habilitado':(0,1),'intervalo_segundos':(1,2592000),'inatividade_numero':(1,36500),
    'lote':(1,1000),'max_bytes':(65536,8388608),'max_pendentes':(1,1000000),
    'max_instancias':(1,1000),'pares_por_tick':(1,100),'fontes_por_tick':(1,100),'timeout':(1,120),
    'sondagem_segundos':(60,31536000),
    'parada_programada':(0,1),'parar_em_segundos':(0,315360000),'retornar_em_segundos':(0,315360000),
}.items()})
NUMEROS.update({("assistente", k): limites for k, limites in {
    "habilitado": (0, 1), "timeout": (1, 60), "max_entrada": (1000, 60000),
    "max_saida_tokens": (128, 4096), "max_chamadas": (1, 100),
    **{k: (0, 1) for k in ("documentos", "correspondencias", "auditoria", "diagnostico", "explicacoes", "municipios")},
}.items()})
NUMEROS.update({("cadastro", k): limites for k, limites in {
    "max_itens": (1, 1000), "max_bytes": (1024, 1048576), "max_pendentes": (1, 100000),
    "lote": (1, 1000), "tentativas": (1, 20), "retencao_dias": (1, 365),
}.items()})
EDITAVEIS_WEB = set(NUMEROS) | {("api", "proxies_confiaveis"),
                              ("consultas", "regras"),
                              ("assistente", "provedor"), ("assistente", "url"), ("assistente", "modelo")}
EDITAVEIS_WEB.update({('traseiro',k) for k in ('nome','api_url','acesso','pares','inatividade_tipo')})


def _erro(status, codigo, mensagem):
    raise GovernancaError(status, codigo, mensagem)


def link_aponta_configuracao(link, arquivo):
    try:
        return link.is_symlink() and link.resolve(strict=True) == arquivo.resolve(strict=True)
    except (OSError, RuntimeError):
        return False


def _arquivo(web=False):
    arq = Path(caminhos.conf_path()).absolute()
    if arq.is_symlink() or not arq.is_file():
        _erro(503, "configuracao_indisponivel",
              "Instale um radar.conf regular antes de configurar pelo painel.")
    if arq.stat().st_size > 65536:
        _erro(503, "configuracao_invalida", "radar.conf excede 64 KiB.")
    if web:
        link = Path(caminhos.web_raiz()) / "radar.conf"
        if link.absolute() != arq.absolute() and not link_aponta_configuracao(link, arq):
            _erro(503, "configuracao_indisponivel", "Execute o instalador para preparar o link radar.conf do painel.")
        # A escrita atomica substitui o destino em /etc, preservando o link.
        arq = link.resolve(strict=True)
    return arq


def _revisao(conteudo):
    return hashlib.sha256(conteudo).hexdigest()


def _permissao_auxiliar(fd, grupo):
    # O shell de root pode usar umask 077. Lock, backup e auditoria precisam
    # continuar gravaveis pelo CGI depois de uma edicao local.
    if os.geteuid() == 0 or os.fstat(fd).st_uid == os.geteuid():
        os.fchown(fd, -1, grupo)
        os.fchmod(fd, 0o660)


def consultar(web=False):
    arq = _arquivo(web)
    conteudo = arq.read_bytes()
    valores, _ = caminhos._ler_conf()
    efetivos = {(i["secao"], i["chave"]): i["valor"] for i in caminhos.resumo()}
    efetivos[("api", "token_arquivo")] = caminhos.token_arquivo()
    itens = []
    motor = caminhos.motor_banco()
    for secao, chaves in caminhos.SECOES.items():
        if secao == "sincronizacao":
            continue  # configuracao legada de operacao externa ao aplicativo
        if secao in ("sqlite", "postgres") and secao != motor:
            continue
        for chave in chaves:
            par = secao, chave
            if par == ("api", "bearer_leitura"):
                continue  # Credencial literal, inclusive na consulta administrativa local.
            valor, origem = caminhos.valor(secao, chave)
            itens.append({"secao": secao, "chave": chave,
                          "valor": valores.get(par, ""),
                          "efetivo": efetivos.get(par, valor), "origem": origem,
                          "ambiente": caminhos._ENV.get(par),
                          "editavel": not web or par in EDITAVEIS_WEB,
                          "tipo": "consultas" if par == ("consultas", "regras")
                                  else "numero" if par in NUMEROS else "texto"})
    from coletor.agenda import AGENDA_PADRAO

    return {"sucesso": True, "arquivo": str(arq),
            "revisao": _revisao(conteudo), "itens": itens,
            "fontes_coleta": [
                *({"chave": k, "nome": v["rotulo"]} for k, v in sorted(AGENDA_PADRAO.items())),
                {"chave": "traseiro", "nome": "Traseiro de Urso — fontes compartilhadas"},
            ],
            "gravavel": os.access(arq, os.R_OK | os.W_OK) and os.access(arq.parent, os.W_OK | os.X_OK),
            "problemas": caminhos.problemas()}


def _validar(valores):
    if any(secao=='traseiro' for secao,chave in valores) or ('api','max_body') in valores:
        from . import traseiro
        efetivos={k:valores.get(('traseiro',k),caminhos.valor('traseiro',k)[0]) for k in caminhos.SECOES['traseiro']}
        if efetivos['acesso'] not in ('livre','tokens') or efetivos['inatividade_tipo'] not in ('dias','tentativas'):
            _erro(422,'traseiro_configuracao_invalida','Use acesso=livre|tokens e inatividade_tipo=dias|tentativas.')
        if efetivos['habilitado']=='1' and int(valores.get(('api','max_body')) or caminhos.valor('api','max_body')[0])<65536:
            _erro(422,'traseiro_corpo_pequeno','A rede exige api.max_body de pelo menos 65536 bytes.')
        try:
            parada=int(efetivos['parada_programada']); inicio=int(efetivos['parar_em_segundos']); fim=int(efetivos['retornar_em_segundos'])
            if (not parada and (inicio or fim)) or (parada and fim and fim<=inicio):
                raise ValueError()
        except (ValueError,TypeError):
            _erro(422,'traseiro_pausa_invalida','Parada cancelada exige prazos zerados; retorno deve ser posterior a parada ou zero para nao retornar.')
        for u in filter(None,[efetivos['api_url']]+[s.strip() for s in efetivos['pares'].split(',')]):
            traseiro.url_publica(u,api=True)
    if any(s == "abuso" for s, _ in valores):
        from .orcamento import parametros
        try:
            parametros(valores)
        except (TypeError, ValueError) as exc:
            _erro(422, "orcamento_invalido", str(exc))
    for par, texto in valores.items():
        if par in (("abuso", "bloqueios"), ("abuso", "liberacoes")):
            from .politica_acesso import ler_bloqueios, ler_liberacoes
            try:
                (ler_bloqueios if par[1] == "bloqueios" else ler_liberacoes)(texto)
            except ValueError as exc:
                _erro(422, "regras_abuso_invalidas", str(exc))
            continue
        if par == ("consultas", "regras"):
            from coletor.politica_http import ler_regras

            try:
                if not isinstance(texto, str) or len(texto.encode("utf-8")) > 48000 or "\r" in texto or "\n" in texto:
                    raise ValueError("Informe regras de consulta em uma linha, com até 48 KB.")
                ler_regras(texto)
            except ValueError as exc:
                _erro(422, "consultas_invalidas", str(exc))
            continue
        if not isinstance(texto, str) or len(texto) > 2048 or any(
                ord(c) < 32 or ord(c) == 127 for c in texto):
            _erro(422, "valor_invalido", "Use texto de uma linha, ate 2048 caracteres.")
        if texto != texto.strip() or '"' in texto or "'" in texto:
            _erro(422, "valor_invalido", "Nao use aspas ou espacos nas extremidades.")
        if par == ("sqlite", "banco") and texto and not caminhos._LEGADO.get() and (Path(texto).name != texto or "\\" in texto or texto in (".", "..")):
            _erro(422, "caminho_invalido", "sqlite.banco aceita somente o nome do arquivo dentro de dados.dir.")
        if texto and par in NUMEROS:
            minimo, maximo = NUMEROS[par]
            if not texto.isdecimal() or not minimo <= int(texto) <= maximo:
                _erro(422, "numero_invalido", "%s.%s: use %d..%d." % (*par, minimo, maximo))
        if par == ("assistente", "provedor") and texto not in ("", "ollama", "openai_compativel"):
            _erro(422, "provedor_invalido", "Use ollama ou openai_compativel.")
        if par == ("postgres", "sslmode") and texto and texto not in caminhos.POSTGRES_SSLMODES:
            _erro(422, "sslmode_invalido", "Use " + ", ".join(caminhos.POSTGRES_SSLMODES) + ".")
        if texto and par == ("api", "proxies_confiaveis"):
            try:
                for rede in texto.split(","):
                    ipaddress.ip_network(rede.strip(), strict=False)
            except ValueError:
                _erro(422, "proxy_invalido", "Informe IPs ou redes CIDR separados por virgula.")
        if texto and par in (("web", "url"), ("web", "origem"), ("sincronizacao", "remoto"), ("assistente", "url")):
            url = urllib.parse.urlsplit(texto)
            if url.username or url.password or url.query or url.fragment:
                _erro(422, "url_invalida", "URLs de configuracao nao podem conter credenciais ou parametros.")
            if par == ("web", "url"):
                if not texto.startswith("/") or texto.startswith("//"):
                    _erro(422, "url_invalida", "O prefixo web deve comecar com uma barra.")
            elif url.scheme not in ("https", "ssh", "http") or not url.netloc:
                _erro(422, "url_invalida", "Informe uma URL https, ssh ou http valida.")
            if par == ("web", "origem") and (url.scheme not in ("http", "https") or url.path not in ("", "/")):
                _erro(422, "url_invalida", "A origem web deve conter somente http(s)://host[:porta].")
            if par == ("assistente", "url") and url.scheme not in ("http", "https"):
                _erro(422, "url_invalida", "O assistente exige uma URL HTTP(S).")
    if any(par in valores for par in (("assistente", "provedor"), ("assistente", "url"))):
        provedor = valores.get(("assistente", "provedor")) or caminhos.valor("assistente", "provedor")[0]
        endereco = valores.get(("assistente", "url")) or caminhos.valor("assistente", "url")[0]
        url = urllib.parse.urlsplit(endereco)
        if provedor == "openai_compativel" and url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
            _erro(422, "url_invalida", "A API externa exige HTTPS; HTTP e aceito somente para testes em localhost.")


def _editar(texto, alteracoes):
    """Uma secao por nome, ultima chave prevalece, comentarios preservados."""
    texto = texto.replace("# Precedencia: variavel de ambiente > este arquivo > padrao do checkout.",
                          "# RADAR_CONF seleciona este arquivo; os parametros sao lidos somente daqui.")
    secoes, inicio, secao = {}, [], None
    for _, linha in caminhos.linhas_conf(texto.split("\n")):
        limpo = linha.strip()
        if limpo.startswith("[") and limpo.endswith("]"):
            secao = limpo[1:-1].strip().lower()
            secoes.setdefault(secao, {"comentarios": [], "valores": {}})
        elif secao is None:
            inicio.append(linha)
        elif limpo and not limpo.startswith(("#", ";")) and "=" in limpo:
            chave, valor = limpo.split("=", 1)
            chave = chave.strip().lower()
            if (secao, chave) not in (("instalacao", "usuario"), ("instalacao", "grupo")):
                secoes[secao]["valores"][chave] = valor.strip()
        elif limpo:
            secoes[secao]["comentarios"].append(linha)
    for (secao, chave), valor in alteracoes.items():
        if (secao, chave) in (("instalacao", "usuario"), ("instalacao", "grupo")):
            continue
        secoes.setdefault(secao, {"comentarios": [], "valores": {}})["valores"][chave] = valor
    regras = secoes.get("abuso", {}).get("valores", {})
    for nome in ("bloqueios", "liberacoes"):
        if nome in regras and "/radares/download" in regras[nome]:
            from .politica_acesso import _lista
            regras[nome] = json.dumps([item for item in _lista(regras[nome])
                                       if item.get("rota") != "/api/v1/radares/download"], ensure_ascii=False)
    for sec, nome in parametros_abuso.ANTIGOS:
        secoes.get(sec, {}).get("valores", {}).pop(nome, None)
    dados = secoes.get("dados", {}).get("valores", {})
    legado = dados.pop("banco", None)
    if legado is not None and (dados.get("motor") or "sqlite").lower() == "sqlite":
        secoes.setdefault("sqlite", {"comentarios": [], "valores": {}})["valores"].setdefault("banco", legado)
    while inicio and not inicio[-1].strip():
        inicio.pop()
    linhas = inicio
    for secao, itens in secoes.items():
        if linhas:
            linhas.append("")
        linhas.extend(("[" + secao + "]", *itens["comentarios"]))
        for chave, valor in itens["valores"].items():
            valor = str(valor)
            if (secao, chave) in caminhos.LISTAS_MULTILINHA:
                primeira, *resto = valor.split("\n")
                valor = "\n".join([primeira, *(
                    "    " + linha if linha and not linha[0].isspace() else linha
                    for linha in resto)])
            linhas.append((chave + " = " + valor).rstrip())
    return "\n".join(linhas).rstrip() + "\n"


def _validar_destinos(alteracoes):
    # Valida a configuracao proposta antes de tocar no arquivo ou nos dados.
    dados = alteracoes.get(("dados", "dir")) or caminhos.data_dir()
    dados = Path(caminhos._absoluto(dados, caminhos.conf_path())).resolve()
    motor = alteracoes.get(("dados", "motor"), caminhos.motor_banco()) or "sqlite"
    if motor not in ("sqlite", "postgres"):
        _erro(422, "motor_invalido", "Use dados.motor=sqlite ou postgres.")
    operacionais = {("logs", "dir"): "logs",
                    ("api", "token_arquivo"): "api_token", ("assistente", "chave_arquivo"): "assistente_chave",
                    ("api", "chaves_leitura_arquivo"): "chaves_leitura.sha256",
                    ("geografia", "malha"): "", ("sincronizacao", "clone"): ""}
    operacionais[('traseiro','tokens_arquivo')]='traseiro_tokens.json'
    if motor == "postgres":
        operacionais.update({("postgres", "pgpass"): "postgres.pgpass",
                              ("postgres", "certificado_ca"): ""})
    else:
        operacionais[("sqlite", "banco")] = caminhos.PADROES[("sqlite", "banco")]
    # Conferir tambem valores que nao foram editados: mudar dados.dir nao pode
    # deixar um token/log/malha absoluto apontando para a antiga raiz.
    for par, padrao in operacionais.items():
        texto = alteracoes.get(par, caminhos.valor(*par, padrao)[0]) or padrao
        if not texto:
            continue
        try:
            token = caminhos._LEGADO.set(False)
            try:
                destino = Path(caminhos.dentro_dados(texto, ".".join(par), base=dados))
            finally:
                caminhos._LEGADO.reset(token)
        except ValueError as exc:
            _erro(422, "destino_fora_dados", str(exc))
        if (par == ("sqlite", "banco") and alteracoes.keys() & {par, ("dados", "dir"), ("dados", "motor")}
                and not destino.is_file()):
            _erro(422, "destino_ausente", "O banco deve existir dentro de dados.dir; a configuracao nao move arquivos.")
    especiais = {("instalacao", "home"): caminhos.home, ("web", "raiz"): caminhos.web_raiz}
    for par, valor in alteracoes.items():
        if par not in CAMINHOS:
            continue
        if par == ("dados", "dir"):
            destino = dados
        elif par in especiais:
            if not valor:
                _erro(422, "destino_invalido", "O destino do codigo/site nao pode ser apagado.")
            destino = Path(caminhos._absoluto(valor, caminhos.conf_path()))
        else:
            if not valor:
                continue
            if par == ("sqlite", "banco") and (Path(valor).name != valor or "\\" in valor or valor in (".", "..")):
                _erro(422, "caminho_invalido", "sqlite.banco deve conter apenas o nome do arquivo.")
            try:
                # A API de configuracao sempre aplica as regras estritas, mesmo
                # quando chamada por uma ferramenta local de manutencao.
                token = caminhos._LEGADO.set(False)
                try:
                    destino = Path(caminhos.dentro_dados(valor, ".".join(par), base=dados))
                finally:
                    caminhos._LEGADO.reset(token)
            except ValueError as exc:
                _erro(422, "destino_fora_dados", str(exc))
        if par != ("sqlite", "banco") and not destino.exists():
            _erro(422, "destino_ausente", ".".join(par) + ": prepare o destino antes de salvar.")
        if par == ("instalacao", "home") and not (destino / "core/entrada_api.py").is_file():
            _erro(422, "destino_invalido", "O codigo deve conter core/entrada_api.py.")
        if par == ("web", "raiz") and not (destino / "api.pse").is_file():
            _erro(422, "destino_invalido", "O site deve conter api.pse.")


def salvar(dados, autor="local", web=False, *, auditar=True):
    if not isinstance(dados, dict) or set(dados) != {"revisao", "alteracoes"}:
        _erro(422, "configuracao_invalida", "Informe revisao e alteracoes.")
    if not isinstance(dados["revisao"], str) or not isinstance(dados["alteracoes"], dict):
        _erro(422, "configuracao_invalida", "Revisao ou alteracoes invalidas.")
    alteracoes = {}
    for nome, valor in dados["alteracoes"].items():
        if not isinstance(nome, str) or "." not in nome:
            _erro(422, "chave_invalida", "Informe secao.chave.")
        secao, chave = nome.split(".", 1)
        if secao == "sincronizacao":
            _erro(422, "configuracao_externa", "O envio privado pertence ao servidor, fora das configuracoes do aplicativo.")
        if chave not in caminhos.SECOES.get(secao, ()):
            _erro(422, "chave_invalida", "Chave de configuracao desconhecida.")
        if (secao, chave) == ("api", "bearer_leitura"):
            _erro(403, "configuracao_local", "Edite a chave de leitura diretamente no radar.conf.")
        if web and (secao, chave) not in EDITAVEIS_WEB:
            _erro(403, "configuracao_local", "Caminhos, destinos e credenciais so podem ser alterados pela API local do servidor.")
        alteracoes[(secao, chave)] = valor
    _validar(alteracoes)
    arq = _arquivo(web)
    try:
        # Lock persistente: jamais remover, pois isso criaria travas independentes.
        auxiliares = Path(caminhos.dentro_dados("configuracao", "configuracao"))
        auxiliares.mkdir(parents=True, exist_ok=True)
        fd = os.open(auxiliares / "radar.conf.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o660)
        with os.fdopen(fd, "a") as trava:
            _permissao_auxiliar(trava.fileno(), arq.stat().st_gid)
            fcntl.flock(trava, fcntl.LOCK_EX)
            anterior = arq.read_bytes()
            if _revisao(anterior) != dados["revisao"]:
                _erro(409, "configuracao_alterada", "Outro administrador alterou o arquivo. Recarregue antes de salvar.")
            caminhos.recarregar()
            if caminhos.problemas():
                _erro(422, "configuracao_invalida", "Corrija os avisos do radar.conf antes de salvar pelo painel.")
            for par in alteracoes:
                if caminhos.valor(*par)[1].startswith("ambiente"):
                    _erro(409, "configuracao_sobreposta", "Remova a variavel de ambiente que sobrepoe %s.%s." % par)
            _validar_destinos(alteracoes)
            novo = _editar(anterior.decode("utf-8"), alteracoes).encode("utf-8")
            if len(novo) > 65536:
                _erro(422, "configuracao_invalida", "radar.conf excede 64 KiB.")
            if novo == anterior:
                return consultar(web)
            info = arq.stat()
            fd, temporario = tempfile.mkstemp(prefix=".radar-", dir=arq.parent)
            try:
                with os.fdopen(fd, "wb") as saida:
                    os.fchmod(saida.fileno(), stat.S_IMODE(info.st_mode))
                    os.fchown(saida.fileno(), -1, info.st_gid)
                    saida.write(novo)
                    saida.flush()
                    os.fsync(saida.fileno())
                backup = auxiliares / "radar.conf.anterior"
                if backup.is_symlink():
                    _erro(422, "configuracao_invalida", "Backup nao pode ser link simbolico.")
                # Backup e metadados da alteracao nao ficam no webroot.
                fd_b = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o660)
                with os.fdopen(fd_b, "wb") as b:
                    _permissao_auxiliar(b.fileno(), info.st_gid)
                    b.write(anterior)
                    b.flush()
                    os.fsync(b.fileno())
                if auditar:
                    auditoria = {"quando": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                 "autor": autor, "revisao_anterior": dados["revisao"],
                                 "revisao_nova": _revisao(novo), "chaves": sorted(dados["alteracoes"])}
                    fd_a = os.open(auxiliares / "radar.conf.auditoria.jsonl", os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o660)
                    with os.fdopen(fd_a, "a", encoding="utf-8") as registro:
                        _permissao_auxiliar(registro.fileno(), info.st_gid)
                        registro.write(json.dumps(auditoria, ensure_ascii=False) + "\n")
                        registro.flush()
                        os.fsync(registro.fileno())
                os.replace(temporario, arq)
                pasta = os.open(arq.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(pasta)
                finally:
                    os.close(pasta)
            finally:
                if os.path.exists(temporario):
                    os.unlink(temporario)
    except PermissionError:
        _erro(503, "configuracao_sem_permissao", "Execute o instalador para habilitar a gravacao da configuracao pelo painel.")
    caminhos.recarregar()
    resultado = consultar(web)
    resultado["mensagem"] = "Configuracao salva. Vale nas proximas chamadas da API e do cron; caminhos nao movem arquivos."
    return resultado


def verificar_gravacao_web():
    arq = _arquivo(web=True)
    if not os.access(arq, os.R_OK | os.W_OK):
        _erro(503, "configuracao_sem_permissao", "O usuario do CGI precisa ler e gravar radar.conf.")
    try:
        with tempfile.NamedTemporaryFile(prefix=".radar-teste-", dir=arq.parent) as teste:
            teste.write(b"verificacao de gravacao\n")
            teste.flush()
            os.fsync(teste.fileno())
    except PermissionError:
        _erro(503, "configuracao_sem_permissao", "O usuario do CGI precisa criar arquivos na pasta da configuracao.")
    return {"sucesso": True, "arquivo": str(arq), "gravavel": True}


@operacao_local
def main(argv):
    import argparse
    import sys
    parser = argparse.ArgumentParser(description="Configuracao pela entrada unica api.pse")
    parser.add_argument("acao", choices=("mostrar", "salvar", "salvar-web", "verificar-web", "verificar", "instalar", "exemplo"), nargs="?", default="mostrar")
    parser.add_argument("--conf", help="arquivo de configuracao local")
    args = parser.parse_args(argv)
    if args.conf:
        os.environ["RADAR_CONF"] = args.conf
        caminhos.recarregar()
    try:
        if args.acao == "instalar":
            from deploy.conf_radar import instalar
            return instalar()
        if args.acao == "exemplo":
            print((Path(caminhos.ROOT) / "deploy" / "radar.conf.exemplo").read_text())
            return 0
        if args.acao == "verificar":
            from deploy.conf_radar import verificar
            return verificar()
        if args.acao == "verificar-web":
            print(json.dumps(verificar_gravacao_web(), ensure_ascii=False))
            return 0
        res = (salvar(json.load(sys.stdin), web=args.acao == "salvar-web",
                      autor="painel" if args.acao == "salvar-web" else "local")
               if args.acao in ("salvar", "salvar-web") else consultar())
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except GovernancaError as exc:
        if args.acao == "salvar-web":
            print(json.dumps({"status": exc.status, "codigo": exc.codigo, "mensagem": exc.mensagem}))
        else:
            print(exc.mensagem, file=sys.stderr)
        return 1
