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
from core.leitura_sql import Leitura
from core.contexto_api import operacao_local
from core import db as dbmod


def _incluir_resumo(q):
    q.incluir("resumo", """
            SELECT r.versao, e.estado, COALESCE(t.nivel,'desconhecido') AS nivel, COUNT(*) AS quantidade
            FROM CANDIDATO_DUPLICIDADE c
            JOIN CANDIDATO_DUPLICIDADE_ESTADO e ON e.id=c.id
            JOIN REGRA_DEDUPLICACAO r ON r.id=c.regra_id
            LEFT JOIN TRIAGEM_CANDIDATO t ON t.candidato_id=c.id
            GROUP BY r.versao, e.estado, COALESCE(t.nivel,'desconhecido')""", "versao estado nivel quantidade")


def _resumo(linhas):
    regras = {}
    for linha in linhas:
        versao, estado, nivel, quantidade = linha.values()
        regra = regras.setdefault(versao, {"total": 0, "por_estado": collections.Counter(),
                                          "por_nivel": collections.Counter()})
        regra["total"] += quantidade
        regra["por_estado"][estado] += quantidade
        regra["por_nivel"][nivel] += quantidade
    return regras


##-- BUNDITA DE URSO #{20} -- Reduzir candidatos nao comprova conservar os registros e as marcacoes originais. ##
CAMPOS = {
    "REGISTRO_FONTE": "id artefato_id numero_ordem identificador_na_fonte hash_registro status_validacao",
    "POSICAO_GEOGRAFICA": "id latitude longitude precisao_metros qualidade_posicao_id metodo_obtencao registro_fonte_id",
    "PONTO_FISCALIZACAO": "id posicao_id endereco_id municipio_id via_id km tipo_pista situacao_operacional_id inicio_operacao data_inativacao observacoes",
    "EQUIPAMENTO": "id modelo_id tipo_radar_id numero_serie ano_fabricacao observacoes",
    "FAIXA_FISCALIZACAO": "id ponto_id numero_faixa sentido_id sentido_original descricao",
    "INSTALACAO": "id ponto_id equipamento_id funcao_equipamento_id situacao_operacional_id inicio_em fim_em data_inicio_autuacao data_inicio_educativo observacoes",
    "LIMITE_VELOCIDADE": "id ponto_id faixa_id categoria_veiculo_id velocidade_kmh vigencia_inicio vigencia_fim registro_fonte_id",
    "REGIME_FISCALIZACAO": "id ponto_id modalidade_id tipo_medicao_id situacao_operacional_id inicio_em fim_em fonte_registro_id",
    "VERIFICACAO_METROLOGICA": "id equipamento_id tipo_verificacao_id resultado_id orgao_executor_id data_verificacao validade_ate numero_certificado norma_aplicada observacoes registro_fonte_id",
}


def _campos(publicacao):
    campos = CAMPOS.copy()
    if publicacao:
        campos["PONTO_FISCALIZACAO"] += " procedencia verificacao_status removido_em removido_por motivo_remocao"
    return campos


def _inventario(conn):
    return _fotografia(conn)["inventario"]


def _fotografia(conn, *, depois=False):
    q = Leitura(conn)
    publicacao = db.publicacao(conn)
    tabelas = _campos(publicacao)
    for tabela, campos in tabelas.items():
        q.incluir(tabela, f"SELECT * FROM {tabela} ORDER BY id", campos)
    _incluir_resumo(q)
    if depois:
        _incluir_fila(q)
        _incluir_conservacao(q, publicacao)
    assinaturas = {t: hashlib.sha256() for t in tabelas}
    totais = collections.Counter()
    demais = collections.defaultdict(list)
    for nome, linha in q.iterar():
        if nome in assinaturas:
            assinaturas[nome].update(json.dumps(list(linha.values()), ensure_ascii=False, default=repr).encode("utf-8"))
            assinaturas[nome].update(b"\n")
            totais[nome] += 1
        else:
            demais[nome].append(linha)
    return {"inventario": {t: {"registros": totais[t], "sha256": h.hexdigest()} for t,h in assinaturas.items()},
            "resumo": _resumo(demais["resumo"]), "fila": _resumo_fila(demais["fila"]),
            "conservacao": _conservacao_consulta(demais["projecoes"])}


def _incluir_conservacao(q, publicacao):
    consultas._identidades(q, publicacao)
    filtros = ["pos.latitude IS NOT NULL", "pos.longitude IS NOT NULL", *consultas._visibilidade(publicacao)]
    consultas._resolver_pontos(q, filtros, [], publicacao, auditar=True)
    q.incluir("projecoes", """
        SELECT r.*,pos.latitude AS lat_projetada,pos.longitude AS lon_projetada FROM resolvidos r
        LEFT JOIN PONTO_FISCALIZACAO p ON p.id=r.id LEFT JOIN POSICAO_GEOGRAFICA pos ON pos.id=p.posicao_id
        ORDER BY r.original
    """, "original latitude longitude id lat_projetada lon_projetada")


def _conservacao_consulta(rows):
    perdas, explicitas = [], 0
    for row in rows:
        if row["id"] is None:
            explicitas += 1
        elif consultas._linha_canonica(row) != (row["latitude"], row["longitude"]):
            perdas.append("P-%d" % row["original"])
    return {"marcacoes_com_gps_examinadas": len(rows),
            "ocultacoes_explicitas_de_aliases": explicitas,
            "marcacoes_nao_representadas": perdas}


##-- BUNDITA DE URSO #{4} -- Comparar uma nova regra nao deve sobrescrever fila historica ou banco de producao. ##
##-- BUNDITA DE URSO #{26} -- A fila precisa informar quantas propostas cabem em cada escopo e quantas sao apenas diagnostico. ##
def _incluir_fila(q):
    sql, params = dedup._sql_candidatos(q.conn, estado="pendente")
    q.incluir("fila", f"""
        WITH revisao AS ({sql}), pendentes AS (
            SELECT COUNT(*) AS total FROM CANDIDATO_DUPLICIDADE c
            JOIN CANDIDATO_DUPLICIDADE_ESTADO e ON e.id=c.id
            JOIN REGRA_DEDUPLICACAO r ON r.id=c.regra_id WHERE e.estado='pendente' AND r.versao=?
        ), origens AS (
            SELECT r.id,f.fonte_id FROM REGISTRO_FONTE r JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
            JOIN RECURSO_FONTE f ON f.id=a.recurso_id
        )
        SELECT p.total,COUNT(r.id) AS n,r.feito_ponto,r.feito_equipamento,
               CASE WHEN a.fonte_id=b.fonte_id THEN 'mesma_fonte' ELSE 'fontes_distintas' END AS origem
        FROM pendentes p LEFT JOIN revisao r ON 1=1 LEFT JOIN origens a ON a.id=r.registro_a_id
        LEFT JOIN origens b ON b.id=r.registro_b_id
        GROUP BY p.total,r.feito_ponto,r.feito_equipamento,origem
    """, "total n feito_ponto feito_equipamento origem", [*params, dedup.VERSAO_REGRA_PADRAO])


def _resumo_fila(linhas):
    por_escopo = collections.Counter()
    por_origem = collections.Counter()
    total = revisao = 0
    for r in linhas:
        total = r["total"]
        n = r["n"]
        if n:
            revisao += n
            por_origem[r["origem"]] += n
            for tipo in ("ponto", "equipamento"):
                if r["feito_" + tipo] == 0:
                    por_escopo[tipo] += n
            if r["feito_ponto"] == r["feito_equipamento"] == 0:
                por_escopo["ambos"] += n
    return {"fila_vigente_pendente": revisao, "diagnosticos_pendentes": total - revisao,
            "propostas_por_escopo": dict(por_escopo), "propostas_por_origem": dict(por_origem)}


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
            antes = _fotografia(copia)
            inventario_antes = antes["inventario"]
            resultado = dedup.gerar_candidatos(copia)
            depois = _fotografia(copia, depois=True)
            inventario_depois = depois["inventario"]
            relatorio = {
                "regra": dedup.VERSAO_REGRA_PADRAO,
                "antes": antes["resumo"], "depois": depois["resumo"],
                "registros": resultado["total_registros"],
                "candidatos_criados": len(resultado["criados"]),
                "candidatos_existentes": len(resultado["existentes"]),
                **depois["fila"],
                "registros_representantes": resultado["registros_representantes"],
                "observacoes_equivalentes_agrupadas": resultado["observacoes_equivalentes_agrupadas"],
                "pares_ja_associados": resultado["pares_ja_associados"],
                "decisoes_aplicadas_nesta_auditoria": 0,
                "conservacao": {
                    "inventario_original_inalterado": inventario_antes == inventario_depois,
                    "antes": inventario_antes, "depois": inventario_depois,
                    **depois["conservacao"],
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
