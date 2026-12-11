# Bundita de Urso

O Bundita de Urso recebe os cadastros que pessoas fazem no formulário público
**Cadastrar radar**. O mapa usa roxo para esses pontos. Importações
autenticadas e fontes externas, como o MapaRadar, preservam sua origem e têm
identificação própria. O motor ativo vem do `radar.conf`.
[Configuração do banco](CONFIGURACAO.md#configuração-do-banco)

## Como os dados entram

| Origem | Entrada | Como o Radar registra |
| --- | --- | --- |
| Importação autenticada | `POST /api/v1/radares` com a chave de escrita em `X-Api-Token` | Preserva os dados enviados na fonte de importação da instalação. |
| Bundita de Urso | Formulário público, que envia a `POST /api/v1/radares/submeter` | Cada cadastro novo aceito é marcado como colaborativo não verificado. |
| Posição enviada por outra instância | `POST /api/v1/intercambio/trocar` com token da rede | Aguarda revisão na fila do Traseiro de Urso. A publicação aprovada conserva a procedência da rede. |

Na importação autenticada e no formulário público, informe latitude e longitude
plausíveis ou município e via. Para publicar uma posição recebida pelo
Traseiro, a equipe verifica as coordenadas. Guarde um identificador estável
na origem quando o mesmo registro precisar ser atualizado. O Radar preserva
os campos ausentes e a procedência de cada dado.

## Importar dados pela API autenticada

Em sua própria instalação, configure `[api] token_arquivo` no `radar.conf` e
guarde a chave nesse arquivo, dentro de `[dados] dir`. Forneça o valor à
integração como `RADAR_TOKEN_ESCRITA`. O exemplo envia um registro de teste e usa
um endereço reservado para documentação.

```sh
curl --fail-with-body --request POST \
  'https://radar.example.org/api.pse?rota=/api/v1/radares' \
  -H "X-Api-Token: $RADAR_TOKEN_ESCRITA" \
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
