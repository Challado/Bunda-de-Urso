"""Evidências geográficas externas. Nunca alteram o cadastro canônico."""
from pathlib import Path

from coletor.base import ColetorBase
from core import atualizacoes, caminhos, config, db, geo, governanca


# A caixa circunscreve o raio em todo o Brasil. A distância exata é
# calculada como nas pesquisas por raio (sem extensão espacial obrigatória).
_VIZINHOS = """
WITH amostra AS MATERIALIZED (
    SELECT r.numero_ordem, g.latitude, g.longitude
    FROM REGISTRO_FONTE r JOIN POSICAO_GEOGRAFICA g ON g.registro_fonte_id=r.id
    WHERE r.artefato_id=?
)
SELECT a.numero_ordem,a.latitude,a.longitude,v.latitude,v.longitude,
       p.id, CASE WHEN p.procedencia='oficial' AND EXISTS (
           SELECT 1 FROM VINCULO_REGISTRO_PONTO vp
           JOIN REGISTRO_FONTE_OFICIAL o ON o.registro_id=vp.registro_id
           WHERE vp.ponto_id=p.id AND vp.decisao_id IS NULL
       ) THEN 1 ELSE 0 END, osm.identificador_na_fonte
FROM amostra a
{join} POSICAO_GEOGRAFICA v ON v.latitude BETWEEN a.latitude-? AND a.latitude+?
    AND v.longitude BETWEEN a.longitude-? AND a.longitude+?
LEFT JOIN PONTO_FISCALIZACAO p ON p.posicao_id=v.id AND {visivel}
LEFT JOIN REGISTRO_FONTE osm ON osm.id=v.registro_fonte_id AND osm.artefato_id=?
WHERE p.id IS NOT NULL OR osm.id IS NOT NULL
"""


def cruzar(conn, artefato_id, osm_id, raio):
    """Uma consulta por arquivo. Prioridade antes da distância, sem fusão."""
    margem = raio / 90000.0
    # No SQLite, fixe a amostra à esquerda para usar IX_POSICAO_LAT_LON.
    visivel, params = governanca.clausulas_consulta(conn)
    if not visivel:
        raise ValueError("O cruzamento requer as migrações de governança.")
    sql = _VIZINHOS.format(join="JOIN" if db.e_postgres(conn) else "CROSS JOIN",
                           visivel=" AND ".join(visivel))
    vizinhos = {}
    for i, lat, lon, lat2, lon2, pid, oficial, osm in conn.execute(
            sql, (artefato_id, margem, margem, margem, margem, *params, osm_id)):
        distancia = geo.haversine_m(lat, lon, lat2, lon2)
        if distancia > raio:
            continue
        prioridade = 0 if oficial else 1 if pid else 2
        chave = (prioridade, distancia, pid or osm)
        if i not in vizinhos or chave < vizinhos[i]:
            vizinhos[i] = chave
    return vizinhos


class ColetorCandidatos(ColetorBase):
    MODO_COLETA = "documental"
    DOCUMENTOS_PRE_VALIDADOS = True
    AUXILIAR_NACIONAL = True
    SECUNDARIO = False

    def arquivo(self, nome):
        pasta = Path(caminhos.dentro_dados(
            f"fontes-auxiliares/{self.CHAVE}", "coleta auxiliar"))
        pasta.mkdir(parents=True, exist_ok=True)
        return pasta / nome

    def validar_coleta(self, conteudo, registros):
        if not registros:
            raise ValueError("Fonte auxiliar sem posições de fiscalização válidas.")
        self.candidatos = registros

    def registrar_documentos(self, artefato_id, lote):
        super().registrar_documentos(artefato_id, lote)
        # Um retorno A -> B -> A reutiliza as observações originais.
        faltantes = self.conn.execute("""
            SELECT r.id,r.numero_ordem FROM REGISTRO_FONTE r
            WHERE r.artefato_id=? AND r.id NOT IN (
                SELECT registro_fonte_id FROM POSICAO_GEOGRAFICA WHERE registro_fonte_id IS NOT NULL
            )
        """, (artefato_id,))
        qualidade = db.domain_id(self.conn, "QUALIDADE_POSICAO", "nao_confirmada")
        db.inserir_lote_relacional(self.conn, "POSICAO_GEOGRAFICA",
            ("registro_fonte_id", "latitude", "longitude", "qualidade_posicao_id", "metodo_obtencao"),
            ("bigint", "numeric", "numeric", "bigint", "text"),
            [(rid, *self.coordenadas(self.candidatos[i]), qualidade, self.FONTE["nome"])
             for rid, i in faltantes])

    def encerrar_execucao(self, exec_id, status, artefato_id=None, **contadores):
        if status in ("documentado", "sem_mudanca") and artefato_id:
            osm_id = None
            if self.SECUNDARIO:
                from .osm import ColetorOSMNacional
                osm_id = db.scalar(self.conn, """
                    SELECT ea.artefato_id FROM EXECUCAO_COLETA e
                    JOIN EXECUCAO_ARTEFATO ea ON ea.execucao_id=e.id
                    JOIN RECURSO_FONTE rf ON rf.id=e.recurso_id
                    JOIN FONTE f ON f.id=rf.fonte_id
                    WHERE f.nome=? AND rf.nome=? AND e.status IN ('documentado','sem_mudanca')
                      AND e.linhas_validas>0 ORDER BY e.id DESC LIMIT 1
                """, (ColetorOSMNacional.FONTE["nome"], ColetorOSMNacional.RECURSO["nome"]))
            raio = config.RAIO_CORRESPONDENCIA_M
            pares = cruzar(self.conn, artefato_id, osm_id, raio)
            # O comparador de versões aceita reordenação. Recupere a ordem
            # do artefato gravado antes de atribuir qualquer sugestão.
            linhas = self.conn.execute("""
                WITH dados AS MATERIALIZED (
                    SELECT r.numero_ordem,r.identificador_na_fonte,g.latitude,g.longitude
                    FROM REGISTRO_FONTE r JOIN POSICAO_GEOGRAFICA g ON g.registro_fonte_id=r.id
                    WHERE r.artefato_id=?
                ) SELECT * FROM dados ORDER BY numero_ordem
            """, (artefato_id,))
            candidatos = []
            for i, ident, lat, lon in linhas:
                item = dict(identificador=ident, latitude=lat, longitude=lon)
                if i in pares:
                    nivel, distancia, alvo = pares[i]
                    item.update(proximo=alvo if nivel == 2 else f"P-{alvo}",
                                origem_proximo=("oficial", "cadastro", "osm")[nivel],
                                distancia_m=round(distancia, 2))
                candidatos.append(item)
            if len(candidatos) != len(self.candidatos):
                raise ValueError("Quantidade de posições divergente do arquivo auxiliar.")
            resumo = dict(total=len(candidatos), sem_vizinho=len(candidatos)-len(pares),
                          raio_m=raio, artefato_id=artefato_id, osm_id=osm_id)
            atualizacoes._atomico(self.arquivo("candidatos.json"), dict(
                resumo, execucao_id=exec_id, fonte=self.FONTE["nome"], data=atualizacoes.agora(),
                candidatos=candidatos))
            self._diario_coleta["cruzamento"] = resumo
        super().encerrar_execucao(exec_id, status, artefato_id, **contadores)
