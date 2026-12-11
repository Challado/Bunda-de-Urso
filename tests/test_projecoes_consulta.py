"""Equivalência e invalidação das projeções das consultas públicas."""
from contextlib import closing
import json
import unittest
from unittest.mock import patch

from coletor.base import ColetorBase
from core import consultas, db, dedup, governanca, painel_status, projecoes_consulta
from core.identidade import VisaoCanonica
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


class TestProjecoesConsulta(test_dedup.BaseDedup):
    def comparar(self):
        ao_vivo = VisaoCanonica(self.con, ao_vivo=True)
        projecoes_consulta.atualizar(self.con)
        materializada = VisaoCanonica(self.con)
        self.assertTrue(materializada.materializada)
        for campo in ("mapas", "grupos", "separacoes", "decisoes"):
            self.assertEqual(getattr(ao_vivo, campo), getattr(materializada, campo), campo)
        for tipo in ("ponto", "equipamento"):
            self.assertEqual(ao_vivo.aliases(tipo), materializada.aliases(tipo))
            for eid in (1, 2, 3, 4, 6, 7, 8, 100):
                self.assertEqual(ao_vivo.canonico(tipo, eid), materializada.canonico(tipo, eid))
                self.assertEqual(ao_vivo.membros(tipo, eid), materializada.membros(tipo, eid))
        return materializada

    def test_migracao_preenche_base_e_reversao_reconstroi_uma_cadeia(self):
        migracoes = governanca.migracoes_disponiveis()
        with patch.object(governanca, "migracoes_disponiveis", return_value=migracoes[:-1]):
            governanca.garantir_esquema(self.con)
        regra, *_ = cadastrar_grafo(self)
        ab = registrar(self.con, regra, 1, 2, escopo=None)
        registrar(self.con, regra, 2, 3, escopo="ponto")
        registrar(self.con, regra, 4, 5, escopo="equipamento")
        registrar(self.con, regra, 6, 7)
        registrar(self.con, regra, 3, 6, decisao="manter_separados")
        self.con.execute("INSERT INTO EQUIPAMENTO_ALIAS (alias_id,equipamento_id,criterio) VALUES (100,2,'teste')")
        self.con.commit()
        governanca.aplicar_migracoes(self.con)
        self.assertTrue(VisaoCanonica(self.con).materializada)
        visao = self.comparar()
        self.assertEqual(visao.membros("ponto", 3), [1, 2, 3])
        self.assertEqual(visao.canonico("equipamento", 100), 1)
        self.assertTrue(visao.separados("ponto", 2, 7))
        dedup.reverter_decisao(self.con, ab, "teste")
        self.assertTrue(VisaoCanonica(self.con).materializada)
        visao = self.comparar()
        self.assertEqual(visao.membros("ponto", 3), [2, 3])
        self.assertEqual(visao.membros("equipamento", 100), [2])
        self.assertTrue(visao.separados("ponto", 2, 7))
        with self.assertRaisesRegex(ValueError, "manter separados"):
            with db.transacao(self.con):
                registrar(self.con, regra, 2, 7)
                projecoes_consulta.atualizar(self.con)
        visao = VisaoCanonica(self.con)
        self.assertTrue(visao.materializada)
        self.assertTrue(visao.separados("ponto", 2, 7))

    def test_invalida_dependencias_e_respeita_rollback(self):
        governanca.garantir_esquema(self.con)
        regra, *_ = cadastrar_grafo(self)
        registrar(self.con, regra, 1, 2)
        self.con.execute("INSERT INTO EQUIPAMENTO_ALIAS (alias_id,equipamento_id,criterio) VALUES (100,2,'teste')")
        self.con.execute("INSERT INTO MUNICIPIO(codigo_ibge,uf_sigla,nome) VALUES ('3106200','MG','Belo Horizonte')")
        self.comparar()
        self.con.commit()
        dependencias = {
            "DECISAO_DUPLICIDADE": ("observacoes", "identidade"),
            "CANDIDATO_DUPLICIDADE": ("estado", "identidade"),
            "VINCULO_REGISTRO_PONTO": ("ponto_id", "identidade uf_cadastral"),
            "VINCULO_REGISTRO_EQUIPAMENTO": ("equipamento_id", "identidade"),
            "EQUIPAMENTO_ALIAS": ("equipamento_id", "identidade"),
            "FONTE": ("natureza_id", "identidade"),
            "NATUREZA_FONTE": ("codigo", "identidade"),
            "RECURSO_FONTE": ("uf_publicacao_sigla", "identidade uf_cadastral"),
            "ARTEFATO_COLETA": ("recurso_id", "identidade uf_cadastral"),
            "REGISTRO_FONTE": ("artefato_id", "identidade uf_cadastral"),
            "PAYLOAD_FONTE": ("uf_publicada_sigla", "uf_cadastral"),
            "PONTO_FISCALIZACAO": ("municipio_id", "uf_cadastral"),
            "MUNICIPIO": ("codigo_ibge", "uf_cadastral"),
        }
        for tabela, (coluna, estados) in dependencias.items():
            with self.subTest(tabela=tabela):
                self.con.execute(f"UPDATE {tabela} SET {coluna}={coluna}")
                validas = {"identidade", "uf_cadastral"} - set(estados.split())
                self.assertEqual(db.projecoes_validas(self.con), validas)
                self.assertEqual(VisaoCanonica(self.con).materializada, "identidade" in validas)
                self.con.rollback()
                self.assertEqual(db.projecoes_validas(self.con), {"identidade", "uf_cadastral"})

    def test_vinculo_oficial_muda_raiz_e_snapshot_e_tick_atualizam(self):
        governanca.garantir_esquema(self.con)
        regra, fonte, recurso, artefato = cadastrar_grafo(self)
        registrar(self.con, regra, 1, 2)
        self.con.execute("UPDATE FONTE SET natureza_id=? WHERE id=?",
                         (db.domain_id(self.con, "NATUREZA_FONTE", "comunitaria"), fonte))
        coletor = ColetorBase(conn=self.con)
        self.con.commit()
        coletor.publicar_snapshot([])
        self.assertEqual(VisaoCanonica(self.con).canonico("ponto", 2), 1)
        nova_fonte = self.fonte("Nova evidência oficial")
        rid = self.registro(self.artefato(self.recurso(nova_fonte)), {"UF": "RJ", "teste": 1})
        self.ligar_ponto(rid, 2)
        self.ligar_equip(rid, 2)
        self.con.execute("UPDATE RECURSO_FONTE SET uf_publicacao_sigla='BA' WHERE id=?", (recurso,))
        self.assertEqual(VisaoCanonica(self.con).canonico("ponto", 1), 2)
        self.assertFalse(VisaoCanonica(self.con).materializada)
        self.con.commit()
        painel_status.aquecer_resumo(self.con)
        visao = self.comparar()
        self.assertEqual(visao.canonico("ponto", 1), 2)
        self.assertEqual(visao.canonico("equipamento", 1), 2)

    def test_uf_publicada_preserva_prioridade_paginacao_e_aliases(self):
        governanca.garantir_esquema(self.con)
        regra, _, recurso, artefato = cadastrar_grafo(self)
        registrar(self.con, regra, 1, 2)
        self.con.execute("UPDATE RECURSO_FONTE SET uf_publicacao_sigla='BA' WHERE id=?", (recurso,))
        self.con.execute("INSERT INTO MUNICIPIO(codigo_ibge,uf_sigla,nome) VALUES ('3106200','MG','Belo Horizonte')")
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id='3106200' WHERE id=4")
        self.ligar_ponto(self.registro(artefato, {"qualquer": "valor"}), self.ponto())
        resultados = [consultas.buscar_cadastral(self.con, {"uf": uf}, limite=2, cursor="1")
                      for uf in ("MG", "BA", "RJ", "GO")]
        self.comparar()
        self.assertEqual(
            [consultas.buscar_cadastral(self.con, {"uf": uf}, limite=2, cursor="1")
             for uf in ("MG", "BA", "RJ", "GO")], resultados)
        self.con.execute("UPDATE PAYLOAD_FONTE SET uf_publicada_sigla='GO'")
        self.assertFalse("uf_cadastral" in db.projecoes_validas(self.con))
        self.assertEqual(consultas.buscar_cadastral(self.con, {"uf": "GO"})[1]["total_pontos"], 10)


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
