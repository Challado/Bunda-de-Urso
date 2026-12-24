# -*- coding: utf-8 -*-
"""Infraestrutura comum aos conectores.

Implementa o fluxo da spec 7/13/17.5:
  descobrir fonte -> baixar/ler bruto -> validar hash -> persistir
  IMUTAVELMENTE (por sha256) -> staging -> deduplicar -> publicar snapshot.

Nada aqui executa em tempo de requisicao da API.
"""
import datetime
import hashlib
import json
import os
import shutil
import sqlite3
import time
import traceback

from coletor import http
from core import config
from core import db as dbmod
from core import atualizacoes, caminhos
from core.contexto_api import _LOCAL


def agora_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S+00:00")


def _chave_identidade(d):
    """Chave de identidade externa de um dict normalizado, ou None.

    (tipo_identificador, valor_normalizado) — a MESMA chave que o upsert usa
    para resolver o ponto (fonte_id entra em separado). Registro sem
    identificador devolve None (nao ha identidade a comparar).
    """
    ident = d.get("identificador")
    if ident in (None, ""):
        return None
    return (str(d.get("tipo_identificador") or "id_orgao"),
            str(ident).strip().upper())


def sha256_bytes(dados):
    return hashlib.sha256(dados).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for bloco in iter(lambda: f.read(65536), b""):
            h.update(bloco)
    return h.hexdigest()


def _validar_origem_local(origem):
    """Valida cada arquivo sem converter listas de URLs em caminhos locais."""
    if isinstance(origem, (list, tuple)):
        return type(origem)(_validar_origem_local(item) for item in origem)
    if origem is None:
        return None  # O conector descobre os recursos publicados.
    referencia = os.fspath(origem)
    if referencia.startswith(("https://", "http://")):
        return origem
    return caminhos.dentro_dados(os.path.abspath(referencia), "arquivo de importacao", base=config.DATA_DIR)


class CacheImutavel(object):
    """Cache de arquivos brutos por sha256 (uma copia por conteudo)."""

    def __init__(self, base_dir=None):
        self.base = base_dir or config.RAW_DIR
        os.makedirs(self.base, exist_ok=True)

    def guardar(self, conteudo, ext):
        h = sha256_bytes(conteudo if isinstance(conteudo, bytes)
                         else conteudo.encode("utf-8"))
        ext = ext if ext.startswith(".") else ("." + ext if ext else "")
        ns = os.path.join(self.base, h[:2])
        os.makedirs(ns, exist_ok=True)
        destino = os.path.join(ns, h + ext)
        if not os.path.exists(destino):
            tmp = destino + ".tmp"
            with open(tmp, "wb") as f:
                f.write(conteudo if isinstance(conteudo, bytes)
                        else conteudo.encode("utf-8"))
            os.replace(tmp, destino)   # publicacao atomica do arquivo
        return destino, h


def publicar_atomico(origem, destino):
    """Publica um arquivo por rename atomico (mesmo filesystem)."""
    os.makedirs(os.path.dirname(os.path.abspath(destino)), exist_ok=True)
    os.replace(origem, destino)


class ColetorBase(object):
    """Classe-base parametrizada por FONTE/RECURSO (dicts canonicos)."""

    MODO_COLETA = "cadastro"
    DOCUMENTOS_PRE_VALIDADOS = False
    VERIFICAR_AO_CRIAR = False

    FONTE = None      # dict com nome, url_institucional, esfera, natureza, organizacao, tipo_organizacao
    RECURSO = None    # dict com nome, url_recurso, formato_origem, dicionario_url, periodicidade_segundos

    def __init__(self, conn=None, db_path=None):
        self._conn = conn
        self._db_path = db_path
        self.cache = CacheImutavel()

    # -- conexao -----------------------------------------------------------
    @property
    def conn(self):
        if self._conn is None:
            self._conn = dbmod.connect(self._db_path or config.DB_PATH)
        return self._conn

    # -- referencias -------------------------------------------------------
    def garantir_referencias(self):
        conn = self.conn
        org_id = dbmod.upsert_lookup(
            conn, "ORGANIZACAO", ["nome"],
            [self.FONTE["organizacao"]],
            extra={"tipo_organizacao_id": dbmod.domain_id(
                conn, "TIPO_ORGANIZACAO",
                self.FONTE.get("tipo_organizacao", "orgao_publico"))})
        natureza_id = dbmod.domain_id(conn, "NATUREZA_FONTE",
                                      self.FONTE.get("natureza", "oficial"))
        fonte_id = dbmod.upsert_lookup(
            conn, "FONTE", ["nome"], [self.FONTE["nome"]],
            extra={
                "organizacao_id": org_id,
                "natureza_id": natureza_id,
                "url_institucional": self.FONTE.get("url_institucional", ""),
                "esfera": self.FONTE.get("esfera", "desconhecida"),
                "licenca": self.FONTE.get("licenca"),
                "documentacao_url": self.FONTE.get("documentacao_url"),
                "situacao": self.FONTE.get("situacao", "ativa"),
                "periodicidade_declarada": self.FONTE.get("periodicidade_declarada"),
            })
        recurso_id = dbmod.upsert_lookup(
            conn, "RECURSO_FONTE", ["fonte_id", "nome"],
            [fonte_id, self.RECURSO["nome"]],
            extra={
                "url_recurso": self.RECURSO.get("url_recurso", ""),
                "formato_origem": self.RECURSO.get("formato_origem", "json"),
                "dicionario_url": self.RECURSO.get("dicionario_url"),
                "periodicidade_segundos": self.RECURSO.get("periodicidade_segundos"),
                "ativo": 1,
                "status_integracao": self.RECURSO.get("status_integracao", "ok"),
                "uf_publicacao_sigla": self.RECURSO.get("uf_publicacao_sigla"),
            })
        dbmod.confirmar(conn)
        return fonte_id, recurso_id

    # -- artefato / cache --------------------------------------------------
    def registrar_artefato(self, recurso_id, conteudo, ext, mime,
                           data_publicacao_origem=None):
        caminho, h = self.cache.guardar(conteudo, ext)
        row = dbmod.query_one(
            self.conn, "SELECT id FROM ARTEFATO_COLETA WHERE recurso_id=? AND hash_sha256=?",
            (recurso_id, h))
        if row is not None:
            return row["id"], h, caminho
        artefato_id = dbmod.inserir_artefato(self.conn, {
            "recurso_id": recurso_id,
            "hash_sha256": h,
            "caminho_cache": caminho,
            "bytes_arquivo": os.path.getsize(caminho),
            "tipo_mime": mime,
            "data_publicacao_origem": data_publicacao_origem,
            "baixado_em": agora_utc(),
            "validado_em": agora_utc(),
            "resultado_validacao": "ok",
        })
        dbmod.confirmar(self.conn)
        return artefato_id, h, caminho

    # -- execucao ----------------------------------------------------------
    def iniciar_execucao(self, recurso_id):
        exec_id = dbmod.insert(self.conn, "EXECUCAO_COLETA", {
            "recurso_id": recurso_id,
            "iniciada_em": agora_utc(),
            "status": "em_andamento",
            "tentativas": 1,
        })
        dbmod.confirmar(self.conn)
        self._diario_coleta = {"execucao_id": exec_id, "recurso_id": recurso_id,
                              "pid": os.getpid(),
                              "fonte": self.FONTE["nome"], "recurso": self.RECURSO["nome"],
                              "iniciado_em": agora_utc(), "estado": "em_andamento", "erros_validacao": []}
        self._diario_coleta["arquivo_relatorio"] = str(os.path.join(
            config.caminhos.data_dir(), "atualizacoes", "coleta-" + str(exec_id) + ".json"))
        self._inicio_coleta = time.monotonic()
        atualizacoes.registrar("coleta", self._diario_coleta, fonte=recurso_id, historico="coleta-" + str(exec_id))
        return exec_id

    def encerrar_execucao(self, exec_id, status, artefato_id=None,
                          **contadores):
        campos = {"terminada_em": agora_utc(), "status": status}
        for k in ("linhas_recebidas", "linhas_validas", "linhas_rejeitadas",
                  "registros_criados", "registros_alterados", "http_status",
                  "erro_codigo", "erro_detalhe"):
            if k in contadores:
                campos[k] = contadores[k]
        sets = ", ".join("%s=?" % k for k in campos)
        if artefato_id is not None:
            if not dbmod.scalar(self.conn, """
                SELECT 1 FROM EXECUCAO_COLETA e JOIN ARTEFATO_COLETA a ON a.recurso_id=e.recurso_id
                WHERE e.id=? AND a.id=?""", (exec_id, artefato_id)):
                raise ValueError("artefato pertence a outro recurso")
            self.conn.execute("INSERT INTO EXECUCAO_ARTEFATO (execucao_id, artefato_id) VALUES (?,?) "
                              "ON CONFLICT(execucao_id) DO UPDATE SET artefato_id=excluded.artefato_id",
                              (exec_id, artefato_id))
        self.conn.execute("UPDATE EXECUCAO_COLETA SET %s WHERE id=?" % sets,
                          list(campos.values()) + [exec_id])
        dbmod.confirmar(self.conn)
        diario = getattr(self, "_diario_coleta", {})
        atualizacoes.registrar("coleta", {
            **diario, "execucao_id": exec_id, "estado": status,
            "terminado_em": agora_utc(), "artefato_id": artefato_id,
            "duracao_s": round(time.monotonic() - getattr(self, "_inicio_coleta", time.monotonic()), 3),
            "contadores": contadores,
        }, fonte=diario.get("recurso_id", self.RECURSO["nome"]), historico="coleta-" + str(exec_id))

    def registrar_falha_de_origem(self, exc, detalhe=None):
        """Grava a tentativa em que a origem não pôde ser descoberta.

        Sem esta execução a agenda continuaria vendo a última leitura boa:
        a fonte ficaria vencida em todo tick, sem espera progressiva, e o
        painel mostraria a leitura antiga como se nada tivesse falhado.
        """
        config.ensure_dirs()
        dbmod.init_db(self.conn)
        _, recurso_id = self.garantir_referencias()
        exec_id = self.iniciar_execucao(recurso_id)
        self._diario_coleta.update(etapa="descoberta_da_origem")
        self.encerrar_execucao(
            exec_id, "erro", erro_codigo=type(exc).__name__,
            http_status=exc.http_status if isinstance(exc, http.ErroFonte) else None,
            erro_detalhe=str(exc)[:500], erro_completo=str(exc), traceback=detalhe)
        return exec_id

    # -- registro bruto ----------------------------------------------------
    def registrar_registro(self, artefato_id, ordem, identificador, payload, *, novo=False):
        texto = payload if isinstance(payload, str) else json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"))
        h = sha256_bytes(texto.encode("utf-8"))
        row = None if novo else dbmod.query_one(
            self.conn, "SELECT id FROM REGISTRO_FONTE WHERE artefato_id=? AND numero_ordem=?",
            (artefato_id, ordem))
        if row is not None:
            return row["id"]
        return dbmod.inserir_registro_fonte(self.conn, {
            "artefato_id": artefato_id,
            "numero_ordem": ordem,
            "identificador_na_fonte": identificador,
            "payload_original": texto,
            "hash_registro": h,
            "status_validacao": "ok",
        })

    def _assinatura(self, registros):
        """Assinatura estavel do CONTEUDO dos registros.

        Independe do hash do arquivo bruto: paginas dinamicas (Joomla, etc.)
        mudam token/contador a cada coleta sem mudar um unico radar.
        """
        hs = []
        for raw in registros:
            texto = raw if isinstance(raw, str) else json.dumps(
                raw, ensure_ascii=False, separators=(",", ":"))
            hs.append(sha256_bytes(texto.encode("utf-8")))
        return sha256_bytes("".join(sorted(hs)).encode("utf-8"))

    def _artefato_repetido(self, recurso_id, registros):
        """ID do último artefato quando os registros confirmam a mesma versão.

        Evita reingerir a mesma tabela quando so mudou token/contador da
        pagina (o hash do arquivo muda e duplicaria todos os registros).
        """
        if not registros:
            return None
        ##-- BUNDITA DE URSO #{9} -- Conteudo de uma tentativa rejeitada precisa poder ser reprocessado. ##
        documental = """AND NOT EXISTS (
            SELECT 1 FROM REGISTRO_FONTE x
            WHERE x.artefato_id=a.id AND x.status_validacao<>'documental'
        )""" if self.MODO_COLETA == "documental" else ""
        registros_anteriores = self.conn.execute(f"""
            WITH ultimo AS (
                SELECT id FROM ARTEFATO_COLETA WHERE recurso_id=? ORDER BY id DESC LIMIT 1
            )
            SELECT a.id, r.hash_registro FROM ultimo a
            JOIN REGISTRO_FONTE r ON r.artefato_id=a.id
            WHERE EXISTS (
                SELECT 1 FROM EXECUCAO_COLETA_DETALHE e
                WHERE e.artefato_id=a.id AND e.status IN ('ok','documentado')
                  AND (e.linhas_validas>0 OR e.registros_criados>0 OR e.registros_alterados>0)
            ) {documental}
            ORDER BY r.hash_registro
        """, (recurso_id,))
        primeiro = registros_anteriores.fetchone()
        if primeiro is None:
            return None
        assinatura = hashlib.sha256(primeiro["hash_registro"].encode("utf-8"))
        for row in registros_anteriores:
            assinatura.update(row["hash_registro"].encode("utf-8"))
        if assinatura.hexdigest() == self._assinatura(registros):
            return primeiro["id"]
        return None

    # -- snapshot ----------------------------------------------------------
    def publicar_snapshot(self, pares, resumo="ok", status="publicado"):
        """pares: lista de (recurso_id, artefato_id)."""
        versao = "rb-" + datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y%m%dT%H%M%S%fZ")
        pares = sorted(set(pares))
        validacao = ""
        parametros = [agora_utc(), status, resumo, versao]
        if pares:
            valores = ",".join("(?,?)" for _ in pares)
            validacao = f"""WHERE NOT EXISTS (
                WITH pares(recurso, artefato) AS (VALUES {valores})
                SELECT 1 FROM pares p LEFT JOIN ARTEFATO_COLETA a
                  ON a.id=p.artefato AND a.recurso_id=p.recurso WHERE a.id IS NULL
            )"""
            parametros.extend(valor for par in pares for valor in par)
        snap_id = dbmod.inserir_id(self.conn, f"""
            INSERT INTO SNAPSHOT_PUBLICADO
                (anterior_id, publicado_em, status, resumo_validacao, identificador_versao)
            SELECT (SELECT id FROM SNAPSHOT_PUBLICADO WHERE status='publicado'
                    ORDER BY publicado_em DESC, id DESC LIMIT 1), ?, ?, ?, ?
            {validacao}
        """, parametros)
        if snap_id is None:
            raise ValueError("artefato pertence a outro recurso")
        if pares:
            entrada, argumentos = dbmod.entrada_ids(self.conn, (aid for _, aid in pares))
            self.conn.execute(f"""
                INSERT INTO SNAPSHOT_RECURSO(snapshot_id, artefato_id)
                SELECT ?, id FROM ({entrada}) lote
            """, (snap_id, *argumentos))
        dbmod.confirmar_publicacao(self.conn, status == "publicado")
        return snap_id, versao

    # -- a implementar por fonte ------------------------------------------
    def validar_origem(self, origem):
        """Valida URLs/arquivos; conectores podem reconhecer seletores proprios."""
        return _validar_origem_local(origem)

    def carregar(self, origem):
        raise NotImplementedError

    def normalizar(self, idx, raw):
        raise NotImplementedError

    def identificador(self, raw):
        return None

    # -- orquestracao ------------------------------------------------------
    def contingencia(self, origem, publicar):
        """Recurso independente que pode manter a cobertura se a origem falhar."""
        return None

    ##-- BUNDITA DE URSO #{9} -- Rejeicoes perdiam a causa e falhas do programa eram publicadas como sucesso. ##
    def validar_coleta(self, conteudo, registros):
        """Validacao adicional de paginas por conectores especializados."""

    def _rejeitar(self, registro_id, exec_id, codigo, descricao):
        if hasattr(self, "_diario_coleta"):
            self._diario_coleta["erros_validacao"].append({
                "registro_id": registro_id, "execucao_id": exec_id, "codigo": codigo, "descricao": descricao})
        self.conn.execute("UPDATE REGISTRO_FONTE SET status_validacao='rejeitado' WHERE id=?",
                          (registro_id,))
        dbmod.registrar_erro_validacao(self.conn, registro_id, exec_id, codigo, descricao)

    def registrar_documentos(self, artefato_id, lote):
        dbmod.inserir_documentos(self.conn, artefato_id, lote)

    def _ingerir_registros(self, conteudo, ext, mime, registros, exec_id,
                           recurso_id, publicar=True, fonte_id=None):
        """Ingere uma lista de registros ja parseados (nucleo reutilizavel).

        E o MESMO caminho usado pela coleta e pela API de escrita: artefato
        imutavel -> REGISTRO_FONTE -> normalizar -> upsert (inserir_normalizado).
        Retorna o resumo com contadores ``criados``/``atualizados``/``rejeitados``.
        """
        ##-- BUNDITA DE URSO #{9} -- Registrar rejeicoes de dados e deixar falhas inesperadas abortarem a transacao. ##
        from coletor.fontes import normalizacao as nz  # noqa: F401
        artefato_id, h, caminho = self.registrar_artefato(
            recurso_id, conteudo, ext, mime)
        criados = 0
        atualizados = 0
        rejeitados = 0
        ignorados = 0
        documentos = 0
        detalhes = []       # por registro aceito: indice/registro/ponto
        pendentes = []      # (idx, reg_id, d) normalizados, ainda nao inseridos
        individuais = registros
        if self.MODO_COLETA == "documental" and self.DOCUMENTOS_PRE_VALIDADOS:
            lote = []
            for raw in registros:
                texto = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
                lote.append((self.identificador(raw), sha256_bytes(texto.encode("utf-8")), texto))
            self.registrar_documentos(artefato_id, lote)
            documentos = len(lote)
            individuais = ()
        existentes = {}
        if individuais:
            existentes = {r["numero_ordem"]: r for r in self.conn.execute("""
                SELECT r.numero_ordem,r.id,
                       EXISTS(SELECT 1 FROM VINCULO_REGISTRO_PONTO v WHERE v.registro_id=r.id)
                       OR EXISTS(SELECT 1 FROM TRECHO_ELEGIVEL t WHERE t.registro_fonte_id=r.id)
                       OR EXISTS(SELECT 1 FROM VINCULO_REGISTRO_TRECHO v WHERE v.registro_id=r.id) AS vinculado
                FROM REGISTRO_FONTE r WHERE r.artefato_id=?
            """, (artefato_id,))}
        for idx, raw in enumerate(individuais):
            anterior = existentes.get(idx)
            reg_id = anterior["id"] if anterior else self.registrar_registro(
                artefato_id, idx, self.identificador(raw), raw, novo=True)
            if self.MODO_COLETA != "documental" and anterior and anterior["vinculado"]:
                ignorados += 1
                continue
            try:
                d = self.normalizar(idx, raw)
            except ValueError as exc:
                self._rejeitar(reg_id, exec_id, type(exc).__name__, str(exc))
                rejeitados += 1
                continue
            if d is None and self.MODO_COLETA == "documental":
                documentos += 1
                self.conn.execute("UPDATE REGISTRO_FONTE SET status_validacao='documental' WHERE id=?", (reg_id,))
                continue
            if d is None:
                self._rejeitar(reg_id, exec_id, "registro_nao_normalizavel",
                               "O conector nao reconheceu um registro valido nesta entrada")
                rejeitados += 1
                continue
            pendentes.append((idx, reg_id, d))
        # Identificador que se REPETE no mesmo artefato designa pontos
        # DIFERENTES (endereco generico, codigo de rota): nao e identidade de
        # UM ponto. Nesses casos o registro ganha ponto proprio (comportamento
        # de fonte sem identificador confiavel) e o valor fica so como
        # evidencia — assim como nos casos em que o (fonte, tipo, valor) ja
        # aponta para mais de um ponto de coletas anteriores.
        ambiguos = self._identidades_ambiguas(pendentes)
        from core import identidade_coleta
        if pendentes and dbmod.e_postgres(self.conn):
            self.conn.execute('SELECT pg_advisory_xact_lock(1919247471, ?)', (fonte_id,))
        chaves = {}
        for idx, _, d in pendentes:
            if d.get("tipo_registro") == "trecho_elegivel":
                continue
            nome = self.FONTE["nome"]
            local = identidade_coleta.tem_identidade_local_inmetro(nome, d)
            valor = identidade_coleta.chave(nome, registros[idx], d)
            legado = identidade_coleta.chave(nome, registros[idx], d, legado=True) if local else None
            chaves[idx] = valor, legado, local
        valores = {v for valor, antigo, _ in chaves.values() for v in (valor, antigo) if v}
        if pendentes:
            referencias = identidade_coleta.referencias_ingestao(self.conn, fonte_id, valores)
            municipios = referencias["municipios"]
        historicos = []
        for idx, reg_id, d in pendentes:
            # um registro ruim nao pode derrubar a fonte inteira:
            # cada registro entra num savepoint proprio.
            self.conn.execute("SAVEPOINT reg")
            try:
                if d.get("tipo_registro") == "trecho_elegivel":
                    trecho = nz.inserir_trecho(self.conn, reg_id, d, fonte_id, cadastro=municipios)
                    if trecho and trecho['trecho_criado']:
                        criados += 1
                    else:
                        atualizados += 1
                    detalhes.append({"indice": idx, "registro_id": reg_id,
                                     "ponto_id": None,
                                     "ponto_criado": False,
                                     "trecho": True})
                else:
                    chave = _chave_identidade(d)
                    valor, legado, local_inmetro = chaves[idx]
                    if valor:
                        pid = identidade_coleta.ponto(referencias, valor)
                        if pid is None and legado:
                            pid = identidade_coleta.ponto(referencias, legado)
                        d['_ponto_recoleta_id'] = pid
                    res = nz.inserir_normalizado(
                        self.conn, reg_id, d, fonte_id,
                        reutilizar_identidade=(not local_inmetro and (chave is None or chave not in ambiguos)),
                        execucao_id=exec_id, verificar_ao_criar=self.VERIFICAR_AO_CRIAR, referencias=referencias)
                    if valor:
                        identidade_coleta.vincular(self.conn, (fonte_id, valor), res['ponto_id'])
                    if res.get("ponto_criado"):
                        criados += 1
                    else:
                        atualizados += 1
                    detalhes.append({"indice": idx, "registro_id": reg_id,
                                     "ponto_id": res.get("ponto_id"),
                                     "ponto_criado": bool(
                                         res.get("ponto_criado"))})
            except (ValueError, sqlite3.IntegrityError) as exc:
                self.conn.execute("ROLLBACK TO reg")
                self.conn.execute("RELEASE reg")
                self._rejeitar(reg_id, exec_id, type(exc).__name__, str(exc))
                rejeitados += 1
                continue
            self.conn.execute("RELEASE reg")
            # Só propague chaves que sobreviveram ao savepoint.
            if idx in chaves:
                if self.FONTE.get("natureza") == "oficial":
                    historicos.append((res["ponto_id"], reg_id, identidade_coleta.snapshot(d)))
                if valor:
                    referencias["pontos"].setdefault(valor, res["ponto_id"])
                codigo = str(d.get("municipio_ibge") or "").strip()
                uf = str(d.get("uf") or "").strip().upper()
                if codigo and codigo not in municipios.cidades and uf in municipios.ufs and d.get("municipio_nome"):
                    municipios.adicionar(codigo, uf, d["municipio_nome"])
            self.conn.execute("UPDATE REGISTRO_FONTE SET status_validacao='ok' WHERE id=?", (reg_id,))
        identidade_coleta.registrar_atualizacoes(self.conn, self.FONTE["nome"], historicos)
        snap_id = None
        versao = None
        status = ("erro" if registros and rejeitados == len(registros)
                  else "sem_mudanca" if ignorados == len(registros) and registros
                  else "documentado" if documentos and documentos + rejeitados == len(registros)
                  else "sem_dados" if not registros else "ok")
        # Publicacao e dados normalizados compartilham a mesma transacao.
        # Um lote vazio/rejeitado nao atesta atualidade nem substitui o snapshot bom.
        if publicar and status == "ok":
            snap_id, versao = self.publicar_snapshot(
                [(recurso_id, artefato_id)],
                resumo="%d criados, %d atualizados" % (criados, atualizados))
        else:
            dbmod.confirmar(self.conn)
        return {
            "status": status,
            "fonte": self.FONTE["nome"],
            "recurso_id": recurso_id, "artefato_id": artefato_id,
            "execucao_id": exec_id, "snapshot_id": snap_id,
            "versao": versao, "hash_sha256": h, "cache": caminho,
            "linhas_recebidas": len(registros),
            "criados": criados, "atualizados": atualizados,
            "rejeitados": rejeitados,
            "ignorados": ignorados,
            "evidencias_documentais": documentos,
            "detalhes": detalhes,
        }

    @staticmethod
    def _identidades_ambiguas(pendentes):
        """Chaves (tipo, valor) que aparecem em >1 registro do MESMO artefato.

        Sao identidades AMBIGUAS: o mesmo valor descreve pontos diferentes.
        """
        from collections import Counter
        contagem = Counter(_chave_identidade(d) for _, _, d in pendentes)
        return {k for k, n in contagem.items() if k is not None and n > 1}

    def sincronizar(self, origem, publicar=True):
        """Executa o pipeline completo para uma origem (arquivo local ou URL).

        Fluxo atomico: tudo entra numa transacao; o snapshot so e publicado
        se nao houver erro. Retorna um resumo com contadores.
        """
        config.ensure_dirs()
        dbmod.init_db(self.conn)
        fonte_id, recurso_id = self.garantir_referencias()
        exec_id = self.iniciar_execucao(recurso_id)
        try:
            self._diario_coleta.update(etapa="download_e_leitura", origem=origem)
            atualizacoes.registrar("coleta", self._diario_coleta, fonte=recurso_id)
            if _LOCAL.get() and not caminhos._LEGADO.get():
                origem = self.validar_origem(origem)
            try:
                conteudo, ext, mime, registros = self.carregar(origem)
            except http.ErroFonte as falha:
                alternativa = self.contingencia(origem, publicar)
                if not alternativa:
                    raise
                # A fonte de apoio conserva a própria execução, artefato e contadores.
                # A tentativa principal continua vencendo com o backoff de falha.
                self._diario_coleta["alternativa"] = alternativa
                self.encerrar_execucao(exec_id, "contingencia", http_status=falha.http_status,
                                       erro_codigo=type(falha).__name__,
                                       erro_detalhe=str(falha)[:500], erro_completo=str(falha))
                return {"status": "contingencia", "fonte": self.FONTE["nome"],
                        "recurso_id": recurso_id, "execucao_id": exec_id,
                        "linhas_recebidas": 0, "criados": 0, "atualizados": 0, "rejeitados": 0,
                        "erro_origem": str(falha), "alternativa": alternativa}
            self.validar_coleta(conteudo, registros)
            self._diario_coleta.update(etapa="normalizacao", recebidos=len(registros), bytes=len(conteudo),
                                      hash_sha256=sha256_bytes(conteudo.encode("utf-8") if isinstance(conteudo, str) else conteudo))
            atualizacoes.registrar("coleta", self._diario_coleta, fonte=recurso_id)
            # Snapshot repetido nao se reingere (spec 8.1-A / 17.4-3): a
            # pagina pode mudar so em token/contador, o que trocaria o hash
            # do artefato e duplicaria TODOS os registros (DER-MG 10/2026).
            repetido = self._artefato_repetido(recurso_id, registros)
            if repetido is not None:
                self.encerrar_execucao(
                    exec_id, "sem_mudanca", artefato_id=repetido, http_status=200,
                    linhas_recebidas=len(registros),
                    **({"linhas_validas": len(registros), "linhas_rejeitadas": 0,
                        "registros_criados": 0, "registros_alterados": 0}
                       if self.MODO_COLETA == "documental" else {}))
                return {
                    "fonte": self.FONTE["nome"], "recurso_id": recurso_id,
                    "execucao_id": exec_id, "sem_mudanca": True,
                    "linhas_recebidas": len(registros),
                    "criados": 0, "atualizados": 0, "rejeitados": 0,
                    "evidencias_documentais": len(registros) if self.MODO_COLETA == "documental" else 0,
                }
            resumo = self._ingerir_registros(
                conteudo, ext, mime, registros, exec_id, recurso_id,
                publicar=publicar, fonte_id=fonte_id)
            ##-- BUNDITA DE URSO #{9} -- Persistir o resultado real do lote, em vez de declarar sucesso incondicional. ##
            self.encerrar_execucao(
                exec_id, resumo["status"], artefato_id=resumo["artefato_id"],
                erro_codigo="lote_sem_registros_validos" if resumo["status"] == "erro" else None,
                linhas_recebidas=resumo["linhas_recebidas"],
                linhas_validas=resumo["criados"] + resumo["atualizados"] + resumo["evidencias_documentais"] + resumo["ignorados"],
                linhas_rejeitadas=resumo["rejeitados"],
                registros_criados=resumo["criados"],
                registros_alterados=resumo["atualizados"],
                http_status=200)
            return resumo
        except Exception as exc:   # noqa: BLE001
            self.conn.rollback()
            try:
                self.encerrar_execucao(
                    exec_id, "erro", erro_codigo=type(exc).__name__,
                    http_status=exc.http_status if isinstance(exc, http.ErroFonte) else None,
                    erro_detalhe=str(exc)[:500], erro_completo=str(exc), traceback=traceback.format_exc())
            except Exception:      # pragma: no cover
                pass
            raise

    def ingerir_registros(self, registros, conteudo=None, ext=".json",
                          mime="application/json", publicar=False):
        """Ingere registros JA normalizaveis (usado pela API de escrita).

        Abre uma EXECUCAO_COLETA para o recurso da fonte, roda o MESMO
        pipeline do coletor (upsert idempotente) e encerra com os contadores.
        """
        import json as _json
        if self.MODO_COLETA == "documental":
            raise ValueError("Coletor documental exige a leitura da publicacao original por sync.")
        config.ensure_dirs()
        dbmod.init_db(self.conn)
        fonte_id, recurso_id = self.garantir_referencias()
        exec_id = self.iniciar_execucao(recurso_id)
        if conteudo is None:
            conteudo = _json.dumps(registros, ensure_ascii=False,
                                   separators=(",", ":")).encode("utf-8")
        try:
            resumo = self._ingerir_registros(
                conteudo, ext, mime, registros, exec_id, recurso_id,
                publicar=publicar, fonte_id=fonte_id)
            ##-- BUNDITA DE URSO #{9} -- Persistir o resultado real do lote, em vez de declarar sucesso incondicional. ##
            self.encerrar_execucao(
                exec_id, resumo["status"], artefato_id=resumo["artefato_id"],
                erro_codigo="lote_sem_registros_validos" if resumo["status"] == "erro" else None,
                linhas_recebidas=resumo["linhas_recebidas"],
                linhas_validas=resumo["criados"] + resumo["atualizados"] + resumo["evidencias_documentais"] + resumo["ignorados"],
                linhas_rejeitadas=resumo["rejeitados"],
                registros_criados=resumo["criados"],
                registros_alterados=resumo["atualizados"],
                http_status=200)
            return resumo
        except Exception as exc:   # noqa: BLE001
            if dbmod.confirmacao_pendente(self.conn):
                raise
            self.conn.rollback()
            try:
                self.encerrar_execucao(
                    exec_id, "erro", erro_codigo=type(exc).__name__,
                    http_status=exc.http_status if isinstance(exc, http.ErroFonte) else None,
                    erro_detalhe=str(exc)[:500], erro_completo=str(exc), traceback=traceback.format_exc())
            except Exception:      # pragma: no cover
                pass
            raise
