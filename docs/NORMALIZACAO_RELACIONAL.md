# Normalização relacional e identidade dos equipamentos

A exigência é 1FN, 2FN e 3FN, conforme a seção 3 da especificação. Separar
arquivos ou criar FKs não demonstra, por si só, essas formas normais. Esta
revisão corrige dependências redundantes identificadas no núcleo da coleta e
corrige, separadamente, a resolução de identidade na escrita.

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


## Projeções de leitura

`CONFIRMACAO_ARTEFATO_ATUAL` tem granularidade de um artefato e guarda
somente a chave da execução que o confirmou por último. O horário e o
resultado continuam na execução. O histórico completo continua em
`EXECUCAO_COLETA` e `EXECUCAO_ARTEFATO`.

`COBERTURA_RESUMO` guarda um agregado derivado do snapshot vigente.
`COBERTURA_PONTO_RESUMO` tem uma linha por ponto canônico elegível e
permite selecionar a UF pela chave de consulta `(uf, ponto_id)`. São
projeções descartáveis, atualizadas na publicação e invalidadas pelas
alterações do cadastro. A UF, o município e a esfera canônicos continuam
sendo obtidos das relações de origem. Com o resumo ausente ou vencido,
as contagens e os detalhes são calculados ao vivo em SQL.

A migração 0025 usa as seguintes dependências nas projeções de consulta:

| Relação | Granularidade e dependência |
|---|---|
| `CANONICO_ENTIDADE` | `(tipo, entidade_id)` determina o ID canônico. O ID de destino pode ter vários membros. |
| `CANONICO_ALIAS_EQUIPAMENTO` | `alias_id` determina o ID canônico. Um ID legado pode resolver o equipamento sem ser membro de um grupo de decisões. |
| `SEPARACAO_CANONICA` | Uma linha por par ordenado de entidades canônicas e tipo. A chave é `(tipo, canonico_a, canonico_b)`. |
| `UF_CADASTRAL_PUBLICADA` | `ponto_id` determina a UF publicada do ponto que não tem município resolvido. |
| `PROJECAO_CONSULTA_INVALIDA` | Uma linha por projeção e transação de origem que a invalidou. A projeção volta a ser válida quando a reconstrução remove essas linhas. |

Cada célula guarda um valor escalar. Os campos que não pertencem à chave
dependem da chave inteira. Fonte, município, decisões vigentes e evidências
continuam nas relações de origem. A reconstrução lê o grafo inteiro para
preservar reversões transitivas e separações. A consulta pública usa um
snapshot transacional para que validade e linhas materializadas sejam lidas
na mesma versão da base. Se uma escrita invalidar a projeção, consultas novas
calculam o resultado ao vivo até a próxima reconstrução.
