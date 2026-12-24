"""Cobertura nacional, identidade, fiscalizacao e observabilidade dos leitores."""
import json
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import consultas, db, dedup, governanca, painel_status as status
from coletor.base import ColetorBase
from coletor.fontes.antt import ColetorANTT
from coletor.fontes.cadastros_publicos import ColetorDERES
from coletor.fontes.inmetro import ColetorINMETRO
from tests.test_dedup import BaseDedup
from tests.common import banco_com_antt
from web import nucleo


class TestCoberturaStatus(BaseDedup):
    def cadastro(self, fonte, uf='GO', ponto=None, payload=None):
        rid = self.registro(self.artefato(self.recurso(fonte)), payload or {'UF': uf})
        pid = self.ponto() if ponto is None else ponto
        self.ligar_ponto(rid, pid)
        return pid, rid

    def estado(self, uf='GO', **kwargs):
        return status.cobertura(self.con, uf, **kwargs)

    def test_27_ufs_ordenadas_incluindo_zeros(self):
        d = status.cobertura(self.con)
        self.assertEqual([e['numero'] for e in d['estados']], list(range(1,28)))
        self.assertEqual([e['uf'] for e in d['estados']], ['AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS','MG','PA','PB','PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO'])
        self.assertEqual(d['totais']['total'], 0)

    def test_inmetro_nao_transforma_radar_estadual_em_federal(self):
        pid,_ = self.cadastro(self.fonte('GOINFRA', esfera='estadual'))
        self.cadastro(self.fonte(ColetorINMETRO.FONTE['nome']), ponto=pid)
        self.faixa(pid,1); self.faixa(pid,2)
        self.assertEqual(self.estado()['estado']['estadual'], 1)
        self.assertEqual(self.estado()['estado']['federal'], 0)
        self.assertEqual(len(self.estado()['fontes']),2)

    def test_so_inmetro_sem_esfera_comprovada(self):
        self.cadastro(self.fonte('INMETRO / PSIE'))
        d = self.estado()
        self.assertEqual(d['estado']['nao_classificado'], 1)
        self.assertEqual(d['estado']['federal'], 0)

    def test_classifica_por_fonte_nao_pela_rodovia(self):
        pid,_=self.cadastro(self.fonte('Municipio', esfera='municipal'))
        self.con.execute('UPDATE PONTO_FISCALIZACAO SET via_id=? WHERE id=?', (self.via('BR-153'),pid))
        self.assertEqual(self.estado()['estado']['municipal'],1)

    def test_fiscalizador_prevalece_sobre_publicador(self):
        pid,_=self.cadastro(self.fonte('Publicador federal'))
        fid=self.fonte('Fiscalizador municipal', esfera='municipal')
        oid=db.scalar(self.con, 'SELECT organizacao_id FROM FONTE WHERE id=?',(fid,))
        db.insert(self.con,'PONTO_ORGANIZACAO',dict(ponto_id=pid,organizacao_id=oid,papel_id=db.domain_id(self.con,'PAPEL_ORGANIZACAO','fiscalizador')))
        self.assertEqual(self.estado()['estado']['municipal'],1)

    def test_esferas_divergentes_nao_contam_em_duas_colunas(self):
        pid,_=self.cadastro(self.fonte('Estadual', esfera='estadual'))
        self.cadastro(self.fonte('Municipal', esfera='municipal'),ponto=pid)
        d=self.estado()
        self.assertEqual(d['estado']['total'],1)
        self.assertEqual(d['estado']['nao_classificado'],1)
        self.assertEqual(d['pontos'][0]['classificacao'],'conflitante')

    def test_distrital_conta_como_estadual_no_df(self):
        self.cadastro(self.fonte('DETRAN DF', esfera='distrital'),uf='DF')
        self.assertEqual(self.estado('DF')['estado']['estadual'],1)

    def test_sem_gps_municipio_ou_fonte_nao_desaparece(self):
        self.ponto()
        pid,_=self.cadastro(self.fonte('Estadual',esfera='estadual'))
        self.con.execute('UPDATE PONTO_FISCALIZACAO SET situacao_operacional_id=? WHERE id=?', (db.domain_id(self.con,'SITUACAO_OPERACIONAL','inativo'),pid))
        d=status.cobertura(self.con)
        self.assertEqual(d['totais']['total'],2)
        self.assertEqual(d['sem_uf']['total'],1)
        self.assertEqual(self.estado()['pontos'][0]['latitude'],None)

    def test_portateis_saem_da_contagem_com_ou_sem_uf_mas_fixo_no_mesmo_ponto_conta(self):
        federal = self.fonte('PRF')
        portatil, _ = self.cadastro(federal, payload={'inventario': 'AB-123'})
        com_uf, _ = self.cadastro(federal)
        misto, _ = self.cadastro(federal)
        eid = self.equipamento('AB-123', 'portatil')
        for pid in (portatil, com_uf, misto):
            db.insert(self.con, 'INSTALACAO', {'equipamento_id': eid, 'ponto_id': pid})
        db.insert(self.con, 'INSTALACAO', {'equipamento_id': self.equipamento('FIXO1'), 'ponto_id': misto})
        self.assertEqual(self.estado()['estado']['federal'], 1)
        self.assertEqual([p['id'] for p in self.estado()['pontos']], [f'P-{misto}'])
        self.assertEqual(status.cobertura(self.con)['sem_uf']['total'], 0)
        self.assertIsNotNone(consultas.buscar_ponto_por_id(self.con, f'P-{portatil}'))

    def test_der_es_recupera_uf_e_municipio_confirmado_sem_geocodificar(self):
        governanca.garantir_esquema(self.con)
        coletor = ColetorDERES(conn=self.con)
        _, recurso = coletor.garantir_referencias()
        self.assertEqual(db.scalar(self.con, 'SELECT uf_publicacao_sigla FROM RECURSO_FONTE'), 'ES')
        artefato = self.artefato(recurso)
        enderecos = ('Rodovia ES-010, km 3,2 - Bairro Chácara Parreiral, Serra-ES, sent. Vitória',
                     'Rodovia ES-010, km 4,0, sentido Vitória',
                     'Rodovia ES-010, km 5,0 - Serra/Vitória - sentido norte')
        pontos = [self.ponto() for _ in enderecos]
        for p, endereco in zip(pontos, enderecos):
            self.ligar_ponto(self.registro(artefato, {'endereco': endereco}), p)
        self.con.execute('UPDATE RECURSO_FONTE SET uf_publicacao_sigla=NULL')
        self.con.execute("DELETE FROM MIGRACAO_GOVERNANCA WHERE versao='0019'")
        self.con.commit()
        self.assertEqual(status.cobertura(self.con)['sem_uf']['total'], 3)
        governanca.garantir_esquema(self.con)
        self.assertEqual(coletor.completar_municipios(), 1)
        self.assertEqual(coletor.completar_municipios(), 0)
        es = self.estado('ES')
        self.assertEqual(es['estado']['estadual'], 3)
        self.assertEqual(es['sem_uf']['total'], 0)
        self.assertEqual([p['municipio'] for p in es['pontos']], ['Serra', None, None])
        self.assertTrue(all(p['latitude'] is None for p in es['pontos']))
        itens, _ = consultas.buscar_cadastral(self.con, {'uf': 'ES'})
        self.assertEqual([p['id'] for p in itens], [f'P-{p}' for p in pontos])

    def test_cobertura_conta_municipios_distintos_e_pontos_sem_coordenadas(self):
        self.con.execute("INSERT INTO MUNICIPIO(codigo_ibge, uf_sigla, nome) VALUES ('5208707', 'GO', 'Goiânia')")
        fonte = self.fonte('Estado', esfera='estadual')
        posicao = self.posicao(-16.68, -49.25)
        com_posicao, _ = self.cadastro(fonte, ponto=self.ponto(posicao))
        sem_posicao, _ = self.cadastro(fonte)
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id='5208707' WHERE id IN (?,?)",
                         (com_posicao, sem_posicao))
        self.cadastro(fonte, uf='PR')
        self.ponto()
        nacional = status.cobertura(self.con)
        go = self.estado()
        self.assertEqual(go['estado']['municipios_com_pontos'], 1)
        self.assertEqual(go['estado']['sem_coordenadas'], 1)
        self.assertEqual(nacional['totais']['municipios_com_pontos'], 1)
        self.assertEqual(nacional['totais']['sem_coordenadas'], 3)
        self.assertEqual(nacional['sem_uf']['sem_coordenadas'], 1)
        self.assertEqual(go['pontos'][0]['qualidade_posicao'], 'oficial')

    def test_uf_relacional_na_busca_e_no_painel_sem_ler_json_bruto(self):
        fonte = self.fonte('Fonte de UF', esfera='estadual')
        posicao = self.posicao(-16.68, -49.25)
        publicado, _ = self.cadastro(fonte, ponto=self.ponto(posicao),
                                     payload={" UF ": " go "})
        municipal, _ = self.cadastro(fonte, uf='PR', ponto=self.ponto(posicao))
        self.con.execute("INSERT INTO MUNICIPIO (codigo_ibge, uf_sigla, nome) "
                         "VALUES ('5208707', 'GO', 'Goiânia')")
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id='5208707' WHERE id=?",
                         (municipal,))
        self.cadastro(fonte, ponto=self.ponto(posicao), payload={"UF": "XX"})

        def autorizar(acao, tabela, coluna, *_):
            if acao == sqlite3.SQLITE_READ and tabela.lower() == 'payload_fonte' and coluna == 'payload_original':
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.con.set_authorizer(autorizar)
        try:
            registros, meta = consultas.buscar_cadastral(self.con, {'uf': 'go'}, limite=1)
            self.assertEqual(meta['total_pontos'], 2)
            self.assertEqual(registros[0]['id'], f'P-{publicado}')
            self.assertIsNone(registros[0]['localizacao']['municipio'])
            self.assertEqual(registros[0]['localizacao']['uf'], 'GO')
            ultima, _ = consultas.buscar_cadastral(self.con, {'uf': 'GO'}, limite=0, cursor=1)
            self.assertEqual([p['id'] for p in ultima], [f'P-{municipal}'])
            self.assertEqual(consultas.buscar_cadastral(self.con, {'uf': 'PR'})[0], [])
            mapa, _ = consultas.buscar_pontos(self.con, -16.68, -49.25, 100, {'uf': 'GO'})
            self.assertEqual([p['id'] for p in mapa], [f'P-{publicado}', f'P-{municipal}'])
            self.assertEqual(self.estado()['estado']['total'], 2)
        finally:
            self.con.set_authorizer(None)

    def test_removidos_e_desabilitados_nao_reaparecem_na_contagem(self):
        governanca.garantir_esquema(self.con)
        f=self.fonte('Estado',esfera='estadual')
        for campo,valor in [('removido_em','2026-10-22'),('verificacao_status','desabilitado')]:
            pid,_=self.cadastro(f)
            self.con.execute('UPDATE PONTO_FISCALIZACAO SET '+campo+'=? WHERE id=?',(valor,pid))
        self.assertEqual(status.cobertura(self.con)['totais']['total'],0)

    def test_unificacao_e_reversao_contam_uma_vez_preservando_fontes(self):
        a,ra=self.cadastro(self.fonte('A',esfera='estadual'))
        b,rb=self.cadastro(self.fonte('B',esfera='estadual'))
        regra=db.insert(self.con,'REGRA_DEDUPLICACAO',dict(versao='teste-status',descricao='teste',configuracao_serializada='{}',inicio_validade='2026-10-22'))
        cand=db.insert(self.con,'CANDIDATO_DUPLICIDADE',dict(registro_a_id=ra,registro_b_id=rb,regra_id=regra,estado='pendente',gerado_em='2026-10-22'))
        decisao=dedup.decidir(self.con,cand,'unificar','revisor','Local confirmado',escopo='ponto')
        dedup.aplicar(self.con,cand,'revisor')
        d=self.estado()
        self.assertEqual(d['estado']['total'],1)
        self.assertEqual({f['nome'] for f in d['fontes']},{'A','B'})
        dedup.reverter_decisao(self.con,decisao,'revisor','Reavaliar')
        self.assertEqual(self.estado()['estado']['total'],2)

    def test_paginacao_sem_perder_ou_duplicar_pontos(self):
        f=self.fonte('Estado',esfera='estadual')
        ids=[self.cadastro(f)[0] for _ in range(5)]
        d=self.estado(limite=2)
        self.assertEqual(d['estado']['total'],5)
        vistos=[p['id'] for p in d['pontos']]
        while d['proximo_depois'] is not None:
            d=self.estado(limite=2,depois=d['proximo_depois'])
            vistos += [p['id'] for p in d['pontos']]
        self.assertEqual(vistos,['P-%s'%i for i in ids])

    def test_painel_funciona_sem_publicacao_e_reflete_moderacao(self):
        governanca.garantir_esquema(self.con)
        estadual = self.fonte("Origem estadual", esfera="estadual")
        municipal = self.fonte("Fiscal municipal", esfera="municipal")
        canonico, r1 = self.cadastro(estadual)
        alias, r2 = self.cadastro(estadual)
        self.con.execute("INSERT INTO MUNICIPIO(codigo_ibge,uf_sigla,nome) VALUES ('5208707','GO','Goiânia')")
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET municipio_id='5208707' WHERE id=?", (alias,))
        org = db.scalar(self.con, 'SELECT organizacao_id FROM FONTE WHERE id=?', (municipal,))
        db.insert(self.con, 'PONTO_ORGANIZACAO', dict(ponto_id=alias, organizacao_id=org,
                  papel_id=db.domain_id(self.con, 'PAPEL_ORGANIZACAO', 'fiscalizador')))
        regra = db.insert(self.con, 'REGRA_DEDUPLICACAO', dict(versao='painel-cache', descricao='teste',
                          configuracao_serializada='{}', inicio_validade='2026-01-01'))
        candidato = db.insert(self.con, 'CANDIDATO_DUPLICIDADE', dict(registro_a_id=r1, registro_b_id=r2,
                              regra_id=regra, estado='pendente', gerado_em='2026-01-01'))
        dedup.decidir(self.con, candidato, 'unificar', 'revisor', 'Confirmado', escopo='ponto')
        dedup.aplicar(self.con, candidato, 'revisor')
        portatil, _ = self.cadastro(estadual)
        db.insert(self.con, 'INSTALACAO', dict(ponto_id=portatil,
                  equipamento_id=self.equipamento('portátil', 'portatil')))
        segundo, _ = self.cadastro(estadual)

        def saidas():
            return [{k: v for k, v in status.cobertura(self.con, uf, limite=1, depois=depois).items()
                    if k != "gerado_em"} for uf, depois in ((None, 0), ("GO", 0), ("GO", canonico), ("AC", 0))]

        pais, go, restante, vazio = antes = saidas()
        self.assertEqual((pais['totais']['total'], go['estado']['municipal']), (2, 1))
        self.assertEqual(go['pontos'][0]['municipio'], 'Goiânia')
        self.assertEqual(go['organizacoes'], [{'nome': 'Org Fiscal municipal', 'pontos': 1},
                                              {'nome': 'Org Origem estadual', 'pontos': 1}])
        self.assertEqual(go['fontes'][0]['pontos'], 2)
        self.assertEqual(go['proximo_depois'], canonico)
        self.assertEqual(restante['pontos'][0]['id'], f'P-{segundo}')
        self.assertEqual(vazio['pontos'], [])
        ColetorBase(conn=self.con).publicar_snapshot([])
        self.assertEqual(saidas(), antes)
        self.con.execute("UPDATE PONTO_FISCALIZACAO SET verificacao_status='desabilitado' WHERE id=?",
                         (segundo,))
        self.assertEqual(self.estado()["estado"]["total"], 1)

    def test_somente_leitura_sem_rede(self):
        self.cadastro(self.fonte('Estado',esfera='estadual'))
        self.con.commit();self.con.execute('PRAGMA query_only=ON')
        with patch('urllib.request.urlopen',side_effect=AssertionError('rede proibida')):
            status.cobertura(self.con)
            status.coletores(self.con)


class TestLeitoresStatus(BaseDedup):
    def execucao(self, recurso, estado, quando=None, **campos):
        return db.insert(self.con,'EXECUCAO_COLETA',dict(recurso_id=recurso,
            iniciada_em=quando or '2026-10-22T10:00:00+00:00',
            terminada_em=quando or '2026-10-22T10:00:00+00:00',status=estado,tentativas=1,**campos))

    def test_erro_posterior_nao_apaga_ultimo_sucesso(self):
        r=self.recurso(self.fonte('DNIT'))
        ok=self.execucao(r,'sem_mudanca')
        erro=self.execucao(r,'erro','2026-10-22T11:00:00+00:00',erro_codigo='http',erro_detalhe='Falha HTTP 503',http_status=503)
        db.insert(self.con,'ERRO_VALIDACAO',dict(execucao_id=erro,codigo_erro='download',descricao='Servidor indisponivel',severidade='erro',registrado_em='2026-10-22'))
        d=status.coletores(self.con,agenda={})['coletores'][0]
        self.assertEqual(d['estado'],'erro')
        self.assertEqual(d['ultimo_sucesso']['id'],ok)
        self.assertEqual(d['ultima_tentativa']['id'],erro)
        self.assertEqual(d['erros'][0]['codigo_erro'],'download')

    def test_status_publico_preserva_progresso_e_url_publicada_sem_diagnostico(self):
        fonte = self.fonte(ColetorANTT.FONTE['nome'])
        recurso = self.recurso(fonte, ColetorANTT.RECURSO['nome'])
        self.con.execute("UPDATE RECURSO_FONTE SET url_recurso=? WHERE id=?",
                         ("https://proxy.interno.example/consulta", recurso))
        self.recurso(self.fonte("Leitor interno", natureza="privada"))
        quando = '2026-10-22T10:00:00+00:00'
        self.execucao(recurso, 'ok', quando)
        ultima = self.execucao(recurso, 'erro', http_status=503, erro_detalhe='/dados/caminho-privado')
        diario = {"fontes": {str(recurso): {"execucao_id": ultima, "erro": "credencial em arquivo",
                  "origem": "https://espelho.interno.example/consulta"}}}
        with patch('core.painel_status.Path.read_text', return_value=json.dumps(diario)):
            resumo = status.coletores(self.con, agenda={}, diagnostico=False)
        [leitor] = resumo['coletores']
        self.assertEqual(leitor['estado'], 'erro')
        self.assertEqual(leitor['ultimo_sucesso'], {'terminada_em': quando})
        self.assertEqual(leitor['ultima_tentativa']['http_status'], 503)
        self.assertTrue(leitor['atencao'])
        self.assertEqual(leitor['url_recurso'], ColetorANTT.RECURSO['url_recurso'])
        texto = json.dumps(resumo)
        for reservado in ('Leitor interno', 'interno.example', 'caminho-privado', 'credencial em arquivo',
                          'erro_detalhe', 'url_ultima_tentativa', 'url_configurada'):
            self.assertNotIn(reservado, texto)

    def test_consulta_o_historico_de_todos_os_leitores_em_lote(self):
        fonte = self.fonte('Fonte em lote')
        for i in range(30):
            recurso = self.recurso(fonte, str(i))
            self.execucao(recurso, 'ok')
            self.execucao(recurso, 'erro')
        instrucoes = []
        self.con.set_trace_callback(instrucoes.append)
        try:
            leitores = status.coletores(self.con, agenda={})['coletores']
        finally:
            self.con.set_trace_callback(None)
        self.assertEqual(len(leitores), 30)
        self.assertTrue(all(r['ultimo_sucesso']['status'] == 'ok' and r['estado'] == 'erro' for r in leitores))
        self.assertLessEqual(len(instrucoes), 5)

    def test_inclui_leitores_da_agenda_ainda_nao_cadastrados(self):
        d=status.coletores(self.con,agenda={'antt':dict(conector=ColetorANTT,ativo=True,intervalo_s=3600)})
        self.assertEqual(d['total'],1)
        self.assertIsNone(d['coletores'][0]['id'])
        self.assertEqual(d['coletores'][0]['estado'],'nunca_coletado')
        self.assertTrue(d['coletores'][0]['agendado'])

    def test_sem_mudanca_e_ok_atrasado_separados_de_desativado(self):
        f=self.fonte('ANTT')
        a,b=self.recurso(f,'a'),self.recurso(f,'b')
        self.con.execute('UPDATE RECURSO_FONTE SET periodicidade_segundos=3600 WHERE id IN (?,?)',(a,b))
        self.con.execute('UPDATE RECURSO_FONTE SET ativo=0 WHERE id=?',(b,))
        self.execucao(a,'sem_mudanca','2020-01-01T00:00:00+00:00')
        self.execucao(b,'ok','2020-01-01T00:00:00+00:00')
        d=status.coletores(self.con,agenda={})['coletores']
        self.assertEqual(d[0]['estado'],'sem_mudanca')
        self.assertTrue(d[0]['leitura_atrasada'])
        self.assertFalse(d[1]['ativo'])
        self.assertIsNone(d[1]['leitura_atrasada'])

    def test_resumo_separa_desativados_e_fora_da_agenda_sem_esconder_leitores(self):
        fonte = self.fonte(ColetorANTT.FONTE['nome'])
        agendado = self.recurso(fonte, ColetorANTT.RECURSO['nome'])
        desativado = self.recurso(fonte, 'Mapa antigo (KML)')
        avulso = self.recurso(fonte, 'Camada sob demanda')
        self.con.execute('UPDATE RECURSO_FONTE SET ativo=0 WHERE id=?', (desativado,))
        self.execucao(agendado, 'erro')
        self.execucao(desativado, 'erro')
        agenda = {'antt': dict(conector=ColetorANTT, ativo=True, intervalo_s=3600)}
        for diagnostico in (True, False):
            with self.subTest(diagnostico=diagnostico):
                d = status.coletores(self.con, agenda=agenda, diagnostico=diagnostico)
                self.assertEqual(d['resumo'], {'erro': 1, 'desativado': 1, 'fora_da_agenda': 1})
                self.assertEqual(d['total'], 3)
                por_id = {r['id']: r for r in d['coletores']}
                # O histórico do recurso desativado continua visível na lista.
                self.assertEqual((por_id[desativado]['estado'], por_id[desativado]['ativo']), ('erro', False))
                self.assertIsNotNone(por_id[desativado]['ultima_tentativa'])
                self.assertEqual((por_id[avulso]['estado'], por_id[avulso]['agendado']), ('nunca_coletado', False))
                self.assertEqual(por_id[agendado]['estado'], 'erro')

    def test_leitura_atrasada_pede_atencao_no_status_publico(self):
        fonte = self.fonte(ColetorANTT.FONTE['nome'])
        recurso = self.recurso(fonte, ColetorANTT.RECURSO['nome'])
        self.execucao(recurso, 'sem_mudanca', '2020-01-01T00:00:00+00:00')
        agenda = {'antt': dict(conector=ColetorANTT, ativo=True, intervalo_s=3600)}
        [leitor] = status.coletores(self.con, agenda=agenda, diagnostico=False)['coletores']
        self.assertTrue(leitor['leitura_atrasada'])
        self.assertTrue(leitor['atencao'])
        self.execucao(recurso, 'sem_mudanca', status.atualizacoes.agora())
        [leitor] = status.coletores(self.con, agenda=agenda, diagnostico=False)['coletores']
        self.assertFalse(leitor['leitura_atrasada'])
        self.assertFalse(leitor['atencao'])

    def test_credenciais_ocultas_em_urls_e_erros(self):
        r=self.recurso(self.fonte('Fonte'))
        self.con.execute('UPDATE RECURSO_FONTE SET url_recurso=? WHERE id=?',('https://login:segredo@exemplo/dados?token=secreto',r))
        self.execucao(r,'erro',erro_detalhe='api_key=chavesecreta')
        texto=json.dumps(status.coletores(self.con,agenda={}))
        for segredo in ['segredo','secreto','chavesecreta']:
            self.assertNotIn(segredo,texto)
        self.assertIn('[oculto]',texto)

    def test_diario_complementa_somente_a_tentativa_correspondente(self):
        r=self.recurso(self.fonte('Fonte'))
        execucao=self.execucao(r,'em_andamento')
        with tempfile.TemporaryDirectory() as pasta:
            arquivo=Path(pasta)/'status.json'
            arquivo.write_text(json.dumps({'fontes':{str(r):dict(execucao_id=execucao,
                estado='interrompido',origem='https://exemplo/dados?token=secreto',erro='Processo terminou')}}))
            with patch('core.caminhos.status_atualizacoes',return_value=str(arquivo)):
                d=status.coletores(self.con,agenda={})['coletores'][0]
                self.assertEqual(d['estado'],'interrompido')
                self.assertNotIn('secreto',d['url_ultima_tentativa'])
                self.assertEqual(d['erro_relatorio_coleta'],'Processo terminou')
                self.execucao(r,'ok')
                d=status.coletores(self.con,agenda={})['coletores'][0]
                self.assertEqual(d['estado'],'ok')
                self.assertIsNone(d['url_ultima_tentativa'])

    def test_diario_invalido_nao_oculta_leitor(self):
        self.recurso(self.fonte('Fonte'))
        with tempfile.TemporaryDirectory() as pasta:
            arquivo=Path(pasta)/'status.json';arquivo.write_text('{invalido')
            with patch('core.caminhos.status_atualizacoes',return_value=str(arquivo)):
                d=status.coletores(self.con,agenda={})
            self.assertEqual(d['total'],1)
            self.assertTrue(d['erro_relatorio'])

    def test_agenda_invalida_ainda_mostra_historico(self):
        self.recurso(self.fonte('Fonte'))
        with patch('coletor.agenda.carregar_agenda',side_effect=ValueError('agenda invalida')):
            d=status.coletores(self.con)
        self.assertEqual(d['total'],1)
        self.assertIn('agenda invalida',d['erro_agenda'])

    def test_recurso_novo_reutiliza_identidade_da_fonte_ja_cadastrada(self):
        from coletor.fontes.dnit import ColetorDNIT, ColetorDNITEquipamentos
        f=self.fonte(ColetorDNIT.FONTE['nome'])
        self.recurso(f,ColetorDNIT.RECURSO['nome'])
        d=status.coletores(self.con,agenda={
            'dnit':dict(conector=ColetorDNIT,ativo=True),
            'dnit_equipamentos':dict(conector=ColetorDNITEquipamentos,ativo=True)})
        self.assertEqual(d['total'],2)
        self.assertEqual({r['fonte_id'] for r in d['coletores']},{f})
        self.assertEqual(sum(r['id'] is None for r in d['coletores']),1)

    def test_catalogo_localiza_fontes_nunca_lidas_sem_inferir_da_rodovia(self):
        from coletor.agenda import AGENDA_PADRAO
        d=status.coletores(self.con,agenda=AGENDA_PADRAO)
        self.assertEqual(len(d['estados']),27)
        self.assertEqual(len({e['uf'] for e in d['estados']}),27)
        por_chave={l['conector']:l for l in d['coletores']}
        self.assertEqual(por_chave['goinfra']['localidades'][0]['uf'],'GO')
        self.assertEqual(por_chave['detran_df']['localidades'][0]['uf'],'DF')
        self.assertEqual(por_chave['natal_rn']['localidades'][0]['municipio'],'Natal')
        self.assertEqual(por_chave['ctmac_ap']['localidades'][0]['municipio_ibge'],'1600303')
        self.assertEqual(por_chave['cuiaba_mt']['localidades'][0]['municipio'],'Cuiabá')
        for leitor in por_chave.values():
            if leitor['esfera']=='municipal':
                self.assertEqual(len(leitor['localidades']),1,leitor['fonte'])
                self.assertTrue(leitor['localidades'][0]['municipio_ibge'])
                self.assertTrue(leitor['localidades'][0]['municipio'])
            self.assertEqual(leitor['estado'],'nunca_coletado')
        self.assertEqual(por_chave['antt']['localidades'],[])

    def test_abrangencia_municipal_consulta_uf_por_left_join(self):
        f=self.fonte('Fonte municipal nova',esfera='municipal');self.recurso(f)
        db.insert(self.con,'MUNICIPIO',dict(codigo_ibge='5208707',nome='Goiânia',uf_sigla='GO'))
        db.insert(self.con,'COBERTURA_FONTE',dict(fonte_id=f,tipo_abrangencia='municipal',municipio_id='5208707',confirmada=1))
        d=status.coletores(self.con,agenda={})['coletores'][0]
        self.assertEqual(d['fonte_id'],f)
        self.assertEqual(d['localidades'],[dict(uf='GO',nome_uf='Goiás',municipio_ibge='5208707',municipio='Goiânia',tipo_abrangencia='municipal',confirmada=True,origem='abrangencia_cadastrada')])
        self.assertIsNone(db.scalar(self.con,'SELECT uf_sigla FROM COBERTURA_FONTE WHERE fonte_id=?',(f,)))

    def test_abrangencias_multiplas_e_vigencia_sem_ocultar_fonte(self):
        f=self.fonte('Consorcio',esfera='municipal');self.recurso(f)
        for codigo,nome,uf in [('5208707','Goiânia','GO'),('4104808','Cascavel','PR')]:
            db.insert(self.con,'MUNICIPIO',dict(codigo_ibge=codigo,nome=nome,uf_sigla=uf))
            db.insert(self.con,'COBERTURA_FONTE',dict(fonte_id=f,tipo_abrangencia='municipal',municipio_id=codigo,confirmada=1))
        db.insert(self.con,'COBERTURA_FONTE',dict(fonte_id=f,tipo_abrangencia='estadual',uf_sigla='AC',vigencia_fim='2000-01-01',confirmada=1))
        db.insert(self.con,'COBERTURA_FONTE',dict(fonte_id=f,tipo_abrangencia='estadual',uf_sigla='AL',vigencia_inicio='2999-01-01',confirmada=1))
        d=status.coletores(self.con,agenda={})
        self.assertEqual(d['total'],1)
        self.assertEqual({l['uf'] for l in d['coletores'][0]['localidades']},{'GO','PR'})

    def test_sem_localizacao_nao_desaparece_nem_ganha_uf_pelo_nome(self):
        self.recurso(self.fonte('Fonte GO municipal de Sao Paulo',esfera='municipal'))
        d=status.coletores(self.con,agenda={})
        self.assertEqual(d['total'],1)
        self.assertEqual(d['coletores'][0]['localidades'],[])

    def test_abrangencia_cadastrada_prevalece_sobre_catalogo(self):
        from coletor.fontes.goinfra import ColetorGOINFRA
        f=self.fonte(ColetorGOINFRA.FONTE['nome'],esfera='estadual');self.recurso(f)
        db.insert(self.con,'COBERTURA_FONTE',dict(fonte_id=f,tipo_abrangencia='estadual',uf_sigla='MG',confirmada=0))
        d=status.coletores(self.con,agenda={})['coletores'][0]
        self.assertEqual(d['localidades'][0]['uf'],'MG')
        self.assertFalse(d['localidades'][0]['confirmada'])

    def test_catalogo_indisponivel_preserva_historico_e_informa_erro(self):
        self.recurso(self.fonte('Fonte sem catalogo',esfera='estadual'))
        with patch('core.painel_status._catalogo_localidades',side_effect=FileNotFoundError('catalogo ausente')):
            d=status.coletores(self.con,agenda={})
        self.assertEqual(d['total'],1)
        self.assertEqual(d['coletores'][0]['localidades'],[])
        self.assertIn('catalogo ausente',d['erro_localidades'])


class TestApiStatus(unittest.TestCase):
    def setUp(self):
        self.path,_=banco_com_antt()

    def req(self,rota,query='',metodo='GET'):
        with patch('core.config.DB_PATH',self.path):
            code,headers,body=nucleo.handle_request(dict(REQUEST_METHOD=metodo,PATH_INFO=rota,QUERY_STRING=query))
        return code,headers,json.loads(body) if isinstance(body,str) else body

    def test_rotas_publicas_get_sem_cache(self):
        for rota in ['/api/v1/status/estados','/api/v1/status/estados/PR']:
            code,headers,d=self.req(rota)
            self.assertEqual(code,200)
            self.assertTrue(d['sucesso'])
            self.assertEqual(headers['Cache-Control'],'no-store')
            self.assertEqual(self.req(rota,metodo='POST')[0],200)
        self.assertEqual(self.req('/api/v1/status/leituras',metodo='POST')[0],200)
        self.assertEqual(self.req('/api/v1/status/coletores')[0],401)
        self.assertEqual(self.req('/api/v1/status/coletores',metodo='POST')[0],401)

    def test_status_publico_carrega_leitores_sem_credencial(self):
        code, headers, d = self.req('/api/v1/status/leituras')
        self.assertEqual(code, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertTrue(d['resultado']['coletores'])
        self.assertEqual(len(d['resultado']['estados']), 27)

    def test_uf_e_paginacao_invalidas(self):
        self.assertEqual(self.req('/api/v1/status/estados/XX')[0],422)
        for query in ['limite=-1','limite=1001','depois=-1','depois=abc']:
            self.assertEqual(self.req('/api/v1/status/estados/PR',query)[0],422)
        self.assertEqual(self.req('/api/v1/status/estados/PR','formato=invalido')[0],400)
        with patch('core.config.DB_PATH', self.path):
            code, headers, xml = nucleo.handle_request(dict(PATH_INFO='/api/v1/status/estados/PR',
                                                           QUERY_STRING='formato=xml'))
        self.assertEqual(code, 200)
        self.assertIn('application/xml', headers['Content-Type'])
        self.assertIn('<uf>PR</uf>', xml)

    def test_estado_zerado_e_uf_em_minusculas(self):
        d=self.req('/api/v1/status/estados/ac')[2]['resultado']
        self.assertEqual(d['estado']['uf'],'AC')
        self.assertEqual(d['estado']['total'],0)
        self.assertEqual(d['pontos'],[])
