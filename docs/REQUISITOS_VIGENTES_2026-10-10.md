# Requisitos de 10/10/2026

Este adendo registra as decisões da revisão de 10/10/2026. Consulte os
guias atuais para operação, cobertura, contribuições e integração.
[Configuração](CONFIGURACAO.md) · [Status das fontes](STATUS.md) · [API](API_E_EXPORTACAO.md) · [Bundita de Urso](BUNDITA_DE_URSO.md) · [Traseiro de Urso](TRASEIRO_DE_URSO.md)

1. FONTES: o cadastro oficial usa publicações de órgãos competentes. O MapaRadar é uma fonte colaborativa opcional, com cadastro separado e revisão no painel Cruzamentos. Sua ativação depende de autorização da fonte para a coleta e a publicação.
2. INVENTÁRIO: `config/fontes_nacionais_27ufs.json` contém pelo menos uma referência por UF, mas NÃO demonstra cobertura estadual; as fontes municipais não podem ser extrapoladas para todos os municípios. `config/fontes_oficiais_prioritarias_2026-10-10.json` traz links oficiais com formatos e ressalvas específicos.
3. AUDITORIA: executar `python3 tools/auditar_fontes_estaduais.py --online --saida /tmp/radar_auditoria_ufs.json` em Debian com internet; revisar candidatos e efetuar a coleta em conectores reais. O auditor somente testa páginas e extrai links; não baixa bases integrais nem altera banco.
4. IMPORTADORES PENDENTES: cada fonte exige confirmar URLs definitivas, data de publicação, MIME/magic, nomes de colunas, EPSG/CRS, histórico, licenciamento, tipo de equipamento, limites de velocidade, distâncias, múltiplas faixas, status, número de série e registros publicados. Não habilitar automaticamente uma fonte só por existir URL.
5. HOMOLOGAÇÃO: antes de classificar UF como coberta, verificar quantas autoridades e municípios são cobertos e qual percentual. Dados de terceiros governamentais têm natureza documental; autorizações, competência fiscalizatória e atualidade devem ser preservadas.
6. DEDUPLICAÇÃO: o mesmo ponto pode ter faixas e instrumentos diferentes. Série igual pode ter mais de uma faixa; mesmo código com série diferente pode representar troca; coordenadas iguais não implicam fusão. Guardar todas as fontes originais, conflitos, histórico e justificativas.
7. COORDENADAS: `latitude`/`longitude` padronizadas em WGS84; dados UTM reprojetados, nunca tratados como graus; GO possui coordenadas inteiras em milionésimos; endereço e km sem GPS não podem ser convertidos arbitrariamente em posição de radar. Em Teresina, uma correspondência única entre o PDF oficial da STRANS e a malha do OpenStreetMap pode preencher automaticamente uma posição ausente, marcada como estimada e com a proveniência indicada.
8. API: manter GET/POST com TXT delimitado configurável, JSON, NDJSON, XML, DIF e UN/EDIFACT; `/api/v1/ajuda`; indicações de cobertura e cache; preservar velocidade de fiscalização separada da velocidade nominal metrológica e de passagens de veículos.
9. RELATÓRIOS: por UF e por autoridade, registrar última coleta validada, idade de publicação, total de registros, instrumentos físicos consolidados, itens sem GPS, inconsistências, e se existem municípios ainda sem fonte conhecida.
10. BLOQUEIO: nenhuma consulta vazia em local sem dados suficientes deve afirmar inexistência de radar; status `sem_cobertura` ou equivalente.
