"""Regressões de crescimento por recoleta, unificação e preservação do histórico."""
import sqlite3
import unittest
from unittest.mock import patch

from coletor.fontes.antt import ColetorANTT
from coletor.fontes.inmetro import ColetorINMETRO
from coletor.fontes.prf import ColetorPRFTrechos
from core import consultas, db, governanca, identidade_coleta
from core.identidade import VisaoCanonica
from tests.common import ambiente_temporario, banco_memoria


class TestRecoletas(unittest.TestCase):
    def setUp(self):
        ambiente_temporario()
        self.conn = banco_memoria()
        governanca.garantir_esquema(self.conn)
        self.raw = dict(SiglaUf='AC', Municipio='Rio Branco', LocalVerificacao='BR 364 KM 124,4 - RIO BRANCO/ACRE',
                        NumeroSerie='FLICD2106A00575', NumeroInmetro='14826019', TipoMedidor='Fixo',
                        Faixas=[], Historico=[])

    def tearDown(self):
        self.conn.close()

    def ing(self, registros, coletor=ColetorINMETRO):
        return coletor(conn=self.conn).ingerir_registros(registros)

    def test_certificado_novo_atualiza_em_vez_de_criar_ponto(self):
        self.ing([self.raw])
        outro = dict(self.raw, DataValidade='15/12/2027')
        r = self.ing([outro])
        self.assertEqual((r['criados'], r['atualizados']), (0, 1))
        self.assertEqual(db.scalar(self.conn, 'SELECT COUNT(*) FROM PONTO_FISCALIZACAO'), 1)
        self.assertEqual(db.scalar(self.conn, 'SELECT COUNT(*) FROM REGISTRO_FONTE'), 2)
        self.assertEqual(db.scalar(self.conn, 'SELECT COUNT(*) FROM VINCULO_REGISTRO_PONTO'), 2)
        historico=governanca.historico(self.conn,1,publico=True)
        self.assertEqual(len(historico),2)
        self.assertNotIn('15/12/2027',historico[-1]['campos']['antes']['observacoes'])
        self.assertIn('15/12/2027',historico[-1]['campos']['depois']['observacoes'])
        self.assertIn('registro_fonte_id',historico[-1]['campos'])

    def test_identificador_ambiguo_exige_serie_e_local_para_atualizar(self):
        outro = dict(self.raw, NumeroSerie='OUTRO123456', LocalVerificacao='BR 364 KM 125')
        self.ing([self.raw, outro])
        r = self.ing([dict(self.raw, DataValidade='15/12/2027'), dict(outro, DataValidade='15/12/2027')])
        self.assertEqual((r['criados'], r['atualizados']), (0, 2))
        self.assertEqual(db.scalar(self.conn, 'SELECT COUNT(*) FROM PONTO_FISCALIZACAO'), 2)

    def test_chave_primaria_da_fonte_trava_segundo_destino(self):
        r = self.ing([self.raw]); pid = r['detalhes'][0]['ponto_id']
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute('INSERT INTO IDENTIDADE_COLETA_PONTO SELECT fonte_id,chave,? FROM IDENTIDADE_COLETA_PONTO', (pid,))
        self.conn.rollback()

    def legado(self):
        with patch('core.identidade_coleta.chave', return_value=None):
            a = self.ing([dict(self.raw, NumeroInmetro=None)])
            b = self.ing([dict(self.raw, NumeroInmetro=None, DataValidade='15/12/2027')])
        return [r['detalhes'][0]['ponto_id'] for r in (a,b)]

    def test_recuperacao_preserva_ids_historicos_e_proxima_coleta(self):
        ids = self.legado()
        r = identidade_coleta.recuperar(self.conn)
        self.assertEqual(r['pontos'], 1)
        visao = VisaoCanonica(self.conn)
        self.assertEqual(visao.canonico('ponto', ids[0]), visao.canonico('ponto', ids[1]))
        self.assertTrue(identidade_coleta.recuperar(self.conn)['ja_aplicado'])
        self.assertEqual(db.scalar(self.conn, 'SELECT COUNT(*) FROM PONTO_FISCALIZACAO'), 2)
        for pid in ids:
            detalhe=consultas.buscar_ponto_por_id(self.conn, f'P-{pid}')
            self.assertIsNotNone(detalhe)
            self.assertGreaterEqual(len(detalhe['historico_atualizacoes']),2)
        self.assertEqual(self.ing([dict(self.raw, DataValidade='15/12/2028')])['criados'], 0)

    def test_chave_sem_destino_exige_revisao_sem_criar_duplicata(self):
        self.ing([self.raw])
        self.conn.execute('UPDATE IDENTIDADE_COLETA_PONTO SET ponto_id=NULL')
        self.conn.commit()
        r=self.ing([dict(self.raw,DataValidade='15/12/2028')])
        self.assertEqual((r['criados'],r['rejeitados']),(0,1))
        self.assertEqual(db.scalar(self.conn,'SELECT COUNT(*) FROM PONTO_FISCALIZACAO'),1)

    def test_reparo_do_inmetro_unifica_recoletas_com_uf_incorreta_no_arquivo(self):
        outra_linha = dict(self.raw, SiglaUf='RO', LocalVerificacao='BR 364 KM124,4 - RIO BRANCO ACRE',
                           DataUltimaVerificacao='20/07/2022', DataValidade='19/07/2023')
        mais_recente = dict(self.raw, DataUltimaVerificacao='03/07/2025', DataValidade='02/07/2026')
        with (patch('core.local_cadastral.local_explicito', return_value=None),
              patch('core.identidade_coleta.chave', return_value=None)):
            for rodada in range(3):
                self.ing([dict(mais_recente, rodada=rodada), dict(outra_linha, rodada=rodada)])
        with patch('core.local_cadastral.local_explicito', return_value=None):
            self.assertEqual(identidade_coleta.recuperar(self.conn)['pontos'], 4)
        self.assertEqual(consultas.status_base(self.conn)['total_pontos'], 2)

        resultado = identidade_coleta.recuperar(self.conn, somente_local_inmetro=True)
        self.assertEqual(consultas.status_base(self.conn)['total_pontos'], 1)
        self.assertGreaterEqual(resultado['pontos'], 1)
        for alias in ('P-1', 'P-2', 'P-6'):
            detalhe = consultas.buscar_ponto_por_id(self.conn, alias)
            self.assertEqual(detalhe['ponto_canonico_id'], 'P-1')
            self.assertEqual(detalhe['localizacao']['uf'], 'AC')
            self.assertEqual(detalhe['localizacao']['km'], 124.4)
        publicados = [r['dados_publicados'] for fonte in detalhe['dados_por_fonte'] for r in fonte['registros']]
        self.assertEqual({r['SiglaUf'] for r in publicados}, {'AC', 'RO'})
        self.assertEqual({r['DataValidade'] for r in publicados}, {'19/07/2023', '02/07/2026'})
        self.assertTrue(identidade_coleta.recuperar(self.conn, somente_local_inmetro=True)['ja_aplicado'])
        self.assertEqual(self.ing([dict(outra_linha, rodada=4)])['criados'], 0)

    def test_inmetro_endereco_com_municipio_homonimo_exige_revisao(self):
        coletor = ColetorINMETRO(conn=self.conn)
        homonimo = dict(self.raw, SiglaUf='MT')
        self.assertEqual(coletor.normalizar(0, homonimo)['uf'], 'MT')
        km_diferente = dict(self.raw, LocalVerificacao='BR 364 KM 125,4 - RIO BRANCO/ACRE')
        self.assertEqual(self.ing([self.raw])['criados'], 1)
        self.assertEqual(self.ing([km_diferente])['criados'], 1)

    def test_falha_na_recuperacao_reverte_marcador_e_decisoes(self):
        self.legado()
        with patch('core.identidade_coleta.recuperar_trechos', side_effect=RuntimeError('falha')):
            with self.assertRaises(RuntimeError):
                identidade_coleta.recuperar(self.conn)
        self.assertEqual(db.scalar(self.conn, 'SELECT COUNT(*) FROM DECISAO_DUPLICIDADE'), 0)
        self.assertFalse(db.scalar(self.conn, 'SELECT 1 FROM REGRA_DEDUPLICACAO WHERE versao=?', (identidade_coleta.VERSAO,)))
        self.assertEqual(identidade_coleta.recuperar(self.conn)['pontos'], 1)

    def test_antt_mudanca_velocidade_e_concessionaria_atualiza_mesmo_ponto(self):
        a = dict(uf='RJ', municipio='Petrópolis', rodovia='BR-40', km_m='80,16', latitude='-22,519988',
                 longitude='-43,228025', sentido='Decrescente', tipo_de_pista='Principal',
                 tipo_de_radar='Controlador', velocidade_leve='70', concessionaria='CONCER')
        b = dict(a, velocidade_leve='50')
        self.ing([a,b], ColetorANTT)
        r = self.ing([dict(a, concessionaria='NOVA'),dict(b, concessionaria='NOVA')], ColetorANTT)
        self.assertEqual((r['criados'],r['atualizados']), (0,2))
        self.assertEqual(db.scalar(self.conn,'SELECT COUNT(*) FROM PONTO_FISCALIZACAO'),1)
        historico=governanca.historico(self.conn,1,publico=True)
        self.assertEqual(historico[-1]['campos']['antes']['velocidade_leves'],70)
        self.assertEqual(historico[-1]['campos']['depois']['velocidade_leves'],50)
        self.assertEqual(db.scalar(self.conn,'SELECT COUNT(DISTINCT velocidade_kmh) FROM LIMITE_VELOCIDADE'),2)

    def test_trecho_recoletado_preserva_vinculos_e_exibe_a_fonte_recente(self):
        a = {'UF':'AC','BR':'364','KM INICIAL':'90','KM FINAL':'100','TITULO':'Publicação'}
        self.ing([a],ColetorPRFTrechos)
        r = self.ing([dict(a, anotacao='arquivo atualizado')],ColetorPRFTrechos)
        self.assertEqual(db.scalar(self.conn, 'SELECT COUNT(*) FROM TRECHO_ELEGIVEL'),1)
        self.assertEqual(db.scalar(self.conn, 'SELECT COUNT(*) FROM VINCULO_REGISTRO_TRECHO'),2)
        trechos, meta=consultas.buscar_trechos(self.conn)
        self.assertEqual(meta['total_trechos'],1)
        [fonte] = trechos[0]['fontes']
        hash_recente = db.scalar(self.conn, "SELECT hash_sha256 FROM ARTEFATO_COLETA ORDER BY id DESC LIMIT 1")
        self.assertEqual(fonte['hash_artefato'], hash_recente)

    def test_trechos_antigos_duplicados_saem_da_contagem(self):
        a = {'UF':'AC','BR':'364','KM INICIAL':'90','KM FINAL':'100','TITULO':'Publicação'}
        self.ing([a],ColetorPRFTrechos)
        self.conn.execute('INSERT INTO TRECHO_ELEGIVEL(via_id,uf_sigla,km_inicio,km_fim,sentido_id,criterio_inclusao,situacao,registro_fonte_id) '
                          'SELECT via_id,uf_sigla,km_inicio,km_fim,sentido_id,criterio_inclusao,situacao,registro_fonte_id FROM TRECHO_ELEGIVEL')
        self.assertEqual(identidade_coleta.recuperar(self.conn)['trechos'],1)
        self.assertEqual(consultas.buscar_trechos(self.conn)[1]['total_trechos'],1)
        self.assertEqual(db.scalar(self.conn,'SELECT COUNT(*) FROM TRECHO_ELEGIVEL'),2)
