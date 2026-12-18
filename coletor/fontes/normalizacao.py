# -*- coding: utf-8 -*-
"""Normalizacao compartilhada: insere registros normalizados no modelo
canonico, preservando proveniencia (REGISTRO_FONTE + VINCULO_*).

Nada e inventado: campos ausentes viram NULL; o payload bruto permanece em
REGISTRO_FONTE.payload_original (spec 3.7, 11).
"""
import logging
import re
import unicodedata

from core import db as dbmod

log = logging.getLogger(__name__)


def _txt(v):
    return "" if v is None else str(v).strip().lower()


def normalizar_tipo_radar(v):
    t = _txt(v)
    if not t:
        return "desconhecido"
    if "fix" in t:
        return "fixo"
    if "port" in t:
        return "portatil"
    if "móv" in t or "mov" in t:
        return "movel"
    return "desconhecido"


def normalizar_situacao(v):
    t = _txt(v)
    if "inoperante" in t:
        return "inativo"
    if "manut" in t:
        return "manutencao"
    if "suspens" in t:
        return "suspenso"
    if "instala" in t:
        return "em_instalacao"
    if "ativ" in t:
        # 'inativo' contem 'ativ'; checar negacao primeiro
        return "inativo" if "inativ" in t or "desativ" in t else "ativo"
    if "inativ" in t or "desativ" in t:
        return "inativo"
    return "desconhecido"


def normalizar_sentido(v):
    t = _txt(v)
    if not t:
        return None
    # 'decrescente' CONTEM a substring 'cresc': testar a negacao primeiro.
    if "decresc" in t:
        return "decrescente"
    if "cresc" in t:
        return "crescente"
    if "ambos" in t or "duplo" in t or "bidir" in t:
        return "ambos"
    return "sentido_geografico"


def pick(d, *chaves):
    for k in chaves:
        if k in d and d[k] not in (None, ""):
            return d[k]
    # fallback case-insensitive
    baixo = {str(k).strip().lower(): v for k, v in d.items()}
    for k in chaves:
        v = baixo.get(str(k).strip().lower())
        if v not in (None, ""):
            return v
    return None


def to_float(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(" ", "")
    # decimal brasileiro: 1.234,56 -> 1234.56
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def velocidade_regulamentada(valor):
    return valor is not None and 20 <= valor <= 120 and valor % 10 == 0


def to_velocidade(v):
    """Converte velocidade publicada em texto livre para float.

    Ex.: "40 Km/h" -> 40.0 ; "60" -> 60.0 ; "N/I" -> None.
    Nao arredonda nem inventa: extrai apenas o numero publicado.
    """
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(v))
    if not m:
        return None
    s = m.group(0)
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def to_int(v):
    f = to_float(v)
    return None if f is None else int(round(f))


def tipo_via_de_rodovia(codigo):
    if not codigo:
        return "desconhecida"
    c = str(codigo).strip().upper()
    if c.startswith("BR"):
        return "federal"
    if len(c) >= 2 and c[:2].isalpha():
        return "estadual"
    return "outra"


def normalizar_nome_texto(valor):
    """Normaliza um nome para casamento: sem acento, maiusculo, espacos
    colapsados (ex.: 'Água Branca ' -> 'AGUA BRANCA').

    Usado para casar o nome de municipio publicado pela fonte com o nome
    oficial em MUNICIPIO; nao altera o valor gravado.
    """
    if valor is None:
        return ""
    s = unicodedata.normalize("NFKD", str(valor).strip())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.upper().split())


class Municipios:
    """Uma referência por ingestão. A aproximação nacional precisa do cadastro IBGE inteiro."""
    @staticmethod
    def incluir(q):
        q.incluir("municipios", "SELECT codigo_ibge,uf_sigla,nome FROM MUNICIPIO", "codigo_ibge uf_sigla nome")
        q.incluir("ufs", "SELECT sigla FROM UF", "sigla")

    @classmethod
    def ler(cls, conn):
        from core.leitura_sql import Leitura
        q = Leitura(conn)
        cls.incluir(q)
        return cls(q.executar())

    def __init__(self, dados):
        self.ufs = {r["sigla"] for r in dados["ufs"]}
        self.cidades = {}
        self.nomes = {}
        self._indice = None
        for r in dados["municipios"]:
            self.adicionar(r["codigo_ibge"], r["uf_sigla"], r["nome"])

    def adicionar(self, cod, uf, nome):
        self.cidades[cod] = (uf, nome)
        self.nomes.setdefault((uf, normalizar_nome_texto(nome)), cod)
        self._indice = None

    def aproximar(self, uf, nome):
        from core import casamento_municipio as cm
        if self._indice is None:
            self._indice = cm.Indice((cod, *dados) for cod, dados in self.cidades.items())
        return cm.resolver(self._indice, nome, uf)


def buscar_municipio_por_nome(conn, uf_sigla, municipio_nome, *, cadastro=None):
    """Casa (uf_sigla, nome) contra MUNICIPIO com normalizacao de
    maiusculas/acentos/espacos. Devolve o codigo_ibge ou None.

    Dois degraus: (1) casamento exato normalizado; (2) na falta dele,
    casamento APROXIMADO (fuzzy + fonetico) via ``core.casamento_municipio``,
    confiante so com ratio/margem. Nada e inventado: sem correspondencia
    oficial na lista, devolve None.
    """
    if not uf_sigla or not municipio_nome:
        return None
    alvo = normalizar_nome_texto(municipio_nome)
    if not alvo:
        return None
    cadastro = cadastro or Municipios.ler(conn)
    exato = cadastro.nomes.get((uf_sigla, alvo))
    if exato:
        return exato
    d = cadastro.aproximar(uf_sigla, municipio_nome)
    if d and d.get("preenche") and d.get("codigo"):
        log.info("municipio casado por aproximacao: nome=%r uf=%r -> %s "
                 "(motivo=%s score=%.3f)", municipio_nome, uf_sigla,
                 d["codigo"], d["motivo"], d["score"])
        return d["codigo"]
    log.debug("municipio nao resolvido (uf=%r nome=%r): fica NULL",
              uf_sigla, municipio_nome)
    return None


def municipio_por_geografia(conn, latitude, longitude, *, cadastro=None):
    """Resolve (codigo_ibge, uf_sigla) pela malha OFICIAL do IBGE, ou (None, None).

    Fallback para quando o nome nao casa contra MUNICIPIO: se o registro tem
    coordenada valida, o ponto-em-poligono sobre a malha municipal do IBGE
    decide o municipio. Nada e inventado: coordenada ausente/implausivel ou
    ponto fora de qualquer municipio (agua/limite) devolvem (None, None).
    """
    if latitude is None or longitude is None:
        return None, None
    try:
        from core import geo_municipio as geo
    except Exception:                                       # noqa: BLE001
        return None, None
    if not geo.coordenada_valida(latitude, longitude):
        return None, None
    codigo = geo.municipio_por_coordenada(latitude, longitude)
    if not codigo:
        return None, None
    if cadastro is not None:
        cidade = cadastro.cidades.get(codigo)
        return (codigo, cidade[0]) if cidade else (None, None)
    row = dbmod.query_one(
        conn, "SELECT uf_sigla FROM MUNICIPIO WHERE codigo_ibge=?", (codigo,))
    if row is None:
        # Municipio da malha que nao esta no cadastro local: nao inventa
        # (evita FK orfa num banco sem a carga oficial do IBGE).
        log.debug("fallback geo achou %s, ausente em MUNICIPIO: fica NULL",
                  codigo)
        return None, None
    return codigo, row["uf_sigla"]


def resolver_uf_municipio(conn, uf_sigla, municipio_nome, municipio_ibge,
                          latitude=None, longitude=None, *, cadastro=None):
    """Resolve/cria municipio e retorna (uf_sigla, municipio_id).

    Ordem de resolucao:
      1. codigo IBGE publicado pela fonte (com cria se ainda nao existir);
      2. (uf_sigla, nome) normalizado contra MUNICIPIO (carga oficial IBGE);
      3. FALLBACK GEOGRAFICO: se 1 e 2 falharam E o registro tem coordenada,
         resolve por ponto-em-poligono sobre a malha oficial do IBGE
         (``core.geo_municipio``) — registrado no log.

    Fontes mandam quase sempre o *nome* e raramente o codigo; por isso o
    passo 2 e o que evita perder o municipio. Nunca insere municipio com
    codigo_ibge NULL: sem correspondencia oficial e sem coordenada fica NULL.
    """
    uf_sigla = (uf_sigla or "").strip().upper() or None
    municipio_ibge = str(municipio_ibge).strip() if municipio_ibge else None
    if cadastro is None and municipio_ibge and not municipio_nome and latitude is None:
        row = dbmod.query_one(conn, """
            SELECT u.sigla, m.codigo_ibge, m.uf_sigla FROM (SELECT 1) base
            LEFT JOIN UF u ON u.sigla=? LEFT JOIN MUNICIPIO m ON m.codigo_ibge=?
        """, (uf_sigla, municipio_ibge))
        return row["uf_sigla"] or row["sigla"], row["codigo_ibge"]
    cadastro = cadastro or Municipios.ler(conn)
    municipio_id = None
    if uf_sigla or municipio_ibge:
        if uf_sigla not in cadastro.ufs:
            uf_sigla = None
        if municipio_ibge in cadastro.cidades:
            municipio_id = municipio_ibge
            uf_sigla = cadastro.cidades[municipio_ibge][0]
        if municipio_id is None and municipio_ibge and uf_sigla and municipio_nome:
            dbmod.insert(conn, "MUNICIPIO", {
                "codigo_ibge": municipio_ibge,
                "uf_sigla": uf_sigla,
                "nome": municipio_nome,
            })
            municipio_id = municipio_ibge
    # sem codigo IBGE (ou codigo desconhecido): casar pelo nome oficial
    if municipio_id is None and municipio_nome:
        municipio_id = buscar_municipio_por_nome(conn, uf_sigla,
                                                 municipio_nome, cadastro=cadastro)
        if municipio_id is None:
            log.debug("municipio nao resolvido (uf=%r nome=%r): fica NULL",
                      uf_sigla, municipio_nome)
    # FALLBACK GEOGRAFICO (malha oficial do IBGE) — so quando o nome falhou
    if municipio_id is None:
        codigo, uf_geo = municipio_por_geografia(conn, latitude, longitude, cadastro=cadastro)
        if codigo:
            municipio_id = codigo
            uf_sigla = uf_geo or uf_sigla
            log.info("municipio resolvido por coordenada (fallback geo): "
                     "nome=%r uf=%r -> %s/%s", municipio_nome, uf_geo,
                     uf_geo, codigo)
    return uf_sigla, municipio_id


def _dominio(conn, referencias, tabela, codigo):
    # Os valores já publicados são estáveis na transação. Não memorize
    # um id recém-criado que ainda possa ser desfeito pelo savepoint.
    if referencias:
        existente = referencias["dominios"].get((tabela, codigo))
        if existente is not None:
            return existente
    return dbmod.domain_id(conn, tabela, codigo)


def obter_via(conn, codigo, tipo_codigo=None, *, referencias=None):
    if not codigo:
        return None
    codigo = str(codigo).strip()
    tipo_codigo = tipo_codigo or tipo_via_de_rodovia(codigo)
    tipo_id = _dominio(conn, referencias, "TIPO_VIA", tipo_codigo)
    return dbmod.upsert_lookup(conn, "VIA", ["tipo_via_id", "codigo"],
                               [tipo_id, codigo])


# Faixa geografica do Brasil. Nenhuma longitude valida no pais e positiva
# (o territorio esta a oeste de Greenwich): -74 a -32 graus. Usada para
# detectar e consertar sinal oeste perdido na fonte.
BRASIL_LAT_MIN, BRASIL_LAT_MAX = -34.0, 6.0
BRASIL_LON_MIN, BRASIL_LON_MAX = -74.0, -32.0


def _localizar_uf_brasil(lat, lon):
    """(codigo_ibge, uf) do municipio da malha oficial que contem o ponto."""
    try:
        from core import geo_municipio as geo
        return geo.municipio_uf_por_coordenada(lat, lon)
    except Exception:                                    # noqa: BLE001
        return None, None


def normalizar_sinal_longitude(lat, lon, uf_esperada=None, localizar=None):
    """Conserta longitude positiva (sinal oeste perdido) de ponto no Brasil.

    Nenhuma longitude valida no Brasil e positiva. Quando a fonte publica o
    valor sem o sinal (ex.: ``48.459841`` em vez de ``-48.459841``), a
    leitura correta e ``-abs(lon)``. A troca nao e chute: so e aceita quando
    o ponto corrigido cai na malha municipal oficial do IBGE e a UF
    (quando conhecida) confere com a declarada; fora disso devolve o valor
    original e o motivo, para quarentena.

    Devolve ``(longitude_final, corrigido, motivo)``:
      - ``corrigido=True`` com ``longitude_final == -abs(lon)`` validado;
      - ``corrigido=False`` com a longitude original e ``motivo`` textual
        quando o valor e implausivel e nao pode ser consertado (ou ``None``
        quando nao ha o que corrigir).
    """
    if lat is None or lon is None:
        return lon, False, None
    if lon <= 0.0:
        return lon, False, None
    if not (BRASIL_LAT_MIN <= lat <= BRASIL_LAT_MAX):
        return lon, False, ("longitude positiva (%.6f) em latitude fora do "
                            "Brasil" % lon)
    candidata = -lon
    if not (BRASIL_LON_MIN <= candidata <= BRASIL_LON_MAX):
        return lon, False, ("longitude positiva (%.6f) fora da faixa "
                            "longitudinal do Brasil" % lon)
    localizar = localizar or _localizar_uf_brasil
    codigo, uf_geo = (localizar(lat, candidata) or (None, None))
    if not codigo:
        return lon, False, ("longitude positiva (%.6f): ponto corrigido "
                            "fora da malha municipal do IBGE" % lon)
    if uf_esperada and uf_geo and str(uf_geo).upper() != str(uf_esperada).upper():
        return lon, False, ("longitude positiva (%.6f): ponto corrigido em "
                            "%s, nao em %s" % (lon, uf_geo, uf_esperada))
    return candidata, True, None


def _anotar_observacao(d, texto):
    atual = (d.get("observacoes") or "").strip()
    d["observacoes"] = (atual + "; " + texto) if atual else texto


def ajustar_coordenada_brasil(d):
    """Conserta/marca, no dict normalizado ``d``, coordenada implausivel.

    - longitude positiva (sinal oeste perdido) VALIDADA pela malha: troca o
      sinal e anota o valor original nas observacoes;
    - longitude positiva nao consertavel, ou ``latitude == longitude``
      (dado degenerado): preserva o bruto e marca qualidade "conflitante"
      (quarentena), sem inventar posicao.
    """
    lat, lon = d.get("latitude"), d.get("longitude")
    if lat is None or lon is None:
        return
    if lat == 0.0 and lon == 0.0:
        return
    if abs(lat - lon) < 1e-9:
        d["qualidade"] = "conflitante"
        _anotar_observacao(
            d, "QUARENTENA: latitude igual a longitude (%.6f): coordenada "
               "degenerada na fonte" % lat)
        return
    if lon <= 0.0:
        return
    nova, corrigido, motivo = normalizar_sinal_longitude(lat, lon, d.get("uf"))
    if corrigido:
        d["longitude"] = nova
        _anotar_observacao(
            d, "longitude normalizada para o hemisferio oeste (sinal oeste "
               "perdido na fonte): %.6f -> %.6f" % (lon, nova))
        return
    if motivo:
        d["qualidade"] = "conflitante"
        _anotar_observacao(d, "QUARENTENA: %s" % motivo)


def _buscar_por(conn, tabela, campos):
    """Primeiro id de `tabela` que casa com `campos` (None = IS NULL).

    Usado para reaproveitar linhas derivadas no upsert sem estourar UNIQUE.
    """
    clausulas, params = [], []
    for col, val in campos.items():
        if val is None:
            clausulas.append("%s IS NULL" % col)
        else:
            clausulas.append("%s = ?" % col)
            params.append(val)
    sql = "SELECT id FROM %s WHERE %s LIMIT 1" % (tabela,
                                                   " AND ".join(clausulas))
    row = dbmod.query_one(conn, sql, params)
    return row["id"] if row is not None else None


def _obter_ou_inserir(conn, tabela, campos, dados):
    """Reusa a linha que casa com `campos` ou insere `dados`: (id, criado)."""
    existente = _buscar_por(conn, tabela, campos)
    if existente is not None:
        return existente, False
    return dbmod.insert(conn, tabela, dados), True


def _resolver_ponto_identificado(conn, fonte_id, d, referencias=None):
    """Resolve a identidade externa (fonte_id, tipo, valor) -> ponto.

    Devolve ``(ponto_id, identificador_id)``. ``identificador_id`` e a linha
    de IDENTIFICADOR_EXTERNO (criada sob demanda); ``ponto_id`` e None quando
    a identidade NAO designa UM ponto unico.

    Guarda de correcao (colapso de pontos distintos): so reaproveita o ponto
    quando a identidade esta ligada a EXATAMENTE UM ponto canonico. Se o mesmo
    (fonte, tipo, valor) ja aponta para varios pontos (identificador ambiguo —
    endereco generico, codigo de rota, etc.), nao se funde nada: e registrado
    como identidade ambigua e o registro ganha ponto proprio, como uma fonte
    sem identificador confiavel.
    """
    identificador_id = _identificador_externo_id(conn, fonte_id, d, referencias)
    if identificador_id is None:
        return None, None
    pontos = dbmod.query_all(
        conn, "SELECT DISTINCT ponto_id FROM IDENTIFICADOR_PONTO "
              "WHERE identificador_id=?", (identificador_id,))
    if len(pontos) != 1:
        # 0 pontos (nunca ligado) ou >1 pontos (identificador ambiguo)
        return None, identificador_id
    return pontos[0]["ponto_id"], identificador_id


def _identificador_externo_id(conn, fonte_id, d, referencias=None):
    """Linha de IDENTIFICADOR_EXTERNO do registro (criada sob demanda).

    Usada quando NAO se reutiliza a identidade (identificador ambiguo): o
    vinculo e gravado como EVIDENCIA, sem servir de chave de fusao.
    """
    if fonte_id is None or d.get("identificador") in (None, ""):
        return None
    tipo_id = _dominio(conn, referencias, "TIPO_IDENTIFICADOR",
                              d.get("tipo_identificador", "id_orgao"))
    original = str(d["identificador"])
    valor = original.strip().upper()
    identificador_id = _buscar_por(conn, "IDENTIFICADOR_EXTERNO", {
        "fonte_id": fonte_id, "tipo_identificador_id": tipo_id, "valor": valor})
    if identificador_id is None:
        identificador_id = dbmod.insert(conn, "IDENTIFICADOR_EXTERNO", {
            "fonte_id": fonte_id, "tipo_identificador_id": tipo_id, "valor": valor,
        })
        if original != valor:
            conn.execute("INSERT INTO IDENTIFICADOR_GRAFIA (identificador_id, valor_original) VALUES (?,?)",
                         (identificador_id, original))
    return identificador_id


def _equipamento_do_ponto(conn, ponto_id, tipo_radar_id, numero_serie, modelo_id=None, ano=None, *, com_modelo=False):
    """Equipamento ja instalado NESTE ponto com o mesmo tipo/serie (ou None).

    Reaproveitar evita que o reingesto idempotente do MESMO ponto crie um
    equipamento novo a cada coleta (upsert). Compara serie com IS NULL.
    """
    from core.equipamentos import equipamento_resolvido, modelos_publicados_compativeis
    from core.leitura_sql import Leitura
    q = Leitura(conn)
    q.definir("candidatos", """
        SELECT DISTINCT e.id, e.modelo_id FROM EQUIPAMENTO e
        JOIN INSTALACAO i ON i.equipamento_id=e.id
        WHERE i.ponto_id=? AND e.tipo_radar_id=? AND UPPER(TRIM(COALESCE(e.numero_serie,'')))=?
          AND (CAST(? AS INTEGER) IS NULL OR e.ano_fabricacao IS NULL OR e.ano_fabricacao=?)
    """, (ponto_id, tipo_radar_id, str(numero_serie or "").strip().upper(), ano, ano))
    q.incluir("equipamentos", "SELECT id, modelo_id FROM candidatos", "id modelo_id")
    q.incluir("modelos", """
        SELECT m.id,m.nome_modelo,o.nome AS fabricante,m.tecnologia_id,
               m.registro_aprovacao_inmetro,m.portaria_aprovacao_modelo
        FROM MODELO_EQUIPAMENTO m LEFT JOIN ORGANIZACAO o ON o.id=m.fabricante_id
        WHERE m.id IN (SELECT modelo_id FROM candidatos) OR m.id=?
    """, "id nome_modelo fabricante tecnologia_id registro_aprovacao_inmetro portaria_aprovacao_modelo", [modelo_id])
    linhas = q.executar()
    modelos = {m["id"]: m for m in linhas["modelos"]}
    candidatos = [e for e in linhas["equipamentos"] if modelos_publicados_compativeis(
        modelos.get(modelo_id), modelos.get(e["modelo_id"]))]
    if len(candidatos) == 1:
        return equipamento_resolvido(candidatos[0], modelos, modelo_id, com_modelo)
    return None


def inserir_normalizado(conn, registro_id, d, fonte_id=None,
                        reutilizar_identidade=True, *, execucao_id=None,
                        verificar_ao_criar=False, referencias=None):
    """Insere OU atualiza o ponto normalizado (dict `d`), preservando evidencia.

    Identidade externa (spec 8.2): quando o registro traz `identificador` e uma
    `fonte_id`, o par (fonte_id, tipo_identificador, valor_normalizado) resolve
    UM ponto canonico via IDENTIFICADOR_EXTERNO + IDENTIFICADOR_PONTO. Se o
    ponto ja existe E a identidade designa UM unico ponto, ele e ATUALIZADO
    (municipio/via/km/pista/situacao/observacoes, por COALESCE — dado novo nao
    nulo sobrescreve, NULL preserva o que ja havia) e as linhas derivadas sao
    reaproveitadas; NAO se cria ponto duplicado. Cada registro adiciona o SEU
    proprio vinculo de evidencia (VINCULO_REGISTRO_PONTO + POSICAO_GEOGRAFICA
    por registro).

    ``reutilizar_identidade=False`` (identificador ambiguo DENTRO do mesmo
    artefato: o mesmo valor aparece em >1 registro que sao pontos diferentes)
    forca o comportamento de fonte sem identificador confiavel: cada registro
    cria o seu ponto. O identificador continua sendo gravado como evidencia.

    ``verificar_ao_criar`` é uma política do coletor para liberar novos pontos.
    A procedência continua sendo determinada pela fonte e pelo normalizador.

    Devolve dict com ids e ``ponto_criado``/``atualizado``.
    """
    dbmod.registrar_velocidades_nominais(conn, registro_id, d.get("velocidades_nominais", ()))
    ajustar_coordenada_brasil(d)
    uf_sigla, municipio_id = resolver_uf_municipio(
        conn, d.get("uf"), d.get("municipio_nome"), d.get("municipio_ibge"),
        latitude=d.get("latitude"), longitude=d.get("longitude"),
        cadastro=referencias["municipios"] if referencias else None)
    via_id = obter_via(conn, d.get("via_codigo"), d.get("via_tipo"), referencias=referencias)

    qualidade_id = _dominio(conn, referencias, "QUALIDADE_POSICAO",
                                   d.get("qualidade") or "desconhecida")
    posicao_id = None
    lat, lon = d.get("latitude"), d.get("longitude")
    # coordenada fora de faixa (ou 0,0) nao vira POSICAO: o registro e
    # preservado sem posicao em vez de estourar o CHECK / apontar pro mar.
    if (lat is not None and lon is not None
            and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0
            and not (lat == 0.0 and lon == 0.0)):
        posicao_id = dbmod.insert(conn, "POSICAO_GEOGRAFICA", {
            "latitude": lat,
            "longitude": lon,
            "precisao_metros": d.get("precisao_metros"),
            "qualidade_posicao_id": qualidade_id,
            "metodo_obtencao": d.get("metodo_obtencao"),
            "registro_fonte_id": registro_id,
        })

    situacao_id = None
    if d.get("situacao"):
        situacao_id = _dominio(conn, referencias, "SITUACAO_OPERACIONAL",
                                      d["situacao"])

    # --- identidade externa: ponto existente OU novo ---------------------
    if reutilizar_identidade:
        ponto_existente_id, identificador_id = _resolver_ponto_identificado(
            conn, fonte_id, d, referencias)
    else:
        ponto_existente_id = None
        identificador_id = _identificador_externo_id(conn, fonte_id, d, referencias)
    if d.get('_ponto_recoleta_id') is not None:
        ponto_existente_id = d['_ponto_recoleta_id']
    if ponto_existente_id is not None and d.get('somente_ponto_colaborativo'):
        atual = dbmod.query_one(conn, 'SELECT procedencia,verificacao_status,removido_em '
                                 'FROM PONTO_FISCALIZACAO WHERE id=?' + (' FOR UPDATE' if dbmod.e_postgres(conn) else ''),
                               (ponto_existente_id,))
        if (atual["procedencia"] != "colaborativo" or atual["removido_em"]
                or atual["verificacao_status"] == "desabilitado"):
            raise ValueError("Ponto protegido pela classificação ou moderação local.")
    ponto_anterior = None
    if ponto_existente_id is not None and d.get("complementar_cadastro_oficial"):
        ponto_anterior = dbmod.query_one(conn, "SELECT municipio_id, via_id, km FROM PONTO_FISCALIZACAO WHERE id=?",
                                         (ponto_existente_id,))
    campos_ponto = {
        "posicao_id": posicao_id,
        "municipio_id": municipio_id,
        "via_id": via_id,
        "km": d.get("km"),
        "tipo_pista": d.get("tipo_pista"),
        "situacao_operacional_id": situacao_id,
        "observacoes": d.get("observacoes"),
    }
    ##-- BUNDITA DE URSO #{8} -- O DEFAULT oficial da migracao rotulava cadastros proprios como prova governamental. ##
    natureza = referencias["natureza"] if referencias else dbmod.scalar(conn, "SELECT n.codigo FROM FONTE f "
                            "JOIN NATUREZA_FONTE n ON n.id=f.natureza_id WHERE f.id=?", (fonte_id,))
    if dbmod.publicacao(conn):
        campos_ponto["procedencia"] = ("oficial" if natureza == "oficial"
                                       else d.get("procedencia") or "cadastro_proprio")
        # Nao sobrescrever revisao/moderacao numa atualizacao do mesmo ponto.
        if ponto_existente_id is None:
            campos_ponto["verificacao_status"] = (
                "verificado" if natureza == "oficial" or verificar_ao_criar else "nao_verificado")
    if ponto_existente_id is None:
        ponto_id = dbmod.insert(conn, "PONTO_FISCALIZACAO", campos_ponto)
        ponto_criado = True
    else:
        ponto_id = ponto_existente_id
        ponto_criado = False
        # COALESCE: valor novo nao nulo atualiza; NULL preserva o existente
        # (uma coleta mais pobre nao apaga o que ja se sabia do ponto).
        sets = ", ".join("%s=COALESCE(?, %s)" % (k, k)
                         for k in campos_ponto)
        conn.execute("UPDATE PONTO_FISCALIZACAO SET %s WHERE id=?" % sets,
                     list(campos_ponto.values()) + [ponto_id])

    # identidade externa -> ponto canonico (varios registros -> 1 ponto)
    if identificador_id is not None:
        if _buscar_por(conn, "IDENTIFICADOR_PONTO", {
                "identificador_id": identificador_id,
                "ponto_id": ponto_id}) is None:
            dbmod.insert(conn, "IDENTIFICADOR_PONTO", {
                "identificador_id": identificador_id, "ponto_id": ponto_id})

    # faixa (sentido) — so quando a fonte informa sentido/pista
    faixa_id = None
    if d.get("sentido") or d.get("sentido_original") or d.get("tipo_pista"):
        sentido_id = None
        if d.get("sentido"):
            sentido_id = _dominio(conn, referencias, "SENTIDO", d["sentido"])
        campos = {"ponto_id": ponto_id, "sentido_id": sentido_id,
                  "sentido_original": d.get("sentido_original"),
                  "descricao": d.get("tipo_pista")}
        faixa_id, _ = _obter_ou_inserir(conn, "FAIXA_FISCALIZACAO", campos,
                                        campos)

    # limites de velocidade por categoria (sem inventar velocidade geral)
    limites = []
    for categoria, chave in (("leves", "velocidade_leves"),
                             ("pesados", "velocidade_pesados"),
                             ("geral", "velocidade_geral")):
        val = d.get(chave)
        if val is None:
            continue
        if not velocidade_regulamentada(val):
            dbmod.registrar_erro_validacao(
                conn, registro_id, execucao_id, "limite_velocidade_invalido",
                f"Limite de {val} km/h fora dos múltiplos de 10 entre 20 e 120 km/h.",
                campo=chave, severidade="aviso")
            continue
        cat_id = _dominio(conn, referencias, "CATEGORIA_VEICULO", categoria)
        limite = {
            "categoria_veiculo_id": cat_id,
            "velocidade_kmh": val,
            "registro_fonte_id": registro_id,
        }
        # exatamente um entre ponto_id/faixa_id (CHECK T28)
        if faixa_id is not None:
            limite["faixa_id"] = faixa_id
            campos = {"faixa_id": faixa_id,
                      "categoria_veiculo_id": cat_id,
                      "velocidade_kmh": val}
        else:
            limite["ponto_id"] = ponto_id
            campos = {"ponto_id": ponto_id,
                      "categoria_veiculo_id": cat_id,
                      "velocidade_kmh": val}
        lid, _ = _obter_ou_inserir(conn, "LIMITE_VELOCIDADE", campos,
                                   limite)
        limites.append(lid)

    # regime de fiscalizacao
    modalidade = d.get("modalidade")
    if modalidade is None:
        modalidade = ("permanente" if d.get("tipo_radar") == "fixo"
                      else "desconhecida")
    modalidade_id = _dominio(conn, referencias, "MODALIDADE_FISCALIZACAO",
                                    modalidade)
    campos = {"ponto_id": ponto_id, "modalidade_id": modalidade_id,
              "situacao_operacional_id": situacao_id}
    if d.get("tipo_medicao"):
        campos["tipo_medicao_id"] = _dominio(conn, referencias, "TIPO_MEDICAO", d["tipo_medicao"])
    regime_id, _ = _obter_ou_inserir(conn, "REGIME_FISCALIZACAO", campos, {
        "ponto_id": ponto_id,
        "modalidade_id": modalidade_id,
        "situacao_operacional_id": situacao_id,
        "fonte_registro_id": registro_id,
        "tipo_medicao_id": campos.get("tipo_medicao_id"),
    })

    # equipamento + modelo + instalacao
    tipo_radar = d.get("tipo_radar") or "desconhecido"
    tipo_radar_id = _dominio(conn, referencias, "TIPO_RADAR", tipo_radar)
    modelo_id = None
    if d.get("modelo") or d.get("fabricante"):
        fabricante_id = None
        if d.get("fabricante"):
            fabricante_id = dbmod.upsert_lookup(
                conn, "ORGANIZACAO", ["nome"], [d["fabricante"]],
                extra={"tipo_organizacao_id": _dominio(conn, referencias, "TIPO_ORGANIZACAO", "fabricante")})
        modelo_id = dbmod.upsert_lookup(
            conn, "MODELO_EQUIPAMENTO", ["fabricante_id", "nome_modelo"],
            [fabricante_id, d.get("modelo") or "desconhecido"])
    dados_equipamento = {
        "modelo_id": modelo_id, "tipo_radar_id": tipo_radar_id,
        "numero_serie": d.get("numero_serie"), "ano_fabricacao": d.get("ano_fabricacao"),
    }
    encontrado = None
    if not ponto_criado:
        encontrado = _equipamento_do_ponto(
            conn, ponto_id, tipo_radar_id, d.get("numero_serie"), modelo_id, d.get("ano_fabricacao"), com_modelo=True)
        if encontrado is None and d.get("complementar_cadastro_oficial") and reutilizar_identidade:
            from core.equipamentos import complementar_cadastro
            encontrado = complementar_cadastro(conn, fonte_id, registro_id, ponto_id,
                identificador_id, dados_equipamento, ponto_anterior, campos_ponto, com_modelo=True)
    if encontrado is None and reutilizar_identidade:
        from core.equipamentos import resolver
        encontrado = resolver(conn, fonte_id, registro_id, ponto_id, dados_equipamento, com_modelo=True)
    if encontrado is None:
        equipamento_id = dbmod.insert(conn, "EQUIPAMENTO", dados_equipamento)
    else:
        equipamento_id, modelo = encontrado
        conn.execute("UPDATE EQUIPAMENTO SET modelo_id=?, numero_serie=COALESCE(numero_serie, ?), "
                     "ano_fabricacao=COALESCE(ano_fabricacao, ?) WHERE id=?",
                     (modelo, d.get("numero_serie"), d.get("ano_fabricacao"), equipamento_id))
    instalacao_id = _buscar_por(conn, "INSTALACAO", {
        "ponto_id": ponto_id, "equipamento_id": equipamento_id})
    funcao_id = _dominio(conn, referencias, "FUNCAO_EQUIPAMENTO", d["funcao_equipamento"]) if d.get("funcao_equipamento") else None
    if instalacao_id is None:
        instalacao_id = dbmod.insert(conn, "INSTALACAO", {
            "ponto_id": ponto_id,
            "equipamento_id": equipamento_id,
            "situacao_operacional_id": situacao_id,
            "funcao_equipamento_id": funcao_id,
        })
    elif funcao_id is not None:
        conn.execute("UPDATE INSTALACAO SET funcao_equipamento_id=? WHERE id=? AND funcao_equipamento_id IS NULL",
                     (funcao_id, instalacao_id))

    # Numero Inmetro identifica tambem o instrumento, com a fonte que o publicou.
    # Fontes antigas guardavam essa chave apenas no ponto (mantida por compatibilidade).
    if identificador_id is not None and d.get("tipo_identificador") == "numero_inmetro":
        conn.execute("INSERT OR IGNORE INTO IDENTIFICADOR_EQUIPAMENTO "
                     "(identificador_id, equipamento_id) VALUES (?,?)",
                     (identificador_id, equipamento_id))

    # Identificador secundario publicado pelo DNIT: o codigo administrativo
    # continua sendo a chave do ponto. Numero de certificado nao entra aqui.
    numero_inmetro = str(d.get("numero_inmetro") or "")
    if (d.get("numero_serie") and re.fullmatch(r"[0-9]+", numero_inmetro)
            and int(numero_inmetro) > 0 and fonte_id is not None
            and natureza == "oficial"):
        auxiliar = _identificador_externo_id(conn, fonte_id, {
            "identificador": numero_inmetro, "tipo_identificador": "numero_inmetro"})
        conn.execute("INSERT OR IGNORE INTO IDENTIFICADOR_EQUIPAMENTO (identificador_id, equipamento_id) VALUES (?,?)",
                     (auxiliar, equipamento_id))

    # vinculo de proveniencia (cada registro -> o ponto canonico)
    conn.execute(
        "INSERT OR IGNORE INTO VINCULO_REGISTRO_PONTO (registro_id, ponto_id) "
        "VALUES (?,?)", (registro_id, ponto_id))
    if registro_id is not None:
        conn.execute(
            "INSERT OR IGNORE INTO VINCULO_REGISTRO_EQUIPAMENTO "
            "(registro_id, equipamento_id) VALUES (?,?)",
            (registro_id, equipamento_id))
    return {"ponto_id": ponto_id, "equipamento_id": equipamento_id,
            "faixa_id": faixa_id, "regime_id": regime_id,
            "instalacao_id": instalacao_id, "limites": limites,
            "posicao_id": posicao_id, "via_id": via_id,
            "municipio_id": municipio_id,
            "ponto_criado": ponto_criado, "atualizado": not ponto_criado}


def inserir_trecho(conn, registro_id, d, fonte_id=None, *, cadastro=None):
    """Insere um TRECHO_ELEGIVEL (spec F07 / 11.5).

    Trecho elegivel NAO e ponto, NAO e equipamento e NAO e operacao
    confirmada: por isso grava direto em TRECHO_ELEGIVEL, sem criar
    PONTO_FISCALIZACAO. Sem via, nao ha trecho (payload fica no bruto).
    """
    via_id = obter_via(conn, d.get("via_codigo"), d.get("via_tipo"))
    if via_id is None:
        return None
    sentido_id = None
    if d.get("sentido"):
        sentido_id = dbmod.domain_id(conn, "SENTIDO", d["sentido"])
    uf = str(d.get("uf") or "").strip().upper()
    cadastro = cadastro or Municipios.ler(conn)
    if uf not in cadastro.ufs:
        uf = None
    campos = {
        'via_id': via_id, 'uf_sigla': uf or None,
        'km_inicio': d.get('km_inicio'), 'km_fim': d.get('km_fim'),
        'sentido_id': sentido_id, 'criterio_inclusao': d.get('criterio_inclusao'),
        'vigencia_inicio': d.get('vigencia_inicio'), 'vigencia_fim': d.get('vigencia_fim'),
        'situacao': d.get('situacao'),
    }
    condicoes, valores = [], []
    for nome, valor in campos.items():
        condicoes.append('t.' + nome + (' IS NULL' if valor is None else '=?'))
        if valor is not None:
            valores.append(valor)
    existente = None
    if fonte_id is not None and uf and d.get('km_inicio') is not None and d.get('km_fim') is not None:
        existente = dbmod.scalar(conn, """SELECT MIN(t.id) FROM TRECHO_ELEGIVEL t
            JOIN REGISTRO_FONTE r ON r.id=t.registro_fonte_id
            JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
            JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id
            WHERE rf.fonte_id=? AND """ + ' AND '.join(condicoes), [fonte_id, *valores])
    trecho_id = existente
    if trecho_id is None:
        trecho_id = dbmod.insert(conn, 'TRECHO_ELEGIVEL', {**campos, 'registro_fonte_id': registro_id})
    conn.execute('INSERT OR IGNORE INTO VINCULO_REGISTRO_TRECHO(registro_id,trecho_id) VALUES (?,?)',
                 (registro_id, trecho_id))
    if uf and d.get("municipio_nome"):
        municipio = buscar_municipio_por_nome(conn, uf, d["municipio_nome"], cadastro=cadastro)
        if municipio is not None:
            conn.execute("INSERT INTO TRECHO_MUNICIPIO(trecho_id,municipio_id) VALUES (?,?) "
                         "ON CONFLICT (trecho_id,municipio_id) DO NOTHING", (trecho_id, municipio))
    return {"trecho_id": trecho_id, "trecho_criado": existente is None,
            "indicador": d.get("indicador"),
            "radar_instalado_confirmado": d.get("radar_instalado_confirmado")}
