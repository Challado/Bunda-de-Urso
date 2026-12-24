#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tick do coletor: uma passada curta, dispara SO as fontes vencidas.

Feito para o cron chamar a cada minuto:

    * * * * * /caminho/do/radar-tick.sh   # caminho vem do .conf

Cada fonte tem o seu intervalo (coletor/agenda.py); a passada decide o que
esta vencido e coleta apenas isso. Se nada venceu, sai sem fazer nada.
Lockfile: duas passadas nunca se sobrepoem.

Nada aqui roda em tempo de requisicao da API.
"""
import argparse
import datetime
import fcntl
import importlib
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config                                   # noqa: E402
from core import db as dbmod                              # noqa: E402
from core import atualizacoes                             # noqa: E402
from coletor import agenda as agenda_mod, politica_http                  # noqa: E402
from coletor.base import ColetorBase                                    # noqa: E402


def agora_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def parse_ts(ts):
    if not ts:
        return None
    try:
        d = datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d


def historico(conn, recurso_id, n=10):
    """Ultimas tentativas daquele recurso, da mais recente para a mais antiga."""
    return dbmod.query_all(
        conn,
        "SELECT status, iniciada_em FROM EXECUCAO_COLETA "
        "WHERE recurso_id = ? ORDER BY id DESC LIMIT ?",
        (recurso_id, n))


def _historicos_da_agenda(conn, itens):
    classes = {chave: item["conector"] for chave, item in itens.items()}
    pares = {chave: (cls.FONTE["nome"], cls.RECURSO["nome"]) for chave, cls in classes.items()}
    frequencias = Counter(pares.values())
    # Recursos partilhados ou atualizados pelo próprio conector podem mudar
    # no meio da rodada. Os demais compartilham uma leitura da agenda.
    entradas = [(chave, *par) for chave, par in pares.items()
                if frequencias[par] == 1
                and classes[chave].garantir_referencias is ColetorBase.garantir_referencias]
    if not entradas:
        return {}
    valores = ",".join("(?,?,?)" for _ in entradas)
    sql = f"""WITH agenda(chave, fonte, recurso) AS (VALUES {valores}),
        recursos AS (
            SELECT a.chave, rf.id FROM agenda a JOIN FONTE f ON f.nome=a.fonte
            JOIN RECURSO_FONTE rf ON rf.fonte_id=f.id AND rf.nome=a.recurso
        )
        SELECT r.chave, r.id AS recurso_id, e.status, e.iniciada_em, e.id AS execucao
        FROM recursos r LEFT JOIN """
    if dbmod.e_postgres(conn):
        sql += """LATERAL (SELECT status, iniciada_em, id FROM EXECUCAO_COLETA
                  WHERE recurso_id=r.id ORDER BY id DESC LIMIT 10) e ON TRUE"""
    else:
        sql += """(SELECT recurso_id, status, iniciada_em, id,
                  ROW_NUMBER() OVER (PARTITION BY recurso_id ORDER BY id DESC) AS ordem
                  FROM EXECUCAO_COLETA WHERE recurso_id IN (SELECT id FROM recursos)
                  ) e ON e.recurso_id=r.id AND e.ordem<=10"""
    resultado = {}
    for row in conn.execute(sql + " ORDER BY r.id, e.id DESC", [v for entrada in entradas for v in entrada]):
        _, historico = resultado.setdefault(row["chave"], (row["recurso_id"], []))
        if row["execucao"] is not None:
            historico.append(row)
    return resultado


def espera_s(intervalo_s, hist):
    """Segundos de espera desde a ultima tentativa (qualquer status).

    Sucesso -> intervalo da fonte. Erro -> backoff exponencial por erro
    consecutivo, com piso, para nao virar tempestade de retentativas.
    """
    if not hist:
        return 0
    ##-- BUNDITA DE URSO #{16} -- Coletas sem mudanca eram contadas como erros e acumulavam backoff. ##
    if hist[0]["status"] in ("ok", "sem_mudanca", "documentado"):
        intervalo = intervalo_s if intervalo_s and intervalo_s > 0 else 0
        return intervalo
    erros = 0
    for h in hist:
        if h["status"] in ("ok", "sem_mudanca", "documentado"):
            break
        erros += 1
    fator = min(2 ** max(erros - 1, 0), agenda_mod.BACKOFF_TETO)
    base = min(intervalo_s, agenda_mod.BACKOFF_BASE_MAX_S) if intervalo_s and intervalo_s > 0 else 0
    return max(base * fator, agenda_mod.BACKOFF_MINIMO_S)


def situacao(conn, item, agora, referencia=None):
    """Decide se a fonte esta vencida. Retorna dict de decisao."""
    if referencia is None:
        conector = item["conector"](conn=conn)
        _, recurso_id = conector.garantir_referencias()
        referencia = recurso_id, historico(conn, recurso_id)
    recurso_id, hist = referencia
    if not hist:
        return {"vencida": True, "motivo": "nunca_coletada",
                "recurso_id": recurso_id, "ultima": None, "espera_s": 0}
    ultima = parse_ts(hist[0]["iniciada_em"])
    espera = espera_s(item.get("intervalo_s"), hist)
    if ultima is None:
        return {"vencida": True, "motivo": "ultima_ilegivel",
                "recurso_id": recurso_id, "ultima": hist[0]["iniciada_em"],
                "espera_s": espera}
    decorrido = (agora - ultima).total_seconds()
    if decorrido >= espera:
        return {"vencida": True, "motivo": "intervalo_vencido",
                "recurso_id": recurso_id, "ultima": hist[0]["iniciada_em"],
                "espera_s": espera, "decorrido_s": int(decorrido)}
    return {"vencida": False, "motivo": "dentro_do_intervalo",
            "recurso_id": recurso_id, "ultima": hist[0]["iniciada_em"],
            "espera_s": espera, "decorrido_s": int(decorrido),
            "faltam_s": int(espera - decorrido)}


def _resolver_pos_coleta(spec):
    """Aceita callable ou 'modulo:funcao' e devolve a funcao (import tardio).

    O import e tardio de proposito: a agenda nao precisa carregar o modulo de
    pos-coleta so para decidir o que esta vencido.
    """
    if callable(spec):
        return spec
    nome_mod, _, nome_fn = str(spec).partition(":")
    if not (nome_mod and nome_fn):
        raise ValueError("pos_coleta invalido: %r" % (spec,))
    return getattr(importlib.import_module(nome_mod), nome_fn)


def _registrar_estado_recursos(conn, agenda, resultados):
    """Inclui a ultima tentativa de TODOS os recursos, mesmo antes do diario.

    Consulta local pela mesma operacao da API, sem download e sem perder fontes
    sem execucao. Um tick ocioso nao transforma uma coleta anterior com erro em ok.
    """
    itens = {(v["conector"].FONTE["nome"], v["conector"].RECURSO["nome"]): (k, v)
             for k, v in agenda.items()}
    decisoes = {v["fonte"]: v for v in resultados}
    recursos = []
    for row in dbmod.query_all(conn, """
        SELECT rf.id AS recurso_id, f.nome AS fonte, rf.nome AS recurso, rf.status_integracao,
               e.id AS execucao_id, e.status, e.iniciada_em, e.terminada_em,
               e.erro_codigo, e.erro_detalhe, e.http_status, e.linhas_recebidas,
               e.linhas_validas, e.linhas_rejeitadas, e.registros_criados, e.registros_alterados
        FROM RECURSO_FONTE rf
        LEFT JOIN FONTE f ON f.id = rf.fonte_id
        LEFT JOIN ULTIMA_EXECUCAO_RECURSO ult ON ult.recurso_id=rf.id
        LEFT JOIN EXECUCAO_COLETA e ON e.id=ult.execucao_id
        ORDER BY rf.id
    """):
        chave, item = itens.get((row["fonte"], row["recurso"]), (None, {}))
        recursos.append({
            "recurso_id": row["recurso_id"], "execucao_id": row["execucao_id"],
            "fonte": row["fonte"], "recurso": row["recurso"],
            "status_integracao": row["status_integracao"],
            "estado": row["status"] or "nunca_coletado",
            "iniciado_em": row["iniciada_em"], "terminado_em": row["terminada_em"],
            "origem_diagnostico": "historico_do_banco",
            "contadores": {k: row[k] for k in ("erro_codigo", "erro_detalhe", "http_status",
                "linhas_recebidas", "linhas_validas", "linhas_rejeitadas", "registros_criados", "registros_alterados")},
            "agenda": {"conector": chave, "gerenciada": chave is not None,
                       "ativa": item.get("ativo", True) if chave else None,
                       "intervalo_s": item.get("intervalo_s"), "decisao": decisoes.get(chave)},
        })
    atualizacoes.registrar("agenda", {"estado": "ok", "total_recursos": len(recursos)}, recursos=recursos)


def executar(db_path=None, agora=None, forcar=None, arquivos=None,
             dry_run=False, agenda=None):
    """Uma passada. Retorna a lista de decisoes (testavel sem rede)."""
    agora = agora or agora_utc()
    forcar = set(forcar or ())
    arquivos = dict(arquivos or {})
    agenda = agenda or agenda_mod.carregar_agenda()
    config.ensure_dirs()
    conn = dbmod.connect(db_path or config.DB_PATH)
    resultados = []
    try:
        dbmod.init_db(conn)
        ativos = {chave: item for chave, item in agenda.items() if item.get("ativo", True) or chave in forcar}
        referencias = _historicos_da_agenda(conn, ativos) if ativos else {}
        for chave, item in sorted(agenda.items()):
            if chave not in ativos:
                resultados.append({"fonte": chave, "acao": "inativo"})
                continue
            referencia = referencias.get(chave)
            diag = situacao(conn, item, agora, referencia)
            if referencia is not None and diag["vencida"] and not dry_run and chave not in forcar:
                # Uma execução manual pode ter ocorrido durante outra coleta deste tick.
                rid = referencia[0]
                diag = situacao(conn, item, agora, (rid, historico(conn, rid)))
            if not diag["vencida"] and chave not in forcar:
                resultados.append({
                    "fonte": chave, "acao": "nao_vencido",
                    "intervalo_s": item.get("intervalo_s"),
                    "faltam_s": diag.get("faltam_s")})
                continue
            if dry_run:
                resultados.append({"fonte": chave, "acao": "executaria", "motivo": diag["motivo"],
                                   "origem": arquivos.get(chave) or item.get("url_direta"),
                                   "origem_a_resolver": not bool(arquivos.get(chave) or item.get("url_direta"))})
                continue
            with politica_http.fonte(chave):
                origem = arquivos.get(chave) or item.get("url_direta")
                if origem is None:
                    resolver = getattr(item["conector"], "resolver_url", None)
                    if callable(resolver):
                        try:
                            origem = resolver()
                        except Exception as exc:            # noqa: BLE001
                            import traceback
                            detalhe = traceback.format_exc()
                            atualizacoes.evento("resolver_url.erro", fonte=chave, erro=str(exc), traceback=detalhe)
                            resultado = {
                                "fonte": chave, "acao": "erro",
                                "tipo": type(exc).__name__,
                                "detalhe": "resolver_url: " + str(exc)[:160]}
                            # A falha de descoberta é uma tentativa como as outras:
                            # entra no histórico, na espera progressiva e no painel.
                            try:
                                conn.rollback()
                                resultado["execucao_id"] = item["conector"](conn=conn).registrar_falha_de_origem(exc, detalhe)
                            except Exception as falha:      # noqa: BLE001
                                conn.rollback()
                                atualizacoes.evento("resolver_url.registro_erro", fonte=chave, erro=str(falha))
                                resultado["registro_erro"] = str(falha)[:160]
                            resultados.append(resultado)
                            continue
                if origem is None:
                    resultados.append({
                        "fonte": chave, "acao": "pulado",
                        "motivo": "sem_origem"})
                    continue
                conector = item["conector"](conn=conn)
                try:
                    resumo = conector.sincronizar(origem)
                    resultado = {
                        "fonte": chave, "acao": "erro" if resumo.get("status") == "erro" else "executado",
                        "motivo": diag["motivo"], "criados": resumo["criados"],
                        "rejeitados": resumo["rejeitados"],
                        "recebidos": resumo["linhas_recebidas"]}
                    if resumo.get("status") == "contingencia":
                        resultado.update(acao="contingencia", alternativa=resumo["alternativa"],
                                         erro_origem=resumo["erro_origem"])
                    # Gancho pos-coleta: so roda se a coleta deu certo. Erro no
                    # gancho NAO derruba a coleta (fica registrado no resultado).
                    spec = item.get("pos_coleta")
                    ##-- BUNDITA DE URSO #{9} -- Nao executar pos-coleta sobre lote vazio ou rejeitado. ##
                    if spec and resumo.get("status", "ok") in ("ok", "sem_mudanca", "documentado"):
                        try:
                            resultado["pos_coleta"] = _resolver_pos_coleta(spec)(conn)
                        except Exception as exc:               # noqa: BLE001
                            import traceback
                            atualizacoes.evento("pos_coleta.erro", fonte=chave, erro=str(exc), traceback=traceback.format_exc())
                            resultado["pos_coleta_erro"] = {
                                "tipo": type(exc).__name__, "detalhe": str(exc)[:200]}
                    resultados.append(resultado)
                except Exception as exc:                       # noqa: BLE001
                    import traceback
                    atualizacoes.evento("fonte.erro", fonte=chave, erro=str(exc), traceback=traceback.format_exc())
                    resultados.append({
                        "fonte": chave, "acao": "erro",
                        "tipo": type(exc).__name__, "detalhe": str(exc)[:200]})
        _registrar_estado_recursos(conn, agenda, resultados)
    finally:
        conn.close()
    return resultados


def _travar(caminho):
    f = open(caminho, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f   # mantem o fd aberto enquanto o processo viver


from core.contexto_api import operacao_local


def _coleta_auxiliar():
    from core import fontes_auxiliares

    try:
        resultado = fontes_auxiliares.executar()
    except (OSError, ValueError) as exc:
        resultado = {"estado": "erro", "erro": atualizacoes.limpar(str(exc))}
        atualizacoes.registrar("fontes_auxiliares", resultado)
    if resultado["estado"] in ("aguardando", "ocupado", "desativado"):
        return {}
    return {"fontes_auxiliares": resultado}


@operacao_local
def _main_servico(argv=None, *, incluir_auxiliares=False):
    p = argparse.ArgumentParser(description="Radar Brasil - tick do coletor")
    p.add_argument("--db", default=None)
    p.add_argument("--forcar", action="append", default=[],
                   help="fonte a executar ignorando a agenda (repetivel)")
    p.add_argument("--arquivo", action="append", default=[],
                   metavar="FONTE=PATH", help="ingere um arquivo local")
    p.add_argument("--dry-run", action="store_true",
                   help="mostra o que faria, sem coletar")
    p.add_argument("--ticks", type=int, default=0,
                   help="0=uma passada (cron); N>0=repete N vezes")
    p.add_argument("--intervalo-tick", type=int, default=60)
    args = p.parse_args(argv)

    arquivos = {}
    for par in args.arquivo:
        k, _, v = par.partition("=")
        if k and v:
            arquivos[k] = v

    config.ensure_dirs()
    verificar_auxiliares = incluir_auxiliares and not args.dry_run
    # As duas agendas usam travas próprias. Uma coleta oficial longa não
    # adia o rodízio, embora ambas sejam chamadas pelo mesmo cron.
    auxiliares = _coleta_auxiliar() if verificar_auxiliares else {}
    trava = _travar(os.path.join(config.DATA_DIR, "tick.lock"))
    if trava is None:
        print(json.dumps({"acao": "pulado", "motivo": "ja_em_execucao", **auxiliares}, ensure_ascii=False))
        return 0

    with trava:
        passadas = max(args.ticks, 1)
        for i in range(passadas):
            if i:
                import time
                time.sleep(args.intervalo_tick)
                auxiliares = _coleta_auxiliar() if verificar_auxiliares else {}
            with atualizacoes.acompanhar("tick", simulacao=args.dry_run) as registro:
                res = executar(db_path=args.db, forcar=args.forcar,
                               arquivos=arquivos, dry_run=args.dry_run)
                falhas = [r for r in res if r["acao"] == "erro" or r.get("pos_coleta_erro")]
                registro.terminar(1 if falhas else 0, resultados=res, falhas=len(falhas),
                                  total_fontes=len(res), **auxiliares)
            print(json.dumps({"quando": agora_utc().isoformat(),
                              "resultados": res, **auxiliares}, ensure_ascii=False),
                  flush=True)
    return 0


def main(argv=None):
    from core.cliente_api import executar
    return executar(["tick"], argv)


if __name__ == "__main__":
    raise SystemExit(main())
