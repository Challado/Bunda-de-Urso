"""TRASEIRO DE URSO: diario imutavel, cadastro mesh e decisoes locais.

Somente a entrada API chama esta camada. Nenhuma requisicao HTTP recebida
inicia downloads. Documentos de rede sao evidencias; entidades e vinculos
vivem em tabelas normalizadas com chaves e restricoes.
"""
import datetime
import fcntl
from functools import wraps
import hashlib
import hmac
import json
import math
from pathlib import Path
import uuid
from urllib.parse import urlsplit, urlunsplit, parse_qsl
from . import caminhos, governanca as gov, db as dbmod, intercambio

PROTOCOLO = intercambio.PROTOCOLO
TIPO_RADAR='radar.v1'
TIPO_FONTE='fonte-coleta.v1'
TIPOS=(TIPO_RADAR,TIPO_FONTE)
CAMPOS = frozenset(('latitude','longitude','uf','municipio','municipio_ibge','via','km',
 'tipo_pista','tipo_radar','sentido','velocidade_geral','velocidade_leves','velocidade_pesados',
 'numero_serie','fabricante','modelo','situacao','precisao_metros','observacoes'))

def gravacao(funcao):
    @wraps(funcao)
    def chamar(*args,**kwargs):
        pasta=Path(caminhos.dentro_dados('traseiro','traseiro')); pasta.mkdir(parents=True,exist_ok=True)
        with (pasta/'gravacao.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            return funcao(*args,**kwargs)
    return chamar

def erro(status, codigo, mensagem):
    raise gov.GovernancaError(status, 'traseiro_'+codigo, mensagem)

def agora():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')

def numero(chave):
    return caminhos.inteiro('traseiro', chave)

def habilitado():
    return numero('habilitado') == 1

def json_doc(doc):
    return json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

def id_uuid(texto):
    try:
        return str(uuid.UUID(str(texto)))
    except (ValueError,TypeError,AttributeError):
        erro(422,'uuid_invalido','Identidade de instancia/evento deve ser UUID.')

def url_publica(texto, *, api=False):
    from coletor.http import url_checada, ErroFonte
    if not isinstance(texto,str) or len(texto)>2048 or any(ord(c)<=32 for c in texto):
        erro(422,'url_invalida','Informe URL HTTPS publica.')
    try:
        url_checada(texto)
        p=urlsplit(texto)
        if p.fragment:
            raise ValueError()
        if any(any(palavra in k.lower() for palavra in ('token','secret','password','senha','signature','api_key')) for k,v in parse_qsl(p.query)):
            raise ValueError()
        return urlunsplit(('https',p.netloc.lower(),p.path or '/',p.query,''))
    except (ErroFonte,ValueError):
        erro(422,'url_invalida','Use URL HTTPS publica sem credenciais ou parametros secretos.')

def api_local():
    explicita=caminhos.valor('traseiro','api_url')[0]
    if explicita:
        return url_publica(explicita,api=True)
    prefixo=caminhos.web_url().strip('/')
    return url_publica(caminhos.valor('web','origem')[0].rstrip('/')+('/'+prefixo if prefixo else '')+'/api.pse?rota=%2Fapi%2Fv1%2Fintercambio%2Ftrocar',api=True)

def identidade(conn):
    if not dbmod.publicacao(conn):
        gov.garantir_esquema(conn)
    row=conn.execute('SELECT uuid,aviso_hash,aviso_em FROM TRASEIRO_LOCAL WHERE singleton=1').fetchone()
    if row is None:
        conn.execute('INSERT OR IGNORE INTO TRASEIRO_LOCAL(singleton,uuid,criado_em) VALUES(1,?,?)',(str(uuid.uuid4()),agora()))
        conn.execute('INSERT OR IGNORE INTO TRASEIRO_PONTO_PENDENTE(ponto_id) SELECT id FROM PONTO_FISCALIZACAO')
        conn.commit()
        row=conn.execute('SELECT uuid,aviso_hash,aviso_em FROM TRASEIRO_LOCAL WHERE singleton=1').fetchone()
    return _identidade_local(conn, row)


def _identidade_local(conn, row):
    return {'uuid':row['uuid'],'nome':caminhos.valor('traseiro','nome')[0],'api_url':api_local(),'protocolo':dict(PROTOCOLO),'aplicacao':'Radar Brasil / TRASEIRO DE URSO',
            'capacidades':{'tipos_evento':list(TIPOS)},'configuracao':informacoes(conn, row)}

def validar_informacoes(doc):
    try:
        return intercambio.validar_configuracao(doc)
    except intercambio.ErroIntercambio as exc:
        erro(422,'informacoes_invalidas',str(exc))

def informacoes(conn, row=None):
    cfg={k:numero(k) for k in ('intervalo_segundos','lote','max_bytes')}
    cfg['max_bytes']=min(cfg['max_bytes'],caminhos.inteiro('api','max_body'))
    parada={k:numero(k) for k in ('parada_programada','parar_em_segundos','retornar_em_segundos')}
    if parada['parada_programada'] not in (0,1) or min(parada['parar_em_segundos'],parada['retornar_em_segundos'])<0 or (not parada['parada_programada'] and (parada['parar_em_segundos'] or parada['retornar_em_segundos'])) or (parada['parada_programada'] and parada['retornar_em_segundos'] and parada['retornar_em_segundos']<=parada['parar_em_segundos']):
        erro(503,'configuracao_invalida','Programacao de parada invalida no radar.conf; ao cancelar, zere os prazos.')
    assinatura=hashlib.sha256(json_doc(parada).encode()).hexdigest()
    if row is None:
        row=conn.execute('SELECT aviso_hash,aviso_em FROM TRASEIRO_LOCAL WHERE singleton=1').fetchone()
    if row['aviso_hash']!=assinatura:
        instante=datetime.datetime.now(datetime.timezone.utc).isoformat()
        conn.execute('UPDATE TRASEIRO_LOCAL SET aviso_hash=?,aviso_em=? WHERE singleton=1',(assinatura,instante)); conn.commit()
    else:
        instante=row['aviso_em']
    decorrido=(datetime.datetime.now(datetime.timezone.utc)-datetime.datetime.fromisoformat(instante)).total_seconds()
    ativa=parada['parada_programada']==1 and (not parada['retornar_em_segundos'] or decorrido<parada['retornar_em_segundos'])
    cfg.update(parada_programada=ativa,
        parar_em_segundos=max(0,math.ceil(parada['parar_em_segundos']-decorrido)) if ativa else 0,
        retornar_em_segundos=max(0,math.ceil(parada['retornar_em_segundos']-decorrido)) if ativa and parada['retornar_em_segundos'] else 0,
        anuncio_id=hashlib.sha256((assinatura+instante).encode()).hexdigest() if ativa else None)
    return validar_informacoes(cfg)

def pausada(info,instante=None):
    if 'parada_programada' in info:
        return bool(info['parada_programada'] and info['parar_em_segundos']==0)
    instante=instante or agora()
    return bool(info.get('pausa_inicio') and info['pausa_inicio']<=instante and (not info.get('pausa_fim') or instante<info['pausa_fim']))

def cabecalho(local):
    return intercambio.codificar_info(local)

def ler_cabecalho(environ):
    try:
        return intercambio.decodificar_info(environ.get('HTTP_X_INTERCHANGE_INFO',''))
    except intercambio.ErroIntercambio as exc:
        erro(422,'informacoes_invalidas',str(exc))

def arquivo_tokens():
    return Path(caminhos.caminho('traseiro','tokens_arquivo'))

def tokens():
    try:
        arq=arquivo_tokens()
        if arq.stat().st_size>65536:
            raise ValueError()
        doc=json.loads(arq.read_text(encoding='utf-8'))
        if not isinstance(doc,dict) or not isinstance(doc.get('entrada',[]),list) or not isinstance(doc.get('saida',{}),dict):
            raise ValueError()
        if any(not isinstance(v,str) or len(v)<24 for v in doc.get('entrada',[])):
            raise ValueError()
        if any(not isinstance(v,str) or len(v)<24 for v in doc.get('saida',{}).values()):
            raise ValueError()
        if doc.get('token_rede') is not None and (not isinstance(doc['token_rede'],str) or len(doc['token_rede'])<24):
            raise ValueError()
        return doc
    except (OSError,ValueError,TypeError):
        erro(503,'tokens_indisponiveis','Prepare o arquivo JSON de tokens da rede dentro de dados.dir.')

def autenticar(environ):
    esquema, _, valor = (environ.get("HTTP_AUTHORIZATION") or "").partition(" ")
    if esquema.lower() != "bearer" or not valor or len(valor) > 2048:
        erro(401, "token_invalido", "Token da rede ausente ou invalido.")
    try:
        arquivo = tokens()
    except gov.GovernancaError:
        erro(401, "token_invalido", "Token da rede ausente ou invalido.")
    aceitos = arquivo.get("entrada", []) + ([arquivo["token_rede"]] if arquivo.get("token_rede") else [])
    if not any(hmac.compare_digest(valor.encode(), token.encode()) for token in aceitos):
        erro(401, "token_invalido", "Token da rede ausente ou invalido.")
    if not habilitado():
        erro(503, "desativado", "TRASEIRO DE URSO desativado nesta instancia.")


def _capacidades(conn,ident,doc,antigos):
    novos=set(doc['capacidades']['tipos_evento'])
    if novos!=antigos:
        conn.execute('DELETE FROM INTERCAMBIO_TIPO_INSTANCIA WHERE instancia_uuid=?',(ident,))
        conn.executemany('INSERT INTO INTERCAMBIO_TIPO_INSTANCIA(instancia_uuid,tipo) VALUES(?,?)',[(ident,t) for t in sorted(novos)])
        if novos-antigos:
            conn.execute('UPDATE TRASEIRO_INSTANCIA SET cursor_saida=0 WHERE uuid=?',(ident,))
    return dict(conn.execute("UPDATE TRASEIRO_INSTANCIA SET aplicacao=? WHERE uuid=? RETURNING *",
                             (doc["aplicacao"], ident)).fetchone())

def tipos_par(conn,ident):
    return {r[0] for r in conn.execute('SELECT tipo FROM INTERCAMBIO_TIPO_INSTANCIA WHERE instancia_uuid=?',(ident,))}

def registrar_instancia(conn,doc):
    try:
        intercambio.validar_identidade(doc)
    except intercambio.ErroIntercambio as exc:
        erro(422,'protocolo_invalido',str(exc))
    info=validar_informacoes(doc.get('configuracao'))
    instante=datetime.datetime.now(datetime.timezone.utc)
    inicio=(instante+datetime.timedelta(seconds=info['parar_em_segundos'])).isoformat(timespec='seconds') if info['parada_programada'] else None
    fim=(instante+datetime.timedelta(seconds=info['retornar_em_segundos'])).isoformat(timespec='seconds') if info['parada_programada'] and info['retornar_em_segundos'] else None
    ident=id_uuid(doc.get('uuid')); local=identidade(conn)
    endereco=url_publica(doc.get('api_url'),api=True); nome=doc.get('nome')
    if not isinstance(nome,str) or not 1<=len(nome.strip())<=120:
        erro(422,'nome_invalido','Nome da instancia deve ter 1 a 120 caracteres.')
    if ident==local['uuid'] or endereco==local['api_url']:
        erro(409,'instancia_local','Nao cadastre a propria instancia como par.')
    linhas = conn.execute("""
        SELECT i.uuid,i.api_url,i.estado,t.tipo,c.total FROM (SELECT COUNT(*) AS total FROM TRASEIRO_INSTANCIA) c
        LEFT JOIN TRASEIRO_INSTANCIA i ON i.uuid=? OR i.api_url=?
        LEFT JOIN INTERCAMBIO_TIPO_INSTANCIA t ON t.instancia_uuid=i.uuid
    """, (ident, endereco)).fetchall()
    row = linhas[0]
    if row["uuid"] is not None:
        if row['uuid']!=ident or row['api_url']!=endereco:
            erro(409,'identidade_conflitante','URL e UUID pertencem a outra identidade; revise o cadastro local.')
        if row['estado']=='bloqueado':
            erro(403,'instancia_bloqueada','Instancia bloqueada pelo administrador local.')
        conn.execute("UPDATE TRASEIRO_INSTANCIA SET nome=?,intervalo_segundos=?,lote=?,max_bytes=?,parada_anunciada=?,anuncio_id=?,pausa_inicio=?,pausa_fim=?,estado=CASE WHEN estado='pausado' AND ?=0 THEN 'ativo' ELSE estado END WHERE uuid=?",
            (nome.strip(),info['intervalo_segundos'],info['lote'],info['max_bytes'],int(info['parada_programada']),info['anuncio_id'],inicio,fim,int(info['parada_programada']),ident))
        atual = _capacidades(conn, ident, doc, {r["tipo"] for r in linhas if r["tipo"]})
        conn.commit()
        return atual
    if row["total"] >= numero('max_instancias'):
        erro(429,'limite_instancias','Limite de instancias da rede atingido.')
    conn.execute('INSERT INTO TRASEIRO_INSTANCIA(uuid,api_url,nome,criado_em) VALUES(?,?,?,?)',(ident,endereco,nome.strip(),agora()))
    conn.execute('UPDATE TRASEIRO_INSTANCIA SET intervalo_segundos=?,lote=?,max_bytes=?,parada_anunciada=?,anuncio_id=?,pausa_inicio=?,pausa_fim=? WHERE uuid=?',
        (info['intervalo_segundos'],info['lote'],info['max_bytes'],int(info['parada_programada']),info['anuncio_id'],inicio,fim,ident))
    atual = _capacidades(conn, ident, doc, set())
    conn.commit()
    return atual


def _incluir_instancias(q):
    q.definir("pares", """SELECT * FROM TRASEIRO_INSTANCIA
        WHERE estado IN ('ativo','pausado') ORDER BY uuid LIMIT ?""", [numero("max_instancias")])
    turno = int(datetime.datetime.now(datetime.timezone.utc).timestamp()) // max(1, numero("intervalo_segundos"))
    q.incluir("pares", """
        SELECT * FROM (SELECT p.*,ROW_NUMBER() OVER (ORDER BY uuid) AS ordem,COUNT(*) OVER () AS n
                       FROM pares p) lista
        ORDER BY CASE WHEN ordem > (? % n) THEN 0 ELSE 1 END,ordem
    """, "uuid nome api_url aplicacao intervalo_segundos lote max_bytes parada_anunciada pausa_inicio pausa_fim anuncio_id",
        [turno])
    q.incluir("capacidades", """SELECT instancia_uuid,tipo FROM INTERCAMBIO_TIPO_INSTANCIA
              WHERE instancia_uuid IN (SELECT uuid FROM pares) ORDER BY instancia_uuid,tipo""", "instancia_uuid tipo")


def instancias_publicas(conn, max_bytes=None):
    from .leitura_sql import Leitura
    q = Leitura(conn)
    _incluir_instancias(q)
    return _instancias(q.executar(), max_bytes)


def _instancias(linhas, max_bytes):
    from .leitura_sql import agrupar
    tipos = agrupar(linhas["capacidades"], "instancia_uuid")
    saida = []
    tamanho = 0
    rows = linhas["pares"]
    for row in rows:
        saida.append({k:row[k] for k in ('uuid','nome','api_url','aplicacao')})
        agora_=datetime.datetime.now(datetime.timezone.utc)
        segundos=lambda t:max(0,math.ceil((datetime.datetime.fromisoformat(t)-agora_).total_seconds())) if t else 0
        fim=segundos(row['pausa_fim'])
        ativa=bool(row['parada_anunciada'] and (not row['pausa_fim'] or fim>0))
        saida[-1].update(protocolo=PROTOCOLO,capacidades={'tipos_evento':[r['tipo'] for r in tipos[row['uuid']]]},configuracao={
            **{k:row[k] for k in ('intervalo_segundos','lote','max_bytes')},
            'parada_programada':ativa,'parar_em_segundos':segundos(row['pausa_inicio']) if ativa else 0,
            'retornar_em_segundos':fim if ativa else 0,'anuncio_id':row['anuncio_id'] if ativa else None})
        n=len(json_doc(saida[-1]).encode())+1
        if max_bytes and tamanho+n>max_bytes:
            saida.pop();break
        tamanho+=n
    return saida

def validar_radar(doc):
    if not isinstance(doc,dict) or set(doc)-CAMPOS:
        erro(422,'radar_invalido','Radar deve conter somente campos publicos do protocolo.')
    for v in doc.values():
        if isinstance(v,(dict,list,bool)) or (isinstance(v,str) and len(v)>2000):
            erro(422,'radar_invalido','Campos devem ser escalares de ate 2000 caracteres.')
    try:
        json_doc(doc); falha=gov.validar_minimo(doc)
    except (ValueError,TypeError,OverflowError):
        falha=('radar','Campos numericos invalidos.')
    if falha:
        erro(422,'radar_invalido',str(falha[1]))
    return doc

def validar_fonte(doc):
    permitidas={'nome','url','formato','campos','caminho_itens','delimitador','intervalo_segundos'}
    if not isinstance(doc,dict) or set(doc)-permitidas:
        erro(422,'fonte_invalida','Receita invalida: nao recebe codigo, comandos nem credenciais.')
    if not isinstance(doc.get('nome'),str) or not 1<=len(doc['nome'])<=160:
        erro(422,'fonte_invalida','Informe o nome da fonte (ate 160 caracteres).')
    url_publica(doc.get('url'))
    if doc.get('formato') not in ('json','csv'):
        erro(422,'fonte_invalida','Receitas ensinadas aceitam JSON ou CSV.')
    campos=doc.get('campos')
    if not isinstance(campos,dict) or not campos or set(campos)-(CAMPOS|{'identificador'}):
        erro(422,'fonte_invalida','Mapeamento de colunas invalido.')
    if any(not isinstance(v,str) or not 1<=len(v)<=100 for v in campos.values()):
        erro(422,'fonte_invalida','Use nomes de colunas, sem expressoes executaveis.')
    if not isinstance(doc.get('caminho_itens',''),str) or len(doc.get('caminho_itens',''))>200:
        erro(422,'fonte_invalida','caminho_itens deve conter chaves separadas por ponto.')
    if doc.get('delimitador',',') not in (',',';','\t','|'):
        erro(422,'fonte_invalida','Delimitador CSV invalido.')
    n=doc.get('intervalo_segundos',86400)
    if type(n) is not int or not 300<=n<=31536000:
        erro(422,'fonte_invalida','Intervalo da fonte: 300 a 31536000 segundos.')
    return doc

def validar_evento(doc):
    if not isinstance(doc,dict) or set(doc)!={'uuid','origem','tipo','chave','revisao','acao','documento'}:
        erro(422,'evento_invalido','Envelope de evento invalido.')
    doc=dict(doc); doc['uuid']=id_uuid(doc['uuid']); doc['origem']=id_uuid(doc['origem'])
    if doc['tipo'] not in TIPOS or doc['acao'] not in ('publicar','retirar'):
        erro(422,'evento_invalido','Tipo ou acao invalido.')
    if not isinstance(doc['chave'],str) or not 1<=len(doc['chave'])<=160 or any(ord(c)<32 for c in doc['chave']):
        erro(422,'evento_invalido','Chave invalida.')
    if type(doc['revisao']) is not int or not 1<=doc['revisao']<=2147483647:
        erro(422,'evento_invalido','Revisao deve ser inteiro positivo.')
    if doc['acao']=='retirar':
        if doc['documento']!={}:
            erro(422,'evento_invalido','Retirada nao recebe dados.')
    else:
        (validar_radar if doc['tipo']==TIPO_RADAR else validar_fonte)(doc['documento'])
    if len(json_doc(doc).encode())>32768:
        erro(413,'evento_grande','Evento excede 32 KiB.')
    return doc

def _envelope(row):
    return {k:json.loads(row[k]) if k=='documento' else row[k] for k in ('uuid','origem','tipo','chave','revisao','acao','documento')}

def _chave(doc):
    return doc["origem"], doc["tipo"], doc["chave"]


def _estado_eventos(conn, docs):
    """Pegue eventos conhecidos, revisões catalogadas e fila no mesmo snapshot."""
    from .leitura_sql import Leitura
    q = Leitura(conn)
    campos = ("uuid", "origem", "tipo", "chave", "revisao")
    entrada = [{k: doc.get(k) for k in campos} for doc in docs]
    sql = ("SELECT * FROM json_to_recordset(CAST(? AS json)) AS t(uuid text,origem text,tipo text,chave text,revisao bigint)"
           if q.postgres else "SELECT " + ",".join(f"json_extract(value,'$.{k}') AS {k}"
                for k in campos) + " FROM json_each(?)")
    q.definir("entrada", sql, [json_doc(entrada)])
    # Só carregue o documento se for a revisão pedida, a última para
    # publicação local ou a que ainda está em um dos dois catálogos.
    q.definir("anteriores", """
        SELECT e.seq FROM entrada i JOIN TRASEIRO_EVENTO e ON e.uuid=i.uuid
        UNION SELECT e.seq FROM entrada i JOIN TRASEIRO_EVENTO e
                ON e.origem=i.origem AND e.tipo=i.tipo AND e.chave=i.chave
                LEFT JOIN TRASEIRO_CADASTRO c ON c.evento_id=e.seq
                LEFT JOIN TRASEIRO_FONTE f ON f.evento_id=e.seq
                WHERE c.id IS NOT NULL OR f.id IS NOT NULL OR e.revisao=i.revisao
                   OR (i.revisao IS NULL AND e.revisao=(
                       SELECT MAX(u.revisao) FROM TRASEIRO_EVENTO u
                       WHERE u.origem=i.origem AND u.tipo=i.tipo AND u.chave=i.chave))
    """)
    q.incluir("eventos", """
        SELECT e.*,COALESCE(c.id,f.id) AS catalogo,c.estado FROM anteriores a
        JOIN TRASEIRO_EVENTO e ON e.seq=a.seq
        LEFT JOIN TRASEIRO_CADASTRO c ON c.evento_id=e.seq
        LEFT JOIN TRASEIRO_FONTE f ON f.evento_id=e.seq ORDER BY e.revisao
    """, "seq uuid origem tipo chave revisao acao documento catalogo estado")
    q.incluir("fila", "SELECT COUNT(*) AS n FROM TRASEIRO_CADASTRO WHERE estado='pendente'", "n")
    linhas = q.executar()
    catalogo = {_chave(r): r for r in linhas["eventos"] if r["catalogo"] is not None}
    return linhas["eventos"], catalogo, linhas["fila"][0]["n"]


def _catalogar(conn, seq, doc, catalogo):
    radar = doc["tipo"] == TIPO_RADAR
    tabela = "TRASEIRO_CADASTRO" if radar else "TRASEIRO_FONTE"
    chave = _chave(doc)
    antigo = catalogo.get(chave)
    if antigo and antigo["revisao"] >= doc["revisao"]:
        return 0
    if antigo is None:
        ident = dbmod.inserir_id(conn, f"INSERT INTO {tabela}(evento_id) VALUES(?)", (seq,))
    else:
        ident = antigo["catalogo"]
        campo = "estado='pendente'" if radar else "ativo=0"
        conn.execute(f"UPDATE {tabela} SET evento_id=?, {campo} WHERE id=?", (seq, ident))
    catalogo[chave] = {"catalogo": ident, "revisao": doc["revisao"], "estado": "pendente" if radar else None}
    return int(radar and (not antigo or antigo["estado"] != "pendente"))


@gravacao
def receber(conn,eventos,via):
    if not isinstance(eventos,list) or len(eventos)>numero('lote'):
        erro(422,'lote_invalido','Envie uma lista com ate traseiro.lote eventos.')
    docs=[validar_evento(e) for e in eventos]; local=identidade(conn)['uuid']; novos=0
    conn.execute('SAVEPOINT traseiro_receber')
    try:
        eventos_atuais, catalogo, pendentes = _estado_eventos(conn, docs)
        uuids = {r["uuid"]: _envelope(r) for r in eventos_atuais}
        revisoes = {(_chave(r), r["revisao"]): uuids[r["uuid"]] for r in eventos_atuais}
        for doc in docs:
            chave = (_chave(doc), doc["revisao"])
            existente = uuids.get(doc["uuid"]) or revisoes.get(chave)
            if existente is not None:
                if existente != doc:
                    erro(409,'evento_conflitante','Evento/revisao imutavel com conteudo divergente.')
                continue
            if doc['origem']==local:
                erro(409,'origem_local','Um par nao cria revisoes em nome desta instancia.')
            if doc['tipo']==TIPO_RADAR and pendentes>=numero('max_pendentes'):
                erro(429,'fila_cheia','Fila mesh cheia; o remetente deve tentar depois.')
            texto=json_doc(doc['documento'])
            seq=dbmod.insert(conn,'TRASEIRO_EVENTO',{**{k:doc[k] for k in ('uuid','origem','tipo','chave','revisao','acao')},'documento':texto,'recebido_via':via,'recebido_em':agora()})
            pendentes += _catalogar(conn, seq, doc, catalogo)
            uuids[doc["uuid"]] = revisoes[chave] = doc
            novos += 1
        conn.execute('RELEASE traseiro_receber'); conn.commit()
    except Exception:
        conn.execute('ROLLBACK TO traseiro_receber'); conn.execute('RELEASE traseiro_receber')
        raise
    return {'recebidos':len(docs),'novos':novos,'repetidos':len(docs)-novos}

@gravacao
def publicar(conn,tipo,chave,documento,acao='publicar',catalogar=True, *, _origem=None):
    tipo={'radar':TIPO_RADAR,'fonte':TIPO_FONTE}.get(tipo,tipo)
    if _origem is not None and not catalogar:
        doc=validar_evento({'uuid':str(uuid.uuid4()),'origem':_origem,'tipo':tipo,'chave':chave,
                           'revisao':1,'acao':acao,'documento':documento})
        texto=json_doc(documento)
        # O evento só existe se mudar a publicação. A revisão é decidida na escrita.
        conn.execute("""
            INSERT INTO TRASEIRO_EVENTO(uuid,origem,tipo,chave,revisao,acao,documento,recebido_em)
            SELECT ?,?,?,?,COALESCE(e.revisao,0)+1,?,?,? FROM (SELECT 1) base
            LEFT JOIN (SELECT revisao,acao,documento FROM TRASEIRO_EVENTO
                       WHERE origem=? AND tipo=? AND chave=? ORDER BY revisao DESC LIMIT 1) e ON 1=1
            WHERE e.revisao IS NULL OR e.acao<>? OR e.documento<>?
        """,(doc["uuid"],_origem,tipo,chave,acao,texto,agora(),_origem,tipo,chave,acao,texto))
        conn.commit()
        return
    local=identidade(conn)['uuid']
    eventos, catalogo, pendentes = _estado_eventos(conn, [
        {"uuid": "", "origem": local, "tipo": tipo, "chave": chave}])
    anterior = eventos[-1] if eventos else None
    if anterior and anterior['acao']==acao and json.loads(anterior['documento'])==documento:
        return anterior['seq']
    if catalogar and tipo == TIPO_RADAR and (local, tipo, chave) not in catalogo and pendentes >= numero('max_pendentes'):
        erro(429,'fila_cheia','Fila mesh cheia; coleta ensinada sera retomada depois.')
    doc=validar_evento({'uuid':str(uuid.uuid4()),'origem':local,'tipo':tipo,'chave':chave,'revisao':anterior['revisao']+1 if anterior else 1,'acao':acao,'documento':documento})
    texto=json_doc(documento)
    seq=dbmod.insert(conn,'TRASEIRO_EVENTO',{**{k:doc[k] for k in ('uuid','origem','tipo','chave','revisao','acao')},'documento':texto,'recebido_em':agora()})
    if catalogar:
        _catalogar(conn, seq, doc, catalogo)
    conn.commit()
    return seq

def pagina(conn,depois=0,limite=None,max_bytes=None,tipos=None, *, par=None, orcamento_catalogo=None):
    if type(depois) is not int or depois<0 or (limite is not None and (type(limite) is not int or limite<0)):
        erro(422,'cursor_invalido','Cursor e limite devem ser inteiros não negativos.')
    teto = numero('lote') if limite is None else min(numero('lote'), limite)
    from .leitura_sql import Leitura
    q = Leitura(conn)
    q.definir("lote_eventos", "SELECT * FROM TRASEIRO_EVENTO WHERE seq>? ORDER BY seq"
              + (" LIMIT ?" if teto else ""), [depois, teto] if teto else [depois])
    if par is not None:
        q.definir("tipos", "SELECT tipo AS id FROM INTERCAMBIO_TIPO_INSTANCIA WHERE instancia_uuid=?", [par])
    elif tipos is not None:
        q.definir("tipos", *dbmod.entrada_ids(conn, tipos or [""]))
    filtro = "WHERE tipo IN (SELECT id FROM tipos)" if par is not None or tipos is not None else ""
    q.incluir("eventos", f"SELECT * FROM lote_eventos {filtro} ORDER BY seq",
              "seq uuid origem tipo chave revisao acao documento")
    # Um tipo não negociado também consome uma posição no cursor original.
    q.incluir("controle", """SELECT MAX(seq) AS fim,(SELECT MAX(seq) FROM TRASEIRO_EVENTO) AS ultimo
                              FROM lote_eventos""", "fim ultimo")
    if orcamento_catalogo is not None:
        _incluir_instancias(q)
    linhas = q.executar()
    controle = linhas["controle"][0]
    cursor = controle["fim"] or depois
    eventos, tamanho = [], 0
    for row in linhas["eventos"]:
        evento = _envelope(row)
        n = len(json_doc(evento).encode()) + 1
        if tamanho + n > min(max_bytes or numero("max_bytes"), numero("max_bytes")) - 8192:
            if not eventos:
                erro(413,'limite_remoto_pequeno','Um evento nao cabe no limite de bytes negociado.')
            cursor = anterior
            break
        eventos.append(evento)
        tamanho += n
        anterior = row["seq"]
    resultado = {"eventos": eventos, "cursor": cursor, "mais": cursor < (controle["ultimo"] or 0)}
    if orcamento_catalogo is not None:
        resultado["instancias"] = _instancias(linhas, orcamento_catalogo)
    return resultado


def exportar_pontos(conn):
    from . import consultas
    from .leitura_sql import Leitura
    q = Leitura(conn)
    consultas._identidades(q, True)
    q.definir("fila", """SELECT f.ponto_id,f.revisao,p.removido_em,p.verificacao_status,
        EXISTS(SELECT 1 FROM TRASEIRO_CADASTRO c WHERE c.ponto_id=f.ponto_id) AS externo
        FROM TRASEIRO_PONTO_PENDENTE f LEFT JOIN PONTO_FISCALIZACAO p ON p.id=f.ponto_id
        ORDER BY f.ponto_id LIMIT ?""", [numero("lote")])
    q.incluir("local", "SELECT uuid FROM TRASEIRO_LOCAL WHERE singleton=1", "uuid")
    q.incluir("fila", "SELECT * FROM fila ORDER BY ponto_id",
              "ponto_id revisao removido_em verificacao_status externo")
    filtros = ["p.id IN (SELECT ponto_id FROM fila WHERE NOT externo)", *consultas._visibilidade(True)]
    consultas._resolver_pontos(q, filtros, [], True, auditar=True)
    q.definir("pagina", "SELECT DISTINCT id,NULL AS distancia FROM resolvidos WHERE id IS NOT NULL")
    q.incluir("resolvidos", "SELECT original,id FROM resolvidos", "original id")
    consultas._incluir_pontos(q, True, False)
    linhas = q.executar()
    if not linhas["local"]:
        identidade(conn)
        return exportar_pontos(conn)
    local = linhas["local"][0]["uuid"]
    visao = consultas._Identidades(linhas)
    pontos = {r["id"]:r for r in consultas._formatar_pontos(
        linhas, visao, consultas._formatar_instrumentos(linhas, visao))}
    mapa = {r["original"]:pontos.get("P-" + str(r["id"])) for r in linhas["resolvidos"]}
    enviados=0
    for row in linhas["fila"]:
        pid, revisao = row["ponto_id"], row["revisao"]
        p = mapa.get(pid)
        if not row["externo"] and (row["removido_em"] or row["verificacao_status"]=="desabilitado"):
            publicar(conn,'radar','P-'+str(pid),{},'retirar',catalogar=False, _origem=local)
        elif p:
            loc=p.get('localizacao') or {}
            doc={k:loc[k] for k in ('latitude','longitude','uf','municipio','km','tipo_pista') if loc.get(k) is not None}
            doc['municipio_ibge']=loc.get('codigo_ibge'); doc['via']=(loc.get('via') or {}).get('codigo')
            if p.get('faixas'):
                doc['sentido']=p['faixas'][0].get('sentido')
            for k in ('leves','pesados'):
                doc['velocidade_'+k]=p.get('velocidade_'+k+'_kmh')
            for l in p.get('limites_velocidade') or []:
                if l.get('categoria_veiculo')=='geral':
                    doc['velocidade_geral']=l.get('velocidade_kmh')
            doc={k:v for k,v in doc.items() if v is not None}
            if gov.validar_minimo(doc) is None:
                publicar(conn,'radar','P-'+str(pid),doc,catalogar=False, _origem=local)
                enviados+=1
        # Coleta e rede rodam separadas: uma mudanca durante o envio fica na fila.
        conn.execute('DELETE FROM TRASEIRO_PONTO_PENDENTE WHERE ponto_id=? AND revisao=?',(pid,revisao))
    conn.commit()
    return enviados

def listar(conn,tipo,depois=0,limite=100):
    tabela='TRASEIRO_CADASTRO' if tipo=='cadastros' else 'TRASEIRO_FONTE'
    teto = dbmod.limite_sql(conn, min(200, limite) if limite >= 0 else 1)
    rows = conn.execute(
        'SELECT c.*,e.origem,e.chave,e.documento,e.acao,e.revisao,e.recebido_em,'
        'i.nome AS instancia_nome,i.api_url AS instancia_url FROM ' + tabela +
        ' c LEFT JOIN TRASEIRO_EVENTO e ON e.seq=c.evento_id '
        'LEFT JOIN TRASEIRO_INSTANCIA i ON i.uuid=e.origem '
        'WHERE c.id>? ORDER BY c.id LIMIT ?', (depois, teto)).fetchall()
    return [{**dict(r),'documento':json.loads(r['documento'])} for r in rows]

@gravacao
def decidir(conn,cadastro_id,acao,ctx,motivo,evento_id):
    gov.exigir(ctx,'moderador')
    gov.garantir_esquema(conn)
    with dbmod.operacao_atomica(conn):
        return _decidir(conn,cadastro_id,acao,ctx,motivo,evento_id)


def _decidir(conn,cadastro_id,acao,ctx,motivo,evento_id):
    if acao not in ('aprovar','rejeitar') or not isinstance(motivo,str) or not 5<=len(motivo.strip())<=2000:
        erro(422,'decisao_invalida','Aprove/rejeite informando como conferiu a posicao (motivo com 5 a 2000 caracteres).')
    row=conn.execute('SELECT c.*,e.origem,e.chave,e.documento,e.acao FROM TRASEIRO_CADASTRO c LEFT JOIN TRASEIRO_EVENTO e ON e.seq=c.evento_id WHERE c.id=?' + (' FOR UPDATE OF c' if dbmod.e_postgres(conn) else ''), (cadastro_id,)).fetchone()
    if row is None:
        erro(404,'cadastro_ausente','Cadastro mesh nao encontrado.')
    if evento_id!=row['evento_id']:
        erro(409,'revisao_alterada','Chegou outra revisao; recarregue antes de validar.')
    if row['estado']!='pendente':
        erro(409,'ja_decidido','Esta revisao ja recebeu uma decisao local.')
    pid=row['ponto_id']
    if acao=='aprovar':
        if row['acao']=='retirar':
            if pid:
                gov.remover_radar(conn,pid,ctx,motivo)
            estado='retirado'
        else:
            doc=json.loads(row['documento']); validar_radar(doc)
            lat,lon=gov._coord_item(doc)
            if lat is None or lon is None:
                erro(422,'posicao_ausente','Para aprovar a posicao, a revisao deve informar latitude e longitude.')
            if lat is not None and gov.bloqueio_que_contem(conn,lat,lon):
                erro(409,'area_bloqueada','Posicao bloqueada pela moderacao local.')
            if pid:
                p=conn.execute('SELECT removido_em,verificacao_status FROM PONTO_FISCALIZACAO WHERE id=?',(pid,)).fetchone()
                if p['removido_em'] or p['verificacao_status']=='desabilitado':
                    erro(409,'ponto_removido','A rede nao reativa radar removido ou desabilitado localmente.')
            from coletor.fontes.traseiro import ColetorTraseiro
            coletor=ColetorTraseiro(conn=conn)
            resumo=coletor.ingerir_registros([dict(doc,identificador=row['origem']+':'+row['chave'])],publicar=False)
            detalhe=next(iter(resumo.get('detalhes') or []),None)
            if detalhe is None:
                detalhe=conn.execute('SELECT vp.ponto_id FROM VINCULO_REGISTRO_PONTO vp LEFT JOIN REGISTRO_FONTE r ON r.id=vp.registro_id WHERE r.artefato_id=? AND vp.decisao_id IS NULL LIMIT 1',(resumo['artefato_id'],)).fetchone()
            if detalhe is None or detalhe['ponto_id'] is None:
                erro(422,'normalizacao_falhou','Normalizador nao aceitou a posicao; nenhuma aprovacao registrada.')
            pid=detalhe['ponto_id']
            conn.execute("UPDATE PONTO_FISCALIZACAO SET procedencia='oficial',verificacao_status='verificado' WHERE id=?",(pid,))
            gov.registrar_alteracao(conn,pid,ctx,'verificado',motivo='TRASEIRO DE URSO: '+motivo,campos={'origem_mesh':row['origem'],'evento_id':evento_id})
            coletor.publicar_snapshot([(resumo['recurso_id'],resumo['artefato_id'])],resumo='Validacao local TRASEIRO DE URSO')
            estado='aprovado'
    else:
        estado='rejeitado'
    conn.execute("UPDATE TRASEIRO_CADASTRO SET estado=?,ponto_id=?,validado_evento_id=CASE WHEN ?='aprovar' THEN evento_id ELSE validado_evento_id END WHERE id=?",(estado,pid,acao,cadastro_id))
    conn.execute('INSERT INTO TRASEIRO_DECISAO(evento_id,acao,quem,motivo,quando) VALUES(?,?,?,?,?)',(evento_id,acao,ctx.get('rotulo') or ctx.get('escopo') or 'operador',motivo.strip(),agora()))
    return {'id':cadastro_id,'estado':estado,'ponto_id':pid}

@gravacao
def ativar_fonte(conn,fonte_id,ativo,ctx,evento_id):
    gov.exigir(ctx,'admin')
    row=conn.execute('SELECT f.*,e.documento,e.acao FROM TRASEIRO_FONTE f LEFT JOIN TRASEIRO_EVENTO e ON e.seq=f.evento_id WHERE f.id=?',(fonte_id,)).fetchone()
    if row is None:
        erro(404,'fonte_ausente','Fonte ensinada nao encontrada.')
    if type(ativo) is not bool or row['evento_id']!=evento_id:
        erro(409,'revisao_alterada','Recarregue a receita antes de ativar/desativar.')
    if ativo:
        if row['acao']!='publicar':
            erro(409,'fonte_retirada','Receita retirada da rede.')
        validar_fonte(json.loads(row['documento']))
    conn.execute('UPDATE TRASEIRO_FONTE SET ativo=? WHERE id=?',(int(ativo),fonte_id))
    conn.execute('INSERT INTO TRASEIRO_DECISAO(evento_id,acao,quem,motivo,quando) VALUES(?,?,?,?,?)',(evento_id,'ativar_fonte' if ativo else 'desativar_fonte',ctx.get('rotulo') or 'admin','Decisao local; nao propagada.',agora()))
    conn.commit()

def status(conn):
    from .leitura_sql import Leitura
    q = Leitura(conn)
    q.incluir("local", "SELECT uuid,aviso_hash,aviso_em FROM TRASEIRO_LOCAL WHERE singleton=1",
              "uuid aviso_hash aviso_em")
    q.incluir("pares","SELECT * FROM TRASEIRO_INSTANCIA ORDER BY nome",
              "uuid api_url nome aplicacao estado criado_em ultimo_contato ultima_tentativa falhas "
              "cursor_entrada cursor_saida ultimo_erro intervalo_segundos lote max_bytes parada_anunciada "
              "anuncio_id pausa_inicio pausa_fim ultima_consulta_recebida")
    q.incluir("totais", """SELECT (SELECT COUNT(*) FROM TRASEIRO_CADASTRO WHERE estado='pendente') AS pendentes,
        (SELECT COUNT(*) FROM TRASEIRO_EVENTO) AS eventos, (SELECT COUNT(*) FROM TRASEIRO_FONTE) AS fontes,
        (SELECT COUNT(*) FROM TRASEIRO_PONTO_PENDENTE) AS outbox""", "pendentes eventos fontes outbox")
    linhas = q.executar()
    local = _identidade_local(conn, linhas["local"][0]) if linhas["local"] else identidade(conn)
    return {'identidade':local,'habilitado':habilitado(),'acesso':caminhos.valor('traseiro','acesso')[0],
        'inatividade_tipo':caminhos.valor('traseiro','inatividade_tipo')[0],
        'inatividade_numero':numero('inatividade_numero'),
        'instancias':linhas["pares"], **linhas["totais"][0]}
