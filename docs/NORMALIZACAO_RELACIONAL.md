# Normalização relacional e identidade dos equipamentos

A exigência é 1FN, 2FN e 3FN, conforme a seção 3 da especificação. Separar
arquivos ou criar FKs não demonstra, por si só, essas formas normais. Esta
revisão corrige dependências redundantes identificadas no núcleo da coleta e
corrige, separadamente, a resolução de identidade na escrita.

## Projeções de identidade na migração 0031

As 107 tabelas canônicas e suas dependências não mudaram. O SQLite mantém
as visões comuns da 0026. No PostgreSQL, `IDENTIDADE_PONTO_PUBLICADA` e
`IDENTIDADE_EQUIPAMENTO_PUBLICADA` são visões materializadas daquelas mesmas
regras. Em cada uma, a chave `entidade_id` determina `canonico_id`.
Um canônico pode ter vários membros. O índice reverso começa pelo canônico.

`REVISAO_IDENTIDADE` e `REVISAO_IDENTIDADE_PUBLICADA` são visões materializadas
de uma linha cada. A chave constante `id = 1` determina a transação e o
instante da revisão. A primeira indica uma escrita que pode afetar o grafo.
A segunda registra a revisão capturada antes de renovar os dois mapas e a
cobertura. A comparação usa igualdade, sem ordenar transações pela data.
A transação distingue escritas com a mesma data. O instante diferencia
renovações da mesma transação durante a manutenção.

As relações de decisão, aplicação e participação continuam determinando o
grafo. Um vínculo original e a cadeia até a natureza da fonte determinam
a preferência oficial. As FKs impedem apagar um ancestral em uso. Os
gatilhos acompanham alterações dessas referências e dos fatos do grafo.
Apenas o marcador da revisão muda na escrita. O coletor atualiza os mapas
após a publicação. Veja a [auditoria](AUDITORIA_SQL.md).

## Revisão integral na migração 0030

O [catálogo relacional](CATALOGO_RELACIONAL.md) registra a granularidade,
as chaves, as referências e as dependências consideradas para cada tabela
e a identificação das linhas das visões. Das 108 tabelas originais, duas
de tráfego passam a compartilhar uma única relação e uma única PK.
O resultado tem 107 tabelas em cada motor.

- A classificação de triagem determinava o encaminhamento. Agora
  `candidato_id → nivel` fica em TRIAGEM_CANDIDATO e a visão
  TRIAGEM_CANDIDATO_DETALHE calcula o encaminhamento. A evidência original
  continua no documento histórico. Decisões distintas sobre o mesmo par
  não duplicam as linhas das visões de separação.
- Os dois geradores de IDs de tráfego podiam gerar o mesmo identificador
  público. Agora o ID de OBSERVACAO_TRAFEGO é único. Só se renumera uma
  observação legada sem local se o número já estiver ocupado. A migração
  preserva o ID antigo em `id_legado_sem_local` e avança o gerador além
  dos IDs utilizados. Uma linha normal aponta para ponto ou faixa. Uma
  linha do arquivo sem local não pode ter esses vínculos ao mesmo tempo.
- As referências de LIMITE_VELOCIDADE_REVISAO a ponto, faixa, categoria
  e registro são FKs. Um vínculo órfão ou um alvo ambíguo impede a migração
  em vez de produzir uma associação inventada. Corrija os dados de origem
  com evidência antes de repetir a atualização.
- Os vínculos de identificadores externos a pontos, equipamentos e operações
  não se repetem quando uma ou ambas as datas são nulas. Para cada repetição
  exata, preserva-se o menor ID. Datas diferentes continuam distintas. Não
  há FK para os IDs dessas cópias. A conciliação de equipamentos preserva a
  associação do destino quando a mesma vigência já existe.
- O método `db.insert` devolve a chave da relação na ordem declarada, em
  uma tupla para chaves compostas. A aplicação não busca metadados em cada
  gravação.

## Política para alterações

Toda alteração no banco deve revisar a granularidade das linhas, as chaves
candidatas e as dependências funcionais afetadas. Grupos repetidos ocupam
relações próprias. Cada atributo depende da chave inteira e os atributos
transitivos são obtidos por JOIN ou view. Mantenha o LEFT JOIN quando a
evidência complementar for opcional. Verifique as restrições e a migração
nos dois motores.

A resolução de duplicidades usa a view `DECISAO_DUPLICIDADE_VIGENTE` para
obter a última decisão ativa de cada candidato. Um índice atende à busca, e
o detalhe reutiliza a mesma resolução no histórico. Views compartilhadas,
subconsultas, junções e índices devem ser avaliados pelo plano de execução e
por medições, conforme a [política de consultas](../AGENTS.md#consultas-e-desempenho).

A vistoria do Bundita deriva a origem pelo vínculo direto de cada registro.
`VINCULO_REGISTRO_PONTO(registro_id, ponto_id)` identifica a evidência. A fonte é
obtida pelas FKs que ligam registro, artefato e recurso. A migração 0028 altera o
estado de verificação do ponto do MapaRadar com base nessa evidência, sem adicionar
colunas, tabelas ou uma cópia da origem.

## Dependências corrigidas

| Relação | Dependência e problema anterior | Representação atual |
|---|---|---|
| Snapshot | `artefato_id → recurso_id`; repetir o recurso na associação permitia contradições | `SNAPSHOT_RECURSO(snapshot_id, artefato_id)`, chave composta; recurso por JOIN com o artefato |
| Execução | Quando havia artefato, seu recurso era repetido junto ao recurso da tentativa | `EXECUCAO_COLETA` registra a tentativa e o recurso solicitado; `EXECUCAO_ARTEFATO(execucao_id PK/FK, artefato_id FK)` registra o resultado opcional |
| Identificador externo | A representação original e a chave normalizada ficavam na mesma linha | `IDENTIFICADOR_EXTERNO` usa a chave canônica, `IDENTIFICADOR_GRAFIA` guarda a grafia original quando diferente |
| Rede mesh | Origem e chave da revisão eram repetidas no cadastro de radar e no cadastro de fonte | O cadastro referencia o evento vigente, de onde se obtêm origem e chave |
| Documento bruto | `hash_registro → payload_original, uf_publicada_sigla, serie_cadastral` | `PAYLOAD_FONTE` guarda um documento por hash. A UF e a série publicadas são atributos do documento, com identidade e procedência próprias. O registro referencia o documento e guarda a proveniência |
| Arquivo bruto | `hash_sha256 → bytes_arquivo` | `CONTEUDO_ARTEFATO` guarda o tamanho uma vez. O artefato vincula a coleta ao conteúdo e conserva os metadados da resposta |
| Alerta | `execucao_id → recurso_id` quando a execução existe | O alerta sem execução pode referenciar o recurso diretamente. Com execução, a view deriva o recurso |
| Cobertura municipal | `municipio_id → uf_sigla`; a cobertura armazenava os dois | Guarda o município; obtém a UF por JOIN. Cobertura estadual continua guardando sua UF |

`SNAPSHOT_RECURSO_DETALHE`, `EXECUCAO_COLETA_DETALHE` e
`COBERTURA_FONTE_DETALHE` são **views**, sem cópia persistida dos campos derivados.
Usam LEFT JOIN para preservar relações sem complemento. A API mantém seus campos
públicos; clientes SQL internos devem usar as views para os campos derivados.

A restrição de um artefato por recurso em cada snapshot continua valendo. O banco
também recusa associar a uma execução um artefato de outro recurso, mudar o recurso
da execução para contradizer seu artefato e mudar a origem de um artefato. As
restrições existem na DDL e nas migrações, além da validação do coletor.

## Chaves e separação de responsabilidades

- Catálogos: `id` e `codigo` único; nomes e descrições ficam no catálogo.
  Municípios referenciam UF, modelos referenciam fabricante e instalações
  referenciam equipamento e ponto. Os textos dessas entidades não são copiados
  para substituir suas FKs.
- Associações N:N: chaves compostas dos participantes; cada coleção de faixas,
  documentos, municípios, licenças e equipamentos tem sua própria relação.
- Entidades temporais: datas e situação pertencem ao evento, instalação ou
  observação correspondente. A identidade do aparelho não depende da instalação.
- Proveniência: `REGISTRO_FONTE` preserva o original e os vínculos identificam
  as entidades observadas. Uma divergência publicada não é um atributo global
  que possa sobrescrever indiscriminadamente as outras fontes.
- Operações: local publicado da operação e referência a um ponto/trecho são
  informações com papéis próprios. Não se presume que toda operação herde
  automaticamente todos os atributos da instalação cadastrada.
- Brutos JSON e textos originais permanecem na ingestão para auditoria,
  conforme a seção 3.7. Não substituem as tabelas canônicas; listas da resposta
  HTTP são montadas a partir de relações, não gravadas como coleções canônicas.

Uma sequência de números de série repetidos, por si só, não comprova violação da
3FN: é também necessário resolver corretamente a identidade das entidades.
Não se declara `UNIQUE(numero_serie)` global, pois há séries ausentes, genéricas,
reutilizadas por fabricantes diferentes e conflitos entre publicações.

## Limites da avaliação de 3FN

A 1FN orienta a separação de faixas, documentos e outros grupos repetidos.
A 2FN orienta as associações com chave composta, como
`VIA_UF(via_id, uf_sigla)`. A revisão de 3FN removeu, por exemplo, a
dependência entre município e UF na cobertura municipal e entre artefato
e recurso nas associações de snapshot. Essas verificações não certificam
todas as dependências funcionais do sistema.

O catálogo relacional guarda as chaves e vínculos usados na operação.
Documentos brutos, mensagens da rede e evidências de auditoria preservam o
conteúdo recebido como unidades opacas. O texto ou JSON de origem pode
conter atributos que aparecem também no catálogo, por se tratar do documento
original da fonte.

## Identidade na escrita

O importador não restringe mais a busca de equipamento ao ponto atual. Reuso
entre publicações exige natureza oficial, tipo conhecido, série exata (apenas
caixa e espaços externos são desconsiderados), ausência de conflitos de modelo,
fabricante e ano, e evidência adicional:

1. fabricante conhecido coincidente; ou
2. município, rodovia e marco quilométrico coincidentes, explicitamente publicados.

Número de série sozinho, município sozinho e distância não bastam. Mais de um
candidato elegível impede a escolha automática. Cadastros públicos continuam
separados dos oficiais e sujeitos à revisão. Identificadores ambíguos no lote
não autorizam o reuso entre pontos. Fabricante/modelo conflitantes no mesmo
ponto também não são encobertos pela idempotência.

O Inmetro passa a mapear rodovia/km de `LocalVerificacao` quando há uma única
rodovia e um único marco com metros explícitos, como `GO060 KM249+100M` ou
`BR 364 KM 123,830`. Texto incompleto, intervalo ou referência múltipla continua
sem esse mapeamento. Não se cria GPS a partir desse texto.

A busca de modelos com fabricante nulo usa comparação correta com NULL;
reprocessar o mesmo modelo incompleto não cria outra linha a cada importação.
A carga metrológica mantém origem e conteúdo na chave de idempotência, para
não descartar divergências entre publicações do equipamento compartilhado.

## Migração e atualização

O instalador aplica as migrações pela API. A reconciliação dos equipamentos
pode ser executada com backup. Não exige apagar a base ou baixar tudo novamente.
SQLite **3.35+** é necessário; o instalador confere isso antes de alterar a
instalação. As duas DDLs são geradas juntas; a [ferramenta de migração para PostgreSQL](MIGRACAO_POSTGRES.md)
valida a cópia e pode ativar o PostgreSQL para o aplicativo.

A reconciliação exige compatibilidade entre **todos** os membros do grupo.
Casos ambíguos, natureza não oficial, atributos conflitantes, registros
compartilhados que causariam perda de metadados e qualquer decisão humana
anterior são mantidos para revisão. O relatório informa grupos pendentes e
quantos cadastros foram reconciliados; isso não significa erro de instalação.

Para os casos comprovados, move FKs de instalações, verificações, identificadores,
documentos, operações e observações para um equipamento comum. Não elimina
publicações, pontos, instalações ou verificações. `EQUIPAMENTO_ALIAS` preserva
os IDs públicos antigos como rótulos históricos que resolvem para a entidade
atual; eles não representam outros equipamentos ativos.

Em bases anteriores, o marco do Inmetro pode ainda estar somente no bruto. A
reconciliação lê essa evidência sem reescrever o ponto e sem inventar coordenadas.
As duas fontes aparecem no detalhe pelo equipamento compartilhado, inclusive
quando ainda não há uma verificação metrológica carregada.

Operação manual, sempre pela API local (o padrão apenas simula):

```sh
python3 web/api.pse ferramenta reconciliar_equipamentos
python3 web/api.pse ferramenta reconciliar_equipamentos --aplicar
```

Os caminhos vêm de `radar.conf`. A simulação desfaz suas escritas; a aplicação
faz um backup consistente do motor ativo em `dados.dir/backups/identidade/`,
e executa a reconciliação em transação. Integridade e FKs são verificadas.

A migração recusa relações antigas contraditórias em vez de descartar um dos
valores. O backup anterior é preservado. Depois de remover colunas redundantes,
o instalador não reinstala automaticamente código antigo que dependa delas:
se uma checagem posterior falhar, mantém o código compatível e registra o motivo
no relatório para corrigir a checagem e reaplicar. Restauração explícita de um
backup de código incompatível também é recusada sem alterar o banco.

## Validação automatizada

`tests/test_normalizacao_relacional.py` verifica as dependências corrigidas,
restrições na escrita, migração populada com FK ativa, recusa de contradições,
NULL em modelos, releitura, ambiguidades, separação de contribuições públicas,
proveniência, aliases, decisões humanas, backup e simulação. Esses testes entram
na suíte obrigatória do GitHub Actions. Não se usa comparação de nomes de
colunas como prova geral de 3FN; as regras de negócio e dependências acima
fazem parte do contrato revisado.

### Reparo de mapeamentos após a revisão inicial

O instalador também completa campos desconhecidos usando os registros arquivados
de ANTT/Inmetro/PRF, dentro da transação e do backup da reconciliação. Não recria
as tabelas nem altera os originais. A [correspondência cadastral sem série](JUNCAO_METROLOGICA.md#correspondência-cadastral-quando-a-fonte-não-publica-série)
é derivada na leitura, com origem e ambiguidades explícitas; não cria identidade
física nem substitui os relacionamentos normalizados por cópias de atributos.


## Identidade, decisões e cobertura

As migrações 0026 e 0027 substituem as projeções em tabelas da 0024 e da
0025. O modelo canônico usa as seguintes chaves e dependências:

| Relação | Chave e dependência |
|---|---|
| `DECISAO_DUPLICIDADE` | O ID da decisão determina escopo, autorização para forçar, autor, fundamento e datas da decisão. |
| `DECISAO_DUPLICIDADE_PONTO` e `DECISAO_DUPLICIDADE_EQUIPAMENTO` | A chave é `(decisao_id, registro_id, ponto_id)` ou `(decisao_id, registro_id, equipamento_id)`. Uma linha registra uma entidade de um lado da decisão. |
| `DECISAO_DUPLICIDADE_APLICACAO` | `decisao_id` determina o instante e o rótulo do aplicador. A reversão preserva esse fato histórico. |
| `TRIAGEM_CANDIDATO` | `candidato_id` determina o nível. A partir da 0030 a visão deriva o encaminhamento. |
| `AVALIACAO_CANDIDATO` | `(candidato_id, escopo)` determina nível e pontuação. Escopos recomendados derivam dos níveis moderado e forte. |
| `BLOQUEADOR_CANDIDATO` | `(candidato_id, escopo, codigo)` registra um bloqueador. `geral` preserva a avaliação global para decisões legadas. |
| `CANDIDATO_DUPLICIDADE` e `CANDIDATO_DUPLICIDADE_ESTADO` | `candidato_id → estado independente` para a triagem sem decisão, como `pendente`. A view deriva o estado efetivo do tipo da decisão vigente e da existência da aplicação. O banco impede gravar novamente os estados derivados no candidato. |
| `OBSERVACAO_TRAFEGO` | O ID determina a medição. Para observações localizadas há um ponto ou uma faixa. Com faixa, a FK `FAIXA_FISCALIZACAO.ponto_id` determina o ponto na view `OBSERVACAO_TRAFEGO_LOCAL`. |
| `OBSERVACAO_TRAFEGO_SEM_LOCAL` | Até a 0029, arquivo de observações sem local. Na 0030 foi incorporado em OBSERVACAO_TRAFEGO com o ID de origem. |
| `SUBMISSAO_PUBLICA` | O ID determina três contagens independentes em lotes interrompidos. Com um item em área bloqueada, o lote inteiro é cancelado. Itens válidos que não estavam na área podem ficar fora de ambos os contadores `aceitos` e `rejeitados`. A diferença para `total` mede os itens não processados. |

As migrações recuperam o conteúdo antigo da decisão e da avaliação. O JSON
permanece como evidência de auditoria. O vínculo de aplicação e as avaliações
relacionais determinam o comportamento de aplicar e reverter. A migração de
tráfego usa a faixa publicada quando o registro antigo guardava simultaneamente
faixa e ponto.

`IDENTIDADE_PONTO` e `IDENTIDADE_EQUIPAMENTO` calculam componentes conexos das
decisões vigentes aplicadas. A preferência é o menor ID com vínculo original
de fonte oficial, seguido do menor ID do componente. A API reutiliza essas views no mesmo comando que aplica os filtros,
calcula os totais e seleciona as relações da página. Os aliases legados ganham uma resolução pública em
`IDENTIDADE_EQUIPAMENTO_PUBLICA`. `SEPARACAO_PONTO` e
`SEPARACAO_EQUIPAMENTO` leem os pares registrados nas decisões vigentes.

`ULTIMA_CONFIRMACAO_ARTEFATO` deriva o instante da última confirmação de
`EXECUCAO_ARTEFATO` e `EXECUCAO_COLETA`. O recorte de evidências consulta
somente os artefatos que aparecem na resposta.

`COBERTURA_PONTO_ATUAL` deriva a cobertura em tempo de leitura.
`COBERTURA_PONTO_PUBLICADA` é a view materializada nativa do PostgreSQL,
com uma linha por ponto da cobertura publicada, inclusive os membros que
contribuíram dados para o canônico. O coletor atualiza a view na mesma conexão
depois de confirmar o snapshot. A leitura usa a view comum quando o snapshot
da materialização está desatualizado ou há alterações ou transições de vigência
registradas desde sua atualização. No SQLite a leitura usa SQL ao vivo.

## Revisão das chaves e do contrato de leitura na migração 0029

A comparação dos catálogos instalados encontrou as mesmas 108 chaves
primárias, incluindo a ordem das colunas, nos dois motores. A migração
0029 faz a PK textual `TRASEIRO_INSTANCIA.uuid` rejeitar nulos também no
SQLite. `api_url` continua chave candidata. Uma base inconsistente exige
correção do UUID de origem. A migração interrompe a transação e preserva os
dados se encontrar um UUID nulo. No PostgreSQL, a trava concorrente usa o
hash do registro nativo `(origem, tipo, chave)`. A verificação de unicidade
continua comparando os valores originais.

- **1FN**. Documentos, verificações e faixas retornam uma linha por fato.
  As listas da API são projeções do programa. A mudança não acrescenta
  coleções persistidas ao modelo canônico.
- **2FN**. Das 25 PKs compostas, 17 contêm todos os atributos da relação.
  Nas demais, a ordem do vértice só identifica uma posição dentro do trecho.
  O fim da recorrência depende da recorrência, dia e início. Nas quatro
  relações de vínculo, a confiança e a decisão qualificam o par de registro
  e entidade. A chave de coleta depende da fonte para identificar um ponto.
  A avaliação depende do candidato e do escopo para determinar nível e nota.
- **3FN**. O recurso de um snapshot vem do artefato. A UF municipal vem do
  cadastro do município. A UF declarada sem município é evidência da fonte.
  O ponto de uma faixa vem da própria faixa. A identidade efetiva e o estado
  de avaliação decorrem das relações e decisões registradas. O novo SQL não
  grava resultados derivados nessas tabelas.

O catálogo verifica estrutura e chaves declaradas. Uma dependência de negócio
não declarada exige análise semântica. A revisão não certifica automaticamente
todas as dependências possíveis. Documentos de origem preservados para
auditoria e a leitura de marcos legados do Inmetro continuam separados dos
formatos de resposta.

As relações independentes de uma consulta compartilham CTEs e retornam
blocos identificados por seção via `UNION ALL`. Assim, duas faixas e três
documentos não viram seis combinações. O PostgreSQL transporta colunas em
registros binários nativos. O SQLite conserva os números em colunas e completa
as seções mais curtas com nulos. Em ambos, somente o programa serializa a
resposta. O painel estadual usa o último ID exibido como chave de continuidade.
Nas consultas com cursor de posição, o SQL aplica `LIMIT` e `OFFSET`.
