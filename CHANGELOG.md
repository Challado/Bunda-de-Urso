# Histórico de alterações

## Desempate o MapaRadar a até 30 m mesmo com outros oficiais por perto

- Decisão do responsável em 25/12/2026. A regra anterior exigia um único
  oficial em 150 m. Na base de produção isso deixava de fora 2.681
  marcadores a até 30 m de um oficial, quase sempre porque o mesmo local
  aparece em mais de um cadastro: vários registros do mesmo órgão, como na
  CET de São Paulo, ou dois órgãos listando o mesmo radar, como ANTT e PRF.
- Nova regra: marcador que só tem o MapaRadar como fonte, a até 30 m de um
  oficial com posição publicada pelo órgão, mesmo município e tipo em
  comum. Cada oficial esconde um marcador só, o mais próximo, e oficial
  que já teve uma correspondência decidida não esconde outro. Contribuição
  de outra origem a até 30 m do oficial impede. Os critérios de 150 m
  saíram.
- O limite de um marcador por oficial não fazia parte do pedido. Foi
  incluído porque, sem ele, dois marcadores junto de um único cadastro
  oficial sumiriam os dois. Na cópia da base real ele deixa 133 marcadores
  como sugestão.
- A avaliação passa a cobrir os municípios inteiros dos pontos recebidos.
  O resultado é o mesmo por UF, por município ou na base inteira.
- Ensaio na cópia do backup real de 25/12/2026, PostgreSQL 16: 2.153
  marcadores resolvidos; a contagem pública vai de 67.345 para 65.192. A
  simulação leva 5 s e a aplicação, com backup, 64 s. Repetir não resolve
  mais nada. Na base de laboratório em SQLite: 580 resolvidos, simulação em
  3,5 s e aplicação em 6,6 s.
- A busca das contribuições vizinhas tem a etapa espacial numa CTE própria.
  Junta com os pontos, o PostgreSQL comparava cada marcador com todas as
  contribuições do país e o lote de São Paulo levava 19 s; separada, leva 5 s.
- O resumo da ferramenta deixa de informar `isolamento_metros`. Os motivos
  `mais_de_um_oficial`, `oficial_alem_do_raio` e `sem_oficial_no_isolamento`
  deram lugar a `sem_oficial_no_raio`, `oficial_com_outro_marcador` e
  `oficial_com_decisao_anterior`.
- `tests/test_desempate_maparadar.py` foi atualizado junto: os testes que
  conferiam o impedimento por outro oficial ou por outra contribuição em
  150 m passaram a conferir a regra nova.

## Tire do reparo a junção que travava o PostgreSQL na base de produção

- Ensaio com o backup real de 25/12/2026 (94.637 pontos, 400.459
  registros, 24.695 decisões), restaurado em PostgreSQL 16. A contagem
  pública da cópia bate com a produção: 67.345.
- A leitura do reparo dos mapeamentos excluía os pontos com histórico por
  um `NOT EXISTS` dentro da junção. Conforme as estatísticas do momento, o
  PostgreSQL estimava uma linha só e escolhia um laço aninhado sem índice
  contra os 263.405 registros. Na cópia real o comando ficou mais de nove
  minutos em 100% de um núcleo e foi interrompido. Com estatísticas
  ligeiramente diferentes, minutos antes, o mesmo comando levou 27 s.
- Os pontos com histórico passam a sair numa seção própria da mesma
  leitura e o descarte é feito no programa. O plano fica com junções por
  hash e não depende mais dessa estimativa.
- Na cópia real, `reconciliar_equipamentos` em simulação leva de 32 a 34 s
  e devolve os mesmos números da produção. A consulta antiga da
  reconciliação, corrigida na entrada anterior, foi deixada rodando na
  mesma base para comparação e passou de 16 minutos sem terminar.

## Corrija o tipo do equipamento mesmo em ponto com registro de auditoria

- O reparo dos mapeamentos pulava o equipamento sempre que o ponto tinha
  algum registro de auditoria. Quase todo ponto tem o "criado pela
  coleta", então a reclassificação do "Estático" do Inmetro não acontecia:
  na base de laboratório só 105 dos 940 equipamentos mudavam, e em
  produção a contagem não se moveu.
- O tipo do equipamento passa a ser completado sem olhar o histórico do
  ponto. A gravação continua só preenchendo tipo ausente ou desconhecido,
  e nunca troca um tipo já definido. Os campos do ponto (via, km, pista e
  situação) seguem protegidos pelo histórico, como antes.
- No PostgreSQL 16 de laboratório, o comando inteiro levou 32 s: os 940
  "Estático" viraram portátil, outros 853 equipamentos sem tipo receberam o
  tipo declarado pela própria fonte, e a contagem caiu de 41.238 para
  40.316.
- O teste do "Estático" criava um ponto sem histórico, caso que quase não
  existe em produção, e por isso passava. Agora o ponto do teste tem o
  registro "criado pela coleta".

## Acelere a reconciliação de equipamentos e refaça a contagem publicada

- **Lentidão.** A leitura que marca os equipamentos com decisão de
  duplicidade percorria todas as decisões para cada equipamento candidato.
  Na base de laboratório eram 19.931 candidatos contra 9.033 decisões, 180
  milhões de sondagens num só comando, com o PostgreSQL em 100% de um
  núcleo por minutos. Os registros decididos passam a ser lidos uma vez e
  cruzados por junção. A etapa caiu de mais de quatro minutos para 2 s no
  PostgreSQL 16 e para 1 s no SQLite, com os mesmos grupos, os mesmos 43
  equipamentos reconciliados e os mesmos pendentes. Na ingestão, que usa a
  mesma leitura para um candidato por vez, o tempo não piorou.
- No PostgreSQL, `reconciliar_equipamentos --aplicar` corrigia os tipos dos
  equipamentos e a contagem publicada continuava com o número anterior até
  a próxima publicação de algum coletor. O tipo decide se um ponto só de
  portáteis entra na contagem, então a aplicação passa a refazer a
  cobertura publicada ao confirmar. A simulação continua sem publicar.
- Em laboratório, com PostgreSQL 16, a contagem ficou em 56.914 depois de
  aplicar e só caiu para 56.827 com a atualização manual; com a correção, o
  número muda ao fim do comando.
- A entrada anterior dizia que a instalação reclassifica o "Estático" do
  Inmetro. Isso vale no SQLite. No PostgreSQL o instalador não executa a
  reconciliação e o operador roda o comando; o texto foi corrigido.

## Desempate do MapaRadar, "Estático" como portátil e páginas maiores no mapa

Três decisões do responsável de 24/12/2026.

- **Desempate do MapaRadar.** A sugestão entre um ponto só do MapaRadar e
  um ponto oficial passa a ser resolvida sozinha, a favor do oficial, quando
  o par está a até 30 m, isolado em 150 m dos dois lados, com posição
  publicada pelo órgão, mesmo município e mesmo tipo. O ponto do MapaRadar é
  desabilitado, não removido, e "Verificar" o devolve ao mapa. A regra roda
  ao fim de cada leitura do MapaRadar e pela ferramenta
  `desempatar_maparadar`, que simula por padrão. Veja
  [CRUZAMENTOS.md](docs/CRUZAMENTOS.md).
- **Ensaio.** Com os 16.963 marcadores do retrato de 18/12/2026 numa cópia
  da base de laboratório, a regra resolveu 1.288 pares no SQLite e 1.287 no
  PostgreSQL; a diferença vem de uma unificação que só existe numa das
  bases. Um cálculo independente, fora do SQL, deu os mesmos pares.
- **Teste alterado.** `test_maparadar_publica_sem_vistoria_e_sem_sobrescrever_oficial`
  punha o marcador sobre o ponto oficial e esperava os dois visíveis. Esse
  é agora o caso que a regra resolve. O marcador do teste foi para 60 m e
  78 m do oficial, onde a sugestão continua pendente, e o que o teste
  conferia segue conferido.
- **"Estático" do Inmetro.** O leitor passa a classificá-lo como portátil,
  e não mais como desconhecido: continua na base e no detalhe, fora da
  contagem de pontos. A reconciliação dos equipamentos reclassifica os
  gravados como desconhecido; no PostgreSQL ela é um comando do operador,
  não uma etapa da instalação. O teste que afirmava
  "desconhecido" para esse tipo foi atualizado.
- **Página do mapa.** A consulta da home pede páginas do tamanho publicado
  em `limite_consulta`, em vez do padrão de 100, para reduzir as idas ao
  servidor. Sem esse valor, nada muda. O teste que exige a consulta sem
  `limite` continua valendo para esse caso.

## Informe a revisão instalada e alivie a partida de cada consulta

- `/health/live` passa a informar `versao_api` e `revisao`, o commit que o
  instalador grava no arquivo `VERSAO`. Fora de uma instalação o campo vem
  nulo. Antes não havia como saber pela API qual código estava no servidor.
- O painel de status é importado só nas rotas de status. As demais deixam
  de carregar a agenda e os clientes HTTP dos coletores a cada processo CGI.
  Em laboratório, a importação da API caiu de 85 para cerca de 57 ms e as
  rotas sem banco de cerca de 100 para 80 ms.
- Um teste novo confere em subprocesso que a API não importa os coletores
  nem o painel fora dessas rotas.

## Registre a falha de descoberta e leia as novas publicações do RS e de Joinville

- Quando `resolver_url` falha, o tick grava a tentativa com estado `erro`,
  código, detalhe e HTTP. A fonte entra na espera progressiva e o painel
  mostra o erro. Antes, a página da fonte era consultada a cada minuto e o
  painel exibia a última leitura boa. Dos 57 leitores ativos, 51 descobrem
  a origem dessa forma.
- Joinville publicou em 12/2026 o cadastro bienal sem o "dos" no nome do
  arquivo. O filtro aceita as duas grafias e continua ignorando o cadastro
  dos radares semafóricos.
- O CPRv BM trocou as planilhas do Google por tabelas na própria página. O
  leitor do DAER-RS lê os dois formatos, preserva unidade e período e informa
  a causa quando a descoberta falha. A página de 24/12/2026 entrou como fixture.
- O resumo de `/api/v1/status/leituras` conta leitores desativados em
  `desativado` e os sem agenda automática em `fora_da_agenda`. Todos seguem
  na lista com o último estado. `atencao` passa a incluir leitura atrasada.
- Testes novos cobrem a tentativa gravada, a espera, a retomada após sucesso,
  os dois nomes de Joinville, a contagem por batalhão e o resumo do painel.
  `test_resolver_planilhas_tolerante_a_falha` e os demais testes do DAER-RS
  seguem iguais.

## Retire a revisão de identidade e reduza o custo das consultas

- A 0032 remove os 23 gatilhos que serializavam alterações em linhas
  independentes, a função de invalidação e quatro visões materializadas do
  PostgreSQL. A identidade vem das decisões vigentes. Só a cobertura do
  painel continua materializada. No SQLite a migração apenas registra a versão.
- Substitua os testes da revisão removida por verificações de concorrência,
  catálogo, aplicação, reversão, rollback e falha na renovação da cobertura.
  O teste do catálogo exige exatamente a materialização que permaneceu.
- No SQLite, expanda os membros a partir de uma única página, filtre a
  modalidade no grupo e consulte o local do instrumento pelos índices.
  No PostgreSQL, use os IDs da página curta para consultar as relações
  da busca cadastral. Preserve a exportação sem teto.
- Confira no CI o custo de expansão das CTEs, a ordem dos registros nos
  dois motores e o limite de uma instrução por leitura. Veja o
  [ensaio por motor](docs/AUDITORIA_SQL.md).

## Materialize as identidades sem atrasar decisões

- Instale a migração 0031 nos dois motores. O PostgreSQL passa a consultar
  os mapas publicados de pontos e equipamentos por índice. A consulta ao
  vivo continua disponível para revisões divergentes e para o SQLite.
- Atualize a revisão de identidade na mesma transação das decisões e dos
  vínculos. A cobertura compara revisões inclusive para datas retroativas.
  O coletor renova as projeções em conjunto após o commit do snapshot.
- Confira reversão, reaplicação, rollback, troca da preferência oficial,
  falha de atualização e decisão concorrente com PostgreSQL real. O teste
  do catálogo passa a verificar as quatro novas visões exclusivas desse
  motor e mantém a comparação de todas as relações comuns.

## Recorte as identidades nas consultas públicas

- Resolva apenas os componentes dos candidatos da busca, do raio, do
  detalhe, do histórico e da assistência. Preserve a preferência oficial
  e os membros de cadeias de decisões.
- Use os índices existentes de série e verificação, evite reler a página
  inteira por ponto e compartilhe a identidade do painel entre resumo e UF.
- Confira os índices no plano da instrução executada pela metrologia.
  A busca por série passou para a CTE dos pares, então o trecho isolado
  usado pelo teste anterior deixou de ser uma consulta completa.
- O resumo do PostgreSQL agora seleciona as colunas comuns à publicação e
  à cobertura ao vivo. Atualize o teste que exigia `SELECT *` para conferir
  a projeção, a seleção de canônicos e as duas condições de vigência.
- Amplie a prova de um comando nos dois motores e registre as
  [medições e limitações](docs/AUDITORIA_SQL.md#leituras-públicas-pequenas).
  A atualização dispensa migrações.

## Elimine releituras e fiscalize as consultas no CI

- Una dados, evidências, totais e paginação em uma instrução por leitura de
  cruzamento, submissão, deduplicação, assistência, intercâmbio e manutenção.
  A fila de duplicidades aceita `limite=0` e mantém o total em páginas vazias.
- Reaproveite referências e modelos na coleta. Registre o histórico do lote
  em ordem, sem consultar a alteração anterior de cada ponto separadamente.
- Na análise interna de correspondências, compare registros vinculados aos
  membros e instrumentos do ponto. Uma sugestão de proximidade não vale como
  prova de outra. A apresentação do detalhe público continua independente.
- Agregue as origens por ponto antes de contar cobertura e atualize as
  estatísticas das tabelas copiadas antes da primeira materialização no
  PostgreSQL. Instalações existentes não exigem nova migração.
- Verifique consultas em laços, paginação em Python e serialização em SQL.
  Exercite 28 cenários com dois volumes nos drivers SQLite e PostgreSQL e
  preserve a revisão sem escopo. Veja a [auditoria](docs/AUDITORIA_SQL.md).

## Aceite Bearer de leitura na API

- Configure cada integração em `dados/chaves/<nome>.conf`. O instalador cria
  a pasta privada. O [modelo](deploy/chave-leitura.conf.exemplo) exemplifica
  restrições por período, origem, método, rota, formato, filtros, paginação,
  tempo de consulta, frequência e orçamento. Cada chave tem contadores próprios.

- Configure `bearer_leitura` diretamente na seção `[api]` da instalação.
  A chave opcional dispensa cotas e bloqueios de consulta da aplicação.
  Os cursores da integração continuam válidos quando o IP ou o agente muda.
- Mantenha as chaves com cota e as permissões de gestão, escrita e rede
  independentes. Oculte o segredo no painel e na consulta local de configuração.

## Normalize a triagem e unifique os IDs de tráfego

- Revise as 108 tabelas e documente chaves e relacionamentos no
  [catálogo](docs/CATALOGO_RELACIONAL.md), incluindo as visões da API. Exiba a chave lógica de cada visão
  nos comentários do PostgreSQL para consulta pelo DBeaver.
- Aplique a migração 0030 em SQLite e PostgreSQL. Unifique as medições com
  e sem local, preserve o ID legado e derive o encaminhamento pelo nível.
  Para leitura SQL direta, use OBSERVACAO_TRAFEGO_LOCAL e
  TRIAGEM_CANDIDATO_DETALHE. A API conserva o prefixo OT.
- Atualize o teste da DDL inicial de 91 para 90 tabelas pela incorporação do
  arquivo sem local. Confira também todos os nomes do gerador, a ausência da
  tabela antiga e a coluna que conserva a referência legada. Com todas as
  migrações aplicadas são 107 tabelas.
- Garanta referências dos limites em revisão, unicidade dos pares de
  separação e dos vínculos de identificadores mesmo sem datas. Devolva a
  PK real ao inserir, inclusive nas associações com chave composta.

## Consulte uma vez e ofereça todos os formatos em cada rota

- Reúna em uma instrução SQL os dados de cada consulta pública, os totais,
  os vínculos e os metadados. Aplique filtros e paginação no banco.
  Evite consultas por membro, por equipamento e por lote de 500 IDs.
  Reutilize as leituras de identidade, metrologia, gestão, rede e coleta.
- Filtre pela UF do município antes de carregar o detalhe dos pontos.
  Consulte a UF da publicação de origem só para pontos sem município.
  Junte os IDs da página aos pontos antes das relações opcionais.
- Preserve a precisão das coordenadas. Use colunas numéricas no SQLite e
  registros binários nativos no PostgreSQL. A aplicação gera todos os formatos.
- Ofereça JSON, NDJSON, XML, TXT, EDIFACT (também EDI) e DIF inclusive em
  rotas administrativas, recibos e erros. Use a projeção das 32 colunas na
  busca cadastral para não perder localização. Corrija chaves XML inválidas
  e a contagem anunciada no EDIFACT. Objetos sem tabela própria passam a
  oferecer caminho, tipo e valor em TXT, DIF e EDIFACT.
- Aplique a migração 0029. Recuse UUID nulo no SQLite e elimine a montagem
  de JSON nos gatilhos de concorrência do PostgreSQL.
- Atualize os testes da interface e do painel que recusavam XML pelo antigo
  contrato. Exija XML válido e preserve a recusa de valores desconhecidos.
  A conservação agora simula duas âncoras de quilometragem para exercitar
  a interpolação SQL. O teste de identidade observa a criação única das CTEs
  que substituíram o resolvedor Python no detalhe e no histórico.
- Reduza a expansão das junções de identidade no plano de cobertura.
  Separe no teste de cadastro a atualização automática do clique manual.
  A conclusão automática removia o botão entre a verificação e o clique.
  O teste com a fila pendente agora exige o clique e confere a resposta HTTP.

## Aviso sobre abusos na API pública

- Explique no guia, na política de uso, na ajuda da API e na documentação
  por que os limites mudaram, como os abusos serão denunciados aos provedores
  e quando as integrações passarão a exigir uma instância própria.

## Orçamento de consultas públicas

- Encerre a distribuição integral da base com HTTP 410 e retire a tarefa e o
  arquivo na instalação, com o backup habitual. O guia orienta solicitar chave.
- Aplique orçamentos simultâneos, penalidades e bloqueios temporários em disco.
  Proteja a sessão pública e a paginação por HMAC. Preserve o limite zero.
- Adapte os testes do guia, da API, da paginação e do cron porque os cursores
  numéricos, as cotas antigas e a quarta tarefa deixaram de fazer parte do contrato.
- Isole os contadores de cada banco de teste de governança para que envios
  de um cenário não consumam o orçamento de outro. Compare GET e POST no
  mesmo instante para a idade do snapshot não mudar entre as chamadas.

## Fontes auxiliares nacionais

- Ative a leitura semanal do OpenStreetMap para o Brasil e a comparação
  secundária com o Recurso de Multa. Preserve a importação regional do OSM.
- Guarde evidências e posições não confirmadas. Priorize o cadastro oficial
  comprovado, respeite a moderação e gere relatórios locais sem publicar
  duplicatas nem alterar a fila do Bundita.
- Exiba os dois leitores em Fontes auxiliares. O teste de navegador agora
  confere as três seções e continua verificando as 27 UFs do MapaRadar.
- Use o espelho do Google para baixar a imagem oficial do PostgreSQL 17
  no CI. O Docker Hub bloqueou os executores antes do teste de migração.

## Leituras federais da ANTT e do DNIT

- Leia as placas de velocidade da ANTT em CSV, JSON ou KMZ. Valide os
  campos e grave as evidências em lotes sem cadastrar radares.
- Busque a planilha do PNCV no catálogo oficial e use DNIT Multas em
  contingência quando houver cobertura confirmada. Mantenha a causa da
  falha e o último sucesso da planilha. Mostre a contingência em Pendentes.
- Atualize o teste de descoberta do DNIT para exigir a edição publicada
  no catálogo HTML e rejeitar links de outros domínios. A URL fixa de
  julho de 2026 também retornou 503 e poderia reintroduzir dados antigos.

## Uso da API pública

- Permita consultas pontuais e integrações particulares de baixo volume diário.
- Inclua no rodapé o guia de desenvolvedores com exemplo, limites da instância
  e orientações de atribuição.

## Links de mapas

- Acrescente Google Satélite, Waze, Apple Mapas e Mapillary aos destinos
  compartilhados da consulta e dos detalhes. Os testes conferem a nova ordem,
  as coordenadas enviadas e o encaixe dos nove links no popup.

## MapaRadar e fila de vistoria

- Libere automaticamente os pontos do MapaRadar como colaborativos de fonte
  externa. A migração 0028 aplica a regra aos pontos ativos que aguardavam
  verificação. A origem, as remoções e os bloqueios de moderação são preservados.
- Restrinja Pendentes e o cruzamento em lote do painel aos envios do formulário
  do Bundita de Urso. O MapaRadar conserva as sugestões do cruzamento automático
  no detalhe. Os testes agora verificam a liberação e a separação das origens.

## Validação dos navegadores e layouts

- Prepare o banco dos testes de navegador pelo inicializador do instalador e
  confira na API se o ponto da ANTT tem procedência oficial. Os testes mantêm
  a verificação da cor do marcador. O cenário de metrologia carrega os dois
  pontos legados antes da inicialização para testar a reconciliação do instalador.
- Nos testes da árvore de leitores, acione o título para recolher o Ceará.
  O toque no centro do cabeçalho atingia o botão de filtrar pendentes em
  algumas larguras. Verifique o fechamento do grupo e que o filtro segue desmarcado.
- Confira a suíte Python e os testes de navegador. Aprove o mesmo SHA nos três
  workflows em uma branch de validação antes de publicar na `main`, e confira
  novamente as execuções após o push.

## Consultas em SQL e normalização da deduplicação

- Resolva a identidade canônica com CTEs recursivas por tipo, com sementes
  limitadas ao recorte da API. Remova as tabelas auxiliares de identidade,
  território, cobertura e confirmação das migrações 0024 e 0025.
- Use view nativa para a cobertura publicada no PostgreSQL. O coletor
  atualiza a view após o commit do snapshot. O SQLite calcula a cobertura
  por SQL na leitura, assim como o PostgreSQL quando a publicação está desatualizada.
- Normalize escopo, autorização para forçar, entidades e aplicação da decisão,
  além das avaliações e bloqueadores por escopo. Derive o estado efetivo do
  candidato pela decisão vigente.
- Observações de tráfego com faixa derivam o ponto dessa faixa. Preserve o
  histórico que chegou sem ponto e sem faixa.

## Detalhes de pontos e equipamentos

- Busque instalações, faixas, documentos, identificadores e verificações metrológicas em lote. O detalhe do ponto reutiliza os mesmos instrumentos para o cadastro agrupado e para os candidatos reconhecidos no local.
- Busque em lote as evidências usadas para cruzar instrumentos, incluindo números do Inmetro, sentidos, modelos e decisões de separação.

## Identidade canônica e busca cadastral

- Materialize os grupos de pontos e equipamentos e as separações aprovadas. A migração 0025 preenche as projeções e as consultas leem apenas os membros pertinentes ao resultado. Decisões, coletas e alterações de origem invalidam a projeção na mesma transação.
- Indexe a UF que a fonte publicou para pontos sem município. A busca mantém a precedência do município, do documento e da abrangência da fonte.
- Aplique os parâmetros de sessão no início da conexão PostgreSQL e reúna as verificações do catálogo em uma consulta por conexão pública de leitura.

## Desempenho de fontes e cobertura

- Mostre uma entrada por recurso, com o artefato mais recente e a última confirmação. Vincule as recoletas sem alteração à publicação que confirmaram.
- Agregue fontes, municípios, órgãos e esferas no banco. Atualize o resumo na publicação do snapshot e invalide-o em mudanças do cadastro.
- Pagine a busca cadastral e os pontos do painel em SQL, inclusive quando há aliases.
- Documente a estimativa manual de coordenadas do PSIE pelo CNEFE.

## Origem dos marcadores e tempo de consulta

- Reserve o rótulo Bundita de Urso aos envios da interface. Mostre as fontes externas, como MapaRadar, com identidade própria no mapa e no detalhe.
- Consulte decisões vigentes de duplicidade numa view indexada pela relação de origem e reutilize a resolução de identidade no histórico do detalhe. Consulte apenas vias calibradas ao procurar posições inferidas.
- Registre a revisão de 1FN, 2FN e 3FN como política para alterações no banco.

## Pendências da auditoria de 10/12/2026

- Habilite o MapaRadar no padrão da instalação, preserve a opção de desligar e aceite leituras parciais com até 5% de rejeitados.
- Remova campos pessoais dos documentos do espelho SQLite e PostgreSQL e evite gravá-los no bruto dos novos envios públicos.
- Valide os limites regulamentados de todas as fontes, archive valores legados inválidos na migração 0022 e preserve a evidência bruta.
- Corrija fontes municipais atribuídas a UFs incorretas e alinhe os inventários estaduais.

## Correções da auditoria de 10/12/2026

- Integre o MapaRadar como fonte colaborativa opcional, com arquivo bruto, identidade por fonte e sugestões de cruzamento. Preserve o rodízio de 53 minutos.
- Separe as velocidades nominais do Inmetro dos limites de via e corrija os valores auditados de PBH, ANTT e Araguaína.
- Corrija a busca por raio, torne atômica a aprovação no Traseiro e informe a idade e as limitações do cache da API.
- Inicialize os domínios também no PostgreSQL e repare coordenadas inválidas durante a atualização.
- Anonimize os backups do espelho nos dois motores.
- Atualize a documentação, os catálogos estaduais e a atribuição do OpenStreetMap em Teresina.

## Identidade das recoletas e histórico do ponto

- A chave de recoleta tem unicidade por fonte no banco. Mudanças de certificado no Inmetro e de velocidade ou concessionária na ANTT atualizam o ponto reconhecido.
- O instalador consolida repetições históricas com provas exatas e mantém os IDs antigos como aliases consultáveis. Os equipamentos são consolidados quando a identificação e os atributos coincidem.
- Cada mudança aceita registra data, fonte, valores anteriores e novos e a referência ao registro original. O detalhe do radar mostra o histórico reunido dos aliases.
- Trechos elegíveis repetidos passam a compartilhar o cadastro e a preservar os vínculos com todas as publicações.

## Posições estimadas em Teresina

- A coleta cruza a latitude da STRANS com endereço e sentido na malha do OpenStreetMap. Correspondências únicas recebem uma posição estimada quando o cadastro ainda está sem coordenadas.

## Controle de equipamentos da STRANS Teresina

- A coleta semanal passou do KML para o PDF oficial da STRANS. Os códigos em comum reaproveitam os pontos e coordenadas cadastrados. O PDF traz apenas latitude, então os equipamentos novos ficam sem marcador até terem localização completa.

## Métodos GET e POST na API

- Todas as consultas aceitam os dois métodos. Operações de escrita podem usar GET ou POST como transporte com o cabeçalho `X-Radar-Metodo` e o corpo JSON da operação.

## Filtros das leituras no painel de status

- Os contadores de leitores OK, com erro, pendentes e desativados filtram as caixas de cada grupo. A busca por UF, município, fonte ou situação combina com o contador selecionado. Limpar os filtros restaura a visualização anterior.

## Mapa oficial da STRANS Teresina

- O leitor de Teresina descobre o KML na página vigente da STRANS e importa códigos, endereços, sentidos e coordenadas publicados. A troca preserva o histórico do leitor anterior.

## Consultas com limite zero

- `limite=0` remove o teto de registros onde esse parâmetro existe, mantendo filtros e posição de início. A busca segue a política de acesso e o intercâmbio segue o orçamento de bytes de cada rodada.

## Leituras públicas e fontes oficiais

- A página de status usa um resumo público das fontes oficiais. A equipe pode abrir o diagnóstico detalhado com a credencial do painel de gestão.
- Cada coletor pode ajustar timeout, tentativas, tamanho da resposta, User-Agent e validação do certificado HTTPS por fonte ou URL. Por padrão, a validação do certificado começa desligada.
- O Detran-DF usa a lista oficial de equipamentos e mantém o histórico do leitor. A camada ArcGIS histórica fica disponível para coleta manual.
- Foram integradas publicações oficiais da CET-Rio, Mogi das Cruzes, EPTC de Porto Alegre e ARTESP. O cruzamento de trechos usa a UF e pode recorrer às malhas da IDE-Sisema, do IBGE e do SNV/DNIT, com indicação de geometria inferida.

## Política da instância pública

- Publica a política de uso.
- Limita a paginação pública, exige chave para consultas profundas e aplica bloqueios e liberações por IP, faixa ou User-Agent.
- Protege os diagnósticos dos leitores, os relatórios de atualização, a rede e o acompanhamento de envios com credenciais ou a liberação prevista para a rota.

## Consultas em lote de radares e leitores

- Buscas carregam faixas, limites, instrumentos, documentos e operações só para os pontos da página. Totais e filtros consideram todos os resultados, inclusive os registros vinculados a aliases.
- A agenda lê o histórico dos recursos cadastrados em lote. O painel e o cron compartilham a visão da última execução por recurso.
- Novos índices atendem as buscas por posição, as junções dos pontos e a leitura das execuções recentes em PostgreSQL e SQLite.

## Configuração por motor de banco

- `[dados]` define o diretório operacional e o motor ativo. `[postgres]` define a conexão com o servidor e `[sqlite]` define o arquivo local.
- O instalador converte configurações antigas e informa o motor ativo no relatório. Em PostgreSQL, a instalação valida o esquema PostgreSQL e omite o campo de arquivo SQLite de origem.

## Descoberta das edições da ANTT

- O coletor acompanha as atividades do conjunto de radares e segue o link da revisão mais recente. O catálogo CKAN também pode indicar a edição atual.
- JSON e CSV da mesma edição podem ser usados na coleta. Uma falha na descoberta ou no arquivo fica no histórico de leituras e preserva os dados já publicados.

## Backup SQL do PostgreSQL

- O backup PostgreSQL agora gera SQL compactado com a estrutura e os dados do esquema ativo. A restauração recria as tabelas em uma transação.

## Ativação do PostgreSQL e normalização do esquema

- A ferramenta local `api.pse ferramenta migrar_postgres` pede dados de conexão e senha oculta. Transfere a base e o histórico para um esquema novo e valida a importação em transação.
- O migrador preserva os IDs, as referências e a precisão decimal do SQLite. Recusa sobrescrita e permite simular a transferência com rollback.
- Com `--ativar`, a API, os coletores, os crons e a manutenção passam a usar o PostgreSQL.
- As migrações separam grafias originais, documentos brutos e tamanho dos artefatos. Origem da revisão mesh e recurso da execução de um alerta são obtidos pelos vínculos relacionais.

## Inmetro: seleção de UFs na coleta automática — 04/11/2026

- Corrige o bloqueio de `TODAS` pela validação de arquivos locais na API/cron. O seletor nacional e seus aliases são reconhecidos pelo conector; siglas de UF são resolvidas para as URLs oficiais.
- Arquivos de importação continuam restritos a `[dados] dir`, incluindo a resolução de links simbólicos. Outros conectores não recebem exceções para os seletores do Inmetro.
- Testes do fluxo completo de sincronização local reproduzem o erro anterior, verificam a coleta por UF/nacional e preservam o bloqueio de arquivos externos. Executados também no GitHub Actions pela suíte existente.
- A correção não exige alterar `radar.conf` nem recriar o banco. Uma sincronização manual do Inmetro antecipa a próxima leitura agendada e atualiza o status com o resultado real.

## DNIT por HTTP direto — 04/11/2026

- Coletor de equipamentos consulta a API pública GeoJSON usada pelo portal de multas, sem Chromium ou exportação `blob:`.
- Mantém a identidade do recurso instalado, as junções por código DNIT e a importação de XLSX local; preserva os registros GeoJSON originais e a ordem longitude/latitude.
- Recusa respostas vazias, esquemas alterados, códigos ausentes/duplicados e coordenadas inválidas, mantendo o tratamento de falhas e retentativas HTTP.
- Workflow manual do DNIT usa o mesmo coletor por HTTP, salva GeoJSON e relatório e dispensa Node/Playwright/Chromium.

## Caixas aninhadas no status

- Menus de fontes apresentados como caixas recolhíveis uma dentro da outra: Federal → estado → município → fonte → leitura.
- Federal ocupa toda a largura e começa aberto; as 27 UFs aparecem fechadas, com cabeçalhos, bordas e contadores próprios.
- Recolher uma caixa oculta seu conteúdo e preserva a abertura dos filhos para a próxima consulta; busca, atualização e controles gerais continuam disponíveis.
- GitHub Actions valida as bordas, a largura e o encaixe dos cinco níveis em celular, tablet e PC, além de clique, toque e teclado.

## Fontes do status por esfera e local

- Árvore recolhível Federal → 27 estados/DF → municípios → fontes → leituras.
- Situações agregadas de OK, erro, pendência e desativação em cada nível, com detalhes e URLs preservados.
- Busca por UF, estado e município abre os caminhos correspondentes, além dos filtros por fonte e situação.
- Abrangências cadastradas obtidas por LEFT JOIN, com catálogo territorial explícito para fontes conhecidas ainda não coletadas; fontes sem localização continuam visíveis.
- Estados sem fonte cadastrada aparecem explicitamente; fontes documentais não são apresentadas como cadastro de radares concluído.

## Retorno à consulta anterior

- Links dos radares na lista e no mapa abrem os detalhes em nova aba, preservando a consulta original.
- Botões de voltar no topo e no fim dos detalhes, acessíveis também no celular.
- Se o navegador bloquear o fechamento da aba, o retorno recompõe as coordenadas e o raio consultados.
- Testes de clique/toque e preservação de busca e rolagem integrados à matriz de layouts.

## Home, navegação e mapas

- Ícone do urso retorna à home em todas as páginas.
- Consulta concluída mostra somente o snapshot, sem resumo técnico de cobertura ou contagens redundantes.
- Links para OpenStreetMap, Google Maps, Street View, Bing Mapas e Streetside no local consultado e nos marcadores, compartilhando os destinos com os detalhes.
- Validação de navegação, coordenadas dos links e busca vazia incluída nos testes de navegador e na matriz de layouts do GitHub Actions.

## Documentação da API e organização do GitHub

- Guia destacado de consulta/exportação, incluindo NDJSON, paginação, XML, TXT, DIF e EDIFACT.
- Notas de estado e histórico retiradas do README e preservadas neste changelog.

## Intercâmbio de Instâncias e TRASEIRO DE URSO

- Contrato genérico HTTPS/JSON, cliente Python independente e negociação dos tipos de documento.
- Rede de radares com identidades persistentes, descoberta de pares, lotes bidirecionais e reenvio sem duplicação.
- Intervalo de consulta independente por servidor, inatividade configurada por tipo/número e parada anunciada com retorno opcional.
- Cadastro separado, validação pela moderação e fonte própria para posições aprovadas.
- Receitas JSON/CSV compartilhadas, desativadas até autorização local.
- Cron independente no usuário da instalação e integração aos relatórios de atualização.

## Links de mapas

Bing Mapas e Bing Streetside acrescentados aos links das coordenadas, com testes de parâmetros e de exibição.

## Histórico de layout preservado do README

## Situação real do desenvolvimento

O projeto implementa a **ESPECIFICACAO_v1.1.txt (10/10/2026)**: coletor/sincronizador, API `.pse`, esquema relacional de **78 tabelas base**, resolvedor geográfico, serializadores em seis formatos, documentação e testes automatizados locais (stdlib `unittest`). Os testes locais não equivalem à homologação das coletas reais em todo o Brasil.

**Ainda precisam de trabalho e validação:** integração e importação real de todas as fontes federais, estaduais e municipais; resolução das coordenadas ausentes; homologação de cada formato e SGBD utilizado; verificação de qualidade e atualização de cada órgão; aferição da cobertura nacional; avaliação de licenças para redistribuição de cada conjunto de dados.

O projeto não deve divulgar percentuais de cobertura, contagens nacionais ou precisão de localização sem medi-los efetivamente. Equipamentos sem coordenada comprovada continuam no inventário para investigação — porque apagar o que não sabemos localizar seria a pior lamúria de todas: esconder o problema debaixo do tapete.

### Layouts e interações no CI

Celular e tablet deixam a página rolar normalmente, com todos os radares abaixo
do mapa. No PC, o mapa e a lista se ajustam à tela, com painel recolhível quando necessário.

O workflow **Layouts e interacoes** valida 18 perfis de celular, tablet e PC em
Chromium, Firefox e WebKit, com 486 verificações de rolagem, clique/toque,
navegação, cadastro e altura do mapa. Roda automaticamente em push/main e PR,
além de permitir acionamento manual. Relatórios, screenshots, medidas e traces
ficam nos artefatos por 14 dias. Veja [a matriz e os cenários](docs/TESTES_LAYOUTS.md).
