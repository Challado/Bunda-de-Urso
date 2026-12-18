"""Estima posições urbanas de cadastros do PSIE a partir dos endereços do IBGE."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
import re

from coletor.base import ColetorBase
from coletor.fontes import cnefe
from coletor.fontes.inmetro import ColetorINMETRO
from coletor.fontes.normalizacao import normalizar_tipo_radar
from core import db, geo_municipio
from core.contexto_api import operacao_local
from core.dedup import normalizar_texto
from .georreferenciar_oficiais import _aplicar_pontos


class ReferenciaCNEFE(ColetorBase):
    FONTE = {
        "nome": "IBGE - CNEFE (referência espacial)",
        "organizacao": "Instituto Brasileiro de Geografia e Estatística",
        "natureza": "oficial",
        "esfera": "federal",
        "url_institucional": cnefe.CATALOGO,
    }


_CADASTROS = """
WITH publicacoes AS (
    SELECT p.id, pf.payload_original,
           DENSE_RANK() OVER (PARTITION BY p.id ORDER BY a.baixado_em DESC, a.id DESC) AS recente
    FROM PONTO_FISCALIZACAO p
    JOIN VINCULO_REGISTRO_PONTO vp ON vp.ponto_id=p.id AND vp.decisao_id IS NULL
    JOIN REGISTRO_FONTE r ON r.id=vp.registro_id AND r.status_validacao='ok'
    JOIN PAYLOAD_FONTE pf ON pf.hash_registro=r.hash_registro
    JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
    JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
    JOIN FONTE f ON f.id=rf.fonte_id
    WHERE p.municipio_id=? AND p.posicao_id IS NULL
      AND p.removido_em IS NULL AND p.km IS NULL
      AND f.nome=?
)
SELECT m.nome, m.uf_sigla, p.id, p.payload_original FROM MUNICIPIO m
LEFT JOIN publicacoes p ON p.recente=1 WHERE m.codigo_ibge=? ORDER BY p.id
"""


def _enderecos(conn, ibge):
    candidatos = defaultdict(set)
    rows = db.query_all(conn, _CADASTROS, (ibge, ColetorINMETRO.FONTE["nome"], ibge))
    if not rows:
        raise ValueError(f"Município {ibge} ausente do cadastro IBGE")
    municipio, uf = rows[0]["nome"], rows[0]["uf_sigla"]
    nome = normalizar_texto(municipio)
    for row in rows:
        if row["id"] is None:
            continue
        bruto = json.loads(row["payload_original"])
        local = None
        if (normalizar_tipo_radar(bruto.get("TipoMedidor")) == "fixo"
                and normalizar_texto(bruto.get("Municipio")) == nome
                and normalizar_texto(bruto.get("SiglaUf")) == uf):
            local = cnefe.endereco(bruto.get("LocalVerificacao"))
        candidatos[row["id"]].add(local)
    validos = {pid: next(iter(locs)) for pid, locs in candidatos.items()
               if len(locs) == 1 and None not in locs}
    return municipio, uf, candidatos, validos


def executar(conn, ibge, *, aplicar=False):
    if not re.fullmatch(r"[0-9]{7}", ibge):
        raise ValueError("Informe o código IBGE de sete dígitos do município")
    nome, uf, candidatos, validos = _enderecos(conn, ibge)
    conn.rollback()  # não mantém a transação aberta durante o download do IBGE
    resultado = {"municipio_ibge": ibge, "municipio": nome, "uf": uf,
                 "cadastros": len(candidatos), "enderecos_utilizaveis": len(validos),
                 "estimados": 0, "gravados": 0, "pontos": []}
    if not validos:
        return resultado

    corpo, url = cnefe.baixar_municipio(ibge, uf)
    achados = cnefe.coordenadas(corpo, ibge, set(validos.values()))
    repetidos = Counter(validos.values())
    planos = [(pid, achados[e]) for pid, e in validos.items()
              if repetidos[e] == 1 and e in achados
              and geo_municipio.municipio_por_coordenada(*achados[e]) == ibge]
    resultado.update(estimados=len(planos), pontos=[f"P-{pid}" for pid, _ in planos], referencia=url)
    if not aplicar or not planos:
        return resultado

    coletor = ReferenciaCNEFE(conn=conn)
    coletor.RECURSO = {"nome": f"CNEFE 2022 - {nome}/{uf} ({ibge})", "url_recurso": url,
                       "formato_origem": "zip", "status_integracao": "ok",
                       "uf_publicacao_sigla": uf}
    _, recurso = coletor.garantir_referencias()
    execucao = coletor.iniciar_execucao(recurso)
    coletor._diario_coleta["origem"] = url
    try:
        with db.operacao_atomica(conn):
            artefato, _, _ = coletor.registrar_artefato(recurso, corpo, ".zip", "application/zip")
            referencia = coletor.registrar_registro(artefato, 0, ibge, {"url": url, "municipio_ibge": ibge})
            conn.execute("UPDATE REGISTRO_FONTE SET status_validacao='documental' WHERE id=?", (referencia,))
            if db.e_postgres(conn):
                fonte_psie = db.scalar(conn, "SELECT id FROM FONTE WHERE nome=?", (ColetorINMETRO.FONTE["nome"],))
                conn.execute("SELECT pg_advisory_xact_lock(1919247471, ?)", (fonte_psie,))
            _, _, _, atuais = _enderecos(conn, ibge)
            repetidos = Counter(atuais.values())
            confirmados = [(pid, pos) for pid, pos in planos
                           if atuais.get(pid) == validos[pid] and repetidos[validos[pid]] == 1]
            qualidade = db.domain_id(conn, "QUALIDADE_POSICAO", "inferida")
            resultado["gravados"] = _aplicar_pontos(
                conn, confirmados, qualidade, referencia, "Endereço do PSIE estimado pelo CNEFE/IBGE",
                vincular_fonte=False)
    except Exception as exc:
        coletor.encerrar_execucao(execucao, "erro", erro_codigo=type(exc).__name__, erro_detalhe=str(exc)[:500])
        raise
    coletor.encerrar_execucao(execucao, "documentado", artefato_id=artefato, linhas_recebidas=1,
                              linhas_validas=1, registros_alterados=resultado["gravados"])
    return resultado


@operacao_local
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--municipio", required=True, help="Código IBGE de sete dígitos")
    parser.add_argument("--aplicar", action="store_true", help="Grava as posições estimadas")
    args = parser.parse_args(argv)
    with closing(db.connect_existing()) as conn:
        resultado = executar(conn, args.municipio, aplicar=args.aplicar)
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    return 0
