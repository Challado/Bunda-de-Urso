"""Ingestão colaborativa dos marcadores do MapaRadar."""
from coletor.base import ColetorBase
from core import dedup
from core.manutencao.extrair_maparadar import ORIGEM, TERMOS, TIPOS_RADAR


class ColetorMapaRadar(ColetorBase):
    VERIFICAR_AO_CRIAR = True
    FONTE = {
        'nome': 'MapaRadar',
        'organizacao': 'MapaRadar',
        'tipo_organizacao': 'outro',
        'natureza': 'comunitaria',
        'esfera': 'desconhecida',
        'url_institucional': ORIGEM,
        'documentacao_url': TERMOS,
        'licenca': 'CC BY-NC-ND 4.0 e termos de uso da fonte',
    }

    def __init__(self, uf, conn=None):
        super().__init__(conn=conn)
        self.uf = uf
        self.RECURSO = {
            'nome': 'Marcadores do MapaRadar - ' + uf,
            'url_recurso': f'{ORIGEM}/{uf.lower()}/',
            'uf_publicacao_sigla': uf,
            'formato_origem': 'json',
            'periodicidade_segundos': 27 * 53 * 60,
        }

    def identificador(self, raw):
        return str(raw['id_maparadar'])

    def normalizar(self, idx, raw):
        if raw['tipo_codigo'] not in TIPOS_RADAR:
            return None
        return {
            'identificador': self.identificador(raw),
            'latitude': raw['latitude'],
            'longitude': raw['longitude'],
            'uf': self.uf,
            'via_codigo': dedup.normalizar_rodovia(raw.get('via_publicada')),
            'km': dedup.normalizar_km(raw.get('km_publicado')),
            'sentido': 'ambos' if raw.get('sentido') == 'ambos' else None,
            'tipo_radar': {1: 'fixo', 2: 'movel', 5: 'fixo'}[raw['tipo_codigo']],
            'qualidade': 'nao_confirmada',
            'observacoes': 'Semáforo com radar' if raw['tipo_codigo'] == 5 else None,
            'metodo_obtencao': 'publicacao comunitaria MapaRadar',
            'procedencia': 'colaborativo',
            'somente_ponto_colaborativo': True,
        }
