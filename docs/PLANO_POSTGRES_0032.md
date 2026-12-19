# PostgreSQL 16 e migração 0032

A referência para o plano ao vivo é `3579baf`. A referência de conteúdo é
`f1989bd`. O ensaio usou PostgreSQL 16 com JIT desligado, 50.251 pontos,
50.251 equipamentos e 5.575 decisões de unificação simuladas.

## Escritas

A 0031 renovava a revisão dentro da transação que alterava uma decisão
ou um vínculo. Duas conexões alterando linhas distintas atingiram
`lock_timeout` de 400 ms na segunda conexão, nos dois casos. Com a 0032,
a segunda escrita terminou em 2,5 ms nas decisões e 8,1 ms nos vínculos.
A única materialização restante é `COBERTURA_PONTO_PUBLICADA`. O teste
compara o catálogo após instalar, reaplicar a 0031 e atualizar duas vezes.

## EXPLAIN ANALYZE

O recorte ao vivo continua semeado pelos candidatos da rota com `LATERAL`.
O PostgreSQL planeja cada CTE uma vez. A métrica de expansão textual do
SQLite não orienta esse motor.

Em Belo Horizonte, o índice de município localizou 1.217 candidatos.
A página de 200 pontos exigiu 300 membros. O plano inicial percorria
46.141 faixas, 50.285 regimes, 50.251 instalações, 42.250 identificadores
e 62.404 vínculos. O recorte de página curta com `= ANY(ARRAY(SELECT ...))`
faz o próprio banco obter os IDs na instrução. O novo plano eliminou
essas varreduras e reduziu os acessos a blocos já em memória de 96.325
para 83.928. A mediana de execução em cinco pares caiu de 129,2 para
69,0 ms. Mantivemos o semijoin na exportação sem teto.

O teste com uma barreira lateral adicional sobre o destino metrológico
levou 63,7 ms em BH. A diferença de 5,3 ms ficou abaixo do corte de
10 ms. O raio e o detalhe também não justificaram estender o uso de
arrays. Nenhum ajuste global de conexão ou pool foi aplicado.

## Equivalência

Os 196 corpos de resposta coincidiram byte a byte com `f1989bd` no
PostgreSQL. O ensaio fixou o relógio, comparou SHA-256 e contou os comandos
pelo driver. As consultas de detalhe, equipamento, histórico, raio, busca
e painel usaram uma única instrução em cada um dos seis formatos e no
alias `edi`, inclusive nos grupos de 2 e 24 membros e acima de mil linhas.

## Medição controlada

Comparei `3579baf` com a 0032 em cinco rodadas alternadas, sem suítes
concorrentes. Em cada conexão nova executei duas vezes
`EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON)` com os parâmetros
do CGI. Cada coluna traz uma mediana em ms. A execução é a da segunda
chamada. A primeira inclui o custo de carregar o catálogo. Também há
variação do ambiente, portanto a diferença é uma estimativa desse custo.

| Consulta | Revisão | Planejamento novo | 2ª vez | Execução | Blocos em memória |
|---|---|---:|---:|---:|---:|
| Raio vazio, 2 km | 3579baf | 59,3 | 40,3 | 5,8 | 396 |
| Raio vazio, 2 km | 0032 | 59,9 | 40,9 | 6,2 | 396 |
| P-225 | 3579baf | 102,4 | 74,7 | 14,4 | 1652 |
| P-225 | 0032 | 106,1 | 78,9 | 9,4 | 1652 |
| BH, 200 | 3579baf | 68,1 | 41,2 | 131,3 | 96325 |
| BH, 200 | 0032 | 52,7 | 42,4 | 72,0 | 83928 |
| BH, 3 km | 3579baf | 58,3 | 40,9 | 44,5 | 55587 |
| BH, 3 km | 0032 | 62,9 | 41,5 | 46,2 | 55587 |

A diferença entre as medianas de planejamento da primeira e da segunda
chamada ficou em 19,0 ms no raio vazio, 27,2 ms em P-225 e 10,3 ms em BH
na 0032. As metas de 30 ms para raio e busca e 45 ms para detalhe em
conexão nova continuam abertas. Nenhum pool foi incluído.

A tabela abaixo mede o processo CGI completo, desde a abertura do Python
até a resposta JSON. Os tempos absolutos desta máquina não são diretamente
comparáveis aos de outro servidor. O filtro de BH seleciona o município
3106200 em MG. A BR-040 usa MG e limite zero. A capital de SP usa
3550308 e limite zero. Os demais parâmetros estão no
[relatório SQLite](PLANO_SQLITE_0032.md).

| CGI em ms | Antes | Depois | Variação |
|---|---:|---:|---:|
| Raio vazio, 2 km | 352,0 | 379,2 | 7,7% |
| P-40 | 501,4 | 511,4 | 2,0% |
| P-225 | 409,6 | 409,0 | -0,1% |
| BH, 3 km | 455,5 | 450,7 | -1,1% |
| BH, 200 | 582,3 | 525,1 | -9,8% |
| BR-040 | 352,2 | 342,6 | -2,7% |
| Estados | 304,5 | 299,9 | -1,5% |
| MG | 398,3 | 399,6 | 0,3% |
| SP capital, sem teto | 1286,5 | 1290,4 | 0,3% |

O alvo de 150 ms para o CGI de BH não foi alcançado. A melhora de execução
do banco não elimina o custo de conexão, planejamento e montagem da resposta.
As variações positivas na tabela indicam quais medianas ficaram mais lentas.

## Planejamento por ramo

Cada célula mostra a mediana de três planejamentos em ms da seleção do
ramo com o prefixo completo de CTEs da rota na 0032, com `EXPLAIN (SUMMARY ON)`.
O custo compartilhado se repete em cada célula. Os tempos não são aditivos.
Este ensaio exploratório ocorreu com outras tarefas em execução. Use a
tabela controlada acima para comparar a instrução inteira.

A busca monta 34 ramos, o raio 35 e o detalhe 45. Apenas o raio agrega
os totais de equipamentos e posições inferidas. A busca dispensa a
correspondência detalhada e as evidências, que pertencem a P-225. A
opção de incluir operações continua controlando os ramos de operações.
Alterar a materialização de `mapa_ponto` ampliou os acessos de 83.928
para 236.743 blocos em BH. Com `join_collapse_limit` e
`from_collapse_limit` iguais a 4 nas opções da conexão, o ensaio de BH
ultrapassou 3 s. Mantivemos os padrões.

| Ramo | Raio vazio | P-225 | BH |
|---|---:|---:|---:|
| `base` | 41,6 | 91,8 | 20,0 |
| `desconhecido` | — | 112,7 | — |
| `doc_equipamento` | 57,3 | 99,9 | 23,9 |
| `doc_operacao` | 46,1 | 128,1 | 31,3 |
| `doc_ponto` | 40,1 | 97,5 | 27,4 |
| `doc_verificacao` | 33,4 | 188,4 | 20,2 |
| `eq` | 61,9 | 100,4 | 49,1 |
| `eq_fx` | 69,8 | 105,8 | 38,9 |
| `eq_inst` | 84,5 | 99,1 | 22,4 |
| `equipamentos` | 49,2 | 98,1 | 44,4 |
| `evidencias` | — | 87,9 | — |
| `faixas` | 53,8 | 118,4 | 28,5 |
| `fonte_operacao` | 42,2 | 94,2 | 34,5 |
| `fonte_ponto` | 46,0 | 110,1 | 45,3 |
| `fonte_posicao` | — | 128,1 | — |
| `fonte_verificacao` | 35,4 | 78,5 | 18,0 |
| `foto` | 28,9 | 92,1 | 29,1 |
| `hist` | — | 84,3 | — |
| `ident_equipamento` | 47,1 | 99,8 | 19,1 |
| `ident_operacao` | 36,5 | 98,0 | 30,8 |
| `ident_ponto` | 32,7 | 97,3 | 30,5 |
| `legados` | 48,8 | 97,8 | 49,2 |
| `limites` | 69,1 | 95,8 | 28,6 |
| `locais` | — | 152,4 | — |
| `mapa_equipamento` | 45,8 | 89,5 | 27,5 |
| `mapa_ponto` | 50,4 | 75,2 | 42,2 |
| `modelos` | — | 171,5 | — |
| `num` | 35,7 | 89,2 | 34,4 |
| `op_dia` | 34,9 | 90,4 | 44,9 |
| `op_eq` | 51,9 | 94,3 | 45,4 |
| `op_fx` | 56,1 | 96,7 | 29,0 |
| `op_rc` | 34,5 | 99,8 | 44,5 |
| `ops` | 34,4 | 102,0 | 30,4 |
| `organizacoes` | 51,6 | 103,0 | 47,2 |
| `origem` | — | 120,3 | — |
| `originais` | — | 107,0 | — |
| `outras` | — | 163,9 | — |
| `pagina_contagem` | 48,9 | — | 22,4 |
| `pontos` | 37,9 | 103,8 | 33,7 |
| `regimes` | 41,6 | 100,6 | 28,7 |
| `rel` | 32,6 | 92,5 | 21,1 |
| `sentidos` | — | 99,3 | — |
| `sep_equipamento` | 32,7 | 79,6 | 28,1 |
| `sep_ponto` | — | 74,0 | — |
| `totais` | 59,3 | — | — |
| `velocidades` | — | 49,1 | — |
| `ver` | 48,5 | 86,0 | 40,5 |
