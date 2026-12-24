"""Importação transacional contra um servidor PostgreSQL real de testes."""

from contextlib import closing
from decimal import Decimal
import gzip
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from core import db, governanca
from core.manutencao.migrar_postgres import ErroMigracao, importar, preparar_origem


@unittest.skipUnless(os.environ.get("RADAR_TESTE_POSTGRES"), "Requer PostgreSQL de testes.")
class MigrarPostgresTest(unittest.TestCase):
    def setUp(self):
        from psycopg import sql

        self.sql = sql
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.origem = Path(temp.name) / "origem.sqlite3"
        self.copia = Path(temp.name) / "copia.sqlite3"
        self.esquema = "radar_teste_" + uuid4().hex
        self.pg = db.connect_postgres(conninfo=os.environ["RADAR_TESTE_POSTGRES"], autocommit=True)
        self.addCleanup(self.pg.close)
        self.addCleanup(self.pg.execute, sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE")
                        .format(sql.Identifier(self.esquema)))

        with closing(db.connect(self.origem)) as c:
            governanca.garantir_esquema(c)
            c.execute("INSERT INTO traseiro_local(singleton, uuid, criado_em) VALUES (1, 'local', '2026-11-19')")
            c.execute("INSERT INTO ponto_fiscalizacao(id, km, observacoes) VALUES (?, ?, ?)",
                      (3000000000, 1.23456789, "Radar ç\nsegunda linha \t \\N"))
            c.execute("INSERT INTO ponto_fiscalizacao(id) VALUES (3000000010)")
            c.execute("DELETE FROM ponto_fiscalizacao WHERE id=3000000010")
            c.execute("UPDATE traseiro_ponto_pendente SET revisao=17 WHERE ponto_id=3000000000")
            c.execute("""
                INSERT INTO snapshot_publicado(id, publicado_em, status, identificador_versao)
                VALUES (2, '2026-11-19T12:00:00-03:00', 'publicado', 'pai')
            """)
            c.execute("""
                INSERT INTO snapshot_publicado(id, anterior_id, publicado_em, status, identificador_versao)
                VALUES (1, 2, '2026-11-19T16:00:00Z', 'publicado', 'filho')
            """)
            c.commit()
        preparar_origem(self.origem, self.copia)

    def tabela(self, nome):
        return self.sql.Identifier(self.esquema, nome)

    def esquema_existe(self):
        return self.pg.execute("SELECT to_regnamespace(%s) IS NOT NULL", (self.esquema,)).fetchone()[0]

    def test_0030_chaves_e_visoes(self):
        from psycopg.conninfo import conninfo_to_dict
        from core import config, postgres_runtime
        from tests import test_dedup, test_normalizacao_0030 as formas

        with closing(db.connect_sqlite(":memory:")) as origem:
            apoio = test_dedup.BaseDedup()
            apoio.con, apoio._seq = origem, 0
            governanca.garantir_esquema(origem)
            formas.preparar_dados(apoio)
            importar(origem, self.pg, self.esquema)
            tabelas = {r[0] for r in origem.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            fks = {(n.lower(), r[3].lower(), r[2].lower(), r[4].lower()) for n in tabelas
                   for r in origem.execute(f"PRAGMA foreign_key_list({n})")}
            pks = {n.lower(): [r[1].lower() for r in sorted(origem.execute(f"PRAGMA table_info({n})"),
                                                          key=lambda r:r[5]) if r[5]] for n in tabelas}
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        with closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as conn:
            conn.execute("ALTER TABLE OBSERVACAO_TRAFEGO DROP COLUMN id_legado_sem_local")
            conn.execute("ALTER TABLE OBSERVACAO_TRAFEGO ADD CHECK ((ponto_id IS NULL) <> (faixa_id IS NULL))")
            pasta = Path(config.SQL_DIR, "migracoes")
            conn.execute("ALTER TABLE CANDIDATO_DUPLICIDADE DROP CONSTRAINT CK_CANDIDATO_ESTADO_INDEPENDENTE")
            conn.execute(next(pasta.glob("0027_*.postgres.sql")).read_text())
            conn.execute("DELETE FROM MIGRACAO_GOVERNANCA WHERE versao='0030'")
            formas.simular_legado(conn)
            governanca.atualizar_esquema_postgres(conn)
            governanca.atualizar_esquema_postgres(conn)
            formas.conferir_migracao(self, conn)
            vinculos = list(conn.execute("""
                SELECT t.relname, a.attname, d.relname, b.attname FROM pg_constraint c
                JOIN pg_class t ON t.oid=c.conrelid JOIN pg_class d ON d.oid=c.confrelid
                JOIN LATERAL unnest(c.conkey,c.confkey) k(x,y) ON true
                JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=k.x
                JOIN pg_attribute b ON b.attrelid=d.oid AND b.attnum=k.y
                WHERE c.connamespace=current_schema()::regnamespace AND c.contype='f' AND c.convalidated
            """))
            self.assertCountEqual(fks, [tuple(r) for r in vinculos])
            primarias = conn.execute("""
                SELECT t.relname,array_agg(a.attname::text ORDER BY k.ord) FROM pg_class t
                LEFT JOIN pg_index i ON i.indrelid=t.oid AND i.indisprimary
                LEFT JOIN LATERAL unnest(i.indkey) WITH ORDINALITY k(n,ord) ON true
                LEFT JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=k.n AND a.attnotnull
                WHERE t.relnamespace=current_schema()::regnamespace AND t.relkind='r' GROUP BY t.relname
            """)
            self.assertEqual(pks, {r[0]:r[1] for r in primarias})

    def test_cruzar_fontes_auxiliares_no_postgres(self):
        from psycopg.conninfo import conninfo_to_dict
        from core import postgres_runtime
        from tests.test_auxiliares_nacionais import conferir_cruzamento

        with closing(db.connect_sqlite_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        with closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as conn:
            conferir_cruzamento(self, conn, self.origem.parent)

    def test_sinalizacao_da_antt_em_lotes_no_postgres(self):
        from psycopg.conninfo import conninfo_to_dict
        from coletor.fontes.antt_sinalizacao import ColetorANTTSinalizacao
        from core import config, postgres_runtime
        from tests.test_leituras_federais import PLACA

        with closing(db.connect_sqlite_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        arquivo = self.origem.parent / "placas.json"
        arquivo.write_text(json.dumps({"velocidade_maxima": [PLACA] * 501}))
        with (closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as conn,
              patch.object(config, "RAW_DIR", self.origem.parent / "raw")):
            c = ColetorANTTSinalizacao(conn=conn)
            r = c.sincronizar(str(arquivo))
            self.assertEqual(r["evidencias_documentais"], 501)
            self.assertIsNone(r["snapshot_id"])
            self.assertTrue(c.sincronizar(str(arquivo))["sem_mudanca"])
            self.assertEqual(tuple(conn.execute("""
                SELECT COUNT(*), COUNT(DISTINCT hash_registro), MAX(numero_ordem)
                FROM REGISTRO_FONTE WHERE artefato_id=? AND status_validacao='documental'
            """, (r["artefato_id"],)).fetchone()), (501, 1, 500))

    def test_atualizacao_libera_maparadar_sem_incluir_na_vistoria_do_bundita(self):
        from psycopg.conninfo import conninfo_to_dict
        from coletor.fontes.maparadar import ColetorMapaRadar
        from core import config, postgres_runtime

        with closing(db.connect_sqlite_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        with (closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as conn,
              patch.object(config, "RAW_DIR", self.origem.parent / "raw")):
            coleta = ColetorMapaRadar("PR", conn=conn).ingerir_registros([{
                "id_maparadar": 42, "tipo_codigo": 1, "latitude": -24.9555, "longitude": -53.4552,
            }], publicar=False)
            ponto_id = coleta["detalhes"][0]["ponto_id"]
            bundita = governanca.submeter(conn, {"latitude": -23.55, "longitude": -46.63})
            conn.execute("UPDATE PONTO_FISCALIZACAO SET verificacao_status='nao_verificado' WHERE id=?", (ponto_id,))
            conn.execute("DELETE FROM MIGRACAO_GOVERNANCA WHERE versao IN ('0028','0029')")
            conn.commit()

            governanca.atualizar_esquema_postgres(conn)
            conn.execute("""WITH evento AS (
                INSERT INTO TRASEIRO_EVENTO(uuid,origem,tipo,chave,revisao,acao,documento,recebido_em)
                VALUES ('evento','par','radar.v1','uma chave',1,'publicar','{}','2026-12-01')
                RETURNING seq)
                INSERT INTO TRASEIRO_CADASTRO(evento_id) SELECT seq FROM evento""")
            self.assertEqual(db.scalar(conn, "SELECT count(*) FROM TRASEIRO_CADASTRO"), 1)
            ponto = db.query_one(conn, "SELECT procedencia,verificacao_status FROM PONTO_FISCALIZACAO WHERE id=?",
                                 (ponto_id,))
            self.assertEqual(tuple(ponto), ("colaborativo", "verificado"))
            fila, meta = governanca.listar_pendentes(conn)
            self.assertEqual(meta["total"], 1)
            self.assertEqual([(p["id"], p["verificacao_status"]) for p in fila],
                             [(bundita["cadastros"][0]["id"], "nao_verificado")])

    def _base_com_cobertura(self):
        from psycopg.conninfo import conninfo_to_dict
        from core import postgres_runtime
        from tests.test_equipamentos_lote import cadastrar_ponto_agrupado

        with closing(db.connect_sqlite(":memory:")) as origem:
            governanca.garantir_esquema(origem)
            cadastrar_ponto_agrupado(origem, 3)
            origem.execute("""INSERT INTO SNAPSHOT_PUBLICADO(id,publicado_em,status,identificador_versao)
                              VALUES (1,'2026-01-01','publicado','inicial')""")
            origem.commit()
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        escrita = postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)
        self.addCleanup(escrita.close)
        return escrita, opcoes

    @patch("web.nucleo._idade_segundos", new=lambda valor: 10 if valor else None)
    def test_identidade_ao_vivo_ativa_reverte_e_preserva_fotografia(self):
        from core import cobertura_sql, identidade_sql, painel_status, postgres_runtime
        from tests.test_equipamentos_lote import corpo_detalhe

        escrita, opcoes = self._base_com_cobertura()
        vigente = cobertura_sql.PUBLICACAO_VIGENTE

        def conferir(con, tipo, esperado):
            recorte = identidade_sql.mapa_recortado(tipo, "SELECT CAST(? AS bigint) AS id", postgres=True)
            self.assertEqual(dict(con.execute(recorte, (2,))), esperado)

        self.assertTrue(db.scalar(escrita, vigente))
        conferir(escrita, "ponto", {1: 1, 2: 1, 3: 1})
        conferir(escrita, "equipamento", {1: 1, 2: 1})
        escrita.execute("DELETE FROM DECISAO_DUPLICIDADE_APLICACAO WHERE decisao_id=-1")
        escrita.execute("UPDATE FONTE SET natureza_id=natureza_id")
        escrita.execute("""INSERT INTO VINCULO_REGISTRO_PONTO(registro_id,ponto_id)
                           VALUES (1,1) ON CONFLICT DO NOTHING""")
        self.assertTrue(db.scalar(escrita, vigente))
        original = corpo_detalhe(escrita, "radares", "P-2")
        total = painel_status.cobertura(escrita)["totais"]["total"]
        escrita.commit()
        reverter = "UPDATE DECISAO_DUPLICIDADE SET revertida_em=clock_timestamp() WHERE id=1"
        escrita.execute(reverter)
        self.assertFalse(db.scalar(escrita, vigente))
        conferir(escrita, "ponto", {2: 2, 3: 2})
        conferir(escrita, "equipamento", {})
        escrita.rollback()
        self.assertTrue(db.scalar(escrita, vigente))
        with closing(postgres_runtime.conectar(db.connect_postgres, leitura=True, opcoes=opcoes)) as anterior:
            self.assertTrue(db.scalar(anterior, vigente))
            escrita.execute(reverter)
            escrita.commit()
            conferir(anterior, "ponto", {1: 1, 2: 1, 3: 1})
        with closing(postgres_runtime.conectar(db.connect_postgres, leitura=True, opcoes=opcoes)) as nova:
            self.assertFalse(db.scalar(nova, vigente))
            conferir(nova, "ponto", {2: 2, 3: 2})
            conferir(nova, "equipamento", {})
            self.assertNotEqual(corpo_detalhe(nova, "radares", "P-2"), original)
            self.assertEqual(painel_status.cobertura(nova)["totais"]["total"], total + 1)
        db.confirmar_publicacao(escrita, True)
        self.assertTrue(db.scalar(escrita, vigente))
        conferir(escrita, "ponto", {2: 2, 3: 2})
        escrita.execute("UPDATE DECISAO_DUPLICIDADE SET revertida_em=NULL WHERE id=1")
        escrita.execute("DELETE FROM DECISAO_DUPLICIDADE_APLICACAO WHERE decisao_id=1")
        db.confirmar_publicacao(escrita, True)
        self.assertTrue(db.scalar(escrita, vigente))
        conferir(escrita, "equipamento", {})
        escrita.execute("""INSERT INTO DECISAO_DUPLICIDADE_APLICACAO(decisao_id,aplicada_em)
                           VALUES (1,clock_timestamp())""")
        escrita.commit()
        self.assertFalse(db.scalar(escrita, vigente))
        conferir(escrita, "equipamento", {1: 1, 2: 1})
        self.assertEqual(corpo_detalhe(escrita, "radares", "P-2"), original)
        self.assertEqual(painel_status.cobertura(escrita)["totais"]["total"], total)
        escrita.execute("DELETE FROM VINCULO_REGISTRO_PONTO WHERE ponto_id=1")
        db.confirmar_publicacao(escrita, True)
        conferir(escrita, "ponto", {1: 2, 2: 2, 3: 2})
        escrita.execute("INSERT INTO VINCULO_REGISTRO_PONTO(registro_id,ponto_id) VALUES (1,1)")
        escrita.commit()
        conferir(escrita, "ponto", {1: 1, 2: 1, 3: 1})

    def test_0032_falha_na_renovacao_da_cobertura_preserva_decisao(self):
        from core import cobertura_sql, identidade_sql

        conn, _ = self._base_com_cobertura()
        executar = conn.execute
        renovacoes = []

        def falhar(sql, *args, **kwargs):
            if sql.startswith("REFRESH "):
                renovacoes.append(sql)
                raise RuntimeError("interrupção de teste")
            return executar(sql, *args, **kwargs)

        conn.execute("UPDATE DECISAO_DUPLICIDADE SET revertida_em=clock_timestamp() WHERE id=1")
        with patch("core.atualizacoes.evento") as evento, patch.object(conn, "execute", side_effect=falhar):
            db.confirmar_publicacao(conn, True)
            evento.assert_called_once()
        self.assertEqual(renovacoes, ["REFRESH MATERIALIZED VIEW CONCURRENTLY COBERTURA_PONTO_PUBLICADA"])
        self.assertFalse(db.scalar(conn, cobertura_sql.PUBLICACAO_VIGENTE))
        mapa = identidade_sql.mapa_recortado("equipamento", "SELECT CAST(2 AS bigint) AS id", postgres=True)
        self.assertEqual(list(conn.execute(mapa)), [])
        db.confirmar_publicacao(conn, True)
        self.assertTrue(db.scalar(conn, cobertura_sql.PUBLICACAO_VIGENTE))
        self.assertEqual(list(conn.execute(mapa)), [])

    def test_0032_nao_serializa_escritas_em_linhas_distintas(self):
        from core import cobertura_sql, postgres_runtime

        primeira, opcoes = self._base_com_cobertura()
        primeira.execute("UPDATE VINCULO_REGISTRO_PONTO SET ponto_id=ponto_id WHERE 1=0")
        self.assertTrue(db.scalar(primeira, cobertura_sql.PUBLICACAO_VIGENTE))
        primeira.commit()
        with closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as segunda:
            for sql in (
                "UPDATE DECISAO_DUPLICIDADE SET fundamentacao=fundamentacao WHERE id=?",
                "UPDATE VINCULO_REGISTRO_PONTO SET ponto_id=ponto_id WHERE ponto_id=?",
            ):
                with self.subTest(sql=sql):
                    try:
                        segunda.execute("SET LOCAL lock_timeout='400ms'")
                        self.assertEqual(primeira.execute(sql, (1,)).rowcount, 1)
                        self.assertEqual(segunda.execute(sql, (2,)).rowcount, 1)
                    finally:
                        segunda.rollback()
                        primeira.rollback()

    def test_0032_catalogo_igual_ao_de_instalacao_nova(self):
        conn, _ = self._base_com_cobertura()

        def catalogo():
            return list(conn.execute("""
                SELECT relkind::text, relname, CASE WHEN relkind IN ('v','m')
                    THEN pg_get_viewdef(oid) END FROM pg_class WHERE relnamespace=current_schema()::regnamespace
                UNION ALL SELECT 'trigger', t.tgname, pg_get_triggerdef(t.oid)
                    FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
                    WHERE NOT t.tgisinternal AND c.relnamespace=current_schema()::regnamespace
                UNION ALL SELECT 'funcao', proname, pg_get_functiondef(oid)
                    FROM pg_proc WHERE pronamespace=current_schema()::regnamespace
                ORDER BY 1,2,3
            """))

        novo = catalogo()
        self.assertEqual([n for k, n, _ in novo if k == 'm'], ['cobertura_ponto_publicada'])
        self.assertFalse(any(n == 'invalidar_identidade' or
                             (k == 'trigger' and n.startswith('identidade_')) for k, n, _ in novo))
        pasta = Path(__file__).resolve().parents[1] / "sql" / "migracoes"
        conn.execute((pasta / "0031_identidade_publicada.postgres.sql").read_text(encoding="utf-8"))
        conn.execute("DELETE FROM MIGRACAO_GOVERNANCA WHERE versao='0032'")
        conn.commit()
        self.assertEqual(sum(k == 'trigger' and n.startswith('identidade_') for k, n, _ in catalogo()), 23)
        governanca.atualizar_esquema_postgres(conn)
        governanca.atualizar_esquema_postgres(conn)
        self.assertEqual(catalogo(), novo)

    def test_auditoria_uma_leitura_no_postgres(self):
        from psycopg.conninfo import conninfo_to_dict
        from core import postgres_runtime
        from tests.test_auditoria_sql import preparar, conferir, linhas_publicas

        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        for quantidade in (2, 24):
            with closing(db.connect_sqlite(":memory:")) as origem:
                governanca.garantir_esquema(origem)
                ids = preparar(origem, quantidade)
                esperadas = linhas_publicas(origem)
                importar(origem, self.pg, self.esquema, recriar=quantidade > 2)
            with closing(postgres_runtime.conectar(db.connect_postgres, leitura=True, opcoes=opcoes)) as conn:
                def medir(funcao, args, kwargs):
                    # Intercepte também chamadas via conn.cursor().execute(...).
                    comandos = []
                    executar = conn.cursor_factory.execute

                    def contar(cursor, sql, params=None, **opcoes):
                        comandos.append((sql, params))
                        return executar(cursor, sql, params, **opcoes)

                    with patch.object(conn.cursor_factory, "execute", contar):
                        resultado = funcao(conn, *args, **kwargs)
                    self.assertEqual(len(comandos), 1, [str(c[0])[:90] for c in comandos])
                    sql, params = comandos[0]
                    self.assertTrue(conn.execute("EXPLAIN " + sql, params).fetchall())
                    return resultado

                conferir(self, conn, ids, quantidade, medir)
                self.assertEqual(linhas_publicas(conn), esperadas)

    def test_desempate_do_maparadar_no_postgres(self):
        from psycopg.conninfo import conninfo_to_dict
        from core import config, cruzamentos, postgres_runtime
        from tests.test_desempate_maparadar import montar_par

        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        with patch.multiple(config, DATA_DIR=pasta.name, RAW_DIR=pasta.name + "/raw",
                            STAGING_DIR=pasta.name + "/staging"), \
                closing(db.connect_sqlite(":memory:")) as origem:
            governanca.garantir_esquema(origem)
            oficial, marcador = montar_par(origem)
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        with closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as conn:
            simulado = cruzamentos.desempatar(conn, [marcador], aplicar=False)
            self.assertEqual((simulado["avaliados"], simulado["unidos"], simulado["motivos"]), (1, 1, {}))
            self.assertEqual(simulado["pares"], [{"contribuicao": f"P-{marcador}", "oficial": f"P-{oficial}",
                                                  "distancia_metros": 14.0}])
            self.assertIsNone(conn.execute("SELECT resolvido_em FROM CORRESPONDENCIA_PONTO").fetchone()[0])
            self.assertEqual(cruzamentos.desempatar(conn, [marcador])["unidos"], 1)
            conn.commit()
            self.assertEqual(tuple(conn.execute(
                "SELECT status,resolvido_por FROM CORRESPONDENCIA_PONTO").fetchone()),
                ("oficial_vence", "Desempate automático"))
            self.assertEqual(conn.execute("SELECT verificacao_status FROM PONTO_FISCALIZACAO WHERE id=?",
                                          (marcador,)).fetchone()[0], "desabilitado")
            repetido = cruzamentos.desempatar(conn, [marcador])
            self.assertEqual((repetido["avaliados"], repetido["unidos"]), (0, 0))

    def test_detalhe_de_ponto_equipamentos_em_lote_no_postgres(self):
        from psycopg.conninfo import conninfo_to_dict
        from core import postgres_runtime
        from tests.test_equipamentos_lote import cadastrar_ponto_agrupado, corpo_detalhe

        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        contagens = []
        for total in (2, 20):
            with closing(db.connect_sqlite(":memory:")) as origem:
                governanca.garantir_esquema(origem)
                membros, _ = cadastrar_ponto_agrupado(origem, total)
                importar(origem, self.pg, self.esquema, recriar=bool(contagens))
            with closing(postgres_runtime.conectar(db.connect_postgres, leitura=True, opcoes=opcoes)) as conn:
                with patch.object(conn, "execute", wraps=conn.execute) as executar:
                    corpo = json.loads(corpo_detalhe(conn, "radares", f"P-{membros[0][0]}"))
                contagens.append(executar.call_count)
                ponto = corpo["resultado"]["pontos"][0]
                self.assertEqual(len(ponto["aliases"]), total - 1)
                self.assertEqual(len(ponto["equipamentos"]), total // 2)
                self.assertEqual(len(ponto["equipamentos"][0]["verificacoes_metrologicas"]), 3)
        self.assertEqual(contagens, [1, 1])

    def test_migracao_das_projecoes_e_consultas_publicas_indexadas(self):
        from psycopg import Connection
        from psycopg.conninfo import conninfo_to_dict
        from core import caminhos, config, postgres_runtime
        from core.identidade_leitura import IdentidadeSQL
        from tests.test_identidade_sql import TABELAS_REMOVIDAS, cadastrar_volume_postgres
        from web import nucleo
        from coletor.base import ColetorBase

        with closing(db.connect_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        comandos = []

        class ConexaoMedida(Connection):
            def execute(self, query, params=None, **kwargs):
                comandos.append(str(query).lower().lstrip())
                return super().execute(query, params, **kwargs)

        def rota(caminho, consulta=""):
            comandos.clear()
            status, _, corpo = nucleo.handle_request({
                "REQUEST_METHOD": "GET", "PATH_INFO": caminho, "QUERY_STRING": consulta,
            })
            self.assertEqual(status, 200)
            self.assertEqual(len(comandos), 1, (caminho, [q[:80] for q in comandos]))
            self.assertFalse(any(not q.startswith(("select", "with", "show")) for q in comandos), comandos)
            return corpo if isinstance(corpo, dict) else json.loads(corpo)

        with closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as escrita:
            pasta = Path(config.SQL_DIR, "migracoes")
            for versao in ("0024", "0025"):
                escrita.execute(next(pasta.glob(f"{versao}_*.postgres.sql")).read_text())
            escrita.execute("DELETE FROM MIGRACAO_GOVERNANCA WHERE versao IN ('0026','0027')")
            escrita.execute("ALTER TABLE CANDIDATO_DUPLICIDADE DROP CONSTRAINT CK_CANDIDATO_ESTADO_INDEPENDENTE")
            cadastrar_volume_postgres(escrita, 5000)
            escrita.execute("INSERT INTO COBERTURA_RESUMO VALUES (1,1,NULL,'{}')")
            escrita.execute("INSERT INTO COBERTURA_PONTO_RESUMO VALUES (1,'MG',NULL,'federal','fonte_oficial')")
            escrita.execute("INSERT INTO CANONICO_ENTIDADE VALUES ('ponto',1,1),('ponto',2,1)")
            escrita.execute("INSERT INTO CANONICO_ALIAS_EQUIPAMENTO VALUES (900,901)")
            escrita.execute("INSERT INTO SEPARACAO_CANONICA VALUES ('ponto',1,3)")
            escrita.execute("INSERT INTO UF_CADASTRAL_PUBLICADA VALUES (1,'MG')")
            escrita.execute("""
                WITH execucao AS (
                    INSERT INTO EXECUCAO_COLETA (recurso_id,iniciada_em,status,tentativas)
                    SELECT recurso_id,'2026-12-02','ok',1 FROM ARTEFATO_COLETA LIMIT 1
                    RETURNING id
                )
                INSERT INTO EXECUCAO_ARTEFATO(execucao_id,artefato_id)
                SELECT id,(SELECT MIN(id) FROM ARTEFATO_COLETA) FROM execucao
            """)
            escrita.commit()
            self.assertTrue(all(db.tabela_existe(escrita, t) for t in TABELAS_REMOVIDAS))
            governanca.atualizar_esquema_postgres(escrita)
            self.assertFalse(any(db.tabela_existe(escrita, t) for t in TABELAS_REMOVIDAS))
            self.assertEqual(db.scalar(escrita, "SELECT count(*) FROM DECISAO_DUPLICIDADE_APLICACAO"), 5000)
            self.assertIsNotNone(db.scalar(escrita, "SELECT iniciada_em FROM ULTIMA_CONFIRMACAO_ARTEFATO"))
            with self.assertRaises(db.ErroIntegridade), escrita.transaction():
                escrita.execute("UPDATE CANDIDATO_DUPLICIDADE SET estado='consolidado' WHERE id=1")

            with (patch.object(caminhos, "motor_banco", return_value="postgres"),
                  patch.object(caminhos, "postgres", return_value=opcoes),
                  patch.object(config, "DB_PATH", None),
                  patch.object(db, "connect_postgres", side_effect=ConexaoMedida.connect),
                  patch("core.identidade.VisaoCanonica", side_effect=AssertionError("grafo Python"))):
                for caminho, consulta in (
                    ("/api/v1/radares/P-225", ""), ("/api/v1/radares/busca", "uf=MG&limite=200"),
                    ("/api/v1/radares/busca", "uf=MG&limite=0"),
                    ("/api/v1/radares", "lat=-19.9&lon=-43.9&raio=2000&limite=200"),
                    ("/api/v1/status/estados", ""), ("/api/v1/status/estados/MG", ""),
                    ("/api/v1/radares/P-225/historico", ""),
                ):
                    rota(caminho, consulta)
                    self.assertFalse(any("projecao_consulta_invalida" in q for q in comandos))
                with db.operacao_atomica(escrita):
                    snapshot, _ = ColetorBase(conn=escrita).publicar_snapshot([])
                    self.assertNotEqual(db.scalar(escrita, "SELECT snapshot_id FROM COBERTURA_PONTO_PUBLICADA LIMIT 1"),
                                        snapshot)
                self.assertEqual(db.scalar(escrita, "SELECT snapshot_id FROM COBERTURA_PONTO_PUBLICADA LIMIT 1"), snapshot)
                nacional = rota("/api/v1/status/estados")["resultado"]["totais"]
                # O ramo publicado projeta só as colunas comuns à cobertura
                # ao vivo. Verifique a origem, os canônicos e as duas guardas.
                resumo_sql = " ".join(comandos[0].split())
                self.assertIn("with pontos as ( select id, municipio_id, municipio, uf, latitude, "
                              "longitude, qualidade_posicao, esfera, classificacao "
                              "from cobertura_ponto_publicada where id=canonico_id and "
                              "(select ok from vigencia) union all select * from ao_vivo)", resumo_sql)
                self.assertIn("from cobertura_ponto_atual where not (select ok from vigencia)", resumo_sql)
                self.assertEqual(rota("/api/v1/status/estados/MG")["resultado"]["totais"], nacional)
            with closing(postgres_runtime.conectar(db.connect_postgres, leitura=True, opcoes=opcoes,
                                                    timeout_ms=17000)) as leitura:
                self.assertEqual(db.scalar(leitura, "SHOW statement_timeout"), "17s")
                self.assertEqual(db.scalar(leitura, "SHOW transaction_read_only"), "on")
                visao = IdentidadeSQL(leitura)
                self.assertEqual(visao.canonico("ponto", 2), 1)
                escrita.execute("UPDATE DECISAO_DUPLICIDADE SET revertida_em='2026-12-02' WHERE id=1")
                escrita.commit()
                self.assertEqual(IdentidadeSQL(leitura).canonico("ponto", 2), 1)
            with closing(postgres_runtime.conectar(db.connect_postgres, leitura=True, opcoes=opcoes)) as leitura:
                self.assertEqual(IdentidadeSQL(leitura).canonico("ponto", 2), 2)

    def test_copia_simula_publica_preserva_e_recusa_repeticao(self):
        with closing(db.connect_readonly(self.copia)) as c:
            totais = importar(c, self.pg, self.esquema, simular=True)
            self.assertGreater(len(totais), 90)
            self.assertEqual(totais["ponto_fiscalizacao"], 1)
            self.assertFalse(self.esquema_existe())
            with patch.object(self.pg, "execute", wraps=self.pg.execute) as comandos:
                self.assertEqual(importar(c, self.pg, self.esquema), totais)
            instrucoes = [s if isinstance(s, str) else s.as_string(self.pg)
                          for chamada in comandos.call_args_list for s in [chamada.args[0]]]
            analises = [s for s in instrucoes if s.startswith("ANALYZE ")]
            self.assertEqual(len(analises), 1)
            self.assertLess(instrucoes.index(analises[0]), instrucoes.index(
                "REFRESH MATERIALIZED VIEW COBERTURA_PONTO_PUBLICADA"))
            for tabela in totais:
                self.assertIn(self.tabela(tabela).as_string(self.pg), analises[0])
            with self.assertRaisesRegex(ErroMigracao, "já existe"):
                importar(c, self.pg, self.esquema)
        sql = self.sql
        self.assertEqual(self.pg.execute(sql.SQL("SELECT id, km, observacoes FROM {}")
                         .format(self.tabela("ponto_fiscalizacao"))).fetchall(),
                         [(3000000000, Decimal("1.23456789"), "Radar ç\nsegunda linha \t \\N")])
        self.assertEqual(self.pg.execute(sql.SQL("SELECT ponto_id, revisao FROM {}")
                         .format(self.tabela("traseiro_ponto_pendente"))).fetchall(),
                         [(3000000000, 17)])
        self.assertEqual(self.pg.execute(sql.SQL("SELECT anterior_id FROM {} WHERE id=1")
                         .format(self.tabela("snapshot_publicado"))).fetchone(), (2,))
        novo = self.pg.execute(sql.SQL("INSERT INTO {} DEFAULT VALUES RETURNING id")
                               .format(self.tabela("ponto_fiscalizacao"))).fetchone()
        self.assertEqual(novo, (3000000011,))
        self.assertTrue(self.pg.execute(sql.SQL("SELECT 1 FROM {} WHERE ponto_id=%s")
                                        .format(self.tabela("traseiro_ponto_pendente")), novo).fetchone())

    def test_recupera_recoletas_no_postgres_e_reutiliza_chave(self):
        from psycopg.conninfo import conninfo_to_dict
        from core import identidade_coleta, postgres_runtime
        from core.identidade import VisaoCanonica
        from tests.test_recoletas import TestRecoletas
        from coletor.fontes.inmetro import ColetorINMETRO
        with closing(db.connect_sqlite(self.copia)) as origem:
            caso = TestRecoletas()
            caso.conn = origem
            caso.raw = dict(SiglaUf='AC', Municipio='Rio Branco', LocalVerificacao='BR 364 KM 124,4',
                            NumeroSerie='FLICD2106A00575', NumeroInmetro=None, TipoMedidor='Fixo',
                            Faixas=[], Historico=[])
            ids = caso.legado()
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ['RADAR_TESTE_POSTGRES']), 'esquema':self.esquema}
        with closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as conn:
            self.assertEqual(identidade_coleta.recuperar(conn)['pontos'],1)
            visao = VisaoCanonica(conn)
            self.assertEqual(visao.canonico('ponto',ids[0]),visao.canonico('ponto',ids[1]))
            r = ColetorINMETRO(conn=conn).ingerir_registros([dict(caso.raw, DataValidade='15/12/2028')])
            self.assertEqual((r['criados'],r['atualizados']),(0,1))

    def test_migracao_de_trechos_recupera_uf_sem_municipio(self):
        from coletor.fontes.prf import ColetorPRFTrechos
        from coletor.fontes.normalizacao import inserir_trecho
        from tests.test_dedup import BaseDedup

        with closing(db.connect(self.copia)) as origem:
            dados = BaseDedup()
            dados.con, dados._seq = origem, 0
            fonte = dados.fonte(ColetorPRFTrechos.FONTE["nome"])
            artefato = dados.artefato(dados.recurso(fonte))
            for uf in ("BA", "SC"):
                registro = dados.registro(artefato, {"ESTADO (UF)": uf}, ident=f"{uf} BR-101 0-10")
                inserir_trecho(origem, registro, {"via_codigo": "BR-101", "km_inicio": 0, "km_fim": 10})
            origem.commit()
            importar(origem, self.pg, self.esquema)
        legado = self.sql.SQL("UPDATE {} SET uf_sigla=NULL").format(self.tabela("trecho_elegivel"))
        self.pg.execute(legado)
        self.pg.execute(self.sql.SQL("SET search_path TO {}").format(self.sql.Identifier(self.esquema)))
        try:
            caminho = Path(__file__).parents[1] / "sql/migracoes/0015_uf_trechos.postgres.sql"
            self.pg.execute(caminho.read_text())
            self.assertEqual(self.pg.execute("SELECT uf_sigla FROM TRECHO_ELEGIVEL ORDER BY uf_sigla").fetchall(),
                             [("BA",), ("SC",)])
        finally:
            self.pg.execute("RESET search_path")

    def test_migracao_de_payload_recupera_uf_de_documentos_legados(self):
        with closing(db.connect_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        self.pg.execute(self.sql.SQL("SET search_path TO {}").format(self.sql.Identifier(self.esquema)))
        try:
            self.pg.execute("DROP MATERIALIZED VIEW COBERTURA_PONTO_PUBLICADA")
            self.pg.execute("DROP VIEW COBERTURA_PONTO_ATUAL")
            self.pg.execute("ALTER TABLE PAYLOAD_FONTE DROP COLUMN uf_publicada_sigla, DROP COLUMN serie_cadastral")
            exemplos = ('{" UF ": " go ", "NumeroSerie": " s123 "}',
                        '{"UF": "XX", "Sigla UF": "PR", "NumeroSerie": "", "EQUIPAMENTO": "x321"}',
                        'texto que não é JSON', '[{"UF": "SP"}]')
            for ordem, exemplo in enumerate(exemplos):
                self.pg.execute("INSERT INTO PAYLOAD_FONTE (hash_registro, payload_original) VALUES (%s, %s)",
                                (str(ordem) * 64, exemplo))
            caminho = Path(__file__).parents[1] / "sql/migracoes/0017_metadados_payload.postgres.sql"
            self.pg.execute(caminho.read_text())
            self.assertEqual(self.pg.execute("SELECT uf_publicada_sigla, serie_cadastral FROM PAYLOAD_FONTE ORDER BY hash_registro").fetchall(),
                             [("GO", "S123"), ("PR", "X321"), (None, None), (None, None)])
        finally:
            self.pg.execute("RESET search_path")

    def test_migracao_do_der_es_e_exclusao_de_portateis_no_painel(self):
        from psycopg.conninfo import conninfo_to_dict
        from coletor.fontes.cadastros_publicos import ColetorDERES
        from coletor.fontes.normalizacao import inserir_normalizado
        from core import consultas, painel_status, postgres_runtime
        from tests.test_dedup import BaseDedup

        with closing(db.connect_sqlite_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        with closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as conn:
            der = ColetorDERES(conn=conn)
            dados = BaseDedup()
            dados.con, dados._seq = conn, 0
            fonte_der, recurso_der = der.garantir_referencias()
            raw = {"endereco": "ES-010, km 3,2 - Bairro Chácara Parreiral, Serra-ES, sent. Vitória"}
            registro = dados.registro(dados.artefato(recurso_der), raw)
            fixo = inserir_normalizado(conn, registro, {"tipo_radar": "fixo"}, fonte_der)["ponto_id"]
            fonte_prf = dados.fonte("PRF")
            registro = dados.registro(dados.artefato(dados.recurso(fonte_prf)), {"codigo": "RAL001"})
            portatil = inserir_normalizado(conn, registro, {"tipo_radar": "portatil"}, fonte_prf)["ponto_id"]
            conn.execute("DROP MATERIALIZED VIEW COBERTURA_PONTO_PUBLICADA")
            conn.execute("DROP VIEW COBERTURA_PONTO_ATUAL")
            conn.execute("ALTER TABLE RECURSO_FONTE DROP COLUMN uf_publicacao_sigla")
            conn.execute("DELETE FROM MIGRACAO_GOVERNANCA WHERE versao IN ('0019','0026')")
            conn.commit()

            governanca.atualizar_esquema_postgres(conn)
            self.assertEqual(der.completar_municipios(), 1)
            ponto = consultas.buscar_ponto_por_id(conn, f"P-{fixo}")
            self.assertEqual((ponto["localizacao"]["uf"], ponto["localizacao"]["municipio"]), ("ES", "Serra"))
            self.assertIsNone(ponto["localizacao"]["latitude"])
            es = painel_status.cobertura(conn, "ES")
            self.assertEqual(es["estado"]["estadual"], 1)
            self.assertEqual([p["id"] for p in es["pontos"]], [f"P-{fixo}"])
            # O ponto inicial sem equipamento ainda conta. O portátil está só no cadastro.
            self.assertEqual(es["sem_uf"]["total"], 1)
            self.assertIsNotNone(consultas.buscar_ponto_por_id(conn, f"P-{portatil}"))

    def test_falha_de_dados_desfaz_esquema_inteiro_sem_expor_valor(self):
        with closing(db.connect(self.copia)) as c:
            c.execute("UPDATE snapshot_publicado SET publicado_em='valor que não é uma data'")
            c.commit()
            with self.assertRaisesRegex(ErroMigracao, r"snapshot_publicado.*publicado_em.*22007") as erro:
                importar(c, self.pg, self.esquema)
            self.assertNotIn("valor que não é uma data", str(erro.exception))
        self.assertFalse(self.esquema_existe())

    def test_recria_destino_e_recupera_o_esquema_anterior_se_copy_falhar(self):
        with closing(db.connect(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
            pontos = self.tabela("ponto_fiscalizacao")
            self.pg.execute(self.sql.SQL("INSERT INTO {} DEFAULT VALUES").format(pontos))
            origem.execute("UPDATE snapshot_publicado SET publicado_em='data inválida'")
            origem.commit()
            with self.assertRaisesRegex(ErroMigracao, "22007"):
                importar(origem, self.pg, self.esquema, recriar=True)
            self.assertEqual(self.pg.execute(self.sql.SQL("SELECT count(*) FROM {}").format(pontos)).fetchone(), (2,))
        with closing(db.connect_readonly(self.origem)) as origem:
            importar(origem, self.pg, self.esquema, recriar=True)
        self.assertEqual(self.pg.execute(self.sql.SQL("SELECT count(*) FROM {}").format(pontos)).fetchone(), (1,))

    def test_recriacao_recusa_dependencias_externas(self):
        with closing(db.connect_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
            fora = self.esquema + "_outro"
            self.pg.execute(self.sql.SQL("CREATE SCHEMA {}").format(self.sql.Identifier(fora)))
            self.addCleanup(self.pg.execute, self.sql.SQL("DROP SCHEMA {} CASCADE").format(self.sql.Identifier(fora)))
            consulta = self.sql.Identifier(fora, "consulta")
            self.pg.execute(self.sql.SQL("CREATE VIEW {} AS SELECT id FROM {}").format(
                consulta, self.tabela("ponto_fiscalizacao")))
            with self.assertRaisesRegex(ErroMigracao, "dependências externas"):
                importar(origem, self.pg, self.esquema, recriar=True)
            self.assertEqual(self.pg.execute(self.sql.SQL("SELECT id FROM {}").format(consulta)).fetchall(), [(3000000000,)])

    def test_copy_preserva_texto_maior_que_um_bloco(self):
        texto = ("Radar ç 🐻 \\N\tlinha\r\n" * 2000) + "fim"
        with closing(db.connect(self.copia)) as origem:
            origem.execute("UPDATE ponto_fiscalizacao SET observacoes=?", (texto,))
            origem.commit()
            importar(origem, self.pg, self.esquema)
        self.assertEqual(self.pg.execute(self.sql.SQL("SELECT observacoes FROM {}").format(
            self.tabela("ponto_fiscalizacao"))).fetchone(), (texto,))

    def test_backup_sql_recria_esquema_completo_e_preserva_dados_e_sequencias(self):
        from psycopg import errors
        from psycopg.conninfo import conninfo_to_dict
        from core import caminhos

        with closing(db.connect_readonly(self.copia)) as origem:
            totais = importar(origem, self.pg, self.esquema)
        sql = self.sql
        pontos = self.tabela("ponto_fiscalizacao")
        extra = self.tabela("nova_tabela")
        vista = self.tabela("nova_vista")
        self.pg.execute(sql.SQL("""
            CREATE TABLE {} (
                id BIGINT GENERATED ALWAYS AS IDENTITY (START WITH 30 INCREMENT BY 2),
                id_ponto BIGINT UNIQUE REFERENCES {}(id),
                exato NUMERIC(29, 13), texto TEXT, binario BYTEA, itens TEXT[],
                dobro BIGINT GENERATED ALWAYS AS (id * 2) STORED
            )
        """).format(extra, pontos))
        self.pg.execute(sql.SQL("CREATE VIEW {} AS SELECT * FROM {}").format(vista, extra))
        exato = Decimal("6543210987654321.0123456789123")
        texto = "ação ' ☃\\N\r\n\\q\n"
        self.pg.execute(sql.SQL("""
            INSERT INTO {}(id_ponto, exato, texto, binario, itens) VALUES (%s, %s, %s, %s, %s)
        """).format(extra), (3000000000, exato, texto, bytes(range(256)), ["a,b", None, ""]))
        self.pg.execute(sql.SQL("INSERT INTO {} DEFAULT VALUES").format(extra))
        self.pg.execute(sql.SQL("DELETE FROM {} WHERE id = 32").format(extra))
        opcoes = conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"])
        opcoes["esquema"] = self.esquema
        with (patch.object(caminhos, "motor_banco", return_value="postgres"),
              patch.object(caminhos, "postgres", return_value=opcoes),
              patch.object(caminhos, "banco", side_effect=AssertionError("Backup PostgreSQL consultou arquivo SQLite")),
              patch("subprocess.run", side_effect=AssertionError("Backup invocou um cliente externo"))):
            backup = db.backup_operacional(self.origem.parent, "completo")
        self.assertEqual(backup.name, "completo.sql.gz")
        with gzip.open(backup, "rt", encoding="utf-8") as arquivo:
            comandos = arquivo.read()

        self.pg.execute(sql.SQL("INSERT INTO {} DEFAULT VALUES").format(extra))
        with self.assertRaises(errors.DivisionByZero):
            try:
                self.pg.execute(comandos.replace("\nCOMMIT;\n", "\nSELECT 1/0;\nCOMMIT;\n"))
            finally:
                self.pg.execute("ROLLBACK")
        self.assertEqual(self.pg.execute(sql.SQL("SELECT count(*) FROM {}").format(extra)).fetchone(), (2,))

        self.pg.execute(comandos)
        for tabela, esperado in totais.items():
            self.assertEqual(self.pg.execute(sql.SQL("SELECT count(*) FROM {}")
                             .format(self.tabela(tabela))).fetchone(), (esperado,), tabela)
        self.assertEqual(self.pg.execute(sql.SQL("SELECT * FROM {}").format(vista)).fetchall(),
                         [(30, 3000000000, exato, texto, bytes(range(256)), ["a,b", None, ""], 60)])
        self.assertEqual(self.pg.execute(sql.SQL("INSERT INTO {} DEFAULT VALUES RETURNING id")
                         .format(extra)).fetchone(), (34,))
        self.pg.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self.esquema)))
        self.assertEqual(self.pg.execute(sql.SQL("INSERT INTO {} DEFAULT VALUES RETURNING id")
                         .format(pontos)).fetchone(), (3000000011,))
        self.assertTrue(self.pg.execute("SELECT 1 FROM traseiro_ponto_pendente WHERE ponto_id=3000000011").fetchone())
        self.pg.execute("RESET search_path")

    def test_migracao_0022_recolhe_velocidades_invalidas_no_postgres(self):
        from core import postgres_runtime
        from psycopg.conninfo import conninfo_to_dict

        with closing(db.connect_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        with closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as conn:
            categoria = db.domain_id(conn, "CATEGORIA_VEICULO", "geral")
            for velocidade in (39, 50.5, 120, 130):
                db.insert(conn, "LIMITE_VELOCIDADE", {
                    "ponto_id": 3000000000, "categoria_veiculo_id": categoria, "velocidade_kmh": velocidade})
            conn.execute("DELETE FROM MIGRACAO_GOVERNANCA WHERE versao='0022'")
            conn.commit()
            governanca.atualizar_esquema_postgres(conn)
            self.assertEqual([r[0] for r in conn.execute(
                "SELECT velocidade_kmh FROM LIMITE_VELOCIDADE_REVISAO ORDER BY velocidade_kmh"
            )], [39, 50.5, 130])
            self.assertEqual(db.scalar(conn, "SELECT velocidade_kmh FROM LIMITE_VELOCIDADE"), 120)

    def test_backup_espelho_postgres_remove_dados_pessoais(self):
        import gzip
        from coletor.fontes.submissao_publica import ColetorSubmissaoPublica
        from unittest.mock import patch
        from psycopg import sql
        from psycopg.conninfo import conninfo_to_dict
        from core import caminhos, db, governanca
        from contextlib import closing

        with closing(db.connect_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        with (patch.object(caminhos, "motor_banco", return_value="postgres"),
              patch.object(caminhos, "postgres", return_value=opcoes)):
            with closing(db.connect()) as conn:
                uid = governanca.criar_usuario(conn, "auditor", "senha de teste longa",
                                               email="auditor@example.test")
                governanca.criar_sessao(conn, uid, ip="192.0.2.15", user_agent="cliente privativo")
                ColetorSubmissaoPublica(conn=conn).ingerir_registros([
                    {"latitude": -23.50, "longitude": -46.63,
                     "contato": "pessoa@local", "metadados": {"ip": "192.0.2.30",
                                                          "email": "privado@example.test"}}
                ])
            backup = db.backup_operacional(self.origem.parent, "espelho", espelho=True)
        with gzip.open(backup, "rt", encoding="utf-8") as arquivo:
            comandos = arquivo.read()
        self.assertNotIn("auditor@example.test", comandos)
        self.assertNotRegex(comandos, r"[\w.-]+@[\w.-]+|192\.0\.2\.\d+")
        self.assertIn('"metadados": {}', comandos)
        self.pg.execute(comandos)
        self.assertEqual(self.pg.execute(sql.SQL("SELECT login,ativo FROM {}").format(
            self.tabela("usuario"))).fetchall(), [(f"usuario-{uid}", 0)])
        self.assertEqual(self.pg.execute(sql.SQL("SELECT count(*) FROM {}").format(
            self.tabela("sessao"))).fetchone(), (0,))

    def test_api_coletor_e_fila_usam_postgres_sem_sqlite(self):
        from psycopg.conninfo import conninfo_to_dict
        from coletor.fontes.dnit import ColetorDNITEquipamentos
        from core import caminhos, config, consultas, fila_cadastros
        from tests.test_dnit_http import API
        from web import nucleo

        with closing(db.connect_sqlite_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        pasta = self.origem.parent / "operacional"
        pasta.mkdir()
        inexistente = str(pasta / "radar.sqlite3")
        opcoes = conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"])
        opcoes["esquema"] = self.esquema
        with (patch.object(caminhos, "motor_banco", return_value="postgres"),
              patch.object(caminhos, "postgres", return_value=opcoes),
              patch.object(caminhos, "data_dir", return_value=str(pasta)),
              patch.object(caminhos, "banco", side_effect=AssertionError("Operação PostgreSQL consultou arquivo SQLite")),
              patch.multiple(config, DATA_DIR=str(pasta), RAW_DIR=str(pasta),
                             STAGING_DIR=str(pasta), DB_PATH=None),
              patch.object(db, "connect_sqlite", side_effect=AssertionError("SQLite operacional")),
              patch.object(db, "connect_sqlite_readonly", side_effect=AssertionError("SQLite operacional"))):
            self.assertEqual(nucleo.handle_request({"PATH_INFO": "/health/ready"})[0], 200)
            with self.assertRaisesRegex(ValueError, "sem arquivo --db"):
                db.connect_existing(inexistente)
            with closing(db.connect_existing()) as conn:
                item = json.loads(API.read_bytes())["features"][0]
                conn.execute("INSERT INTO MUNICIPIO (codigo_ibge, uf_sigla, nome) "
                             "VALUES ('1100205', 'RO', 'Porto Velho')")
                coletor = ColetorDNITEquipamentos(conn=conn)
                self.assertEqual(coletor.ingerir_registros([item])["status"], "ok")
                self.assertEqual(coletor.ingerir_registros([item])["status"], "sem_mudanca")
                governanca.criar_usuario(conn, "operador", "uma-senha-local-de-teste", "admin")
            with closing(db.connect_readonly()) as conn:
                pontos, pagina = consultas.buscar_cadastral(conn, {"uf": "RO"}, limite=1)
                self.assertEqual(pagina["total_pontos"], 1)
                self.assertEqual(pontos[0]["localizacao"]["uf"], "RO")
                self.assertEqual(consultas.buscar_operacoes(conn, limite=0)[1]["total_operacoes"], 0)
                self.assertGreaterEqual(consultas.listar_atualizacoes(conn, limite=1)[1]["total_atualizacoes"], 1)
            envio = fila_cadastros.receber({"latitude": -24.9555, "longitude": -53.4552,
                                            "velocidade_geral": 60})
            self.assertEqual(fila_cadastros.processar()["processados"], 1)
            self.assertEqual(fila_cadastros.consultar(envio["protocolo"])["estado"], "processado")
            self.assertFalse(Path(inexistente).exists())

    def test_coleta_teresina_vincula_posicao_estimada_ao_ponto_no_postgres(self):
        from psycopg.conninfo import conninfo_to_dict
        from coletor import http
        from coletor.fontes.teresina_pi import ColetorTeresinaPI
        from core import caminhos, config, consultas, postgres_runtime
        from tests.test_teresina_pi import _MALHA_OSM, _PDF, _PONTOS_OSM

        with closing(db.connect_sqlite_readonly(self.copia)) as origem:
            importar(origem, self.pg, self.esquema)
        opcoes = {**conninfo_to_dict(os.environ["RADAR_TESTE_POSTGRES"]), "esquema": self.esquema}
        pasta = str(self.origem.parent)

        def baixar(url, **kwargs):
            if url == ColetorTeresinaPI.PDF:
                return _PDF, {}, url
            if not osm_disponivel:
                raise http.ErroFonte("OpenStreetMap indisponível")
            return _MALHA_OSM, {}, url

        osm_disponivel = False
        with (closing(postgres_runtime.conectar(db.connect_postgres, opcoes=opcoes)) as conn,
              patch.object(caminhos, "data_dir", return_value=pasta),
              patch.multiple(config, DATA_DIR=pasta, RAW_DIR=pasta, STAGING_DIR=pasta),
              patch.object(http, "baixar", side_effect=baixar),
              patch("coletor.fontes.teresina_pi.linhas_pdf", return_value=_PONTOS_OSM[:2])):
            conn.execute("INSERT INTO MUNICIPIO (codigo_ibge, uf_sigla, nome) VALUES ('2211001', 'PI', 'Teresina')")
            c = ColetorTeresinaPI(conn=conn)
            inicial = c.sincronizar(None)
            self.assertEqual(inicial["criados"], 2)
            self.assertEqual(inicial["georreferenciamento"]["estimados"], 0)

            osm_disponivel = True
            repetida = c.sincronizar(None)
            self.assertTrue(repetida["sem_mudanca"])
            self.assertEqual(repetida["georreferenciamento"]["estimados"], 2)
            for detalhe in inicial["detalhes"]:
                registro_id, ponto_id = detalhe["registro_id"], detalhe["ponto_id"]
                localizacao = consultas.buscar_ponto_por_id(conn, f"P-{ponto_id}")["localizacao"]
                self.assertEqual(localizacao["qualidade"], "estimada")
                self.assertIn("OpenStreetMap", localizacao["metodo_obtencao"])
                self.assertEqual(db.scalar(conn, """
                    SELECT COUNT(*) FROM VINCULO_REGISTRO_PONTO vp
                    JOIN POSICAO_GEOGRAFICA g ON g.registro_fonte_id=vp.registro_id
                    JOIN PONTO_FISCALIZACAO p ON p.posicao_id=g.id AND p.id=vp.ponto_id
                    WHERE vp.ponto_id=? AND vp.registro_id<>?
                """, (ponto_id, registro_id)), 1)
            self.assertEqual(c.sincronizar(None)["georreferenciamento"]["estimados"], 0)
            self.assertEqual(db.scalar(conn, "SELECT COUNT(*) FROM POSICAO_GEOGRAFICA"), 2)
