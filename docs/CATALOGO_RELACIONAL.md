# Catálogo relacional do Radar Brasil

Revisão da migração 0030. As 108 tabelas da 0029 estão cobertas abaixo.
A antiga tabela OBSERVACAO_TRAFEGO_SEM_LOCAL foi incorporada em
OBSERVACAO_TRAFEGO. Restam 107 tabelas de aplicação, 19 visões comuns e
cinco visões materializadas exclusivas do PostgreSQL desde a 0031. A tabela interna
sqlite_sequence não faz parte do modelo.

## Como conferir no DBeaver

Abra o esquema da aplicação e atualize os metadados após a migração.
Em **Tabelas**, confira chaves, referências de saída e referências de entrada.
Em **Visões**, confira o SQL e a coluna de identificação indicada abaixo.
As visões projetam fatos já identificados nas tabelas. O catálogo do motor
não lhes atribui as PKs e FKs das relações de origem. No PostgreSQL, a descrição de cada
visão informa sua chave lógica depois da migração 0030. Uma tabela sem FK
de saída pode receber várias referências, como os catálogos de domínio.

As três tabelas autônomas são MIGRACAO_GOVERNANCA, SUBMISSAO_PUBLICA e
TRASEIRO_LOCAL. O instalador aplica versões antes de haver cadastros.
Um envio pode falhar antes de gerar qualquer dado cadastral. A identidade
local existe mesmo sem pares. Não há correspondência obrigatória por IP,
nome, data ou UUID remoto que permita ligar esses fatos com segurança.

## Critérios de revisão

- **1FN**. Cada linha tem um significado e cada coluna representa um valor
  do domínio. Associações, listas de documentos, faixas e velocidades têm
  linhas próprias. Documento bruto, configuração versionada e cópia de
  auditoria são unidades históricas. Consultas de decisão usam as relações
  normalizadas. Formatos de transporte são responsabilidade da API.
- **2FN**. Leia cada chave completa como determinante dos atributos não
  pertencentes às chaves. Isso inclui alternativas compostas mesmo se a PK
  for numérica. Nos pares puros não há atributo não chave. Um atributo de
  um só participante é obtido na entidade correspondente.
- **3FN**. Para cada dependência não trivial entre atributos, o determinante
  deve ser superchave ou o atributo dependente deve integrar alguma chave
  candidata. A última coluna explicita as dependências e distingue fatos
  locais, atributos históricos e valores derivados. A revisão vale para as
  regras de negócio documentadas. Uma amostra de dados não prova uma
  dependência funcional para todas as entradas possíveis.

## Tabelas após a migração

Cada grupo entre crases é uma chave inteira. O asterisco indica unicidade
condicional quando todos os valores estão presentes. Uma restrição UNIQUE
anulável, isoladamente, não é chave candidata total. As três relações de
identificadores também têm índices parciais cobrindo as combinações de datas
ausentes. A FK de saída liga a coluna local à chave indicada após a seta.

| Tabela | PK | Outras restrições únicas | FKs de saída | Fato e dependências |
|---|---|---|---|---|
| `ALERTA_OPERACIONAL` | `id` | — | `execucao_id → EXECUCAO_COLETA.id`, `recurso_direto_id → RECURSO_FONTE.id`, `snapshot_id → SNAPSHOT_PUBLICADO.id` | Incidente monitorado. Todas as ocorrências e datas qualificam o incidente. Com execução, o recurso vem dela, sem repetir o recurso direto. |
| `API_TOKEN` | `id` | `valor_hash` | — | Credencial individual. Hash identifica o token, prefixo não identifica o dono. Escopo é um único nível de autorização. |
| `ARTEFATO_COLETA` | `id` | `recurso_id, hash_sha256` | `hash_sha256 → CONTEUDO_ARTEFATO.hash_sha256`, `recurso_id → RECURSO_FONTE.id` | Versão de arquivo por recurso e hash. Caminho, resposta HTTP e validação dependem da coleta. Tamanho depende só do hash e fica em CONTEUDO_ARTEFATO. |
| `AVALIACAO_CANDIDATO` | `candidato_id, escopo` | — | `candidato_id → CANDIDATO_DUPLICIDADE.id` | A nota e o nível dependem do candidato e do escopo juntos. A nota sozinha não determina o nível, pois há bloqueadores e regras de evidência. |
| `BLOQUEADOR_CANDIDATO` | `candidato_id, escopo, codigo` | — | `candidato_id → CANDIDATO_DUPLICIDADE.id` | Uma ocorrência de código por candidato e escopo. Só há atributos da chave. |
| `BLOQUEIO_GEOGRAFICO` | `id` | — | `criado_por_usuario_id → USUARIO.id`, `origem_ponto_id → PONTO_FISCALIZACAO.id` | Uma restrição definida por um autor. Centro e raio ficam congelados mesmo se mudar a localização do ponto de origem. |
| `CANDIDATO_DUPLICIDADE` | `id` | `registro_a_id, registro_b_id, regra_id` | `registro_a_id → REGISTRO_FONTE.id`, `registro_b_id → REGISTRO_FONTE.id`, `regra_id → REGRA_DEDUPLICACAO.id` | Um par de registros sob uma versão de regra. Pontuação não identifica o par. Só o estado de triagem independente é gravado. Evidência é documento de auditoria. |
| `CATALOGO_CAMPO` | `id` | `entidade_logica, nome_campo` | — | Um campo de uma entidade lógica. Só a combinação determina o tipo e a descrição. |
| `CATEGORIA_VEICULO` | `id` | `codigo` | — | Categoria da norma. O código também determina a descrição. Valores do limite pertencem aos fatos. |
| `COBERTURA_FONTE` | `id` | — | `fonte_id → FONTE.id`, `municipio_id → MUNICIPIO.codigo_ibge`, `uf_sigla → UF.sigla`, `via_id → VIA.id` | Uma declaração de abrangência durante uma vigência. Se municipal, a UF vem de MUNICIPIO. Uma fonte pode ter mais de uma abrangência. |
| `CONTEUDO_ARTEFATO` | `hash_sha256` | — | — | Um conteúdo por digest. Tamanho é propriedade do conteúdo. Coletas e recursos ficam fora. |
| `CORRESPONDENCIA_PONTO` | `id` | `ponto_colaborativo_id, ponto_oficial_id` | `ponto_colaborativo_id → PONTO_FISCALIZACAO.id`, `ponto_oficial_id → PONTO_FISCALIZACAO.id` | Uma sugestão por par de pontos. Distância avaliada e decisão pertencem à sugestão, inclusive se a posição mudar depois. |
| `DECISAO_DUPLICIDADE` | `id` | — | `candidato_id → CANDIDATO_DUPLICIDADE.id` | Um ato, possivelmente revertido. Candidato admite histórico. Vigência efetiva e aplicação são consultadas à parte. |
| `DECISAO_DUPLICIDADE_APLICACAO` | `decisao_id` | — | `decisao_id → DECISAO_DUPLICIDADE.id` | Uma execução de decisão. Momento e autoria da aplicação são distintos dos da decisão. |
| `DECISAO_DUPLICIDADE_EQUIPAMENTO` | `decisao_id, registro_id, equipamento_id` | — | `decisao_id → DECISAO_DUPLICIDADE.id`, `equipamento_id → EQUIPAMENTO.id`, `registro_id → REGISTRO_FONTE.id` | Um equipamento de um lado da decisão. Os três atributos compõem a chave, sem listas persistidas. |
| `DECISAO_DUPLICIDADE_PONTO` | `decisao_id, registro_id, ponto_id` | — | `decisao_id → DECISAO_DUPLICIDADE.id`, `ponto_id → PONTO_FISCALIZACAO.id`, `registro_id → REGISTRO_FONTE.id` | Um ponto de um registro sob uma decisão. A chave é a relação inteira. |
| `DECISAO_VALOR_CANONICO` | `id` | — | `equipamento_id → EQUIPAMENTO.id`, `instalacao_id → INSTALACAO.id`, `operacao_id → OPERACAO_FISCALIZACAO.id`, `ponto_id → PONTO_FISCALIZACAO.id`, `trecho_id → TRECHO_ELEGIVEL.id`, `valor_observado_id → VALOR_OBSERVADO.id`, `verificacao_id → VERIFICACAO_METROLOGICA.id` | Uma escolha de valor para um único alvo. A instalação não repete seu equipamento ou ponto como outro alvo. |
| `DOCUMENTO` | `id` | — | `orgao_emissor_id → ORGANIZACAO.id`, `tipo_documento_id → TIPO_DOCUMENTO.id` | Documento ou versão emitida. Código não é global. Dados do emissor pertencem a ORGANIZACAO e vínculos estão nas associações. |
| `DOCUMENTO_EQUIPAMENTO` | `documento_id, equipamento_id` | — | `documento_id → DOCUMENTO.id`, `equipamento_id → EQUIPAMENTO.id` | Um documento vinculado a um instrumento. A relação é o par inteiro. |
| `DOCUMENTO_OPERACAO` | `documento_id, operacao_id` | — | `documento_id → DOCUMENTO.id`, `operacao_id → OPERACAO_FISCALIZACAO.id` | Uma anexação de documento à operação. Sem atributos fora do par. |
| `DOCUMENTO_PONTO` | `documento_id, ponto_id` | — | `documento_id → DOCUMENTO.id`, `ponto_id → PONTO_FISCALIZACAO.id` | Um vínculo de documento ao local. Cada documento e cada ponto podem ter vários vínculos. |
| `DOCUMENTO_TRECHO` | `documento_id, trecho_id` | — | `documento_id → DOCUMENTO.id`, `trecho_id → TRECHO_ELEGIVEL.id` | Associação binária de documento a trecho. Nenhuma propriedade do trecho é copiada. |
| `DOCUMENTO_VERIFICACAO` | `documento_id, verificacao_id` | — | `documento_id → DOCUMENTO.id`, `verificacao_id → VERIFICACAO_METROLOGICA.id` | Associação binária de documento ao ato metrológico. Certificado e ato têm identidades diferentes. |
| `ENDERECO` | `id` | — | — | Descrição de local. CEP e logradouro não identificam de modo unívoco número, complemento ou referência. |
| `EQUIPAMENTO` | `id` | — | `modelo_id → MODELO_EQUIPAMENTO.id`, `tipo_radar_id → TIPO_RADAR.id` | Um instrumento. Série pode estar ausente ou ser reutilizada. Fabricante e tecnologia pertencem ao modelo. Tipo de fiscalização é do instrumento cadastrado. |
| `EQUIPAMENTO_ALIAS` | `alias_id` | — | `equipamento_id → EQUIPAMENTO.id` | Endereço histórico de instrumento consolidado. O alias sobrevive à exclusão do instrumento antigo e aponta ao remanescente. |
| `ERRO_VALIDACAO` | `id` | — | `execucao_id → EXECUCAO_COLETA.id`, `registro_id → REGISTRO_FONTE.id` | Uma ocorrência. Registro e execução são independentes porque um arquivo pode ser revalidado. Descrição é a mensagem específica da ocorrência. |
| `EXECUCAO_ARTEFATO` | `execucao_id` | — | `artefato_id → ARTEFATO_COLETA.id`, `execucao_id → EXECUCAO_COLETA.id` | A execução confirma no máximo um artefato. O mesmo artefato pode ser confirmado em execuções posteriores. |
| `EXECUCAO_COLETA` | `id` | — | `recurso_id → RECURSO_FONTE.id` | Uma tentativa de leitura de recurso. Os contadores são observados separadamente, inclusive em erros, reprocessamentos e respostas sem mudança. |
| `FAIXA_FISCALIZACAO` | `id` | — | `ponto_id → PONTO_FISCALIZACAO.id`, `sentido_id → SENTIDO.id` | Faixa de um ponto. Número não é global e pode faltar. Grafia publicada do sentido é evidência distinta do sentido classificado. |
| `FONTE` | `id` | — | `natureza_id → NATUREZA_FONTE.id`, `organizacao_id → ORGANIZACAO.id` | Publicação mantida por uma organização. Esfera e política declarada são da fonte. Uma organização pode ter várias publicações. |
| `FUNCAO_EQUIPAMENTO` | `id` | `codigo` | — | Papel de um instrumento na instalação. Código determina descrição. |
| `IDENTIDADE_COLETA_PONTO` | `fonte_id, chave` | — | `fonte_id → FONTE.id`, `ponto_id → PONTO_FISCALIZACAO.id` | O identificador nativo é local à fonte. Só fonte e chave juntas determinam o ponto. Diferentes chaves podem resolver o mesmo ponto. |
| `IDENTIFICADOR_EQUIPAMENTO` | `id` | — | `equipamento_id → EQUIPAMENTO.id`, `identificador_id → IDENTIFICADOR_EXTERNO.id` | Um período de associação da identidade externa ao instrumento. O mesmo identificador pode ser reutilizado. Intervalos idênticos não se repetem. |
| `IDENTIFICADOR_EXTERNO` | `id` | `fonte_id, tipo_identificador_id, valor` | `fonte_id → FONTE.id`, `tipo_identificador_id → TIPO_IDENTIFICADOR.id` | Identidade do publicador. Valor só identifica algo com tipo e fonte. O alvo e a vigência pertencem às associações. |
| `IDENTIFICADOR_GRAFIA` | `identificador_id` | — | `identificador_id → IDENTIFICADOR_EXTERNO.id` | Um texto original por identificador. O texto não identifica uma fonte nem um alvo. |
| `IDENTIFICADOR_OPERACAO` | `id` | — | `identificador_id → IDENTIFICADOR_EXTERNO.id`, `operacao_id → OPERACAO_FISCALIZACAO.id` | Uma associação temporal à operação. Não se confunde um número externo com a chave da operação. |
| `IDENTIFICADOR_PONTO` | `id` | `identificador_id, ponto_id, vigencia_inicio`∗ | `identificador_id → IDENTIFICADOR_EXTERNO.id`, `ponto_id → PONTO_FISCALIZACAO.id` | Vínculo temporal entre código externo e ponto. Com início informado, ele e o par determinam o término. A identidade corrente da coleta é separada. |
| `INSTALACAO` | `id` | — | `equipamento_id → EQUIPAMENTO.id`, `funcao_equipamento_id → FUNCAO_EQUIPAMENTO.id`, `ponto_id → PONTO_FISCALIZACAO.id`, `situacao_operacional_id → SITUACAO_OPERACIONAL.id` | Uso de um instrumento em um ponto num período. Função e situação são da instalação e podem divergir da situação do ponto. |
| `INSTALACAO_FAIXA` | `instalacao_id, faixa_id` | — | `faixa_id → FAIXA_FISCALIZACAO.id`, `instalacao_id → INSTALACAO.id` | Uma aplicação da instalação à faixa. A chave inteira define o fato, sem cópia do ponto. |
| `INTERCAMBIO_TIPO_INSTANCIA` | `instancia_uuid, tipo` | — | `instancia_uuid → TRASEIRO_INSTANCIA.uuid` | Uma capacidade por instância e tipo. Não se guarda lista separada por vírgulas. |
| `LICENCA_DADOS` | `id` | `codigo` | — | Uma política identificada pelo seu código. A vigência de cada aplicação a recurso pertence ao vínculo. |
| `LIMITE_VELOCIDADE` | `id` | — | `categoria_veiculo_id → CATEGORIA_VEICULO.id`, `faixa_id → FAIXA_FISCALIZACAO.id`, `ponto_id → PONTO_FISCALIZACAO.id`, `registro_fonte_id → REGISTRO_FONTE.id` | Restrição por alvo, classe e vigência com proveniência. Ponto e faixa são exclusivos. A faixa determina o ponto. |
| `LIMITE_VELOCIDADE_REVISAO` | `limite_id` | — | `categoria_veiculo_id → CATEGORIA_VEICULO.id`, `faixa_id → FAIXA_FISCALIZACAO.id`, `ponto_id → PONTO_FISCALIZACAO.id`, `registro_fonte_id → REGISTRO_FONTE.id` | Uma ocorrência arquivada por ID retirado dos limites ativos. O ID histórico é PK própria. Ponto ou faixa, categoria e registro continuam referenciados. |
| `MIGRACAO_GOVERNANCA` | `id` | `versao` | — | Evento de instalação por versão única. Histórico próprio do esquema, sem entidade de negócio pai. |
| `MODALIDADE_FISCALIZACAO` | `id` | `codigo` | — | Modalidade identificada por código. O regime referencia essa modalidade. |
| `MODELO_EQUIPAMENTO` | `id` | `fabricante_id, nome_modelo`∗ | `fabricante_id → ORGANIZACAO.id`, `tecnologia_id → TECNOLOGIA_MEDICAO.id` | Um modelo, com tecnologia e dados de aprovação. Com fabricante conhecido, fabricante e nome identificam o modelo. Só o nome não identifica fabricante. |
| `MUNICIPIO` | `codigo_ibge` | `uf_sigla, nome` | `uf_sigla → UF.sigla` | Município pelo IBGE ou por nome e UF. Nome isolado é ambíguo. O nome da UF é consultado pelo catálogo. |
| `NATUREZA_FONTE` | `id` | `codigo` | — | Classe da procedência. Código determina o nome e descrição da classe. |
| `OBSERVACAO_TRAFEGO` | `id` | `id_legado_sem_local`∗ | `categoria_veiculo_id → CATEGORIA_VEICULO.id`, `equipamento_id → EQUIPAMENTO.id`, `faixa_id → FAIXA_FISCALIZACAO.id`, `ponto_id → PONTO_FISCALIZACAO.id`, `registro_fonte_id → REGISTRO_FONTE.id`, `sentido_id → SENTIDO.id` | Uma medição com origem documentada. Local por ponto ou faixa, ou referência explícita ao arquivo legado. A data informada e o instante são campos independentes da publicação. A velocidade original não é o limite da via. |
| `OPERACAO_EQUIPAMENTO` | `operacao_id, equipamento_id` | — | `equipamento_id → EQUIPAMENTO.id`, `operacao_id → OPERACAO_FISCALIZACAO.id` | Participação de instrumento numa operação. Relação inteira na chave. |
| `OPERACAO_FAIXA` | `operacao_id, faixa_id` | — | `faixa_id → FAIXA_FISCALIZACAO.id`, `operacao_id → OPERACAO_FISCALIZACAO.id` | Faixa abrangida pela operação. Par sem dados da faixa ou da operação. |
| `OPERACAO_FISCALIZACAO` | `id` | — | `modalidade_id → MODALIDADE_FISCALIZACAO.id`, `municipio_id → MUNICIPIO.codigo_ibge`, `organizacao_id → ORGANIZACAO.id`, `ponto_id → PONTO_FISCALIZACAO.id`, `posicao_id → POSICAO_GEOGRAFICA.id`, `registro_fonte_id → REGISTRO_FONTE.id`, `situacao_operacao_id → SITUACAO_OPERACAO.id`, `trecho_id → TRECHO_ELEGIVEL.id`, `via_id → VIA.id` | Uma ação publicada. Local anunciado é o do ato e pode divergir do cadastro corrente do ponto ou da geometria do trecho. |
| `OPERACAO_RECORRENCIA` | `id` | — | `operacao_id → OPERACAO_FISCALIZACAO.id` | Uma regra de repetição de uma ação. Fuso e período são da regra, janelas semanais ficam em RECORRENCIA_DIA. |
| `ORGANIZACAO` | `id` | `cnpj`∗ | `municipio_id → MUNICIPIO.codigo_ibge`, `tipo_organizacao_id → TIPO_ORGANIZACAO.id` | Uma entidade. CNPJ informado é único. Nome e município sozinhos não identificam uma entidade. |
| `PAPEL_ORGANIZACAO` | `id` | `codigo` | — | Função de uma organização na fiscalização. Código determina descrição. |
| `PAYLOAD_FONTE` | `hash_registro` | — | `uf_publicada_sigla → UF.sigla` | Um documento por hash. UF e série extraídas pertencem à versão publicada, não à posição ou instrumento consolidados. |
| `PONTO_FISCALIZACAO` | `id` | — | `endereco_id → ENDERECO.id`, `municipio_id → MUNICIPIO.codigo_ibge`, `posicao_id → POSICAO_GEOGRAFICA.id`, `situacao_operacional_id → SITUACAO_OPERACIONAL.id`, `via_id → VIA.id` | Um local cadastral. Endereço, posição e município são referências distintas. Via e km não identificam o ponto. A UF municipal é derivada. |
| `PONTO_ORGANIZACAO` | `id` | — | `organizacao_id → ORGANIZACAO.id`, `papel_id → PAPEL_ORGANIZACAO.id`, `ponto_id → PONTO_FISCALIZACAO.id` | Um exercício de papel de uma organização no ponto durante um período. O mesmo órgão pode ter papéis diferentes. |
| `POSICAO_GEOGRAFICA` | `id` | — | `qualidade_posicao_id → QUALIDADE_POSICAO.id`, `registro_fonte_id → REGISTRO_FONTE.id` | Uma determinação geográfica. Coordenadas repetidas podem ter precisão, método, origem e qualidade diferentes. |
| `QUALIDADE_POSICAO` | `id` | `codigo` | — | Classe de qualidade por código. Precisão numérica pertence à posição. |
| `RADAR_ALTERACAO` | `id` | — | `ponto_id → PONTO_FISCALIZACAO.id`, `quem_token_id → API_TOKEN.id`, `quem_usuario_id → USUARIO.id` | Um ato registrado. Rótulo é o autor no momento do ato. A diferença registrada é documento histórico e não substitui o estado corrente. |
| `RECORRENCIA_DIA` | `recorrencia_id, dia_semana, hora_inicio` | — | `recorrencia_id → OPERACAO_RECORRENCIA.id` | O término depende da recorrência, dia da semana e hora de início juntos. Um dia admite múltiplas janelas. |
| `RECURSO_FONTE` | `id` | — | `fonte_id → FONTE.id`, `uf_publicacao_sigla → UF.sigla` | Um item coletável. URL pode mudar ou ser compartilhada. Periodicidade e UF declarada são do recurso. |
| `RECURSO_LICENCA` | `id` | `recurso_id, licenca_id, vigencia_inicio`∗ | `licenca_id → LICENCA_DADOS.id`, `recurso_id → RECURSO_FONTE.id` | Uma aplicação de política com vigência. Quando informado, o início completa o par para identificar o fim e observações da aplicação. |
| `REGIME_FISCALIZACAO` | `id` | — | `fonte_registro_id → REGISTRO_FONTE.id`, `modalidade_id → MODALIDADE_FISCALIZACAO.id`, `ponto_id → PONTO_FISCALIZACAO.id`, `situacao_operacional_id → SITUACAO_OPERACIONAL.id`, `tipo_medicao_id → TIPO_MEDICAO.id` | Um regime publicado num período. Modalidade, medição e situação são do regime. Ativação não é determinada pelo ponto sozinho. |
| `REGISTRO_FONTE` | `id` | `artefato_id, numero_ordem` | `artefato_id → ARTEFATO_COLETA.id`, `hash_registro → PAYLOAD_FONTE.hash_registro` | Uma ocorrência de linha dentro do artefato. Hash referencia o documento. Conteúdo idêntico pode aparecer em diferentes coletas. |
| `REGRA_DEDUPLICACAO` | `id` | `versao` | — | Uma definição versionada. Versão identifica o documento integral da configuração, comparado como unidade, e o início de validade. |
| `RESULTADO_VERIFICACAO` | `id` | `codigo` | — | Resultado classificado por código. O ato de verificação fica na tabela metrológica. |
| `SENTIDO` | `id` | `codigo` | — | Código de sentido normalizado. Descrições originais das fontes não são o catálogo. |
| `SESSAO` | `id` | `token_hash` | `usuario_id → USUARIO.id` | Uma autenticação por hash de sessão. IP, agente e expiração são da sessão, não do usuário. |
| `SITUACAO_OPERACAO` | `id` | `codigo` | — | Estado possível de ação. Código determina descrição, sem datas da ação. |
| `SITUACAO_OPERACIONAL` | `id` | `codigo` | — | Estado possível de funcionamento. Código determina descrição, sem dados do equipamento. |
| `SNAPSHOT_PUBLICADO` | `id` | `identificador_versao` | `anterior_id → SNAPSHOT_PUBLICADO.id` | Uma edição identificada pela versão. A anterior é uma referência recursiva. Recursos ficam nos vínculos. |
| `SNAPSHOT_RECURSO` | `snapshot_id, artefato_id` | — | `artefato_id → ARTEFATO_COLETA.id`, `snapshot_id → SNAPSHOT_PUBLICADO.id` | Um artefato de uma edição. Só há atributos da chave. Recurso é derivado do artefato e há no máximo um por edição. |
| `SUBMISSAO_PUBLICA` | `id` | — | — | Um envio para controle de volume, inclusive quando não gera cadastro. Total inclui itens cancelados antes da classificação. IP não identifica usuário ou ponto. |
| `TECNOLOGIA_MEDICAO` | `id` | `codigo` | — | Tecnologia de medição por código. As características do modelo não são copiadas. |
| `TIPO_DOCUMENTO` | `id` | `codigo` | — | Classe de documento por código. Atributos individuais permanecem em DOCUMENTO. |
| `TIPO_IDENTIFICADOR` | `id` | `codigo` | — | Categoria do identificador por código. A chave externa inclui fonte e valor. |
| `TIPO_MEDICAO` | `id` | `codigo` | — | Medição classificada por código. Valores observados pertencem aos fatos. |
| `TIPO_ORGANIZACAO` | `id` | `codigo` | — | Categoria institucional por código. Identificação individual permanece em ORGANIZACAO. |
| `TIPO_RADAR` | `id` | `codigo` | — | Tipo por código. Modelo e série não são atributos do tipo. |
| `TIPO_VERIFICACAO` | `id` | `codigo` | — | Classe de verificação por código. Não replica a validade do certificado. |
| `TIPO_VIA` | `id` | `codigo` | — | Classificação de via por código. Uma classificação contém diversas vias. |
| `TRASEIRO_CADASTRO` | `id` | `evento_id` | `evento_id → TRASEIRO_EVENTO.seq`, `ponto_id → PONTO_FISCALIZACAO.id`, `validado_evento_id → TRASEIRO_EVENTO.seq` | Uma proposta identificada pelo evento vigente. A última revisão aprovada é um evento distinto da nova proposta. Estado é do cadastro local. |
| `TRASEIRO_DECISAO` | `id` | — | `evento_id → TRASEIRO_EVENTO.seq` | Um ato local sobre um evento, com motivo e autor históricos. Um evento pode ser reavaliado. |
| `TRASEIRO_EVENTO` | `seq` | `origem, tipo, chave, revisao`, `uuid` | `recebido_via → TRASEIRO_INSTANCIA.uuid` | Uma revisão identificada pelo UUID ou pela chave completa de origem, tipo, chave e revisão. O remetente é o par imediato. Origem pode ser remota indireta. |
| `TRASEIRO_FONTE` | `id` | `evento_id` | `evento_id → TRASEIRO_EVENTO.seq` | Uma fonte aprendida por evento. Ativação e tentativas são locais, distintas do conteúdo remoto. |
| `TRASEIRO_INSTANCIA` | `uuid` | `api_url` | — | Um par por UUID ou endpoint único. Parâmetros, pausa e cursores são do par. O identificador de anúncio vem do protocolo externo. |
| `TRASEIRO_LOCAL` | `singleton` | `uuid` | — | Uma identidade local única. Estado do aviso próprio, sem referência obrigatória a um par remoto. |
| `TRASEIRO_PONTO_PENDENTE` | `ponto_id` | — | `ponto_id → PONTO_FISCALIZACAO.id` | Última revisão a divulgar por ponto. Não contém o documento de evento. |
| `TRECHO_ELEGIVEL` | `id` | — | `registro_fonte_id → REGISTRO_FONTE.id`, `sentido_id → SENTIDO.id`, `uf_sigla → UF.sigla`, `via_id → VIA.id` | Um segmento publicado. Via pode atravessar estados. UF do segmento não depende só da via. |
| `TRECHO_MUNICIPIO` | `trecho_id, municipio_id` | — | `municipio_id → MUNICIPIO.codigo_ibge`, `trecho_id → TRECHO_ELEGIVEL.id` | Par trecho e município. Um trecho pode atravessar mais de um município. |
| `TRECHO_VERTICE` | `trecho_id, ordem` | — | `posicao_id → POSICAO_GEOGRAFICA.id`, `trecho_id → TRECHO_ELEGIVEL.id` | A posição depende do trecho e da ordem. Índice de vértice só é único no trecho. |
| `TRIAGEM_CANDIDATO` | `candidato_id` | — | `candidato_id → CANDIDATO_DUPLICIDADE.id` | Um nível global por candidato. O encaminhamento é função do nível e foi retirado da tabela. |
| `UF` | `sigla` | `nome` | — | Estado ou DF identificado por sigla ou nome. A identificação de municípios é independente. |
| `USUARIO` | `id` | `login` | — | Conta por login. Sal, derivação e parâmetros pertencem à credencial individual. O papel não determina a conta. |
| `VALOR_OBSERVADO` | `id` | — | `campo_id → CATALOGO_CAMPO.id`, `registro_id → REGISTRO_FONTE.id` | Uma evidência de campo no registro. Um mesmo campo pode ter várias observações. O valor normalizado depende do contexto, não só do texto. |
| `VELOCIDADE_NOMINAL_INSTRUMENTO` | `registro_id, velocidade_kmh` | — | `registro_id → REGISTRO_FONTE.id` | Uma velocidade por registro e valor. O par inteiro é a chave, sem lista de números. |
| `VERIFICACAO_METROLOGICA` | `id` | — | `equipamento_id → EQUIPAMENTO.id`, `orgao_executor_id → ORGANIZACAO.id`, `registro_fonte_id → REGISTRO_FONTE.id`, `resultado_id → RESULTADO_VERIFICACAO.id`, `tipo_verificacao_id → TIPO_VERIFICACAO.id` | Um ato metrológico do instrumento. A validade é da verificação específica, não da série nem do órgão. |
| `VIA` | `id` | `tipo_via_id, codigo` | `tipo_via_id → TIPO_VIA.id` | Uma via por tipo e código. O nome não determina o tipo. Estados ficam em VIA_UF. |
| `VIA_UF` | `via_id, uf_sigla` | — | `uf_sigla → UF.sigla`, `via_id → VIA.id` | Associação integral de via e UF. Uma via pode ter diversas UFs. |
| `VINCULO_REGISTRO_EQUIPAMENTO` | `registro_id, equipamento_id` | — | `decisao_id → DECISAO_DUPLICIDADE.id`, `equipamento_id → EQUIPAMENTO.id`, `registro_id → REGISTRO_FONTE.id` | Confiança e decisão dizem respeito ao par registro e instrumento, não ao registro isolado. |
| `VINCULO_REGISTRO_OPERACAO` | `registro_id, operacao_id` | — | `decisao_id → DECISAO_DUPLICIDADE.id`, `operacao_id → OPERACAO_FISCALIZACAO.id`, `registro_id → REGISTRO_FONTE.id` | Confiança e decisão qualificam a associação entre a publicação e a operação. |
| `VINCULO_REGISTRO_PONTO` | `registro_id, ponto_id` | — | `decisao_id → DECISAO_DUPLICIDADE.id`, `ponto_id → PONTO_FISCALIZACAO.id`, `registro_id → REGISTRO_FONTE.id` | Confiança e decisão dependem do registro e do ponto juntos. Vínculo de evidência não substitui a identidade da coleta. |
| `VINCULO_REGISTRO_TRECHO` | `registro_id, trecho_id` | — | `decisao_id → DECISAO_DUPLICIDADE.id`, `registro_id → REGISTRO_FONTE.id`, `trecho_id → TRECHO_ELEGIVEL.id` | Confiança e decisão qualificam registro e trecho em conjunto. |
| `VINCULO_REGISTRO_VERIFICACAO` | `registro_id, verificacao_id` | — | `registro_id → REGISTRO_FONTE.id`, `verificacao_id → VERIFICACAO_METROLOGICA.id` | Um registro vinculado a uma verificação. Apenas os dois participantes compõem a linha. |

## Visões e chaves lógicas

Cada chave identifica uma linha no resultado. Uma junção de consumo que
multiplique essa linha deve documentar sua própria granularidade.

| Visão | Identificação | Derivação |
|---|---|---|
| `ALERTA_OPERACIONAL_DETALHE` | id | Recurso direto ou recurso da execução, por alerta. |
| `ARTEFATO_COLETA_DETALHE` | id | ARTEFATO_COLETA e tamanho em CONTEUDO_ARTEFATO pelo hash. |
| `CANDIDATO_DUPLICIDADE_ESTADO` | id | Candidato com a decisão vigente e sua aplicação, preservado quando nenhuma existe. |
| `COBERTURA_FONTE_DETALHE` | id | Abrangência da fonte, com UF derivada do município se houver. |
| `COBERTURA_PONTO_ATUAL` | id | Projeção de cobertura por ponto canônico. |
| `COBERTURA_PONTO_PUBLICADA` | id | Visão materializada no PostgreSQL com índice único por ponto, renovada na publicação. |
| `DECISAO_DUPLICIDADE_VIGENTE` | candidato_id | Última decisão não revertida. O ID do ato também é único. |
| `EXECUCAO_COLETA_DETALHE` | id | Execução com artefato confirmado, se houver. |
| `IDENTIDADE_EQUIPAMENTO` | entidade_id | Instrumento no componente de identidade e seu canônico. |
| `IDENTIDADE_EQUIPAMENTO_PUBLICA` | entidade_id | Resolução do ID, incluindo endereços históricos sem duplicar o ID atual. |
| `IDENTIDADE_EQUIPAMENTO_PUBLICADA` | entidade_id | Canônico do equipamento na revisão publicada (PostgreSQL). |
| `IDENTIDADE_PONTO_PUBLICADA` | entidade_id | Canônico do ponto na revisão publicada (PostgreSQL). |
| `REVISAO_IDENTIDADE` | id | Revisão transacional das dependências de identidade, uma linha (PostgreSQL). |
| `REVISAO_IDENTIDADE_PUBLICADA` | id | Revisão incorporada nas projeções, uma linha (PostgreSQL). |
| `IDENTIDADE_PONTO` | entidade_id | Ponto no componente de identidade e seu canônico. |
| `OBSERVACAO_TRAFEGO_LOCAL` | id | Medição única. O ponto pode vir da faixa ou estar ausente no arquivo legado. |
| `REGISTRO_FONTE_DETALHE` | id | Linha publicada e documento por hash. |
| `REGISTRO_FONTE_OFICIAL` | registro_id | Projeção de pertencimento a fonte de natureza oficial. Os demais dados vêm de REGISTRO_FONTE por ID. |
| `SEPARACAO_EQUIPAMENTO` | entidade_a, entidade_b | Par orientado de instrumentos. Decisões distintas sobre o mesmo par não multiplicam resultados. |
| `SEPARACAO_PONTO` | entidade_a, entidade_b | Par orientado de pontos com decisão de separação. O histórico fica nas decisões. |
| `SNAPSHOT_RECURSO_DETALHE` | snapshot_id, artefato_id | Recurso derivado pelo artefato. Também há uma única versão por recurso na edição. |
| `TRIAGEM_CANDIDATO_DETALHE` | candidato_id | Nível registrado e encaminhamento calculado pelo nível. |
| `ULTIMA_CONFIRMACAO_ARTEFATO` | artefato_id | Confirmação de coleta por artefato. |
| `ULTIMA_EXECUCAO_RECURSO` | recurso_id | Última execução do recurso ou referência nula se nunca foi consultado. |
