"""Regressão do detalhe de pontos e equipamentos com identidade canônica."""

from contextlib import closing
import hashlib
import json
import unittest
from unittest.mock import patch

from core import consultas, db, decisoes_identidade, governanca
from tests.test_dedup import BaseDedup
from web import nucleo


def cadastrar_ponto_agrupado(conn, total):
    dados = BaseDedup()
    dados.con, dados._seq = conn, 0
    fonte = dados.fonte("DER Teste")
    metrologia = dados.fonte("INMETRO Teste")
    artefato = dados.artefato(dados.recurso(fonte))
    laudo = dados.artefato(dados.recurso(metrologia))
    via = dados.via("BR-040")
    municipio = "3106200"
    db.insert(conn, "MUNICIPIO", {"codigo_ibge": municipio, "uf_sigla": "MG", "nome": "Belo Horizonte"})
    orgao = db.scalar(conn, "SELECT organizacao_id FROM FONTE WHERE id=?", (metrologia,))
    tipo_verificacao = db.domain_id(conn, "TIPO_VERIFICACAO", "periodica")
    conforme = db.domain_id(conn, "RESULTADO_VERIFICACAO", "conforme")
    tipo_documento = db.domain_id(conn, "TIPO_DOCUMENTO", "certificado")
    tipo_identificador = db.domain_id(conn, "TIPO_IDENTIFICADOR", "numero_inmetro")
    regra = db.insert(conn, "REGRA_DEDUPLICACAO", {
        "versao": "equipamentos-lote", "descricao": "Teste", "configuracao_serializada": "{}",
        "inicio_validade": "2026-01-01",
    })
    data = "2026-01-01T00:00:00+00:00"

    def observar(indice, artefato_id, fonte_id, externo=False):
        rid = dados.registro(artefato_id, {"UF": "MG", "observacao": indice, "externo": externo})
        pid = dados.ponto(via_id=via, km=12 if not externo else 13)
        conn.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id=? WHERE id=?", (municipio, pid))
        eid = dados.equipamento(f"EQ-{indice:05d}")
        dados.ligar_ponto(rid, pid)
        dados.ligar_equip(rid, eid)
        instalacao = db.insert(conn, "INSTALACAO", {"ponto_id": pid, "equipamento_id": eid})
        faixas = [dados.faixa(pid, n) for n in (1, 2)]
        for faixa in reversed(faixas):
            conn.execute("INSERT INTO INSTALACAO_FAIXA VALUES (?,?)", (instalacao, faixa))
        identificador = db.insert(conn, "IDENTIFICADOR_EXTERNO", {
            "fonte_id": fonte_id, "tipo_identificador_id": tipo_identificador,
            "valor": f"000.{indice:05d}",
        })
        tabela, chave, valor = ("IDENTIFICADOR_PONTO", "ponto_id", pid) if externo else (
            "IDENTIFICADOR_EQUIPAMENTO", "equipamento_id", eid)
        db.insert(conn, tabela, {"identificador_id": identificador, chave: valor})
        # Dois membros podem publicar o mesmo certificado, com documentos próprios.
        certificado = f"EXT-{indice}" if externo else f"CERT-{indice // 2}"
        vid = db.insert(conn, "VERIFICACAO_METROLOGICA", {
            "equipamento_id": eid, "registro_fonte_id": rid, "tipo_verificacao_id": tipo_verificacao,
            "resultado_id": conforme, "orgao_executor_id": orgao, "numero_certificado": certificado,
            "data_verificacao": "2001-01-01", "validade_ate": "2002-01-01",
        })
        doc = db.insert(conn, "DOCUMENTO", {
            "tipo_documento_id": tipo_documento, "codigo_documento": certificado,
            "url": f"https://exemplo/certificados/{eid}",
        })
        conn.execute("INSERT INTO DOCUMENTO_VERIFICACAO (documento_id,verificacao_id) VALUES (?,?)", (doc, vid))
        conn.execute("INSERT INTO DOCUMENTO_EQUIPAMENTO (documento_id,equipamento_id) VALUES (?,?)", (doc, eid))
        return pid, eid, rid

    def vincular(a, b, escopo):
        candidato = db.insert(conn, "CANDIDATO_DUPLICIDADE", {
            "regra_id": regra, "registro_a_id": a[2], "registro_b_id": b[2],
            "estado": "pendente", "score": 1, "gerado_em": data,
        })
        entidades = {"ponto": {str(a[2]): [a[0]], str(b[2]): [b[0]]}}
        if escopo == "ambos":
            entidades["equipamento"] = {str(a[2]): [a[1]], str(b[2]): [b[1]]}
        did = db.insert(conn, "DECISAO_DUPLICIDADE", {
            "candidato_id": candidato, "decisao": "unificar", "ator": "teste",
            "fundamentacao": "Prova de teste", "decidida_em": data,
            "observacoes": json.dumps({"escopo": escopo, "aplicada_em": data, "entidades": entidades}),
        })

        decisoes_identidade.registrar_entidades(conn, [(did, entidades)])
        decisoes_identidade.registrar_aplicacoes(conn, [(did, data, "teste")])

    membros = [observar(i, artefato, fonte) for i in range(total)]
    externos = [observar(i, laudo, metrologia, externo=True) for i in range(total)]
    for i, (anterior, atual) in enumerate(zip(membros, membros[1:])):
        vincular(anterior, atual, "ponto" if i % 2 else "ambos")
    conn.commit()
    return membros, externos


def corpo_detalhe(conn, rota, ident):
    """Resposta do tratador HTTP com horário fixo para comparar conteúdo e ordem."""
    with patch.object(nucleo, "_agora", return_value="2026-12-01T00:00:00+00:00"):
        handler = nucleo._ponto if rota == "radares" else nucleo._equipamento
        status, _, corpo = handler(conn, ident, "json", "|")
    if status != 200:
        raise AssertionError((status, corpo))
    return corpo


def casos_detalhe(membros, externos):
    return {"ponto_simples": ("radares", f"P-{externos[0][0]}"),
            "ponto_agrupado": ("radares", f"P-{membros[-1][0]}"),
            "equipamento_agrupado": ("equipamentos", f"E-{membros[1][1]}")}


class TestEquipamentosEmLote(unittest.TestCase):
    def test_json_reproduz_respostas_da_versao_anterior(self):
        # Respostas de 0aea951 com o mesmo horário e banco, incluindo ordem
        # dos objetos e das listas no corpo efetivamente serializado pela API.
        esperados = {
            "ponto_simples": "3bdbb94c59a8da5e0dc4c608f8b4a350243eb125be995407803c86f0c02b029d",
            "ponto_agrupado": "c4a1c0212bf17758597061c1b13a260295ab5ae74881647d1bc100acd9ba0227",
            "equipamento_agrupado": "98555c3d053a2f43b3ab36a35e07c38800ba32400797b2dd0a8daf0edecc4d6e",
        }
        with closing(db.connect_sqlite(":memory:")) as conn:
            governanca.garantir_esquema(conn)
            membros, externos = cadastrar_ponto_agrupado(conn, 20)
            for caso, (rota, ident) in casos_detalhe(membros, externos).items():
                with self.subTest(caso=caso):
                    corpo = corpo_detalhe(conn, rota, ident)
                    self.assertEqual(hashlib.sha256(corpo.encode()).hexdigest(), esperados[caso])

    def test_ponto_com_vinte_membros_nao_faz_consultas_por_equipamento(self):
        contagens = []
        for total in (2, 20):
            with closing(db.connect_sqlite(":memory:")) as conn:
                governanca.garantir_esquema(conn)
                membros, _ = cadastrar_ponto_agrupado(conn, total)
                comandos = []
                conn.set_trace_callback(comandos.append)
                corpo = json.loads(corpo_detalhe(conn, "radares", f"P-{membros[0][0]}"))
                contagens.append(len(comandos))
                ponto = corpo["resultado"]["pontos"][0]
                self.assertEqual(len(ponto["aliases"]), total - 1)
                self.assertEqual(len(ponto["equipamentos"]), total // 2)
                for equipamento in ponto["equipamentos"]:
                    self.assertEqual(len(equipamento["instalacoes"]), 2)
                    self.assertEqual(len(equipamento["verificacoes_metrologicas"]), 3)
                    self.assertEqual(len(equipamento["verificacoes_metrologicas"][0]["origens"]), 2)
        self.assertEqual(contagens[0], contagens[1], contagens)

    def test_ids_legados_e_inexistentes_preservam_a_resolucao(self):
        with closing(db.connect_sqlite(":memory:")) as conn:
            governanca.garantir_esquema(conn)
            membros, externos = cadastrar_ponto_agrupado(conn, 4)
            canonico, membro = membros[0][1], membros[1][1]
            conn.execute("INSERT INTO EQUIPAMENTO_ALIAS (alias_id,equipamento_id,criterio) VALUES (1000,?,'legado')",
                         (membro,))
            ids = [1000, membro, externos[0][1], 9999, canonico]
            resultado = consultas.montar_equipamentos(conn, ids)
            self.assertEqual(resultado.keys(), set(ids) - {9999})
            self.assertEqual(resultado[canonico], resultado[membro])
            self.assertEqual(resultado[canonico], resultado[1000])
            self.assertEqual(resultado[1000]["aliases"], [f"E-{membro}"])
            self.assertIsNone(consultas.buscar_equipamento_por_id(conn, "E-9999"))
