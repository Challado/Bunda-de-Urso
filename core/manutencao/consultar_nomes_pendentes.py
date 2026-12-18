#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pendentes de municipio: resolve por aproximacao e, no que sobrar, PERGUNTA
ao MODELO LOCAL (ollama). O modelo apenas PROPÕE; quem decide e o cadastro
oficial do IBGE (validacao deterministica). Nada e inventado.

Por que assim
-------------
Um modelo de linguagem erra codigo IBGE com facilidade (medido: o gemma4
respondeu ``5106105`` para Poxoreu/MT, cujo codigo real e ``5106109``). Por
isso a consulta ao modelo serve so para AMPLIAR o texto candidato; o candidato
volta e e conferido contra a lista oficial (exato ou aproximado com margem).
Se nao fechar, fica NULL e vai para revisao humana.

Fluxo, por (uf, nome) distinto pendente
---------------------------------------
1. casamento aproximado deterministico (``core.casamento_municipio``);
2. se falhar, consulta o provedor opcional pelo nome oficial + UF (JSON);
3. valida a sugestao contra MUNICIPIO (exato ou aproximado com margem);
4. confiante -> proposta CSV. ``--aplicar`` aplica somente aproximacoes locais;
   propostas do modelo exigem conferencia humana antes de virar correcao;
   nao confiante -> ``revisar_humano``.

Uso:
  python3 tools/consultar_nomes_pendentes.py            # so reporta
  python3 tools/consultar_nomes_pendentes.py --aplicar
  --modelo gemma4:26b --ollama http://127.0.0.1:11434 --limite 200
"""
import argparse
import csv
import os
import sys


from core import correcoes_municipio as corr                # noqa: E402
from core import casamento_municipio as cm                  # noqa: E402
from core.manutencao.preencher_municipio import (                     # noqa: E402
    ler_pendencias, SQL_PONTOS, extrair_municipio_uf, uf_da_fonte)
from core.contexto_api import operacao_local
from core import db as dbmod
from core import caminhos  # caminhos so pela porta unica

DB_PADRAO = caminhos.banco()
OLLAMA_PADRAO = caminhos.valor("assistente", "url")[0]
MODELO_PADRAO = caminhos.valor("assistente", "modelo")[0]
CSV_PADRAO = os.path.join(caminhos.data_dir(), "calibracao",
                          "nomes_pendentes.csv")


def pendentes(conn, *, pontos=None):
    """-> {(uf, nome): {"pontos": [ids], "fonte": nome_fonte}}."""
    grupos = {}
    for r in (conn.execute(SQL_PONTOS) if pontos is None else pontos):
        nome, uf = extrair_municipio_uf(r["payload"])
        if not nome:
            continue
        if not uf:
            uf = uf_da_fonte(r["fonte"])
        chave = (uf or "", nome)
        g = grupos.setdefault(chave, {"pontos": [], "fonte": r["fonte"]})
        g["pontos"].append(r["ponto_id"])
    return grupos


def perguntar_modelo(base, modelo, nome, uf, timeout=90):
    """A consulta antiga tambem respeita o interruptor geral, provedor e limites."""
    from core.assistente_ia import consultar_json
    resultado = consultar_json("municipios", 'Sugira somente nome oficial e UF: {"municipio":"nome","uf":"UF"}. Se incerto, use strings vazias.',
                               {"nome": nome, "uf": uf}, url=base, modelo=modelo)
    return resultado["resposta"] if resultado["usou_ia"] else None


def validar_sugestao(conn, sugestao, *, indice=None):
    """Confere a sugestao do modelo contra o cadastro IBGE (deterministico).

    -> (codigo, uf, score, motivo) ou (None, None, score, motivo).
    """
    if not sugestao:
        return None, None, 0.0, "sem_sugestao"
    nome = (sugestao.get("municipio") or "").strip()
    uf = (sugestao.get("uf") or "").strip().upper()[:2] or None
    if not nome:
        return None, None, 0.0, "modelo_sem_resposta"
    # 1) exato (nome + uf) na lista oficial
    alvo = cm.normalizar(nome)
    indice = indice or cm.Indice.do_banco(conn)
    exatos = [(cod, sigla) for normalizado, cod, sigla, _ in
              (indice.por_uf.get(uf, ()) if uf else indice.nacional) if normalizado == alvo]
    if len(exatos) == 1:
        return *exatos[0], 1.0, "exato"
    # 2) aproximado (com margem) contra a mesma lista oficial
    d = cm.resolver(indice, nome, uf)
    if d and d.get("preenche"):
        return d["codigo"], d["cand_uf"], d["score"], "aproximado"
    return None, None, (d["score"] if d else 0.0), "nao_confirmado"


def analisar(conn, grupos, base, modelo, limite, consultar=True, *, indice=None):
    """-> lista de propostas {nome_fonte, uf_fonte, origem, ...}."""
    indice = indice or cm.Indice.do_banco(conn)
    propostas = []
    for (uf, nome), g in sorted(grupos.items(),
                                key=lambda x: -len(x[1]["pontos"])):
        if limite and len(propostas) >= limite:
            break
        d = cm.resolver(indice, nome, uf)
        if d and d.get("preenche"):
            propostas.append({
                "nome_fonte": nome, "uf_fonte": uf, "origem": "aproximacao",
                "municipio": d["cand_nome"], "uf_sug": d["cand_uf"],
                "codigo": d["codigo"], "score": d["score"],
                "motivo": d["motivo"], "pontos": g["pontos"],
            })
            continue
        sugestao = (perguntar_modelo(base, modelo, nome, uf)
                    if consultar else None)
        codigo, uf_sug, score, motivo = validar_sugestao(conn, sugestao, indice=indice)
        propostas.append({
            "nome_fonte": nome, "uf_fonte": uf,
            "origem": "modelo_validado" if codigo else "revisar_humano",
            "municipio": (sugestao or {}).get("municipio", ""),
            "uf_sug": uf_sug or (sugestao or {}).get("uf", ""),
            "codigo": codigo, "score": score,
            "motivo": motivo + ("|ollama_off" if (sugestao is None and
                                                 consultar) else ""),
            "pontos": g["pontos"],
        })
    return propostas


def escrever_csv(caminho, propostas):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["nome_fonte", "uf_fonte", "origem", "municipio_sugerido",
                    "uf_sugerida", "codigo_ibge", "score", "motivo",
                    "pontos"])
        for p in propostas:
            w.writerow([p["nome_fonte"], p["uf_fonte"], p["origem"],
                        p["municipio"], p["uf_sug"], p["codigo"] or "",
                        "%.3f" % p["score"] if p["score"] else "",
                        p["motivo"], len(p["pontos"])])
    return caminho


def aplicar(propostas, db, csv_correcoes=corr.CAMINHO_PADRAO):
    """Grava as propostas confiaveis no CSV reaplicavel e aplica no banco."""
    linhas = [p for p in propostas if p["codigo"] and p["origem"] == "aproximacao"]
    if not linhas:
        print("nada confiavel para aplicar.")
        return 0
    destino = dbmod.backup_manutencao(db, "consultar_nomes_pendentes")
    print("backup: %s" % destino)
    with open(csv_correcoes, "a", encoding="utf-8") as f:
        for p in linhas:
            for pid in p["pontos"]:
                f.write("%s;%s;%s\n" % (pid, p["codigo"], p["origem"]))
    conn = dbmod.connect(db)
    if not dbmod.e_postgres(conn):
        conn.execute("PRAGMA foreign_keys = ON")
    try:
        res = corr.aplicar_correcoes(conn, corr.carregar_correcoes(csv_correcoes))
    finally:
        conn.close()
    return res


@operacao_local
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Resolve pendentes por aproximacao e consulta ao modelo.")
    ap.add_argument("--db", default=DB_PADRAO)
    ap.add_argument("--ollama", default=OLLAMA_PADRAO)
    ap.add_argument("--modelo", default=MODELO_PADRAO)
    ap.add_argument("--saida", default=CSV_PADRAO)
    ap.add_argument("--limite", type=int, default=0,
                    help="maximo de decisoes distintas a processar (0=todas)")
    ap.add_argument("--sem-modelo", action="store_true",
                    help="nao consulta IA (so aproximacao deterministica)")
    ap.add_argument("--aplicar", action="store_true",
        help="aplica somente aproximacoes locais; propostas de IA ficam no relatorio")
    args = ap.parse_args(argv)

    if not dbmod.postgres_ativo() and not os.path.exists(args.db):
        print("ERRO: banco nao encontrado: %s" % args.db, file=sys.stderr)
        return 2

    conn = dbmod.connect(args.db)
    try:
        dados = ler_pendencias(conn)
        grupos = pendentes(conn, pontos=dados["pontos"])
        indice = cm.Indice(r.values() for r in dados["municipios"])
        propostas = analisar(conn, grupos, args.ollama, args.modelo,
                             args.limite, consultar=not args.sem_modelo, indice=indice)
    finally:
        conn.close()

    caminho = escrever_csv(args.saida, propostas)
    n_aprox = sum(1 for p in propostas if p["origem"] == "aproximacao")
    n_mod = sum(1 for p in propostas if p["origem"] == "modelo_validado")
    n_rev = sum(1 for p in propostas if p["origem"] == "revisar_humano")
    print("decisoes distintas pendentes: %d" % len(propostas))
    print("  resolvidas por aproximacao:  %d" % n_aprox)
    print("  resolvidas pelo modelo+IBGE: %d" % n_mod)
    print("  para revisao humana:         %d" % n_rev)
    print("CSV: %s" % caminho)
    for p in propostas[:12]:
        print("  [%-15s] %-32s uf=%-3s -> %s/%s %s"
              % (p["origem"], p["nome_fonte"][:32], p["uf_fonte"] or "-",
                 p["codigo"] or "-", p["uf_sug"] or "-", p["motivo"]))
    if args.aplicar:
        res = aplicar(propostas, args.db)
        if res:
            print("aplicado: %s" % res)
    return 0
