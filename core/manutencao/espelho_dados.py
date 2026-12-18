"""Exporta os metadados e o backup do banco ativo para o sincronizador local."""
import argparse
from contextlib import closing
import json
from pathlib import Path

from core import caminhos, db
from core.leitura_sql import Leitura
from core.contexto_api import operacao_local

CONTAGENS = (
    "PONTO_FISCALIZACAO", "REGISTRO_FONTE", "EQUIPAMENTO",
    "POSICAO_GEOGRAFICA", "CANDIDATO_DUPLICIDADE", "DECISAO_DUPLICIDADE",
    "RADAR_ALTERACAO", "SUBMISSAO_PUBLICA", "TRECHO_ELEGIVEL",
)


def _incluir_retrato(q):
    totais = ",".join(f"(SELECT COUNT(*) FROM {t}) AS {t}" for t in CONTAGENS)
    q.incluir("retrato", f"""
        SELECT s.id AS snapshot_id,s.identificador_versao AS snapshot_versao,{totais},
               a.*, (SELECT COUNT(*) FROM EXECUCAO_COLETA) AS execucoes
        FROM (SELECT COUNT(*) AS artefatos, COALESCE(MAX(id),0) AS artefato_max_id,
                     COALESCE(SUM(bytes_arquivo),0) AS artefato_bytes FROM ARTEFATO_COLETA_DETALHE) a
        LEFT JOIN (SELECT id,identificador_versao FROM SNAPSHOT_PUBLICADO ORDER BY id DESC LIMIT 1) s ON 1=1
    """, "snapshot_id snapshot_versao " + " ".join(CONTAGENS).lower()
        + " artefatos artefato_max_id artefato_bytes execucoes")


def _retrato(row):
    return {**{t: row[t.lower()] for t in CONTAGENS},
            **{k: row[k] for k in ("snapshot_id","snapshot_versao","artefatos","artefato_max_id","execucoes")},
            "artefato_bytes": int(row["artefato_bytes"])}


def retrato(conn):
    return consultar(conn, historico=False)["retrato"]


def consultar(conn, *, historico=True):
    q = Leitura(conn)
    _incluir_retrato(q)
    if historico:
        q.incluir("brutos", """
            SELECT a.id,a.hash_sha256,a.caminho_cache,a.bytes_arquivo,a.baixado_em,
                   a.tipo_mime,a.recurso_id,r.nome AS recurso,f.nome AS fonte,
                   (SELECT MIN(e.execucao_id) FROM EXECUCAO_ARTEFATO e WHERE e.artefato_id=a.id) AS execucao
            FROM ARTEFATO_COLETA_DETALHE a JOIN RECURSO_FONTE r ON r.id=a.recurso_id
            JOIN FONTE f ON f.id=r.fonte_id
            WHERE f.nome NOT IN ('Bundita de Urso - A base do Bunda de urso',
                                  'Contribuicoes publicas do Bunda de Urso')
            ORDER BY a.id
        """, "id hash_sha256 caminho_cache bytes_arquivo baixado_em tipo_mime recurso_id recurso fonte execucao")
        q.incluir("execucoes", """
            SELECT e.id,f.nome AS fonte,e.recurso_id,e.iniciada_em,e.terminada_em,
                   e.status,e.http_status,e.tentativas,e.linhas_recebidas,
                   e.linhas_validas,e.linhas_rejeitadas,e.registros_criados,
                   e.registros_alterados,e.erro_codigo,e.erro_detalhe,e.artefato_id
            FROM EXECUCAO_COLETA_DETALHE e JOIN RECURSO_FONTE r ON r.id=e.recurso_id
            JOIN FONTE f ON f.id=r.fonte_id
            WHERE f.nome NOT IN ('Bundita de Urso - A base do Bunda de urso',
                                  'Contribuicoes publicas do Bunda de Urso')
            ORDER BY e.id
        """, "id fonte recurso_id iniciada_em terminada_em status http_status tentativas linhas_recebidas linhas_validas linhas_rejeitadas registros_criados registros_alterados erro_codigo erro_detalhe artefato_id")
    linhas = q.executar()
    resultado = {"retrato": _retrato(linhas["retrato"][0])}
    if historico:
        resultado.update(brutos=linhas["brutos"], execucoes=linhas["execucoes"])
    return resultado


@operacao_local
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", help="nome de saída no diretório privado de backups")
    args = parser.parse_args(argv)
    with closing(db.connect_readonly(caminhos.banco())) as conn:
        resultado = {"motor": caminhos.motor_banco(), **consultar(conn, historico=not args.backup),
                     "dados_dir": caminhos.data_dir(), "raw": caminhos.bruto(),
                     "clone": caminhos.sync_clone()}
    if args.backup:
        import re

        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", args.backup):
            parser.error("Informe um nome de arquivo válido, sem extensão.")
        pasta = Path(caminhos.dentro_dados("backups/espelho-dados", "backup do espelho"))
        pasta.mkdir(parents=True, mode=0o700, exist_ok=True)
        resultado["backup"] = str(db.backup_operacional(pasta, args.backup, espelho=True))
        resultado["anonimizado"] = True
    print(json.dumps(resultado, ensure_ascii=False))
    return 0
