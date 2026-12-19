# Auditoria das consultas

A auditoria interna usou o commit `5561dd1`. A revisão das leituras públicas usa `c62256c`. A regra do
[AGENTS.md](../AGENTS.md) vale para qualquer leitor. A informação completa
solicitada deve sair de uma instrução parametrizada, inclusive quando o
cliente pede todos os registros de uma UF ou quando a página está vazia.

## Revisão 0031 no PostgreSQL

O mapa publicado só é usado enquanto as revisões atual e publicada coincidem.
A mesma instrução parametrizada escolhe o caminho e busca os membros. Para a
projeção válida, o PostgreSQL encontra o canônico pelo índice único e recupera
os membros por `(canonico_id, entidade_id)`. Quando as revisões divergem, a
consulta percorre as decisões vigentes a partir dos candidatos filtrados.
O painel também invalida a cobertura e passa a calculá-la ao vivo.

Após o commit da publicação, a mesma conexão inicia uma transação. Primeiro
captura a revisão publicada, depois renova os mapas de pontos e equipamentos
e a cobertura, sempre com `REFRESH MATERIALIZED VIEW CONCURRENTLY`. Se uma
escrita for confirmada entre as etapas, a revisão capturada ficará diferente
da atual e impedirá o uso dos mapas. Se a atualização falhar, o rollback
preserva o conjunto anterior e a consulta continua conferindo a revisão.
Nunca renove apenas a revisão publicada. O importador faz a carga inicial das
quatro projeções na mesma ordem dentro da transação de importação.

Uma transação de leitura já iniciada mantém sua fotografia. A decisão vale
para a própria transação de escrita e para as leituras iniciadas após o
commit. Escritas concorrentes que invalidam a revisão podem aguardar a
liberação do marcador até o commit. Evite manter transações abertas.
O papel de escrita precisa poder renovar as visões materializadas.
O SQLite continua com o percurso ao vivo.

### Ensaio da 0031 contra `3579baf`

Usei a mesma cópia do ensaio anterior, com 50.251 pontos, 50.251 equipamentos
e 5.575 decisões aplicadas. PostgreSQL 16 com JIT desligado, Python 3.13,
um comando parametrizado por leitura e relógio civil fixo. As colunas CGI
mostram a mediana de nove chamadas por revisão para cada rota pequena e
três para SP. Alternei as versões. Plano e execução são medianas de três
`EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)` fora do cronômetro CGI. Todos os
tempos estão em ms. A máquina é compartilhada e parte das chamadas ocorreu
durante ensaios do SQLite.

| Rota | CGI antes | CGI depois | Plano antes | Plano depois | Execução antes | Execução depois |
|---|---:|---:|---:|---:|---:|---:|
| Raio vazio | 261,0 | 271,8 | 40,9 | 41,3 | 6,1 | 9,3 |
| P-225 | 362,9 | 345,5 | 112,7 | 73,5 | 12,6 | 7,7 |
| P-14 | 435,7 | 421,8 | 72,4 | 74,0 | 32,0 | 10,7 |
| Raio BH | 393,1 | 430,4 | 41,4 | 39,5 | 44,4 | 27,2 |
| Busca BH | 522,7 | 653,3 | 38,2 | 39,6 | 135,7 | 139,6 |
| BR-040 | 327,3 | 301,4 | 39,5 | 60,5 | 6,5 | 9,8 |
| Estados | 228,5 | 257,7 | 8,1 | 6,9 | 33,7 | 26,3 |
| MG | 339,4 | 321,5 | 12,5 | 12,0 | 105,5 | 74,6 |
| SP sem teto | 4437,0 | 4204,3 | 44,3 | 38,5 | 1089,0 | 868,2 |
| E-225 | 228,1 | 220,1 | 22,5 | 18,8 | 3,7 | 2,9 |
| Histórico | 178,3 | 183,4 | 2,4 | 2,4 | 0,3 | 0,2 |

Em P-14 os blocos acessados em cache caíram de 49.973 para 5.413.
Na busca de BH, de 96.326 para 53.862. O plano consultou os índices de
entidade e de canônico. Houve ganho em SP sem teto, nos detalhes e na
execução do raio de BH. A medição CGI piorou na busca e no raio de BH,
no raio vazio, no histórico e no resumo de estados. O planejamento das
rotas de pontos ainda supera 20 ms. As metas de latência permanecem abertas.

Com a revisão divergente, a busca de BH voltou ao percurso ao vivo
(96.339 acessos a blocos). Em uma atualização após o commit, os dois
mapas levaram 392 ms no total e a cobertura, 1.974 ms. Esse custo fica
no coletor. O SQLite preservou o SQL e os planos anteriores.

### Controle sem suítes concorrentes

Repeti as cinco rotas que pioraram no primeiro ensaio. Foram nove pares
alternados por rota com instrumentação adicional de abertura, leitura e
serialização. Medianas CGI em ms no PostgreSQL 16.

| Rota | Antes | Depois |
|---|---:|---:|
| Busca BH | 562,1 | 489,5 |
| Raio BH | 406,8 | 375,6 |
| Estados | 234,5 | 254,4 |
| Raio vazio | 272,6 | 290,0 |
| Histórico | 178,3 | 192,9 |

A piora de BH não se repetiu. A etapa de busca e agrupamento no driver
passou de 299,1 para 239,3 ms. Persistiram aumentos de 15 a 20 ms no raio
vazio, no resumo nacional e no histórico. O custo de conferir a vigência
e planejar as duas opções pesa em consultas pequenas. No histórico, a
conexão passou de 95,2 a 106,7 ms, enquanto o plano executou em menos de
1 ms. Os tempos incluem a variação do ambiente.

## Leituras públicas pequenas

Filtre primeiro os candidatos por ID, caixa, rodovia ou território. A partir
deles, `mapa_recortado` percorre as unificações vigentes e aplicadas nos dois
sentidos. Uma janela por semente escolhe o menor ID com registro oficial ou,
se não houver, o menor ID do grupo. O mapa inclui todos os membros alcançados,
inclusive os de fora do filtro. Um ID sem decisão conserva a própria identidade
e não dispara a expansão de um instrumento agrupado.

A resolução de marcações equivalentes continua antes da contagem e da
paginação. O raio conta os instrumentos de todos os elegíveis. Instalações e
verificações podem exigir outros componentes, obtidos na mesma instrução.
A página fornece a posição dos principais sem uma nova varredura por membro.
A comparação de séries parte da página e usa `IX_EQUIPAMENTO_SERIE_TIPO`
e `IX_VERIFICACAO_EQUIPAMENTO`. O detalhe só usa o ramo de separação de
pontos para correspondências por local.

A assistência, a fila de intercâmbio e o histórico também partem dos IDs
selecionados. A auditoria de conservação percorre os pontos com coordenadas.
O resumo nacional e a publicação da cobertura continuam precisando da
identidade nacional. Um ponto pode herdar o município de um membro. Na
cobertura estadual, o PostgreSQL usa a publicação se vigente e a apuração
ao vivo em caso contrário. O SQLite reaproveita os aliases do resumo.
O detalhe estadual no SQLite restringe o território antes das evidências.
Aninhar o resumo inteiro em cada uso do detalhe tornava a preparação da
consulta lenta até em base vazia. O teste do Paraná e o do Acre detectaram
o problema no Chromium. Ambos mantêm o prazo original.
O agrupamento por UF e município conserva os pontos sem município no total
e os exclui da contagem de municípios.

### Medição local contra `c62256c`

Medianas em ms, três execuções CGI por rota com JSON, relógio fixo e
um comando por execução. O ensaio usou uma cópia com 50.251 pontos,
50.251 equipamentos e 5.575 decisões de unificação aplicadas em laboratório.
Cada mapa nacional tinha 7.518 membros. PostgreSQL 16 com JIT desligado e
SQLite 3.46.1, ambos com estatísticas. O relógio de duração é monotônico.
A máquina compartilhada e a distribuição dos grupos diferem das da solicitação.

| Leitura | PostgreSQL antes | Depois | SQLite antes | Depois |
|---|---:|---:|---:|---:|
| Raio vazio, 2 km | 738 | 279 | 2301 | 489 |
| P-225 | 1094 | 338 | 1714 | 1119 |
| P-14 | 1063 | 391 | 1337 | 1052 |
| BH, raio de 3 km | 1120 | 379 | 944 | 510 |
| BH, até 200 | 1876 | 541 | 917 | 601 |
| MG, BR-040 sem teto | 687 | 321 | 620 | 677 |
| Estados | 298 | 263 | 29647 | 2705 |
| MG | 437 | 351 | 41485 | 2644 |
| SP sem teto | 5270 | 4606 | 11418 | 3265 |

No PostgreSQL, `EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)` mostrou 1.217
varreduras de 7.518 linhas de `mapa_ponto` na busca de BH. Depois do recorte,
cada leitura do mapa fez uma passagem por até 795 linhas. A mediana de
execução do plano caiu de 1.586 para 121,5 ms. Em P-225 caiu de 791 para
10 ms. Em SP a maior CTE relida no laço tinha nove confirmações.
No SQLite, `EXPLAIN QUERY PLAN` mostrou a busca pelo índice de série e o
fim da varredura de `pagina` por ponto. A diferença na BR-040 do SQLite
merece nova medição em ambiente isolado.

As metas absolutas de CGI e de planejamento seguem em aberto. O plano de
P-225 exige mais planejamento e a instrução passou de 38 para 46 kB com
as recursões locais. O ganho medido veio da execução. A proposta de materialização dessa rodada foi aprovada posteriormente
e implementada na migração 0031.

## Escopo da revisão

- O verificador de leituras examinou 184 módulos Python e entradas PSE
  de `core`, `coletor`, `web`, `tools` e `deploy`, além de 62 arquivos SQL.
  A inspeção dos clientes incluiu também JavaScript, HTML e shell.
  Testes, geradores, scripts de CI, migrações e documentação foram conferidos
  conforme sua função. O acervo histórico em `referencia/` não é executado
  como parte da aplicação.
- No instalador e no espelho privado, a integração continua pela API.
  A cópia de um banco, a atualização do esquema e uma escrita transacional
  têm operações próprias. Não se deve consultar novamente um dado para
  completar uma resposta já iniciada.
- Não houve mudança de relação persistente, chave ou dependência funcional.
  As CTEs existem só durante a instrução. Continuam valendo o
  [catálogo](CATALOGO_RELACIONAL.md), os testes de geração dos esquemas,
  chaves e integridade e a [revisão de 1FN a 3FN](NORMALIZACAO_RELACIONAL.md).
  Uma verificação automática de chaves não prova todas as dependências
  semânticas do modelo.

## O que passou a ser lido em conjunto

| Área | Dados da mesma leitura | Regra de conservação |
|---|---|---|
| Cruzamento e cadastro | Centros, candidatos oficiais no raio e evidências, além dos resultados de cada item submetido | Distância exata antes da seleção. Registros sem posição continuam no resultado de submissão. |
| Assistência | Ponto, membros, até 20 vizinhos e até três registros de cada lado para comparação | Só vínculos do grupo e das suas instalações entram como evidência. Não se usa uma hipótese metrológica ou cadastral como prova de outra. A pontuação pertence à aplicação. |
| Deduplicação | Candidatos, escopos, origens e decisão vigente | A fila usa `LIMIT` e `OFFSET` e preserva o total se a página estiver vazia. `limite=0` não elimina o deslocamento. Rever uma decisão não unifica entidades. |
| Coleta | Identidades da fonte, municípios, UF, natureza e domínios antes da gravação. Último estado dos pontos na etapa de histórico | Cada alteração efetiva mantém o registro de origem. Uma repetição no mesmo lote não apaga a mudança anterior. |
| Intercâmbio | Página de eventos, cursor, tipos aceitos e catálogo autorizado. Na recepção, eventos conhecidos, revisão catalogada e ocupação da fila | O orçamento de bytes depende da serialização. O cursor só avança pelos eventos entregues. Um conflito desfaz a recepção do lote. |
| Manutenção | Cobertura, inventário, validação metrológica, reparos, dados para georreferenciamento e espelho | Cada fotografia usa uma instrução. A fotografia anterior a uma mutação e a posterior são observações distintas. |

A aplicação ainda executa escritas, validações de integridade, travas e
savepoints. Por exemplo, uma importação pode criar uma via inexistente e
precisa respeitar a identidade de um equipamento criado pelo registro anterior.
A meta de uma instrução por leitura não limita a transação inteira a um comando.

## Evidência reproduzível

No conjunto de `tests.test_auditoria_sql.preparar(conn, 24)`, uma análise de
correspondência devolveu 20 candidatos. Antes, a operação chamava `_ponto`
e depois `_correspondencias`. Agora recebe diretamente o ID. O teste de
regressão mede a operação completa em vez de cronometrar cada consulta.

| Motor | Comandos antes | Comandos depois | Mediana antes | Mediana depois |
|---|---:|---:|---:|---:|
| PostgreSQL 17 | 62 | 1 | 3.350,12 ms | 40,22 ms |
| SQLite | 62 | 1 | 208,73 ms | 6,90 ms |

Valores locais de cinco repetições após uma execução de aquecimento, com
Python 3.13, dados sintéticos e carga concorrente. A duração varia com
o ambiente. O CI exige o número de comandos e resultados corretos.
No plano de correspondências, os ramos de evidência compartilham os IDs
selecionados. A composição usa `UNION ALL` e registros binários no PostgreSQL,
com colunas numéricas no SQLite. Não há conversão das coordenadas para JSON.

### Monitor de cobertura

O monitor já emitia um único comando, mas localizava uma fonte por ponto
com uma subconsulta correlacionada. Agora agrupa os vínculos pelo ponto e
escolhe o menor registro antes dos `LEFT JOIN`. Um ponto sem vínculo entra
em `(sem fonte)`. A contagem não se multiplica quando há várias fontes.

Num segundo ensaio, após inserir mais 20 mil pontos com vínculos, as duas
estratégias devolveram os mesmos 26 grupos. A mediana de sete execuções no
PostgreSQL com estatísticas atualizadas caiu de 921,43 ms para 57,91 ms.
No SQLite passou de 87,16 ms para 90,76 ms. O pequeno custo adicional nesse
ensaio deve ser acompanhado em bases com outra distribuição de vínculos.

### Estatísticas da migração PostgreSQL

A carga inicial por `COPY` e a criação da primeira fotografia de cobertura
compartilham a transação. O autovacuum ainda não vê as linhas novas quando
o plano do `REFRESH` é escolhido. A migração executa um `ANALYZE` com os
nomes qualificados das tabelas copiadas antes de atualizar a visão.

No ensaio de 20 mil pontos adicionais, a medição antiga do `REFRESH` foi
interrompida após mais de 200 segundos. Com as estatísticas, a importação
inteira nesse ensaio terminou em 2,52 segundos. O teste de integração
verifica a ordem dos comandos, o escopo das tabelas, a simulação e a cópia.
Quem já opera em PostgreSQL não precisa migrar de novo.

## Barreiras no CI

1. `python3 .github/scripts/verificar_banco.py` verifica o acesso dos clientes,
   a abertura de conexões e padrões de serialização em SQL no código.
2. `python3 .github/scripts/verificar_leituras.py` analisa a sintaxe das
   chamadas diretas, de leitores conhecidos, dos laços e das compreensões.
   Reprova leituras repetidas no mesmo bloco, paginação por fatia de
   resultados e montagem de formatos em SQL. A migração histórica 0010
   só é aceita com o hash original. A 0029 substituiu a expressão de trava.
   Para DDL e cópia transacional há limites explícitos por função.
3. `tests/test_auditoria_sql.py` e `tests/test_migrar_postgres.py` executam
   cenários internos e públicos com grupos de 2 e 24 e mais de mil pontos, contam comandos reais e consultam os
   planos com `EXPLAIN QUERY PLAN` e `EXPLAIN`. Executar o plano não avalia
   automaticamente o custo. Revise-o ao alterar filtros ou cardinalidades.
4. `tests/test_leitura_sql.py` cobre mais de mil linhas, filtros, total e
   deslocamento. `tests/test_formatos_api.py` compara a consulta de 13 rotas
   nas representações JSON, NDJSON, XML, TXT, EDIFACT (inclusive `edi`)
   e DIF e verifica também respostas de erro.

O analisador não resolve todas as chamadas dinâmicas, aliases ou condições
em tempo de execução. Ao criar uma leitura, acrescente um cenário de
integração que invoque a operação completa, incluindo funções auxiliares.
Use um PostgreSQL descartável em `RADAR_TESTE_POSTGRES` para a suíte local.
