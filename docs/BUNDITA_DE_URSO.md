# Bundita de Urso

O Bundita de Urso é o cadastro próprio de uma instalação do Bunda de Urso.
A equipe pode incluir uma vistoria, uma localização que conferiu em campo ou
informações coletadas por um sistema autorizado. Os registros ficam no mesmo
banco das coletas oficiais, com procedência de cadastro próprio. O motor
ativo vem do `radar.conf`. [Configuração do banco](CONFIGURACAO.md#configuração-do-banco)

## Como os dados entram

| Origem | Entrada | Como o Radar registra |
| --- | --- | --- |
| Cadastro próprio | `POST /api/v1/radares` com a chave de escrita em `X-Api-Token` | Usa a fonte Bundita de Urso e preserva os dados enviados. |
| Contribuição de uma pessoa | Formulário público ou `POST /api/v1/radares/submeter` | Usa a fonte de contribuições públicas. Cada cadastro novo aceito é marcado como colaborativo não verificado. |
| Posição enviada por outra instância | `POST /api/v1/intercambio/trocar` com token da rede | Aguarda revisão na fila do Traseiro de Urso. A publicação aprovada conserva a procedência da rede. |

No cadastro próprio e na contribuição pública, informe latitude e longitude
plausíveis ou município e via. Para publicar uma posição recebida pelo
Traseiro, a equipe verifica as coordenadas. Guarde um identificador estável
na origem quando o mesmo registro precisar ser atualizado. O Radar preserva
os campos ausentes e a procedência de cada dado.

## Cadastrar pela API autenticada

Em sua própria instalação, configure `[api] token_arquivo` no `radar.conf` e
guarde a chave nesse arquivo, dentro de `[dados] dir`. Forneça o valor à
integração como `BUNDITA_TOKEN`. O exemplo envia um registro de teste e usa
um endereço reservado para documentação.

```sh
curl --fail-with-body --request POST \
  'https://radar.example.org/api.pse?rota=/api/v1/radares' \
  -H "X-Api-Token: $BUNDITA_TOKEN" \
  -H 'Content-Type: application/json' \
  --data-binary '{"identificador":"vistoria-42","latitude":-23.5501,"longitude":-46.6301,"velocidade_geral":60}'
```

A API aceita um objeto ou um array de objetos. A resposta informa
`criados`, `atualizados`, `rejeitados` e os erros por item. O token de escrita
vem de `api.token_arquivo`. O painel e o intercâmbio têm credenciais próprias.
[Guia de configuração](CONFIGURACAO.md) · [Métodos da API](API_E_EXPORTACAO.md#get-e-post)

## Enviar e revisar uma contribuição

O formulário oferece um modo simplificado com latitude, longitude e
velocidade. O modo avançado aceita outros detalhes e permite informar
município e via quando faltam coordenadas. Depois de enviar, guarde o
protocolo para acompanhar a fila. A consulta ao protocolo depende da política
de acesso da instância. Quando a consulta está autorizada e o processamento
termina com sucesso, o formulário pode mostrar o link do cadastro.
[Formulário](https://servidor3.lucas.inf.br/openclaw/radar/cadastro.html) · [Fila de cadastros](FILA_CADASTROS.md)

O painel de gestão permite à equipe verificar, editar ou remover
contribuições conforme as permissões do usuário. Se existir um cadastro
oficial compatível, o sistema sugere a correspondência para revisão.
A decisão preserva o histórico e a referência às fontes.
[Governança](GOVERNANCA.md) · [Cruzar com fontes oficiais](CRUZAMENTOS.md)

## Trocar dados entre instalações

Para sincronizar com outra instalação, use o Traseiro de Urso. A equipe
receptora revisa os pontos recebidos no painel da rede. Sistemas de terceiros
podem implementar o protocolo de intercâmbio numa instância autorizada.
[Guia do Traseiro](TRASEIRO_DE_URSO.md) · [Protocolo de Intercâmbio de Instâncias](INTERCAMBIO_INSTANCIAS.md)
