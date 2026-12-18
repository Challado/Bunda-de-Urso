# Auditoria das consultas de 18/12/2026

A referência da comparação é o commit `5561dd1`. A regra do
[AGENTS.md](../AGENTS.md) vale para qualquer leitor. A informação completa
solicitada deve sair de uma instrução parametrizada, inclusive quando o
cliente pede todos os registros de uma UF ou quando a página está vazia.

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
   28 cenários com grupos de 2 e 24, contam comandos reais e consultam os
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
