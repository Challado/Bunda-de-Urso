"""Equivalência e invalidação das projeções das consultas públicas."""
from contextlib import closing
import json
import unittest
from unittest.mock import patch

from core import consultas, db, decisoes_identidade, dedup, governanca
from core.identidade import VisaoCanonica
from core.identidade_leitura import IdentidadeSQL
from tests import test_dedup


def cadastrar_grafo(dados, pares=5):
    """Pares de pontos e equipamentos, com chaves de origem distintas."""
    conn = dados.con
    fonte = dados.fonte("Fonte oficial")
    recurso = dados.recurso(fonte)
    artefato = dados.artefato(recurso)
    via = dados.via("BR-040")
    regra = db.insert(conn, "REGRA_DEDUPLICACAO", {
        "versao": "projecao", "descricao": "Teste", "configuracao_serializada": "{}",
        "inicio_validade": "2026-01-01",
    })
    for eid in range(1, pares * 2 + 1):
        rid = dados.registro(artefato, {"UF": "MG" if eid % 4 else "RJ", "id": eid})
        pid = dados.ponto(via_id=via, km=eid)
        equipamento = dados.equipamento(f"TESTE-{eid}")
        dados.ligar_equip(rid, equipamento)
        dados.ligar_ponto(rid, pid)
    return regra, fonte, recurso, artefato


def registrar(conn, regra, a, b, *, escopo="ambos", decisao="unificar"):
    data = "2026-12-01T00:00:00+00:00"
    candidato = db.insert(conn, "CANDIDATO_DUPLICIDADE", {
        "regra_id": regra, "registro_a_id": a, "registro_b_id": b, "score": 1,
        "estado": "consolidado", "gerado_em": data, "evidencias_resumo": json.dumps({"aplicado_em": data}),
    })
    obs = {} if escopo is None else {"escopo": escopo, "aplicada_em": data, "entidades": {
        tipo: {str(a): [a], str(b): [b]} for tipo in ("ponto", "equipamento") if escopo in ("ambos", tipo)
    }}
    return db.insert(conn, "DECISAO_DUPLICIDADE", {
        "candidato_id": candidato, "decidida_em": data, "ator": "teste", "decisao": decisao,
        "fundamentacao": "Prova de teste", "observacoes": json.dumps(obs),
    })


TABELAS_REMOVIDAS = (
    "COBERTURA_RESUMO", "COBERTURA_PONTO_RESUMO", "CONFIRMACAO_ARTEFATO_ATUAL",
    "CANONICO_ENTIDADE", "CANONICO_ALIAS_EQUIPAMENTO", "SEPARACAO_CANONICA",
    "UF_CADASTRAL_PUBLICADA", "PROJECAO_CONSULTA_INVALIDA",
)


class TestIdentidadeSQL(test_dedup.BaseDedup):
    def comparar(self, ids=range(1, 11)):
        escrita = VisaoCanonica(self.con)
        leitura = IdentidadeSQL(self.con)
        for tipo in ("ponto", "equipamento"):
            visao = "IDENTIDADE_PONTO" if tipo == "ponto" else "IDENTIDADE_EQUIPAMENTO_PUBLICA"
            global_sql = dict(self.con.execute(f"SELECT entidade_id, canonico_id FROM {visao}"))
            leitura.precarregar(tipo, [*ids, 100])
            self.assertEqual(escrita.aliases(tipo), [
                i for i in sorted([*ids, 100]) if leitura.canonico(tipo, i) != i])
            for eid in (*ids, 100):
                self.assertEqual(escrita.canonico(tipo, eid), leitura.canonico(tipo, eid))
                self.assertEqual(escrita.canonico(tipo, eid), global_sql.get(eid, eid))
                self.assertEqual(escrita.membros(tipo, eid), leitura.membros(tipo, eid))
            for a in ids:
                self.assertEqual([b for b in ids if escrita.separados(tipo, a, b)],
                                 [b for b in ids if leitura.separados(tipo, a, b)])
        return leitura

    def test_migracao_populada_aplicacao_reversao_e_preferencia_oficial(self):
        antigas = [(v, p) for v, p in governanca.migracoes_disponiveis() if v < "0026"]
        with patch.object(governanca, "migracoes_disponiveis", return_value=antigas):
            governanca.garantir_esquema(self.con)
        regra, fonte, recurso, artefato = cadastrar_grafo(self)
        ab = registrar(self.con, regra, 1, 2, escopo=None)
        registrar(self.con, regra, 2, 3, escopo="ponto")
        registrar(self.con, regra, 4, 5, escopo="equipamento")
        registrar(self.con, regra, 6, 7)
        registrar(self.con, regra, 3, 6, decisao="manter_separados")
        self.con.execute("INSERT INTO EQUIPAMENTO_ALIAS (alias_id,equipamento_id,criterio) VALUES (100,2,'teste')")
        snapshot = db.insert(self.con, "SNAPSHOT_PUBLICADO", dict(
            status="publicado", publicado_em="2026-12-01", identificador_versao="teste"))
        self.con.execute("INSERT INTO COBERTURA_RESUMO VALUES(1,?,NULL,'{}')", (snapshot,))
        self.con.execute("INSERT INTO COBERTURA_PONTO_RESUMO VALUES(1,'MG',NULL,'federal','fonte_oficial')")
        self.con.execute("INSERT INTO CANONICO_ENTIDADE VALUES('ponto',1,1),('ponto',2,1)")
        self.con.execute("INSERT INTO CANONICO_ALIAS_EQUIPAMENTO VALUES(100,1)")
        self.con.execute("INSERT INTO SEPARACAO_CANONICA VALUES('ponto',1,6)")
        self.con.execute("INSERT INTO UF_CADASTRAL_PUBLICADA VALUES(1,'MG')")
        execucao = db.insert(self.con, "EXECUCAO_COLETA", dict(recurso_id=recurso,
            iniciada_em="2026-12-01", status="ok", tentativas=1))
        self.con.execute("INSERT INTO EXECUCAO_ARTEFATO (execucao_id,artefato_id) VALUES (?,?)", (execucao,artefato))
        self.con.commit()
        self.assertTrue(all(db.tabela_existe(self.con, t) for t in TABELAS_REMOVIDAS))
        governanca.aplicar_migracoes(self.con)
        self.assertFalse(any(db.tabela_existe(self.con, t) for t in TABELAS_REMOVIDAS))
        self.assertEqual(db.scalar(self.con, "SELECT iniciada_em FROM ULTIMA_CONFIRMACAO_ARTEFATO"), "2026-12-01")
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM DECISAO_DUPLICIDADE_APLICACAO"), 4)
        self.assertEqual(db.scalar(self.con, "SELECT COUNT(*) FROM DECISAO_DUPLICIDADE_PONTO"), 8)
        visao = self.comparar()
        self.assertEqual(visao.membros("ponto", 3), [1, 2, 3])
        self.assertEqual(visao.canonico("equipamento", 100), 1)
        self.assertTrue(visao.separados("ponto", 2, 7))

        dedup.reverter_decisao(self.con, ab, "teste")
        visao = self.comparar()
        self.assertEqual(visao.membros("ponto", 3), [2, 3])
        self.assertEqual(visao.membros("equipamento", 100), [2])
        self.assertTrue(visao.separados("ponto", 2, 7))

        candidato = db.insert(self.con, "CANDIDATO_DUPLICIDADE", {
            "regra_id": regra, "registro_a_id": 2, "registro_b_id": 7, "score": 1,
            "estado": "pendente", "gerado_em": "2026-12-01",
        })
        dedup.decidir(self.con, candidato, "unificar", "teste", "Verificar validação", escopo="ponto")
        with self.assertRaisesRegex(ValueError, "manter separados"):
            dedup.aplicar(self.con, candidato)
        self.assertTrue(self.comparar().separados("ponto", 2, 7))

        self.con.execute("UPDATE FONTE SET natureza_id=? WHERE id=?",
                         (db.domain_id(self.con, "NATUREZA_FONTE", "comunitaria"), fonte))
        nova_fonte = self.fonte("Nova evidência oficial")
        rid = self.registro(self.artefato(self.recurso(nova_fonte)), {"UF": "RJ", "teste": 1})
        self.ligar_ponto(rid, 3)
        self.assertEqual(self.comparar().canonico("ponto", 2), 3)

    def test_uf_publicada_preserva_precedencia_sem_periodo_de_aquecimento(self):
        governanca.garantir_esquema(self.con)
        _, _, recurso, artefato = cadastrar_grafo(self)
        self.con.execute("UPDATE RECURSO_FONTE SET uf_publicacao_sigla='BA' WHERE id=?", (recurso,))
        self.con.execute("INSERT INTO MUNICIPIO(codigo_ibge,uf_sigla,nome) VALUES ('3106200','MG','Belo Horizonte')")
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id='3106200' WHERE id=4")
        self.ligar_ponto(self.registro(artefato, {"qualquer": "valor"}), self.ponto())
        self.assertEqual(consultas.buscar_cadastral(self.con, {"uf":"BA"})[1]["total_pontos"], 1)
        self.con.execute("UPDATE PAYLOAD_FONTE SET uf_publicada_sigla='GO'")
        self.assertEqual(consultas.buscar_cadastral(self.con, {"uf":"GO"})[1]["total_pontos"], 10)
        self.assertEqual(consultas.buscar_cadastral(self.con, {"uf":"MG"})[1]["total_pontos"], 1)


def cadastrar_volume_postgres(conn, pares):
    """Carga SQL determinística para exercitar o plano, com decisões aplicadas."""
    dados = test_dedup.BaseDedup()
    dados.con, dados._seq = conn, 0
    recurso = dados.recurso(dados.fonte("Fonte de volume"))
    conn.execute("UPDATE RECURSO_FONTE SET uf_publicacao_sigla='MG' WHERE id=?", (recurso,))
    artefato = dados.artefato(recurso)
    via = dados.via("BR-040")
    regra = db.insert(conn, "REGRA_DEDUPLICACAO", {
        "versao": "volume", "descricao": "Teste", "configuracao_serializada": "{}",
        "inicio_validade": "2026-01-01",
    })
    conn.execute("INSERT INTO PAYLOAD_FONTE(hash_registro,payload_original) VALUES (repeat('a',64),'{}')")
    conn.execute("""
        INSERT INTO PONTO_FISCALIZACAO(id,via_id,km)
        SELECT n, ?, (n+1)/2 FROM generate_series(1,?) n
    """, (via, pares * 2))
    conn.execute("""
        INSERT INTO REGISTRO_FONTE(id,artefato_id,numero_ordem,hash_registro,status_validacao)
        SELECT n, ?, n, repeat('a',64), 'ok' FROM generate_series(1,?) n
    """, (artefato, pares * 2))
    conn.execute("""
        INSERT INTO VINCULO_REGISTRO_PONTO(registro_id,ponto_id)
        SELECT n,n FROM generate_series(1,?) n
    """, (pares * 2,))
    conn.execute("""
        INSERT INTO CANDIDATO_DUPLICIDADE(id,regra_id,registro_a_id,registro_b_id,score,estado,gerado_em)
        SELECT n, ?, n*2-1, n*2, 1, 'consolidado', '2026-12-01' FROM generate_series(1,?) n
    """, (regra, pares))
    conn.execute("""
        INSERT INTO DECISAO_DUPLICIDADE(candidato_id,decisao,ator,fundamentacao,decidida_em,observacoes)
        SELECT n, 'unificar', 'teste', 'Teste', '2026-12-01',
               json_build_object('escopo','ponto','aplicada_em','2026-12-01','entidades',
                   json_build_object('ponto',json_build_object(n*2-1,json_build_array(n*2-1),
                                                               n*2,json_build_array(n*2))))::text
        FROM generate_series(1,?) n
    """, (pares,))
    conn.execute("ANALYZE")
    conn.commit()


class TestNormalizacaoDecisoesETrafego(test_dedup.BaseDedup):
    def test_aplicacao_usa_escopo_e_bloqueadores_relacionais(self):
        governanca.garantir_esquema(self.con)
        regra, *_ = cadastrar_grafo(self)
        cid = db.insert(self.con, "CANDIDATO_DUPLICIDADE", {
            "regra_id": regra, "registro_a_id": 1, "registro_b_id": 2, "score": 1,
            "estado": "pendente", "gerado_em": "2026-12-01",
        })
        decisoes_identidade.registrar_avaliacoes(self.con, [(cid, {"avaliacao_escopos": {
            "ponto": {"nivel": "contraditorio", "score": 0, "bloqueadores": [{"nome": "via_divergente"}]},
            "equipamento": {"nivel": "forte", "score": 1, "bloqueadores": []},
        }})])
        did = dedup.decidir(self.con, cid, "unificar", "teste", "Decisão", escopo="ponto")
        self.con.execute("UPDATE DECISAO_DUPLICIDADE SET observacoes=? WHERE id=?",
                         (json.dumps({"escopo": "equipamento", "forcar": True}), did))
        self.assertFalse(dedup.aplicar(self.con, cid)[0]["aplicado"])
        self.assertEqual(db.scalar(self.con, "SELECT estado FROM CANDIDATO_DUPLICIDADE_ESTADO"), "decidido_unificar")
        dedup.reverter_decisao(self.con, did, "teste")
        did = dedup.decidir(self.con, cid, "unificar", "teste", "Decisão", escopo="ponto", forcar=True)
        self.con.execute("UPDATE DECISAO_DUPLICIDADE SET observacoes='{}' WHERE id=?", (did,))
        self.assertTrue(dedup.aplicar(self.con, cid, "aplicador")[0]["aplicado"])
        self.assertEqual(db.scalar(self.con, "SELECT estado FROM CANDIDATO_DUPLICIDADE"), "pendente")
        with self.assertRaises(db.ErroIntegridade):
            self.con.execute("UPDATE CANDIDATO_DUPLICIDADE SET estado='consolidado' WHERE id=?", (cid,))
        self.assertEqual(db.scalar(self.con, "SELECT estado FROM CANDIDATO_DUPLICIDADE_ESTADO"), "consolidado")
        self.assertEqual(db.scalar(self.con, "SELECT aplicada_por FROM DECISAO_DUPLICIDADE_APLICACAO"), "aplicador")
        self.assertEqual(IdentidadeSQL(self.con).canonico("ponto", 2), 1)
        self.assertEqual(IdentidadeSQL(self.con).canonico("equipamento", 2), 2)
        dedup.reverter_decisao(self.con, did, "teste")
        self.assertEqual(db.scalar(self.con, "SELECT estado FROM CANDIDATO_DUPLICIDADE_ESTADO"), "pendente")
        self.assertEqual(db.scalar(self.con, "SELECT count(*) FROM DECISAO_DUPLICIDADE_APLICACAO"), 1)

    def test_migracao_trafego_conserva_faixa_informada_e_historico_sem_local(self):
        antigos = [(v, p) for v, p in governanca.migracoes_disponiveis() if v < "0027"]
        with patch.object(governanca, "migracoes_disponiveis", return_value=antigos):
            governanca.garantir_esquema(self.con)
        _, _, _, artefato = cadastrar_grafo(self, 1)
        rid = self.registro(artefato, {"volume": 90})
        faixa = self.faixa(2)
        self.con.execute("PRAGMA ignore_check_constraints=ON")
        self.con.execute("""
            INSERT INTO OBSERVACAO_TRAFEGO (id,registro_fonte_id,ponto_id,faixa_id) VALUES
                (100,?,1,?), (101,?,NULL,NULL)
        """, (rid, faixa, rid))
        self.con.execute("PRAGMA ignore_check_constraints=OFF")
        self.con.commit()
        governanca.aplicar_migracoes(self.con)
        dados = self.con.execute("SELECT id,ponto_id,faixa_id FROM OBSERVACAO_TRAFEGO_LOCAL ORDER BY id")
        self.assertEqual([tuple(r) for r in dados], [(100, 2, faixa), (101, None, None)])
        self.assertIsNone(db.scalar(self.con, "SELECT ponto_id FROM OBSERVACAO_TRAFEGO WHERE id=100"))
        with self.assertRaises(db.ErroIntegridade):
            db.insert(self.con, "OBSERVACAO_TRAFEGO", {"registro_fonte_id": rid, "ponto_id": 2, "faixa_id": faixa})
        novo = db.insert(self.con, "OBSERVACAO_TRAFEGO", {"registro_fonte_id": rid, "ponto_id": 2})
        self.assertGreater(novo, 101)
        self.assertEqual(consultas.buscar_trafego(self.con, ponto_id=2)[1]["total_observacoes"], 2)
