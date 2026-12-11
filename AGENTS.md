# Política de banco de dados

O modelo canônico do Radar Brasil deve cumprir a primeira, a segunda e a
terceira formas normais em SQLite e PostgreSQL.

- Ao alterar uma relação, identifique suas chaves candidatas, a granularidade
  das linhas e as dependências funcionais dos atributos modificados.
- Represente coleções em relações próprias, garanta dependência da chave
  inteira e derive atributos transitivos por JOIN ou view. Preserve a
  proveniência e use LEFT JOIN quando a informação complementar for opcional.
- Atualize os esquemas juntos pelo gerador e crie migrações em par para bases
  existentes. Teste a alteração com dados e verifique chaves e integridade
  nos dois motores. Registre as dependências revisadas quando o modelo mudar.

## Consultas e desempenho

- Aplique filtros, junções, agrupamento, ordenação e paginação no SQL quando
  preservarem o contrato da consulta. O código da aplicação monta a resposta
  e calcula apenas o que depende de regras fora do banco.
- Reutilize views para regras SQL compartilhadas. Use subconsultas ou CTEs
  para compor resultados quando forem adequadas ao plano. Evite consultas
  por registro e a leitura de tabelas inteiras para filtrar na aplicação.
- Confira o plano com `EXPLAIN QUERY PLAN` no SQLite e `EXPLAIN` no PostgreSQL.
  Crie índices ou views quando o plano e medições justificarem a mudança.
  Mantenha uma única origem de verdade para cada atributo canônico.
- Monte as leituras em SQL, com views, CTEs, subconsultas e índices. Reserve
  tabelas para fatos do modelo. É proibido preencher tabelas auxiliares pela
  aplicação, por gatilhos ou por cron para acelerar leituras. Quando a medição
  mostrar que uma view comum não atinge a meta, use uma view materializada
  nativa no PostgreSQL e uma view comum no SQLite. Atualize a view materializada com
  `REFRESH MATERIALIZED VIEW CONCURRENTLY` na mesma conexão após confirmar a
  publicação do snapshot pelo coletor, sem agendamento à parte.

Veja [Normalização relacional](docs/NORMALIZACAO_RELACIONAL.md).
