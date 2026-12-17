"""Padrões e intervalos comuns ao instalador, editor e controle da API."""
# valor padrão, mínimo, máximo
NUMEROS = {
    "janela_segundos": (600, 10, 86400),
    "janela_longa_segundos": (86400, 60, 604800),
    "cursor_publico_max": (400, 0, 100000),
    "raio_publico_m": (100000, 200, 1000000),
    "cursor_ttl": (300, 10, 3600),
    "sessao_ttl": (10800, 60, 86400),
    "pagina_grande_min": (150, 1, 200),
    "custo_base": (10, 1, 100000),
    "resultados_por_ponto": (20, 1, 1000),
    "custo_pagina_grande": (12, 1, 100000),
    "custo_cursor": (15, 1, 100000),
    "custo_uf": (35, 1, 100000),
    "raio_por_ponto_m": (2000, 1, 1000000),
    "grade_pontos": (30, 3, 256),
    "grade_extensao_m": (20000, 100, 10000000),
    "custo_grade": (250, 1, 1000000),
    "agentes_por_ip": (3, 1, 30),
    "custo_troca_agente": (100, 1, 1000000),
    "bloqueio_1_s": (3600, 1, 2592000),
    "bloqueio_2_s": (86400, 1, 2592000),
    "bloqueio_3_s": (604800, 1, 2592000),
    "entradas_por_particao": (128, 1, 512),
    "repetir_apos_s": (60, 1, 86400),
}
for perfil, curta, longa in (
    ("ip", 1200, 9000), ("rede", 4500, 48000), ("agente", 490, 5000),
    ("nuvem", 480, 3600), ("generico", 490, 4000),
    ("site", 3600, 30000), ("chave", 50000, 1000000),
):
    NUMEROS[perfil + "_curta"] = (curta, 1, 1000000000)
    NUMEROS[perfil + "_longa"] = (longa, 1, 1000000000)

PADROES = {k: str(v[0]) for k, v in NUMEROS.items()}
PADROES.update(
    redes_isentas="127.0.0.0/8,::1,10.242.0.0/16,192.168.0.0/16",
    # Cada CIDR tem orçamento independente. Recortes, não catálogos de AS.
    redes_nuvem="2a04:4e41::/32,2606:54c1::/32,104.28.0.0/16,20.40.0.0/13,"
                "34.64.0.0/10,35.192.0.0/12,3.80.0.0/12,54.144.0.0/12,"
                "143.198.0.0/16,167.99.0.0/16,51.68.0.0/16,162.19.0.0/16,"
                "65.108.0.0/16,2a01:4f8::/32",
)
# Somente para a transição de instalações anteriores.
ANTIGOS = {("api", "cursor_publico_max"), ("abuso", "max_paginas_grandes"),
           ("abuso", "max_downloads_por_etag")}
