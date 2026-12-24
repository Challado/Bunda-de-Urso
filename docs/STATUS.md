# Status de cobertura e leitores

O painel de cobertura é público e acessível pelo endereço direto. Clicar
em um estado abre os detalhes em outra aba. GitHub e contato ficam no
rodapé. [Painel de status](https://servidor3.lucas.inf.br/openclaw/radar/status.html)

A tabela numera de 1 a 27 todos os estados e o DF, por nome, inclusive sem
cadastros. Conta **pontos únicos publicados**, não linhas recebidas, faixas,
instrumentos ou total presumido de radares existentes no estado. Inclui
inativos e exclui pontos atendidos apenas por radares portáteis. O tipo
"Estático" do Inmetro, medidor de tripé ou viatura sem local de instalação,
é lido como portátil. Também exclui
removidos, desabilitados e registros ocultados por decisões
de governança. Unificações aplicadas contam uma vez; reversões voltam a separar.
GPS, município e correspondência no Inmetro não são pré-requisitos da contagem.
A UF vem do município normalizado, de um membro do grupo unificado, da UF
publicada no registro ou da abrangência estadual explícita do recurso, como
na lista do DER-ES. Pontos sem UF aparecem à parte no total nacional.

Busque um estado pelo nome ou pela sigla e use o intervalo para limitar
qualquer coluna numérica. Por exemplo, selecione **Municipais** com máximo 0
para ver as UFs sem pontos municipais na base. Clique em um cabeçalho ou use
**Ordenar por** para mudar a ordem. O rodapé soma as UFs exibidas. Os cartões
acima da tabela mostram o total nacional, incluindo os pontos sem UF.

A coluna **Municípios com pontos** conta os municípios identificados com ao
menos um ponto cadastrado. **Coordenadas oficiais** conta as posições
publicadas pela fonte, inclusive as de precisão reduzida. **Coordenadas
estimadas** conta as posições inferidas por quilometragem, endereço ou outra
referência espacial. **Sem coordenadas** conta os pontos sem latitude ou
longitude cadastrada. Posições conflitantes continuam identificadas no
detalhe do estado.

A esfera vem dos vínculos vigentes de órgão fiscalizador. Na ausência deles,
usa a esfera da fonte oficial que cadastrou o ponto. **Inmetro comprova
metrologia, não esfera de fiscalização**. Também não se infere esfera pelo
prefixo BR/rodovia. Distrital entra em estadual. Esferas divergentes e cadastros
sem comprovação ficam na coluna “Sem classificação”, sem duplicar contagens.
**Zero indica falta de cadastro nesta base, não inexistência de radares.**

O detalhe do estado mostra municípios, órgãos/publicadores, fontes e uma lista
paginada de pontos (100 por página), com a qualidade das coordenadas e links
para o detalhe de cada radar. **Ver leituras desta UF** abre os leitores
filtrados pela sigla do estado.
As listas de fontes e órgãos podem incluir o mesmo ponto em mais de uma origem.

Em **Status das leituras**, abra os menus aninhados de Brasil (federal),
estados e municípios. Dentro de cada localidade ficam os órgãos e seus
leitores. A busca aceita siglas de UF, municípios, fontes e situações. Os
contadores **OK**, **com erro**, **pendentes** e **desativados** filtram
os leitores do grupo clicado e respeitam o texto da busca. Pendentes
incluem, por exemplo, leitores ainda sem coleta, leituras atrasadas e
leituras com rejeições. **Só com erro** seleciona as falhas no Brasil.
**Limpar filtros** restaura a lista e as caixas que estavam abertas.
Leitores desativados e fora da agenda automática continuam na lista, com o
último estado e a última tentativa. No campo `resumo` de
`/api/v1/status/leituras` eles contam em `desativado` e `fora_da_agenda`;
os demais contam pelo estado da última leitura. `atencao` também vem
verdadeiro quando a leitura está atrasada.
[Leituras das fontes](https://servidor3.lucas.inf.br/openclaw/radar/status.html#leituras)

**Fonte alternativa em uso** fica em **Pendentes**. Quando a planilha
do PNCV está indisponível, o sistema identifica se há uma leitura válida
do DNIT Multas dentro do intervalo de coleta. A última leitura bem-sucedida
da planilha mantém a data original. Consulte os equipamentos no leitor
do DNIT Multas. Se ambos falharem, o painel mostra o erro. Veja os
[critérios da contingência](DNIT_EQUIPAMENTOS_COMPLEMENTO.md#indisponibilidade-da-planilha-pncv).

**Fontes auxiliares** separa as leituras nacionais do OpenStreetMap e do
Recurso de Multa das coletas por UF. As nacionais mostram intervalo, última
tentativa, último sucesso, posições aceitas e links da fonte. O resultado
`documentado` indica que as evidências estão disponíveis para
[cruzamento](CONFIGURACAO.md#cruzamento-nacional-de-fontes-auxiliares).
O MapaRadar
mostra a última tentativa, a última leitura bem-sucedida, a próxima coleta
prevista, contagens por categoria, URLs e histórico recente. O rodízio consulta
uma UF a cada 53 minutos pelo `cron tick` já instalado. Os marcadores ficam
disponíveis para conferência local. Os totais da cobertura usam o cadastro
publicado.

O modo público mostra última tentativa, último sucesso (incluindo “sem
alteração”), agendamento, intervalo, atraso, código HTTP, contagens e
links oficiais do catálogo. Inclui leitores ainda sem histórico.

**Diagnóstico da equipe** abre o painel com uma sessão de moderador ou
administrador. Mostra as mensagens de erro e os endereços configurados
ou efetivamente usados. O diário complementa a última tentativa quando
o ID da execução coincide com o do banco. Se a sessão expirar, o painel
mostra as informações públicas e oferece o link para entrar novamente.
[Diagnóstico da equipe](https://servidor3.lucas.inf.br/openclaw/radar/status.html?diagnostico=1#leituras)

Abrir ou atualizar a página consulta o histórico armazenado pela API.

O painel pede JSON por padrão. Todas as rotas também oferecem NDJSON, XML,
TXT delimitado, EDIFACT e DIF pelo parâmetro `formato`.
Veja o [contrato de saída](API_E_EXPORTACAO.md#formatos-de-exportação).

| Rota GET ou POST | Resultado |
|---|---|
| `/api/v1/status/estados` | 27 UFs, totais nacionais, sem UF e critério |
| `/api/v1/status/estados/{uf}` | Estado, municípios, órgãos, fontes e pontos |
| `/api/v1/status/leituras` | Leituras públicas das fontes oficiais e status das fontes auxiliares por UF |
| `/api/v1/status/coletores` | Diagnóstico técnico, com sessão ou token de moderador ou administrador |
| `/api/v1/atualizacoes/status` | Relatório consolidado, com a mesma credencial |

Use `api.pse?rota=/api/v1/status/estados/TO`. O detalhe aceita `limite=0`
para todos os pontos após `depois`. Valores positivos seguem o teto da
instância, por padrão 200, e valores acima do teto retornam HTTP 422. Passe
o valor opaco e assinado de `proximo_depois` em `depois` para continuar a
paginação na mesma UF. Omita `depois` na primeira página. Se vier
`exige_chave`, solicite a chave antes de prosseguir.
O campo vem nulo na última página. As respostas do painel usam
`Cache-Control: no-store`. As rotas protegidas retornam HTTP 401 sem
credencial. [Relatórios de atualização](RELATORIOS_ATUALIZACOES.md)

O instalador existente publica os dois HTMLs, CSS, JavaScript e implementação
da API, preservando configuração, banco e rotinas específicas do servidor.
Não precisa nova tabela, novo cron ou dependência em produção.
Os testes do Actions cobrem classificação, identidade, remoções, paginação,
leitores sem coleta/com erro e navegação em Chromium e Firefox, nas telas larga
e estreita. Firefox com tela estreita é teste Gecko; não emula Firefox Android.

## Leituras documentais e rejeições antigas (24/10/2026)

O status consultado no servidor mostrava 50 recursos: 48 leituras sem erro e
2 erros `lote_sem_registros_validos`, em Boa Vista e STTU Natal. O OSM aparecia
adicionalmente como nunca coletado, mas está desativado. A PRF constava como
leitura OK com 16 linhas rejeitadas, entre 1.591 recebidas.

Boa Vista, Natal, Joinville (estudos), Belém (portarias), Macapá, Cuiabá,
DER-AL, Detran-AC e Teresina eram leitores de documentação na data da revisão.
As páginas documentais são validadas e os registros ficam preservados, com resultado `documentado`,
zero radares criados e integração ainda pendente. Uma repetição documental
mantém o aviso **Cadastro de radares pendente**. Erros HTTP, títulos de erro
mesmo com HTTP 200, página desconhecida ou extração vazia continuam falhando;
nenhum snapshot de radares é publicado por esses leitores.

A PRF publica 16 registros inoperantes sem IDENTIFICADOR nem GPS, mas com
código em EQUIPAMENTO. Esse código é aceito como identificador administrativo,
sem preencher série ou posição. A leitura atual de 1.591 registros foi
validada pela API em banco temporário: 1.591 aceitos, zero rejeições.
O portal atual de Natal também foi lido pela API: documentação aceita, sem
publicar radar. Boa Vista foi verificada por fixture da notícia; o download
dessa origem retornou 503 neste ambiente, enquanto a tentativa registrada
no servidor tinha HTTP 200.

O `instalar-servidor3.sh` atualizado do repositório privado executa pela API
`ferramenta reprocessar_fontes_corrigidas` após aplicar os fontes. A operação
reconhece as fontes afetadas, confere o hash e reprocessa somente o necessário
no cache original local. Não usa rede, não remove histórico de rejeições e
não recria pontos já vinculados. Repetir é idempotente. Se o cache estiver
inexistente ou inválido, informa a pendência/erro no JSON e no log; não inventa
uma coleta bem-sucedida. A coleta normal também pode reaproveitar o mesmo
arquivo para recuperar as rejeições da PRF, após a correção do parser.


## Recoletas e histórico de atualizações

`IDENTIDADE_COLETA_PONTO` tem chave primária composta por fonte e chave da
observação e aponta para um único ponto. No Inmetro, a observação é reconhecida
pela série, UF, município e endereço. Na ANTT, a identificação usa UF,
município, rodovia, km, coordenadas, pista e sentido publicado. No Inmetro, um
endereço que publica rodovia, km, município e estado por extenso pode confirmar
o município no IBGE. Nesses casos, o número Inmetro, a série e o local
confirmado identificam o ponto mesmo com grafias diferentes do endereço. As velocidades,
certificados e concessionárias ficam no histórico de alterações.

A inicialização executada pelo instalador recupera as repetições antigas uma
vez, mesmo com `--sem-reprocessamento`. A operação usa uma transação e mantém
os registros de origem. As unificações são registradas na governança com a
regra `recoleta-exata-1`. Decisões de separação e coordenadas divergentes
impedem a consolidação automática. Uma chave histórica com destinos ainda
conflitantes exige revisão e a próxima coleta registra a pendência.
Em bases atualizadas anteriormente, o instalador aplica a regra
`recoleta-local-inmetro-1` aos locais confirmados pelo endereço. O campo de
UF do documento original continua disponível na publicação de origem.

O detalhe do ponto inclui `historico_atualizacoes`. O histórico público também
está em `/api/v1/radares/{id}/historico`. Cada atualização contém data, fonte,
valores anteriores e novos e referência ao registro que trouxe a mudança.
A recuperação recompõe o histórico disponível nos registros antigos do
Inmetro e da ANTT. Os aliases reúnem os eventos de seus pontos de origem.
O histórico começa nas publicações conservadas na base.

Trechos elegíveis usam UF, rodovia, limites de km, sentido, critério, vigências,
situação e fonte para reconhecer recoletas. Os vínculos em
`VINCULO_REGISTRO_TRECHO` conservam as publicações de cada trecho. As consultas
contam o cadastro canônico e mantêm as fontes de todas as versões vinculadas.
