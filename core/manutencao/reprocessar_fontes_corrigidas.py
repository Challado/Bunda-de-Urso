"""Reprocessa o cache das correcoes documentais/PRF sem rede ou recriar a base."""
import argparse
import hashlib
import json
from pathlib import Path

from coletor.agenda import AGENDA_PADRAO
from core import atualizacoes, config, db, caminhos
from core.contexto_api import operacao_local


def _ultimos(conn):
    alvos = [(chave, cfg["conector"]) for chave, cfg in AGENDA_PADRAO.items()
             if cfg["conector"].MODO_COLETA == "documental" or chave == "prf_fixos"]
    if not alvos:
        return
    valores = ",".join("(CAST(? AS TEXT),CAST(? AS TEXT),CAST(? AS TEXT),CAST(? AS INTEGER))"
                       for _ in alvos)
    parametros = [valor for chave, classe in alvos for valor in
                  (chave, classe.FONTE["nome"], classe.RECURSO["nome"], int(classe.MODO_COLETA == "documental"))]
    linhas = db.query_all(conn, f"""
        WITH agenda(chave,fonte,recurso,documental) AS (VALUES {valores}),
        ultimos AS (
            SELECT g.chave,g.documental,a.id,a.hash_sha256,a.caminho_cache
            FROM agenda g JOIN FONTE f ON f.nome=g.fonte
            JOIN RECURSO_FONTE rf ON rf.fonte_id=f.id AND rf.nome=g.recurso
            JOIN ARTEFATO_COLETA a ON a.id=(SELECT MAX(id) FROM ARTEFATO_COLETA WHERE recurso_id=rf.id)
        )
        SELECT u.*, r.payload_original, r.id AS registro FROM ultimos u
        LEFT JOIN REGISTRO_FONTE_DETALHE r ON r.artefato_id=u.id AND (
            (u.documental=1 AND COALESCE(r.status_validacao,'')<>'documental') OR
            (u.documental=0 AND NOT EXISTS (SELECT 1 FROM VINCULO_REGISTRO_PONTO v WHERE v.registro_id=r.id)))
        ORDER BY u.chave,r.id
    """, parametros)
    from itertools import groupby
    por_chave = {k: list(g) for k, g in groupby(linhas, key=lambda r: r["chave"])}
    for chave, classe in alvos:
        if chave in por_chave:
            yield chave, classe, por_chave[chave]


def reprocessar(conn):
    resultados = []
    for chave, classe, rows in _ultimos(conn):
        artefato = rows[0]
        documental = bool(artefato["documental"])
        coletor = classe(conn=conn)
        pendente = any(r["registro"] is not None and (documental or
                       coletor.normalizar(0, json.loads(r["payload_original"])) is not None) for r in rows)
        if not pendente:
            resultados.append(dict(fonte=chave, estado='ja_corrigido'))
            continue
        try:
            arquivo = Path(caminhos.dentro_dados(artefato['caminho_cache'], 'artefato.caminho_cache'))
            if not arquivo.is_file():
                resultados.append(dict(fonte=chave, estado='pendente', motivo='Cache ausente; aguarda a proxima coleta da origem.'))
                continue
            if hashlib.sha256(arquivo.read_bytes()).hexdigest() != artefato['hash_sha256']:
                raise ValueError('Hash do cache diverge do artefato original; arquivo nao reprocessado.')
            resumo = coletor.sincronizar(str(arquivo), publicar=not documental)
            resultados.append(dict(fonte=chave, estado=resumo.get('status', 'sem_mudanca'),
                                   origem='cache_local', resumo={k:v for k,v in resumo.items() if k not in ('detalhes','cache')}))
        except Exception as exc:
            resultados.append(dict(fonte=chave, estado='erro', motivo=str(exc)))
    return resultados


@operacao_local
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    with atualizacoes.acompanhar('reprocessar_fontes_corrigidas') as diario:
        if not db.postgres_ativo() and not Path(config.DB_PATH).is_file():
            raise FileNotFoundError('Banco existente nao encontrado; reprocessamento recusado sem criar uma base vazia.')
        conn = db.connect(config.DB_PATH)
        try:
            fontes = reprocessar(conn)
        finally:
            conn.close()
        falhou = any(r['estado'] == 'erro' for r in fontes)
        diario.terminar(1 if falhou else 0, fontes=fontes)
    print(json.dumps(atualizacoes.limpar(dict(sucesso=not falhou, fontes=fontes)),ensure_ascii=False,indent=2))
    return 1 if falhou else 0
