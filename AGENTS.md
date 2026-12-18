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

## Contrato de consulta e representação

- Em todo o projeto, obtenha cada leitura lógica em **uma instrução SQL
  parametrizada**. Inclua total, página, metadados e relações necessárias
  ao resultado. O número de registros, membros, instrumentos e fontes não
  pode aumentar a quantidade de consultas. Não consulte por linha, por
  campo, por relação ou por lote de IDs para completar uma resposta.
- Aplique filtros, inclusive UF e raio, antes da contagem e do recorte.
  Ordene com desempate estável. Use `LIMIT` e `OFFSET` ou o equivalente
  do motor. `limite=0` preserva o filtro e não impõe teto de linhas.
  Respeite a validação de acesso e de cursores do serviço.
- O banco retorna colunas tipadas. Nunca gere JSON, NDJSON, XML, TXT,
  EDIFACT, DIF ou qualquer outra representação de saída em SQL.
  Serialização, nomes dos campos públicos e escapes pertencem à aplicação.
  A leitura de um parâmetro ou documento preexistente é outra operação.
- **Toda rota da API**, inclusive escrita, gestão, saúde e intercâmbio,
  oferece todos os formatos de resposta do registro de serializadores.
  Preserve o JSON padrão, o alias `edi`, a autenticação, os códigos HTTP
  e os cabeçalhos. Se adicionar um formato, cubra também as respostas
  de erro e os objetos sem leiaute próprio. Atualize ajuda, contrato e testes.
- Teste o número de comandos SQLite e PostgreSQL, a igualdade dos dados
  entre formatos e a ordem das listas. Autenticação, mutações, migrações
  e cópias transacionais têm efeitos próprios e devem ser testadas à parte.
  Nenhuma delas justifica reconsultar a base durante a montagem da saída.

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

Veja [Normalização relacional](docs/NORMALIZACAO_RELACIONAL.md) e
[Auditoria de consultas](docs/AUDITORIA_SQL.md). Ao modificar uma leitura,
cubra a operação completa nos dois drivers, inclusive as funções indiretas.
Confirme uma execução para cada tamanho de conjunto, o conteúdo e a ordem.
Não aumente limites do verificador para acomodar novas consultas de domínio.

## Antes de concluir

- Rode a suíte Python e os testes de navegador com os mesmos comandos do CI.

  ```sh
  python3 .github/scripts/verificar_leituras.py
  python3 .github/scripts/rodar_suite.py
  npm ci --ignore-scripts --no-audit --no-fund
  npx playwright install --with-deps chromium
  npx playwright test --project="chromium-*"
  npx playwright test --config=playwright.layouts.config.cjs --project="chromium-*"
  ```

- Quando a mudança afetar página, CSS ou JavaScript, instale também Firefox e
  WebKit e rode os projetos desses navegadores definidos nos workflows.

  ```sh
  npx playwright install --with-deps firefox webkit
  npx playwright test --project="firefox-*"
  npx playwright test --config=playwright.layouts.config.cjs --project="firefox-*" --project="webkit-*"
  ```

- Antes de publicar na `main`, envie o commit candidato para uma branch de
  validação e execute nela os workflows **Validação**, **Navegadores** e
  **Layouts e interacoes**. Confirme que os três passaram para o mesmo SHA.
  Corrija qualquer falha na branch de validação e confira novamente os três
  workflows para o novo SHA.
- Publique na `main` exatamente o SHA aprovado, por fast-forward. Se a `main`
  avançar e o candidato já não puder entrar por fast-forward, integre a nova
  base sem reescrever o histórico e valide o SHA resultante antes de publicar.
- Após a publicação, confira também as execuções disparadas na `main` e só
  declare o trabalho concluído quando os três workflows estiverem verdes.
- Nunca pule, desative, marque como `skip` ou afrouxe um teste para deixá-lo
  verde. Se uma mudança intencional tornar um teste desatualizado, atualize-o
  no mesmo commit e explique o motivo no `CHANGELOG.md`.
