"""Exercite as chaves efetivas da base instalada, inclusive nas visões."""
from pathlib import Path
import re
from unittest.mock import patch

from core import consultas, db, governanca
from tests import test_dedup
from tests.test_identidade_sql import cadastrar_grafo


def preparar_dados(apoio):
    con = apoio.con
    regra, fonte, _, _ = cadastrar_grafo(apoio, 1)
    db.insert(con, "CANDIDATO_DUPLICIDADE", dict(
        regra_id=regra, registro_a_id=1, registro_b_id=2, score=1,
        estado="pendente", gerado_em="2026-12-18"))
    db.insert(con, "IDENTIFICADOR_EXTERNO", dict(
        fonte_id=fonte, valor="PI-01",
        tipo_identificador_id=db.domain_id(con, "TIPO_IDENTIFICADOR", "id_orgao")))
    con.execute("INSERT INTO OBSERVACAO_TRAFEGO(id,registro_fonte_id,ponto_id,volume_total) VALUES (1,1,1,42)")
    con.commit()


def simular_legado(con):
    # A versão 0029 não protegia vínculos sem data nem o espaço comum de IDs.
    con.execute("DROP INDEX IF EXISTS uq_id_equipamento_00")
    con.execute("DROP VIEW IF EXISTS TRIAGEM_CANDIDATO_DETALHE")
    con.execute("ALTER TABLE TRIAGEM_CANDIDATO ADD COLUMN encaminhamento TEXT")
    con.execute("INSERT INTO TRIAGEM_CANDIDATO VALUES (1,'moderado','revisao')")
    con.execute("""INSERT INTO IDENTIFICADOR_EQUIPAMENTO(identificador_id,equipamento_id)
                   VALUES (1,1),(1,1)""")
    con.execute("""INSERT INTO OBSERVACAO_TRAFEGO_SEM_LOCAL(id,registro_fonte_id,volume_total)
                   VALUES (1,2,33),(50,2,17)""")
    con.commit()


def conferir_migracao(teste, con):
    linhas = con.execute("""SELECT id,id_legado_sem_local,volume_total FROM OBSERVACAO_TRAFEGO
                            ORDER BY id""")
    teste.assertEqual([tuple(r) for r in linhas], [(1, None, 42), (50, 50, 17), (51, 1, 33)])
    teste.assertEqual(db.insert(con, "OBSERVACAO_TRAFEGO", {"ponto_id": 1, "registro_fonte_id": 1}), 52)
    teste.assertEqual([r["id"] for r in consultas.buscar_trafego(con, limite=0)[0]],
                      ["OT-52", "OT-51", "OT-50", "OT-1"])
    teste.assertEqual(db.insert(con, "AVALIACAO_CANDIDATO", dict(candidato_id=1, escopo="ponto")),
                      (1, "ponto"))
    teste.assertEqual(db.insert(con, "LIMITE_VELOCIDADE_REVISAO", dict(
        limite_id=799, categoria_veiculo_id=db.domain_id(con, "CATEGORIA_VEICULO", "geral"),
        ponto_id=1, velocidade_kmh=19, arquivado_em="2026-12-18")), 799)
    conferir_visoes(teste, con)
    for nivel, fluxo in (("moderado", "revisao"), ("fraco", "diagnostico"),
                         ("forte", "revisao"), ("contraditorio", "diagnostico"),
                         ("ja_associado", "ja_associado")):
        con.execute("UPDATE TRIAGEM_CANDIDATO SET nivel=?", (nivel,))
        teste.assertEqual(db.scalar(con, "SELECT encaminhamento FROM TRIAGEM_CANDIDATO_DETALHE"), fluxo)
    teste.assertEqual(db.scalar(con, "SELECT COUNT(*) FROM REGISTRO_FONTE_OFICIAL"), 2)
    for tabela, alvo in (("IDENTIFICADOR_EQUIPAMENTO", "equipamento_id"),
                         ("IDENTIFICADOR_PONTO", "ponto_id")):
        for ini, fim in ((None, None), ("2020-01-01", None), (None, "2019-01-01"),
                         ("2010-01-01", "2011-01-01")):
            for _ in range(2):
                con.execute(f"""INSERT OR IGNORE INTO {tabela}
                    (identificador_id,{alvo},vigencia_inicio,vigencia_fim) VALUES (1,1,?,?)""",
                            (ini, fim))
        teste.assertEqual(db.scalar(con, f"SELECT COUNT(*) FROM {tabela}"), 4)
    teste.assertEqual(db.scalar(con, "SELECT MIN(id) FROM IDENTIFICADOR_EQUIPAMENTO"), 1)


MATERIALIZADAS = {"COBERTURA_PONTO_PUBLICADA", "IDENTIDADE_PONTO_PUBLICADA",
                 "IDENTIDADE_EQUIPAMENTO_PUBLICADA", "REVISAO_IDENTIDADE",
                 "REVISAO_IDENTIDADE_PUBLICADA"}


def conferir_visoes(teste, con):
    doc = Path(__file__).resolve().parents[1] / "docs" / "CATALOGO_RELACIONAL.md"
    chaves = dict(re.findall(r"^\| `(\w+)` \| ([a-z_, ]+) \| ", doc.read_text(encoding="utf-8"), re.M))
    if db.e_postgres(con):
        visoes = {r[0].upper(): r[1] for r in con.execute("""
            SELECT relname, obj_description(oid,'pg_class') FROM pg_class
            WHERE relnamespace=current_schema()::regnamespace AND relkind IN ('v','m')
        """)}
        teste.assertEqual(set(visoes), set(chaves))
        for nome, chave in chaves.items():
            teste.assertIn(f"Chave lógica ({chave})", visoes[nome])
    else:
        for nome in MATERIALIZADAS:
            chaves.pop(nome)
    for nome, chave in chaves.items():
        with teste.subTest(visao=nome):
            nulo = " OR ".join(c + " IS NULL" for c in chave.split(", "))
            teste.assertIsNone(con.execute(f"""
                SELECT {chave} FROM {nome} GROUP BY {chave}
                HAVING COUNT(*) > 1 OR {nulo} LIMIT 1
            """).fetchone())


class TestChaves(test_dedup.BaseDedup):
    def test_migrar_colisoes_e_proteger_novas_escritas(self):
        antigas = [(v, p) for v, p in governanca.migracoes_disponiveis() if v < "0030"]
        with patch.object(governanca, "migracoes_disponiveis", return_value=antigas):
            governanca.garantir_esquema(self.con)
        preparar_dados(self)
        simular_legado(self.con)
        governanca.aplicar_migracoes(self.con)
        governanca.aplicar_migracoes(self.con)
        conferir_migracao(self, self.con)
        self.assertEqual(list(self.con.execute("PRAGMA foreign_key_check")), [])
        self.assertEqual(db.scalar(self.con, "PRAGMA foreign_keys"), 1)
        self.assertEqual(db.scalar(self.con, "PRAGMA legacy_alter_table"), 0)
        for col in ("ponto_id", "faixa_id", "registro_fonte_id", "categoria_veiculo_id"):
            dados = dict(limite_id=12, ponto_id=1, velocidade_kmh=19, categoria_veiculo_id=1,
                         arquivado_em="2026-12-01")
            if col == "faixa_id":
                del dados["ponto_id"]
            dados[col] = 999999
            with self.subTest(coluna=col), self.assertRaises(db.ErroIntegridade):
                db.insert(self.con, "LIMITE_VELOCIDADE_REVISAO", dados)

    def test_catalogo_e_dependencias(self):
        governanca.garantir_esquema(self.con)
        from core.manutencao.build_schema import emit
        raiz = Path(__file__).resolve().parents[1]
        for motor in ("sqlite", "postgres"):
            self.assertEqual(emit(motor), (raiz / "sql" / f"schema.{motor}.sql").read_text(encoding="utf-8"))
        doc = (raiz / "docs" / "CATALOGO_RELACIONAL.md").read_text(encoding="utf-8")
        objetos = list(self.con.execute("""SELECT name,type FROM sqlite_master
            WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'"""))
        self.assertEqual({r[0] for r in objetos} | MATERIALIZADAS,
                         {s.split('`')[1] for s in doc.splitlines() if s.startswith('| `')})
        for nome, tipo in objetos:
            with self.subTest(nome=nome):
                if tipo == "view":
                    self.con.execute(f"SELECT * FROM {nome} LIMIT 0")
                    continue
                cols = list(self.con.execute(f"PRAGMA table_info({nome})"))
                pk = [c for c in sorted(cols, key=lambda c: c[5]) if c[5]]
                self.assertTrue(pk)
                self.assertEqual(db._CHAVES_ESPECIAIS.get(nome, "id"), ", ".join(c[1] for c in pk))
                self.assertTrue(all(c[3] or (len(pk)==1 and c[2]=="INTEGER") for c in pk))
                self.assertIn(f"| `{nome}` | `{', '.join(c[1] for c in pk)}` |", doc)
                for _, _, alvo, campo, chave, *_ in self.con.execute(f"PRAGMA foreign_key_list({nome})"):
                    self.assertIn(f"`{campo} → {alvo}.{chave}`", next(
                        s for s in doc.splitlines() if s.startswith(f"| `{nome}` |")))
