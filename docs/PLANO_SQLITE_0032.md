# SQLite 3.53.1 e migração 0032

O SQLite continua resolvendo a identidade ao vivo. A migração só registra
a versão. Comparei o código de `f1989bd` e o candidato sobre a mesma cópia
com estatísticas de `ANALYZE`, 50.251 pontos, 50.251 equipamentos e 5.575
decisões de unificação simuladas. A coleta e a instalação do servidor
ficaram fora do ensaio.

## Expansão no preparo

O teste `test_caminhos_das_leituras_sqlite` calcula o peso de cada CTE de
`Leitura` na ordem em que foi definida. O peso começa em um e soma o peso
da dependência a cada citação textual. A soma das citações nos ramos é a
métrica de regressão. O limite é 900. A mesma rota com filtro pontual
não pode custar mais caminhos que a rota sem filtro.

| Consulta | Antes | Depois |
|---|---:|---:|
| Raio | 2.097 | 440 |
| Raio com fiscalização pontual | 4.405 | 440 |
| P-225 | 3.450 | 747 |
| BH, 200 | 2.584 | 375 |
| Busca com UF sem município | 3.381 | 455 |
| Equipamento | 348 | 107 |

Com as âncoras de calibração do teste, o raio com e sem o filtro tem
803 caminhos. O filtro correlaciona a semente ao ponto, antes de contar
e paginar. A página fornece uma única fronteira para a recursão de membros.
A agregação preserva a distância de um principal que também seja membro de
outro grupo selecionado. As instalações e verificações incluem destinos
externos. A separação consulta os dois lados com uma referência ao recorte.

## EXPLAIN QUERY PLAN

No detalhe, o plano anterior percorria equipamentos, limites e pontos para
obter instrumentos no mesmo marco. A nova ordem parte de uma origem de no
máximo uma linha. O plano usa `IX_INSTALACAO_PONTO_EQUIPAMENTO`,
`IX_PONTO_LOCAL_CADASTRAL`, `IX_LIMITE_PONTO` e `IX_LIMITE_FAIXA`.
A busca usa `IX_PONTO_MUNICIPIO_CADASTRAL` e os percursos partem dos
índices `IX_DECISAO_IDENTIDADE_PONTO` e `IX_DECISAO_IDENTIDADE_EQUIPAMENTO`.
Os planos e o SQL do painel nacional e de MG ficaram idênticos.

## Equivalência

A API em CGI executou um comando por solicitação. O relógio foi fixado
para comparar os corpos por SHA-256. As 196 comparações com `f1989bd`
coincidiram. O ensaio incluiu 14 rotas ou filtros sobre a base de volume e
sete em cada cenário com 2 e 24 membros, incluindo busca sem teto acima
de mil registros. Cada cenário cobriu JSON, NDJSON, XML, TXT, EDIFACT,
o alias `edi` e DIF.

## Medição controlada

Medianas de três medições em ms com SQLite 3.53.1. Cada preparo usou
`EXPLAIN` em uma conexão nova com o cache de instruções desligado.
O total SQL usou `execute` e `fetchall` em outra conexão. São amostras
independentes, sujeitas a variação. O CGI inclui iniciar o Python,
abrir o banco, executar a leitura e receber a resposta JSON completa.
As duas versões foram alternadas, sem suítes concorrentes.

| Leitura | Preparo antes | Preparo depois | Total SQL antes | Total SQL depois |
|---|---:|---:|---:|---:|
| Raio vazio, 2 km | 361,9 | 29,3 | 344,8 | 44,6 |
| BH, 3 km, pontual | 570,4 | 32,1 | 622,8 | 47,5 |
| BH, 3 km | 184,9 | 31,6 | 232,8 | 113,5 |
| P-225 | 349,2 | 36,7 | 582,6 | 64,4 |
| BH, 200 | 235,6 | 27,0 | 290,2 | 114,4 |

| CGI em ms | Antes | Depois | Variação |
|---|---:|---:|---:|
| Raio vazio, 2 km | 567,6 | 212,4 | -62,6% |
| BH, 3 km, pontual | 1341,9 | 193,6 | -85,6% |
| BH, 3 km | 630,2 | 310,9 | -50,7% |
| P-225 | 737,6 | 208,8 | -71,7% |
| BH, 200 | 820,4 | 304,7 | -62,9% |
| Estados | 981,8 | 1017,9 | 3,7% |
| MG | 1819,1 | 1714,6 | -5,7% |

O preparo ficou abaixo de 150 ms em todos os recortes. O CGI de P-225
e o de BH cumpriram as metas de 300 e 450 ms. O filtro pontual ficou
abaixo do tempo do raio equivalente sem filtro. O raio vazio ficou
12,4 ms acima da meta de 200 ms. No painel nacional, houve uma alta de
36,1 ms na mediana local. MG caiu 104,5 ms. Ambos ficaram acima dos
tempos de referência de 720 e 1.275 ms, inclusive na base anterior.
O SQL e o plano do painel foram comparados byte a byte. A troca de
`MATERIALIZED` por `NOT MATERIALIZED` nas saídas isoladas do raio vazio
não mostrou ganho consistente. Mantivemos a materialização local da CTE.

Para reproduzir, use a mesma cópia analisada nos dois checkouts. Consulte
o raio vazio em -23.5505, -46.6333 e o de BH em -19.9191, -43.9386,
com e sem `fiscalizacao_pontual=true`. A busca de BH usa `uf=MG`,
`municipio_ibge=3106200` e `limite=200`. Capture o comando pelo
`set_trace_callback` e execute o plano fora do cronômetro do CGI.
