#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compara a geracao vigente numa copia temporaria; o banco informado e read-only."""
import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from core import caminhos


from core import consultas, db, dedup, governanca
from core.identidade_leitura import IdentidadeSQL
from core.contexto_api import operacao_local
from core import db as dbmod


def _resumo(conn):
    regras = {}
    for versao, estado, nivel, quantidade in conn.execute("""
            SELECT r.versao, e.estado, COALESCE(t.nivel,'desconhecido'), COUNT(*)
            FROM CANDIDATO_DUPLICIDADE c
            JOIN CANDIDATO_DUPLICIDADE_ESTADO e ON e.id=c.id
            JOIN REGRA_DEDUPLICACAO r ON r.id=c.regra_id
            LEFT JOIN TRIAGEM_CANDIDATO t ON t.candidato_id=c.id
            GROUP BY r.versao, e.estado, COALESCE(t.nivel,'desconhecido')"""):
        regra = regras.setdefault(versao, {"total": 0, "por_estado": collections.Counter(),
                                          "por_nivel": collections.Counter()})
        regra["total"] += quantidade
        regra["por_estado"][estado] += quantidade
        regra["por_nivel"][nivel] += quantidade
    return regras


##-- BUNDITA DE URSO #{20} -- Reduzir candidatos nao comprova conservar os registros e as marcacoes originais. ##
def _inventario(conn):
    saida = {}
    for tabela in ("REGISTRO_FONTE", "POSICAO_GEOGRAFICA", "PONTO_FISCALIZACAO",
                   "EQUIPAMENTO", "FAIXA_FISCALIZACAO", "INSTALACAO",
                   "LIMITE_VELOCIDADE", "REGIME_FISCALIZACAO", "VERIFICACAO_METROLOGICA"):
        assinatura = hashlib.sha256()
        total = 0
        for row in conn.execute("SELECT * FROM %s ORDER BY id" % tabela):
            assinatura.update(json.dumps(list(row), ensure_ascii=False, default=repr).encode("utf-8"))
            assinatura.update(b"\n")
            total += 1
        saida[tabela] = {"registros": total, "sha256": assinatura.hexdigest()}
    return saida


def _conservacao_consulta(conn):
    visao = IdentidadeSQL(conn)
    clausulas, params = consultas._filtros_extra({"incluir_inativos": True}, conn)
    where = ["pos.latitude IS NOT NULL", "pos.longitude IS NOT NULL"] + clausulas
    rows = db.query_all(conn, consultas._PONTO_SQL + " WHERE " + " AND ".join(where), params)
    contexto = consultas._contexto_canonico(conn, rows, visao)
    perdas, explicitas = [], 0
    for row in rows:
        projetada = consultas._linha_canonica(conn, row, visao, contexto)
        if projetada is None:
            # Uma exclusao/moderacao explicita do mesmo local nao e perda acidental.
            canonico = visao.canonico("ponto", row["ponto_id"])
            sql = consultas._PONTO_SQL + " WHERE p.id=?"
            original = db.query_one(conn, sql, (canonico,))
            if clausulas:
                sql += " AND " + " AND ".join(clausulas)
            visivel = db.query_one(conn, sql, [canonico] + params)
            if canonico != row["ponto_id"] and original is not None and visivel is None:
                explicitas += 1
                continue
        if projetada is None or any(projetada[k] != row[k] for k in ("latitude", "longitude")):
            perdas.append("P-%d" % row["ponto_id"])
    return {"marcacoes_com_gps_examinadas": len(rows),
            "ocultacoes_explicitas_de_aliases": explicitas,
            "marcacoes_nao_representadas": perdas}


##-- BUNDITA DE URSO #{4} -- Comparar uma nova regra nao deve sobrescrever fila historica ou banco de producao. ##
##-- BUNDITA DE URSO #{26} -- A fila precisa informar quantas propostas cabem em cada escopo e quantas sao apenas diagnostico. ##
def _resumo_fila(conn):
    revisao = list(dedup.candidatos_com_escopos(conn, estado="pendente"))
    todas = dedup.candidatos(conn, estado="pendente", incluir_diagnosticos=True)
    por_escopo = collections.Counter()
    por_origem = collections.Counter()
    fontes = dict(conn.execute("SELECT a.id, b.fonte_id FROM REGISTRO_FONTE a "
                               "JOIN ARTEFATO_COLETA b1 ON b1.id=a.artefato_id "
                               "JOIN RECURSO_FONTE b ON b.id=b1.recurso_id"))
    for row, escopos in revisao:
        por_escopo.update(escopos)
        if set(escopos) == {"ponto", "equipamento"}:
            por_escopo["ambos"] += 1
        por_origem["mesma_fonte" if fontes[row["registro_a_id"]] == fontes[row["registro_b_id"]]
                   else "fontes_distintas"] += 1
    return {"fila_vigente_pendente": len(revisao),
            "diagnosticos_pendentes": len(todas) - len(revisao),
            "propostas_por_escopo": dict(por_escopo),
            "propostas_por_origem": dict(por_origem)}


def _salvar_copia(conn, destino):
    with tempfile.NamedTemporaryFile(dir=destino.parent, suffix=".sqlite3", delete=False) as tmp:
        temporario = Path(tmp.name)
    try:
        copia = dbmod.connect(temporario)
        try:
            conn.backup(copia)
            copia.execute("PRAGMA journal_mode=DELETE")
        finally:
            copia.close()
        os.link(temporario, destino)
    finally:
        temporario.unlink(missing_ok=True)


def auditar(caminho, salvar_copia=None):
    origem = Path(caminho).resolve(strict=True)
    destino = Path(salvar_copia).resolve() if salvar_copia else None
    if destino and (destino == origem or destino.exists()):
        raise ValueError("a copia deve ser um arquivo novo, diferente da origem")
    with tempfile.TemporaryDirectory(prefix="bundita-auditoria-", dir=caminhos.temporarios()) as pasta:
        copia = db.connect(str(Path(pasta, "radar.sqlite3")))
        try:
            fonte = dbmod.connect(origem.as_uri() + "?mode=ro", uri=True)
            try:
                fonte.backup(copia)
            finally:
                fonte.close()
            governanca.aplicar_migracoes(copia)
            antes = _resumo(copia)
            inventario_antes = _inventario(copia)
            resultado = dedup.gerar_candidatos(copia)
            inventario_depois = _inventario(copia)
            relatorio = {
                "regra": dedup.VERSAO_REGRA_PADRAO,
                "antes": antes, "depois": _resumo(copia),
                "registros": resultado["total_registros"],
                "candidatos_criados": len(resultado["criados"]),
                "candidatos_existentes": len(resultado["existentes"]),
                **_resumo_fila(copia),
                "registros_representantes": resultado["registros_representantes"],
                "observacoes_equivalentes_agrupadas": resultado["observacoes_equivalentes_agrupadas"],
                "pares_ja_associados": resultado["pares_ja_associados"],
                "decisoes_aplicadas_nesta_auditoria": 0,
                "conservacao": {
                    "inventario_original_inalterado": inventario_antes == inventario_depois,
                    "antes": inventario_antes, "depois": inventario_depois,
                    **_conservacao_consulta(copia),
                },
            }
            if destino:
                if (not relatorio["conservacao"]["inventario_original_inalterado"]
                        or relatorio["conservacao"]["marcacoes_nao_representadas"]):
                    raise ValueError("a auditoria de conservacao falhou; copia nao publicada")
                _salvar_copia(copia, destino)
            return relatorio
        finally:
            copia.close()


@operacao_local
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="banco existente, aberto somente para leitura")
    parser.add_argument("--salvar-copia", help="salva o banco auditado em arquivo NOVO para revisar a fila")
    args = parser.parse_args(argv)
    resultado = auditar(args.db, args.salvar_copia)
    print(json.dumps(resultado, ensure_ascii=False, indent=2, sort_keys=True))
    conservacao = resultado["conservacao"]
    return int(not conservacao["inventario_original_inalterado"] or bool(conservacao["marcacoes_nao_representadas"]))
