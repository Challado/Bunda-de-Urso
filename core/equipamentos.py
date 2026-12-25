"""Identidade fisica na escrita; fontes e instalacoes continuam independentes.

Serie isolada e proximidade nao sao chaves. Reuso automatico exige fontes
oficiais, tipo/serie exatos e fabricante conhecido ou local cadastral completo.
"""
import json
import math

from . import db
from .leitura_sql import Leitura, agrupar
from .dedup import normalizar_serie, normalizar_texto, serie_generica


def serie_valida(valor):
    normalizada = normalizar_serie(valor)
    return (normalizada and not serie_generica(normalizada)
            and normalizada not in ('DESCONHECIDO', 'NAOINFORMADO')
            and len(normalizada) >= 5)


def modelos_por_id(conn, ids):
    return {row["id"]: row for row in db.consultar_ids(conn, """
        SELECT m.id, m.nome_modelo, o.nome AS fabricante, m.tecnologia_id,
               m.registro_aprovacao_inmetro, m.portaria_aprovacao_modelo
        FROM MODELO_EQUIPAMENTO m
        LEFT JOIN ORGANIZACAO o ON o.id=m.fabricante_id WHERE m.id IN ({ids})
    """, ids)}


def _nome_e_fabricante(row):
    def conhecido(v):
        v = normalizar_texto(v)
        return v if v and v not in ('DESCONHECIDO', 'NAOINFORMADO') else None

    return (conhecido(row["nome_modelo"]), conhecido(row["fabricante"])) if row else (None, None)


def modelos_compativeis(conn, a, b):
    modelos = modelos_por_id(conn, {a, b} - {None})
    return modelos_publicados_compativeis(modelos.get(a), modelos.get(b))


def modelos_publicados_compativeis(ra, rb):
    ma, mb = _nome_e_fabricante(ra), _nome_e_fabricante(rb)
    if any(x and y and x != y for x, y in zip(ma, mb)):
        return False
    if ra and rb:
        for campo in ('tecnologia_id', 'registro_aprovacao_inmetro', 'portaria_aprovacao_modelo'):
            if ra[campo] is not None and rb[campo] is not None and ra[campo] != rb[campo]:
                return False
    return True


def modelo_complementado(conn, atual, novo):
    modelos = modelos_por_id(conn, {atual, novo} - {None})
    return _complementado(modelos, atual, novo)


def _complementado(modelos, atual, novo):
    if atual is None:
        return novo
    ra, rb = modelos.get(atual), modelos.get(novo)
    if not rb or not ra or not modelos_publicados_compativeis(ra, rb):
        return atual
    campos = ('tecnologia_id', 'registro_aprovacao_inmetro', 'portaria_aprovacao_modelo')

    def completude(row):
        return sum(v is not None for v in _nome_e_fabricante(row)) + sum(row[c] is not None for c in campos)

    preserva = all(ra[c] is None or ra[c] == rb[c] for c in campos)
    return novo if preserva and completude(rb) > completude(ra) else atual


def _instrumentos(q, registro_id=None, modelo_id=None, *, locais=True):
    """Reúna origens, decisões e modelos somente das séries candidatas."""
    from collections import defaultdict
    from .local_cadastral import extrair
    # Registros com decisão de duplicidade, lidos uma vez. A forma anterior
    # percorria todas as decisões para cada equipamento candidato: na
    # reconciliação da base inteira eram dezenas de milhões de sondagens e
    # minutos de processador num só comando.
    q.definir("decididos", """
        SELECT c.registro_a_id AS registro_id FROM CANDIDATO_DUPLICIDADE c
        JOIN DECISAO_DUPLICIDADE d ON d.candidato_id=c.id
        UNION
        SELECT c.registro_b_id FROM CANDIDATO_DUPLICIDADE c
        JOIN DECISAO_DUPLICIDADE d ON d.candidato_id=c.id""")
    q.incluir("equipamentos", """
        SELECT e.*,t.codigo AS tipo,UPPER(TRIM(e.numero_serie)) AS serie,
               (EXISTS(SELECT 1 FROM decididos x WHERE x.registro_id=?)
                OR e.id IN (SELECT v.equipamento_id FROM VINCULO_REGISTRO_EQUIPAMENTO v
                            JOIN candidatos k ON k.id=v.equipamento_id
                            JOIN decididos x ON x.registro_id=v.registro_id)) AS decidido
        FROM candidatos e LEFT JOIN TIPO_RADAR t ON t.id=e.tipo_radar_id ORDER BY e.id
    """, "id tipo_radar_id serie numero_serie modelo_id ano_fabricacao observacoes tipo decidido",
        [registro_id])
    q.incluir("modelos", """
        SELECT m.id,m.nome_modelo,o.nome AS fabricante,m.tecnologia_id,
               m.registro_aprovacao_inmetro,m.portaria_aprovacao_modelo
        FROM MODELO_EQUIPAMENTO m LEFT JOIN ORGANIZACAO o ON o.id=m.fabricante_id
        WHERE m.id IN (SELECT modelo_id FROM candidatos) OR m.id=?
    """, "id nome_modelo fabricante tecnologia_id registro_aprovacao_inmetro portaria_aprovacao_modelo", [modelo_id])
    q.incluir("vinculos", """
        SELECT v.equipamento_id,v.registro_id,v.decisao_id,r.identificador_na_fonte,rf.fonte_id,n.codigo AS natureza
        FROM VINCULO_REGISTRO_EQUIPAMENTO v JOIN candidatos e ON e.id=v.equipamento_id
        LEFT JOIN REGISTRO_FONTE r ON r.id=v.registro_id LEFT JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        LEFT JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id LEFT JOIN FONTE f ON f.id=rf.fonte_id
        LEFT JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
    """, "equipamento_id registro_id decisao_id identificador_na_fonte fonte_id natureza")
    if locais:
        q.incluir("locais", """
            SELECT i.equipamento_id,p.municipio_id,v.codigo,p.km FROM INSTALACAO i
            JOIN candidatos e ON e.id=i.equipamento_id JOIN PONTO_FISCALIZACAO p ON p.id=i.ponto_id
            JOIN VIA v ON v.id=p.via_id WHERE p.municipio_id IS NOT NULL AND p.km IS NOT NULL
        """, "equipamento_id municipio_id codigo km")
        # Só as bases antigas podem depender do marco no documento bruto.
        q.incluir("legado", """
            SELECT ve.equipamento_id,r.payload_original,p.municipio_id
            FROM VINCULO_REGISTRO_EQUIPAMENTO ve JOIN candidatos e ON e.id=ve.equipamento_id
            JOIN REGISTRO_FONTE_DETALHE r ON r.id=ve.registro_id
            JOIN VINCULO_REGISTRO_PONTO vp ON vp.registro_id=r.id
            JOIN PONTO_FISCALIZACAO p ON p.id=vp.ponto_id
            WHERE ve.decisao_id IS NULL AND vp.decisao_id IS NULL AND p.municipio_id IS NOT NULL
        """, "equipamento_id payload_original municipio_id")
    linhas = q.executar()
    modelos = {r["id"]: r for r in linhas["modelos"]}
    vinculos = agrupar(linhas["vinculos"], "equipamento_id")
    marcos = defaultdict(set)
    for r in linhas["locais"]:
        marcos[r["equipamento_id"]].add((r["municipio_id"],r["codigo"],r["km"]))
    for r in linhas["legado"]:
        try:
            bruto = json.loads(r["payload_original"])
        except (TypeError, ValueError):
            continue
        if isinstance(bruto, dict):
            marco = extrair(bruto.get('LocalVerificacao'))
            if marco:
                marcos[r["equipamento_id"]].add((r["municipio_id"], *marco))
    for r in linhas["equipamentos"]:
        r["vinculos"] = vinculos[r["id"]]
        r["locais"] = marcos[r["id"]]
        r["oficial"] = {v["natureza"] for v in r["vinculos"] if v["decisao_id"] is None} == {"oficial"}
    return linhas, modelos


def _compativeis(modelos, a, b):
    ma, mb = modelos.get(a["modelo_id"]), modelos.get(b["modelo_id"])
    if not modelos_publicados_compativeis(ma, mb):
        return False
    for coluna in ('ano_fabricacao', 'observacoes'):
        if a[coluna] is not None and b[coluna] is not None and a[coluna] != b[coluna]:
            return False
    _, fa = _nome_e_fabricante(ma)
    _, fb = _nome_e_fabricante(mb)
    return bool((fa and fa == fb) or a["locais"] & b["locais"])


def equipamento_resolvido(row, modelos, novo, com_modelo):
    """Reutilize os modelos que já participaram da decisão de identidade."""
    if com_modelo:
        return row["id"], _complementado(modelos, row["modelo_id"], novo)
    return row["id"]


def resolver(conn, fonte_id, registro_id, ponto_id, dados, *, com_modelo=False):
    """Reaproveita apenas um candidato comprovado. Ambíguos ficam separados."""
    if not serie_valida(dados['numero_serie']):
        return None
    q = Leitura(conn)
    q.definir("candidatos", """
        SELECT e.* FROM EQUIPAMENTO e JOIN TIPO_RADAR t ON t.id=e.tipo_radar_id
        WHERE UPPER(TRIM(e.numero_serie))=UPPER(TRIM(?)) AND e.tipo_radar_id=? AND t.codigo<>'desconhecido'
          AND EXISTS (SELECT 1 FROM FONTE f JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
                      WHERE f.id=? AND n.codigo='oficial')
    """, [dados["numero_serie"], dados["tipo_radar_id"], fonte_id])
    q.incluir("ponto", """SELECT p.municipio_id,v.codigo,p.km FROM PONTO_FISCALIZACAO p
        JOIN VIA v ON v.id=p.via_id WHERE p.id=? AND p.municipio_id IS NOT NULL AND p.km IS NOT NULL""",
        "municipio_id codigo km", [ponto_id])
    linhas, modelos = _instrumentos(q, registro_id, dados["modelo_id"])
    modelo = modelos.get(dados["modelo_id"])
    _, fabricante = _nome_e_fabricante(modelo)
    local = next(((p["municipio_id"],p["codigo"],p["km"]) for p in linhas["ponto"]), None)
    elegiveis = []
    for c in linhas["equipamentos"]:
        if not c["oficial"] or c["decidido"]:
            continue
        outro = modelos.get(c["modelo_id"])
        _, outro_fabricante = _nome_e_fabricante(outro)
        if (not modelos_publicados_compativeis(modelo, outro)
                or (dados["ano_fabricacao"] is not None and c["ano_fabricacao"] is not None
                    and dados["ano_fabricacao"] != c["ano_fabricacao"])):
            return None
        if (fabricante and fabricante == outro_fabricante) or local in c["locais"]:
            elegiveis.append(c)
    if len(elegiveis) == 1:
        return equipamento_resolvido(elegiveis[0], modelos, dados["modelo_id"], com_modelo)
    return None


def complementar_cadastro(conn, fonte_id, registro_id, ponto_id, identificador_id,
                          dados, anterior, local, *, com_modelo=False):
    """Refina um unico equipamento do mesmo codigo oficial e mesmo local.

    Opt-in do conector DNIT. Um cadastro sem serie nao e prova de um segundo
    instrumento. Nao altera serie conhecida, decisoes, certificados, outros
    locais ou publicacoes de outro codigo/orgao. Series divergentes continuam
    sendo equipamentos distintos (possivel substituicao).
    """
    if not anterior or identificador_id is None:
        return None
    if any(anterior[k] is None or local[k] is None for k in ("municipio_id", "via_id", "km")):
        return None
    if (anterior["municipio_id"] != local["municipio_id"] or anterior["via_id"] != local["via_id"]
            or not math.isclose(anterior["km"], local["km"], abs_tol=0.000001, rel_tol=0)):
        return None
    q = Leitura(conn)
    q.definir("candidatos", """SELECT e.* FROM EQUIPAMENTO e JOIN INSTALACAO i ON i.equipamento_id=e.id
        WHERE i.ponto_id=? AND EXISTS (SELECT 1 FROM FONTE f JOIN NATUREZA_FONTE n ON n.id=f.natureza_id
                                      WHERE f.id=? AND n.codigo='oficial')""", [ponto_id, fonte_id])
    q.incluir("criterios", """
        SELECT (SELECT valor FROM IDENTIFICADOR_EXTERNO WHERE id=?) AS codigo,
            EXISTS(SELECT 1 FROM INSTALACAO i JOIN candidatos e ON i.equipamento_id=e.id WHERE i.ponto_id<>?) AS outros,
            EXISTS(SELECT 1 FROM VERIFICACAO_METROLOGICA v JOIN candidatos e ON v.equipamento_id=e.id) AS laudos
    """, "codigo outros laudos", [identificador_id,ponto_id])
    linhas, modelos = _instrumentos(q, registro_id, dados["modelo_id"], locais=False)
    criterios = linhas["criterios"][0]
    codigo, rows = criterios["codigo"], linhas["equipamentos"]
    if len(rows) != 1:
        return None
    row = rows[0]
    a, b = str(row["numero_serie"] or "").strip().upper(), str(dados["numero_serie"] or "").strip().upper()
    if (a and b and a != b) or row["tipo_radar_id"] != dados["tipo_radar_id"]:
        return None
    if row["decidido"] or not modelos_publicados_compativeis(modelos.get(row["modelo_id"]), modelos.get(dados["modelo_id"])):
        return None
    origens = row["vinculos"]
    do_orgao = [o for o in origens if o["fonte_id"] == fonte_id]
    if not do_orgao or any(o["decisao_id"] is not None
                         or str(o["identificador_na_fonte"] or "").strip().upper() != codigo for o in do_orgao):
        return None
    # Republicacao mais pobre preserva a relacao instalada conhecida, inclusive
    # quando o Inmetro ja corroborou o instrumento em seu proprio ponto.
    if a and not b:
        return equipamento_resolvido(row, modelos, dados["modelo_id"], com_modelo) if row["oficial"] else None
    if any(o["fonte_id"] != fonte_id or o["decisao_id"] is not None for o in origens):
        return None
    if criterios["outros"] or (not a and criterios["laudos"]):
        return None
    return equipamento_resolvido(row, modelos, dados["modelo_id"], com_modelo)


def reconciliar(conn):
    """Migra duplicatas comprovadas na transacao do chamador, mantendo aliases.

    Nao apaga publicacoes, pontos, instalacoes, documentos ou verificacoes.
    Decisoes humanas e grupos ambiguos ficam pendentes para revisao.
    """
    q = Leitura(conn)
    q.definir("candidatos", """SELECT * FROM (
        SELECT e.*,COUNT(*) OVER (PARTITION BY UPPER(TRIM(numero_serie)),tipo_radar_id) AS n
        FROM EQUIPAMENTO e) repetidos WHERE n>1""")
    linhas, modelos = _instrumentos(q)
    grupos = {}
    for r in linhas["equipamentos"]:
        grupos.setdefault((r["serie"], r["tipo_radar_id"]), []).append(r)
    res = {'grupos': len(grupos), 'equipamentos_reconciliados': 0, 'grupos_pendentes': 0}
    for (serie, _), rows in grupos.items():
        if (not serie_valida(serie) or rows[0]["tipo"] == "desconhecido"
                or any(not r["oficial"] or r["decidido"] for r in rows)
                or any(not _compativeis(modelos, a, b) for i, a in enumerate(rows) for b in rows[i+1:])):
            res['grupos_pendentes'] += 1
            continue
        registros = [v["registro_id"] for row in rows for v in row["vinculos"]]
        if len(registros) != len(set(registros)):
            res['grupos_pendentes'] += 1
            continue
        canonico = rows[0]['id']
        modelo = rows[0]['modelo_id']
        for r in rows[1:]:
            antigo = r['id']
            # Preserve o ID do vínculo remanescente e as vigências distintas.
            igual = "IS NOT DISTINCT FROM" if db.e_postgres(conn) else "IS"
            conn.execute(f"""
                DELETE FROM IDENTIFICADOR_EQUIPAMENTO AS velho
                WHERE velho.equipamento_id=? AND EXISTS (
                    SELECT 1 FROM IDENTIFICADOR_EQUIPAMENTO atual
                    WHERE atual.equipamento_id=? AND atual.identificador_id=velho.identificador_id
                      AND atual.vigencia_inicio {igual} velho.vigencia_inicio
                      AND atual.vigencia_fim {igual} velho.vigencia_fim)
            """, (antigo, canonico))
            for tabela in ('INSTALACAO', 'IDENTIFICADOR_EQUIPAMENTO', 'VERIFICACAO_METROLOGICA',
                           'OBSERVACAO_TRAFEGO', 'DECISAO_VALOR_CANONICO'):
                conn.execute('UPDATE %s SET equipamento_id=? WHERE equipamento_id=?' % tabela, (canonico, antigo))
            for tabela, campos in (("DOCUMENTO_EQUIPAMENTO","documento_id"),
                                   ("OPERACAO_EQUIPAMENTO","operacao_id"),
                                   ("VINCULO_REGISTRO_EQUIPAMENTO","registro_id,confianca,decisao_id")):
                conn.execute(f"""INSERT INTO {tabela}(equipamento_id,{campos})
                    SELECT ?,{campos} FROM {tabela} WHERE equipamento_id=? ON CONFLICT DO NOTHING""",
                    (canonico, antigo))
                conn.execute('DELETE FROM %s WHERE equipamento_id=?' % tabela, (antigo,))
            modelo = _complementado(modelos, modelo, r["modelo_id"])
            conn.execute('UPDATE EQUIPAMENTO SET modelo_id=?, '
                         'ano_fabricacao=COALESCE(ano_fabricacao,?), observacoes=COALESCE(observacoes,?) WHERE id=?',
                         (modelo, r['ano_fabricacao'], r['observacoes'], canonico))
            conn.execute("UPDATE EQUIPAMENTO_ALIAS SET equipamento_id=? WHERE equipamento_id=?", (canonico, antigo))
            conn.execute("INSERT INTO EQUIPAMENTO_ALIAS (alias_id, equipamento_id, criterio) VALUES (?,?,?)",
                         (antigo, canonico, 'serie_tipo_fabricante_ou_local_cadastral'))
            conn.execute('DELETE FROM EQUIPAMENTO WHERE id=?', (antigo,))
            res['equipamentos_reconciliados'] += 1
    return res
