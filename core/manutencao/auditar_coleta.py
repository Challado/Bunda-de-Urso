#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Monitor POS-COLETA da cobertura: municipio e posicao, por fonte.

Rodado depois de cada coleta (ou por cron / heartbeat), mede por fonte:
  - pontos totais;
  - quantos com municipio resolvido (cobertura de municipio);
  - quantos com posicao geografica (cobertura de posicao).

Compara com um baseline versionado (``config/cobertura_fontes.json``) e
ALERTA quando:
  - aparece uma FONTE NOVA (coleta nova entrando); ou
  - a cobertura de municipio ou de posicao de uma fonte CAI (regressao).

Nao grava no banco. Sai com codigo 1 quando ha alerta, para o cron avisar.

Uso:
  python3 tools/auditar_coleta.py [--db CAMINHO] [--tolerancia 1.0]
  python3 tools/auditar_coleta.py --atualizar-baseline
"""
import argparse
import json
import os
import sys


from core.config import ROOT                      # noqa: E402
from core.contexto_api import operacao_local
from core import db as dbmod
from core import caminhos  # caminhos so pela porta unica

DB_PADRAO = caminhos.banco()
BASELINE_PADRAO = os.path.join(ROOT, "config", "cobertura_fontes.json")
MINIMO_PADRAO = os.path.join(ROOT, "config", "cobertura_minima.json")

# O vínculo de menor registro fornece uma única origem por ponto, mesmo
# após consolidações. Agregue os vínculos antes de juntar os nomes.
SQL_PONTOS = """
WITH primeira AS (
    SELECT ponto_id,MIN(registro_id) AS registro_id
    FROM VINCULO_REGISTRO_PONTO GROUP BY ponto_id
)
SELECT COALESCE(NULLIF(f.nome,''),'(sem fonte)') AS fonte,COUNT(*) AS pontos,
       COUNT(p.municipio_id) AS municipio,COUNT(p.posicao_id) AS posicao
FROM PONTO_FISCALIZACAO p
LEFT JOIN primeira v ON v.ponto_id=p.id
LEFT JOIN REGISTRO_FONTE r ON r.id=v.registro_id
LEFT JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
LEFT JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
LEFT JOIN FONTE f ON f.id=rf.fonte_id
GROUP BY COALESCE(NULLIF(f.nome,''),'(sem fonte)') ORDER BY fonte
"""


def medir(conn):
    """-> {fonte: {pontos, municipio, posicao, pct_municipio, pct_posicao}}."""
    por = {r["fonte"]: {k: r[k] for k in ("pontos", "municipio", "posicao")}
           for r in conn.execute(SQL_PONTOS)}
    for d in por.values():
        n = d["pontos"] or 1
        d["pct_municipio"] = round(100.0 * d["municipio"] / n, 2)
        d["pct_posicao"] = round(100.0 * d["posicao"] / n, 2)
    return por


def comparar(atual, baseline, tolerancia):
    """Lista de alertas (strings). Sem baseline: nao alerta (so informa)."""
    alertas = []
    if not baseline:
        return alertas
    for fonte, d in sorted(atual.items()):
        b = baseline.get(fonte)
        if b is None:
            alertas.append("FONTE NOVA: %s (%d pontos)" % (fonte, d["pontos"]))
            continue
        for campo in ("pct_municipio", "pct_posicao"):
            queda = b.get(campo, 0.0) - d[campo]
            if queda > tolerancia:
                alertas.append(
                    "%s: cobertura de %s caiu %.2f -> %.2f (%.2f p.p.)"
                    % (fonte, campo.replace("pct_", ""), b.get(campo, 0.0),
                       d[campo], queda))
    return alertas


def minimos_de(atual):
    """-> pisos de cobertura por fonte a partir de uma medicao.

    Congela o estado atual como "minimo esperado": o teste por fonte
    (``tests/test_cobertura_fontes.py``) quebra quando a cobertura de uma
    fonte cai abaixo disso. Atualizar e um ato DELIBERADO
    (``--atualizar-minimos``), nao um efeito colateral da coleta.
    """
    return {f: {"pct_municipio": d["pct_municipio"],
                "pct_posicao": d["pct_posicao"]}
            for f, d in atual.items()}


@operacao_local
def main(argv=None):
    ap = argparse.ArgumentParser(description="Monitor pos-coleta da cobertura.")
    ap.add_argument("--db", default=DB_PADRAO)
    ap.add_argument("--baseline", default=BASELINE_PADRAO)
    ap.add_argument("--tolerancia", type=float, default=1.0,
                    help="queda em p.p. que dispara alerta (padrao 1.0)")
    ap.add_argument("--atualizar-baseline", action="store_true",
                    help="grava o estado atual como novo baseline")
    ap.add_argument("--atualizar-minimos", action="store_true",
                    help="grava os pisos de cobertura (config/cobertura_minima.json)")
    args = ap.parse_args(argv)

    if not dbmod.postgres_ativo() and not os.path.exists(args.db):
        print("ERRO: banco nao encontrado: %s" % args.db, file=sys.stderr)
        return 2

    conn = dbmod.connect_readonly(args.db)
    try:
        atual = medir(conn)
    finally:
        conn.close()

    baseline = None
    if os.path.exists(args.baseline):
        with open(args.baseline, encoding="utf-8") as f:
            baseline = json.load(f)

    if args.atualizar_baseline:
        os.makedirs(os.path.dirname(args.baseline), exist_ok=True)
        with open(args.baseline, "w", encoding="utf-8") as f:
            json.dump(atual, f, ensure_ascii=False, indent=2, sort_keys=True)
        print("baseline atualizado: %s" % args.baseline)

    if args.atualizar_minimos:
        os.makedirs(os.path.dirname(MINIMO_PADRAO), exist_ok=True)
        with open(MINIMO_PADRAO, "w", encoding="utf-8") as f:
            json.dump(minimos_de(atual), f, ensure_ascii=False, indent=2,
                      sort_keys=True)
        print("pisos de cobertura atualizados: %s" % MINIMO_PADRAO)

    alertas = comparar(atual, baseline, args.tolerancia)

    print("cobertura por fonte (%d fontes):" % len(atual))
    for fonte, d in sorted(atual.items(), key=lambda x: -x[1]["pontos"]):
        print("  %-42s pontos=%-6d municipio=%6.2f%%  posicao=%6.2f%%"
              % (fonte, d["pontos"], d["pct_municipio"], d["pct_posicao"]))
    if alertas:
        print("\nALERTAS (%d):" % len(alertas))
        for a in alertas:
            print("  ! %s" % a)
        return 1
    print("\nsem alertas.")
    return 0
