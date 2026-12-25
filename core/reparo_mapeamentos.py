"""Completa campos perdidos na importacao, sem reinserir pontos nem reescrever bruto."""
import json
from collections import defaultdict

from .leitura_sql import Leitura, agrupar


def reparar(conn):
    from coletor.fontes.antt import ColetorANTT
    from coletor.fontes.inmetro import ColetorINMETRO
    from coletor.fontes.prf import ColetorPRFFixos
    from coletor.fontes import normalizacao as nz
    adaptadores = [('ANTT - ', object.__new__(ColetorANTT)),
                   ('INMETRO / ', object.__new__(ColetorINMETRO)),
                   ('PRF - Radares fixos', object.__new__(ColetorPRFFixos))]
    propostas = defaultdict(set)
    q = Leitura(conn)
    res = {'registros_lidos': 0, 'campos_completados': 0, 'campos_divergentes_preservados': 0}
    q.definir("origens", """SELECT r.id, r.payload_original, f.nome
        FROM REGISTRO_FONTE_DETALHE r JOIN ARTEFATO_COLETA a ON a.id=r.artefato_id
        JOIN RECURSO_FONTE rf ON rf.id=a.recurso_id JOIN FONTE f ON f.id=rf.fonte_id
        JOIN NATUREZA_FONTE n ON n.id=f.natureza_id AND n.codigo='oficial'
        WHERE f.nome LIKE 'ANTT - %' OR f.nome LIKE 'INMETRO / %' OR f.nome='PRF - Radares fixos'
    """)
    q.incluir("registros", "SELECT * FROM origens ORDER BY id", "id payload_original nome")
    q.incluir("pontos", """
        SELECT v.registro_id, v.ponto_id FROM VINCULO_REGISTRO_PONTO v JOIN origens r ON r.id=v.registro_id
        WHERE v.decisao_id IS NULL AND NOT EXISTS (SELECT 1 FROM RADAR_ALTERACAO a WHERE a.ponto_id=v.ponto_id)
    """, "registro_id ponto_id")
    q.incluir("instrumentos", """
        SELECT v.registro_id, v.equipamento_id FROM VINCULO_REGISTRO_EQUIPAMENTO v
        JOIN origens r ON r.id=v.registro_id WHERE v.decisao_id IS NULL
    """, "registro_id equipamento_id")
    for tabela in ("SITUACAO_OPERACIONAL", "TIPO_RADAR"):
        q.incluir(tabela, f"SELECT id,codigo FROM {tabela}", "id codigo")
    dados = q.executar()
    pontos = agrupar(dados["pontos"], "registro_id")
    instrumentos = agrupar(dados["instrumentos"], "registro_id")
    situacoes = {r["codigo"]: r["id"] for r in dados["SITUACAO_OPERACIONAL"]}
    tipos = {r["codigo"]: r["id"] for r in dados["TIPO_RADAR"]}
    for row in dados["registros"]:
        adaptador = next((a for prefixo,a in adaptadores if row['nome'].startswith(prefixo)), None)
        if adaptador is None:
            continue
        try:
            raw = json.loads(row['payload_original'])
            d = adaptador.normalizar(0, raw) if isinstance(raw, dict) else None
        except (ValueError, TypeError, AttributeError):
            continue
        if not d:
            continue
        res['registros_lidos'] += 1
        for ponto in pontos[row['id']]:
            pid = ponto['ponto_id']
            for coluna in ('km', 'tipo_pista'):
                if d.get(coluna) is not None:
                    propostas['PONTO_FISCALIZACAO', pid, coluna].add(d[coluna])
            if d.get('via_codigo'):
                via = nz.obter_via(conn, d['via_codigo'], d.get('via_tipo'))
                propostas['PONTO_FISCALIZACAO', pid, 'via_id'].add(via)
            if d.get('situacao') not in (None, 'desconhecido'):
                sid = situacoes[d['situacao']]
                propostas['PONTO_FISCALIZACAO', pid, 'situacao_operacional_id'].add(sid)
        # O tipo do equipamento não depende do histórico do ponto: a gravação
        # abaixo só completa tipo ausente ou desconhecido e nunca troca um
        # tipo já definido. Dentro do laço dos pontos, este trecho era
        # pulado em todo ponto com registro de auditoria, inclusive o
        # "criado pela coleta", e quase nenhum equipamento era corrigido.
        if d.get('tipo_radar') not in (None, 'desconhecido'):
            tid = tipos[d['tipo_radar']]
            for equip in instrumentos[row['id']]:
                propostas['EQUIPAMENTO', equip['equipamento_id'], 'tipo_radar_id'].add(tid)
    desconhecidos = {
        'situacao_operacional_id': situacoes['desconhecido'],
        'tipo_radar_id': tipos['desconhecido'],
    }
    for (tabela, eid, coluna), valores in propostas.items():
        if len(valores) != 1:
            res['campos_divergentes_preservados'] += 1
            continue
        valor = next(iter(valores))
        alteracao = conn.execute(
            f"UPDATE {tabela} SET {coluna}=? WHERE id=? AND ({coluna} IS NULL OR {coluna}=?)",
            (valor, eid, desconhecidos.get(coluna)))
        res['campos_completados'] += alteracao.rowcount
    return res
