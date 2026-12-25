# Cruzar novamente contribuições com fontes oficiais

Depois de importar uma fonte nova ou atualizá-la, entre no painel de gestão como
moderador ou administrador. Abra **Cruzamentos → Cruzar todos os cadastros ativos**,
ou abra uma contribuição em **Radar → Cruzar com fontes oficiais**. Não precisa
reenviar o cadastro nem desfazer sua verificação manual.

O cruzamento em lote do painel percorre os envios do formulário público
do Bundita de Urso. As coletas do MapaRadar fazem seu próprio cruzamento
automático e registram as sugestões no detalhe dos pontos.

A busca usa as fontes oficiais já importadas no banco local e o raio configurado
em `radar.conf`, seção `governanca`, chave `raio_correspondencia_m`. Não consulta a
internet nem exige IA. Somente registros com cadeia documental de fonte oficial
são candidatos. Fontes sem município, via ou velocidade continuam na comparação;
dados ausentes não são tratados como iguais. Cadastros sem coordenadas são
indicados para revisão manual. Removidos e desabilitados ficam fora da busca.

O resultado informa o cadastro oficial, fonte, distância, rodovia, quilômetro e
divergências de localização cadastral ou velocidade comparável. Proximidade gera
sugestão, inclusive se houver vários candidatos ou conflitos. Não confirma
automaticamente identidade de aparelho, número de série ou certificado Inmetro.
A verificação manual e os campos do cadastro permanecem como estavam.
Se as coordenadas mudarem e o par sair do raio configurado, ou se a fonte
for removida/desabilitada, a sugestão antiga continua no histórico, mas fica
indisponível para confirmação. A distância exibida usa as coordenadas atuais.

Ao conferir as evidências, **Usar cadastro oficial** mantém o ponto oficial no
mapa e retira a contribuição duplicada da consulta pública por remoção lógica;
os registros de origem e o histórico da contribuição permanecem. **Manter
contribuição** conserva o colaborativo e oculta o ponto oficial correspondente,
exigindo justificativa. Recruzar não desfaz nem reabre decisões anteriores.

## Desempate automático do MapaRadar

Regra aprovada pelo responsável em 24/12/2026 e ampliada em 25/12/2026.
Uma sugestão entre um ponto que só tem o MapaRadar como fonte e um ponto
oficial é resolvida sozinha, a favor do oficial, quando tudo isto vale:

1. O oficial está a até 30 m. Outros oficiais por perto não impedem.
2. A posição do oficial tem qualidade `oficial`: foi publicada pelo órgão,
   não inferida nem estimada.
3. Os dois pontos têm o mesmo município e ao menos um tipo de radar em comum.
4. Cada ponto oficial esconde um marcador só. Registros oficiais unificados
   contam como um. Oficial que já teve uma correspondência decidida, por
   pessoa ou pela regra, não esconde outro.
5. Não há contribuição de outra origem, como a do formulário, a até 30 m do
   oficial.

Os pares que passam nos critérios 1 a 3 e 5 são percorridos do mais próximo
para o mais distante. Cada marcador fica com o primeiro oficial ainda livre.
Onde há mais marcadores do que cadastros oficiais, os que sobram continuam
no mapa, como sugestão. Marcador que não passa nos critérios não ocupa o
oficial.

A primeira versão exigia um único oficial em 150 m. Na base de produção de
25/12/2026 isso deixava de fora 2.681 marcadores a até 30 m de um oficial,
quase sempre porque o mesmo local aparece em mais de um cadastro: vários
registros do mesmo órgão, ou dois órgãos listando o mesmo radar. A regra
só esconde o marcador; não diz qual dos cadastros oficiais é o dele nem
unifica os oficiais entre si.

A sugestão passa a `oficial_vence`, resolvida por `Desempate automático`,
com o motivo e a distância. O ponto do MapaRadar é **desabilitado**, não
removido: sai da consulta pública e da contagem, e seus registros de origem
e seu histórico ficam na base. **Verificar**, no painel de gestão, devolve o
ponto ao mapa, e a regra não volta a escondê-lo, porque só age sobre
sugestões ainda sem decisão. Uma decisão humana anterior nunca é reaberta.

Tudo que não passa nos critérios continua como sugestão para revisão.
Proximidade sozinha segue sem provar identidade.

A regra roda ao fim de cada leitura do MapaRadar; o resultado da leitura
informa `desempatados`. A avaliação cobre os municípios inteiros dos pontos
lidos, para o resultado não depender do lote. Para ver ou aplicar o efeito
na base inteira de uma vez, como root:

```bash
python3 /var/www/html/openclaw/radar/api.pse ferramenta desempatar_maparadar
python3 /var/www/html/openclaw/radar/api.pse ferramenta desempatar_maparadar --aplicar
```

Sem `--aplicar` o comando só simula e informa quantos pares seriam
resolvidos e por que os demais ficaram de fora; `--pares` lista cada par.
O motivo informado para um marcador é o do oficial mais próximo dele:
`sem_oficial_no_raio`, `sem_sugestao_pendente`,
`oficial_com_decisao_anterior`, `oficial_com_outra_contribuicao`,
`posicao_oficial_nao_publicada`, `municipio_diferente`, `tipo_diferente` ou
`oficial_com_outro_marcador`.
Com `--aplicar`, grava um backup em `<dados.dir>/backups/desempate/` antes.

## API

As operações passam por `web/api.pse` e exigem sessão ou token com escopo
`moderador` ou `admin`:

- `POST /api/v1/gestao/radar/{id}/cruzar`, corpo `{}`: recruza uma contribuição
  ativa, verificada ou não, e retorna `resultado` e `radar` atualizado.
- `POST /api/v1/gestao/cruzamentos`, corpo `{}`: inicia uma passagem pelas
  contribuições ativas do Bundita de Urso, em lotes de até 20. Retorna `resultado.resultados`,
  `processados`, `ate_id` e `proximo_cursor`. Enquanto houver cursor, envie
  `{"cursor": <proximo_cursor>, "ate_id": <ate_id>}`. Valores positivos de
  `limite` vão de 1 a 20. Use `limite=0` para cruzar todos os itens restantes
  até `ate_id` na mesma chamada. IDs novos acima de `ate_id` ficam para a
  próxima execução. O painel continua enviando lotes curtos.
- `POST /api/v1/gestao/correspondencias/{id}`: confirma a decisão revisada,
  usando `status` igual a `oficial_vence` ou `colaborativo_vence` e `motivo`.

Cada radar conferido registra o resultado na auditoria existente. O lote faz
chamadas curtas com progresso e permite parar entre chamadas. Se houver falha,
os cadastros já conferidos permanecem salvos; repetir não duplica sugestões.
No esquema legado, a sugestão pendente é armazenada com status `corroborado` e
`resolvido_em` vazio. O painel a exibe como **aguardando revisão**; esse estado
não torna a contribuição oficial. Não há mudança de esquema nem novo cron.

## Validação

`tests/test_desempate_maparadar.py` cobre cada critério do desempate, a
simulação, a preservação de decisões humanas, a ingestão e a ferramenta.
`tests/test_cruzamentos.py` cobre fonte importada depois da verificação, fontes
sem cadeia oficial, candidatos ambíguos, divergências, preservação de decisões,
remoção lógica, permissões e paginação. `tests/e2e/gestao.spec.cjs` exercita os
botões reais, o menu, confirmação e falhas da API em Chromium e Firefox no
workflow de navegadores, em desktop e tela estreita.
