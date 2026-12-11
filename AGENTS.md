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

Veja [Normalização relacional](docs/NORMALIZACAO_RELACIONAL.md).
