"""Desempate do MapaRadar junto de ponto oficial por api.pse, com simulacao e backup."""
import argparse
from contextlib import closing
import datetime
import json
from pathlib import Path

from core import caminhos, cruzamentos, db
from core.contexto_api import operacao_local

# Só sugestões ainda sem decisão entram. A regra confere o restante.
PENDENTES = """
    SELECT DISTINCT cp.ponto_colaborativo_id FROM CORRESPONDENCIA_PONTO cp
    JOIN PONTO_FISCALIZACAO p ON p.id=cp.ponto_colaborativo_id
    WHERE cp.resolvido_em IS NULL AND p.procedencia='colaborativo' AND p.removido_em IS NULL
      AND COALESCE(p.verificacao_status,'')<>'desabilitado'
"""


@operacao_local
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default=caminhos.banco())
    parser.add_argument('--aplicar', action='store_true', help='grava apos backup; padrao simula')
    parser.add_argument('--pares', action='store_true', help='lista cada par resolvido')
    args = parser.parse_args(argv)
    with closing(db.connect_existing(args.db)) as conn:
        backup = None
        if args.aplicar:
            pasta = Path(caminhos.data_dir()) / 'backups' / 'desempate'
            pasta.mkdir(parents=True, exist_ok=True, mode=0o700)
            ts = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            backup = db.backup_operacional(pasta, ts, args.db)
        try:
            ids = [r[0] for r in conn.execute(PENDENTES)]
            resumo = cruzamentos.desempatar(conn, ids, aplicar=args.aplicar)
            if args.aplicar:
                db.confirmar_publicacao(conn, bool(resumo["unidos"]))
            else:
                conn.rollback()
        except BaseException:
            conn.rollback()
            raise
    if not args.pares:
        del resumo["pares"]
    print(json.dumps(dict(resumo, raio_metros=cruzamentos.DESEMPATE_RAIO_M,
                          isolamento_metros=cruzamentos.DESEMPATE_ISOLAMENTO_M,
                          modo='aplicado' if args.aplicar else 'simulacao',
                          backup=str(backup) if backup else None), ensure_ascii=False))
    return 0
