"""Prepara a base da aplicacao pela API local, preservando bases existentes."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import tempfile

from coletor.fontes.cadastros_publicos import ColetorDERES
from core import config, db, governanca, identidade_coleta
from core.contexto_api import operacao_local
from core.manutencao.corrigir_coordenadas_brasil import reparar


def _atualizar_exportacao(resultado, banco):
    if banco == config.DB_PATH and (resultado['pontos'] or resultado['trechos']):
        from core import dump_radares
        if dump_radares.arquivo().exists():
            # O cron regenera o arquivo atomicamente na próxima rodada.
            os.utime(dump_radares.arquivo(), (1, 1))


def _recuperar_recoletas(conn, banco):
    for somente_local_inmetro in (False, True):
        resultado = identidade_coleta.recuperar(conn, somente_local_inmetro=somente_local_inmetro)
        print('Locais do Inmetro:' if somente_local_inmetro else 'Recoletas:', resultado)
        _atualizar_exportacao(resultado, banco)


@operacao_local
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=config.DB_PATH)
    parser.add_argument("--origem", help="snapshot existente; copiado apenas se a base destino nao existir")
    args = parser.parse_args(argv)
    if db.postgres_ativo():
        if args.origem:
            parser.error("Use o migrador PostgreSQL para copiar um SQLite.")
        with closing(db.connect_existing(args.db)) as conn:
            governanca.atualizar_esquema_postgres(conn)
            print("Coordenadas revisadas:", reparar(conn))
            _recuperar_recoletas(conn, args.db)
            municipios = ColetorDERES(conn=conn).completar_municipios()
            if municipios:
                print(f"DER-ES: {municipios} município(s) recuperado(s) nos pontos existentes.")
        print("Base PostgreSQL preparada.")
        return 0
    destino = Path(args.db).resolve()
    destino.parent.mkdir(parents=True, exist_ok=True)
    if args.origem and not destino.exists():
        origem = Path(args.origem).resolve(strict=True)
        with tempfile.NamedTemporaryFile(dir=destino.parent, suffix=".sqlite3", delete=False) as f:
            temporario = Path(f.name)
        try:
            with closing(db.connect_readonly(origem)) as fonte, closing(db.connect(temporario)) as copia:
                fonte.backup(copia)
                copia.execute("PRAGMA journal_mode=DELETE")
            # Nao sobrescreve base criada em paralelo.
            os.link(temporario, destino)
        finally:
            temporario.unlink(missing_ok=True)
    with closing(db.connect(destino)) as conn:
        governanca.garantir_esquema(conn)
        print("Coordenadas revisadas:", reparar(conn))
        _recuperar_recoletas(conn, args.db)
        municipios = ColetorDERES(conn=conn).completar_municipios()
        if municipios:
            print(f"DER-ES: {municipios} município(s) recuperado(s) nos pontos existentes.")
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Falha na integridade da base")
        print("Base preparada: %s" % destino)
    return 0
