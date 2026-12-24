"""Coleta auxiliar e histórico local por UF para o painel de status."""
from contextlib import closing
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import time

from coletor import http, politica_http
from core import atualizacoes, caminhos, cruzamentos, db, governanca
from core.domains import UFS
from core.manutencao import extrair_maparadar

INTERVALO = 53 * 60
SIGLAS = tuple(sorted(dict(UFS)))
PASTA = "fontes-auxiliares/maparadar"
TENTATIVAS_NO_PAINEL = 10


def _arquivo(nome):
    return Path(caminhos.dentro_dados(f"{PASTA}/{nome}", "dados das fontes auxiliares"))


def _iso(instante):
    return dt.datetime.fromtimestamp(instante, dt.timezone.utc).isoformat()


def _ler_estado(arquivo):
    try:
        estado = json.loads(arquivo.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"indice": 0, "proxima": None, "ufs": {}}
    if (not isinstance(estado, dict) or type(estado.get("indice")) is not int
            or not 0 <= estado["indice"] < len(SIGLAS)
            or type(estado.get("proxima")) is not int
            or not isinstance(estado.get("ufs"), dict)
            or any(uf not in SIGLAS or not isinstance(local, dict)
                   or not isinstance(local.get("ultima_tentativa"), dict)
                   or "estado" not in local["ultima_tentativa"]
                   or not isinstance(local.get("historico", []), list)
                   for uf, local in estado["ufs"].items())):
        raise ValueError("Histórico auxiliar em formato inválido.")
    return estado


def habilitado():
    return caminhos.inteiro("maparadar", "habilitado") == 1


def status():
    """Resume os resultados do disco sem abrir os arquivos de marcadores."""
    try:
        estado = _ler_estado(_arquivo("estado.json"))
        erro = None
    except (OSError, ValueError):
        estado = {"indice": 0, "proxima": None, "ufs": {}}
        erro = "Histórico das coletas auxiliares indisponível."
    ufs = []
    for i, uf in enumerate(SIGLAS):
        salvo = estado["ufs"].get(uf, {})
        ultima = salvo.get("ultima_tentativa", {})
        proxima = estado["proxima"]
        if proxima is not None:
            proxima = _iso(proxima + ((i - estado["indice"]) % len(SIGLAS)) * INTERVALO)
        ufs.append({
            "uf": uf,
            "pagina": f"{extrair_maparadar.ORIGEM}/{uf.lower()}/",
            "estado": ultima.get("estado", "nunca_coletado") if erro is None else "indisponivel",
            "proxima_coleta": proxima,
            "total_rejeitados": ultima.get("total_rejeitados"),
            "ultima_tentativa": ultima or None,
            "ultimo_sucesso": salvo.get("ultimo_sucesso"),
            "historico": salvo.get("historico", []),
        })
    return [{"nome": "MapaRadar", "intervalo_segundos": INTERVALO, "erro": erro, "habilitado": habilitado(), "ufs": ufs}]


def _concluir(estado, uf, tentativa):
    local = estado["ufs"][uf]
    local["ultima_tentativa"] = tentativa
    local["historico"] = [tentativa, *local.get("historico", [])][:TENTATIVAS_NO_PAINEL]
    if tentativa["estado"] == "ok" or (tentativa["estado"] == "parcial" and "ingestao" in tentativa):
        local["ultimo_sucesso"] = tentativa


def _persistir_conclusao(arquivo, estado, uf, tentativa):
    _concluir(estado, uf, tentativa)
    atualizacoes._atomico(arquivo, estado)
    atualizacoes.registrar("fontes_auxiliares", {"fonte": "MapaRadar", "recurso": uf, "uf": uf, **tentativa},
                          fonte="auxiliar:maparadar:" + uf)


def _ingerir(uf, pontos, bruto):
    from coletor.fontes.maparadar import ColetorMapaRadar

    radares = [p for p in pontos if p["tipo_codigo"] in extrair_maparadar.TIPOS_RADAR]
    with closing(db.connect()) as conn:
        governanca.garantir_esquema(conn)
        resultado = ColetorMapaRadar(uf, conn=conn).ingerir_registros(radares, bruto, publicar=True)
        # Reconsulta também artefatos já ingeridos caso a tentativa anterior tenha
        # sido interrompida entre o commit da coleta e o envio das sugestões.
        ids = db.query_all(conn, """
            SELECT DISTINCT vp.ponto_id FROM REGISTRO_FONTE r
            JOIN VINCULO_REGISTRO_PONTO vp ON vp.registro_id=r.id AND vp.decisao_id IS NULL
            JOIN PONTO_FISCALIZACAO p ON p.id=vp.ponto_id
            WHERE r.artefato_id=? AND p.procedencia='colaborativo'
              AND p.removido_em IS NULL AND p.verificacao_status<>'desabilitado'
        """, (resultado["artefato_id"],))
        for (ponto_id,) in ids:
            cruzamentos.cruzar(conn, ponto_id, {"rotulo": "MapaRadar"}, auditar=False)
        conn.commit()
        saida = {"estado": resultado["status"], **{campo: resultado[campo] for campo in
                 ("criados", "atualizados", "rejeitados", "ignorados")}}
        # A coleta e as sugestões já estão gravadas. Uma falha no desempate
        # não desfaz a leitura da UF; fica registrada para o operador.
        try:
            desempate = cruzamentos.desempatar(conn, [ponto_id for (ponto_id,) in ids])
            # O desempate muda o que é público depois do snapshot da coleta.
            db.confirmar_publicacao(conn, bool(desempate["unidos"]))
            saida["desempatados"] = desempate["unidos"]
        except Exception as exc:
            conn.rollback()
            # O resultado da leitura é público. O detalhe fica no registro interno.
            saida["desempate_erro"] = "Falha no desempate automático."
            atualizacoes.registrar("auxiliares.erro", {"uf": uf, "estado": "erro", "etapa": "desempate",
                                                      "erro": str(exc)})
        return saida


def _coletar(arquivo_estado, estado, inicio):
    uf = SIGLAS[estado["indice"]]
    tentativa = {"estado": "em_andamento", "iniciada_em": _iso(inicio), "url_dados": None}
    estado["ufs"].setdefault(uf, {})["ultima_tentativa"] = tentativa
    estado["indice"] = (estado["indice"] + 1) % len(SIGLAS)
    estado["proxima"] = inicio - inicio % 60 + INTERVALO
    atualizacoes._atomico(arquivo_estado, estado)

    def registrar_url(url):
        tentativa["url_dados"] = url

    bruto = []
    try:
        with politica_http.fonte("maparadar"):
            resultado = extrair_maparadar.extrair(uf, ao_descobrir=registrar_url, ao_baixar=bruto.append)
        tentativa.update(
            estado=resultado["estado"] if resultado["total_marcadores"] else "sem_dados",
            url_dados=resultado["url_dados"],
            total_marcadores=resultado["total_marcadores"],
            total_por_tipo=resultado["total_por_tipo"],
            total_rejeitados=len(resultado["rejeitados"]),
        )
        leitura_parcial = tentativa["estado"] == "parcial"
        # O total anunciado inclui os rejeitados. Compare inteiros para incluir exatamente 5%.
        toleravel = tentativa["total_rejeitados"] * 20 <= tentativa["total_marcadores"]
        if tentativa["estado"] == "ok" or (leitura_parcial and toleravel):
            atualizacoes._atomico(_arquivo(uf + ".json"), {
                **resultado, "coletado_em": atualizacoes.agora(),
            })
            tentativa["ingestao"] = _ingerir(uf, resultado["pontos"], bruto[0])
            if tentativa["ingestao"]["estado"] == "erro":
                tentativa.update(estado="erro", erro="A ingestão auxiliar rejeitou o lote.")
        elif leitura_parcial:
            tentativa["erro"] = "Ingestão suspensa: mais de 5% dos marcadores da UF foram rejeitados."
        else:
            tentativa["erro"] = "O arquivo não trouxe marcadores."
    except Exception as exc:
        publico = "Falha ao gravar o resultado local." if isinstance(exc, OSError) else str(exc)
        tentativa.update(estado="erro", erro=atualizacoes.limpar(publico))
        if isinstance(exc, OSError):
            atualizacoes.registrar("auxiliares.erro", {"uf": uf, "estado": "erro", "erro": str(exc)})
    tentativa["terminada_em"] = atualizacoes.agora()
    _persistir_conclusao(arquivo_estado, estado, uf, tentativa)
    return {"uf": uf, **tentativa}


def executar(agora=None):
    if not habilitado():
        return {"estado": "desativado"}
    inicio = int(time.time()) if agora is None else agora
    arquivo = _arquivo("estado.json")
    arquivo.parent.mkdir(parents=True, mode=0o770, exist_ok=True)
    trava = os.open(arquivo.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(trava, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"estado": "ocupado"}
        estado = _ler_estado(arquivo)
        for uf, local in estado["ufs"].items():
            anterior = local["ultima_tentativa"]
            if anterior["estado"] == "em_andamento":
                _persistir_conclusao(arquivo, estado, uf, {
                    **anterior, "estado": "interrompido", "terminada_em": _iso(inicio),
                    "erro": "O processo anterior terminou antes de concluir esta coleta.",
                })
        if estado["proxima"] is not None and inicio < estado["proxima"]:
            return {"estado": "aguardando", "proxima_coleta": _iso(estado["proxima"])}
        return _coletar(arquivo, estado, inicio)
    finally:
        os.close(trava)
