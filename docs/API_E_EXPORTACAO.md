# API de consulta e exportação

A API pública permite consultas pontuais e uso em programas particulares e
pequenas aplicações com baixo volume diário. Considere o volume agregado de
todos os usuários e reutilize resultados recentes. Cada consulta lê a base
local, sem disparar coletas em portais externos.

Para sistemas complexos, navegação contínua, serviços com vários usuários ou
consultas em grande volume, [solicite uma chave de leitura](https://servidor.lucas.inf.br/site/contato).
É proibido reconstruir a base por paginação
ou por varreduras geográficas, mesmo que cada consulta seja pequena.

Após abusos, encerramos a distribuição da base completa. Vamos bloquear
acessos abusivos e denunciar os casos documentados aos provedores dos IPs de
origem para que apurem possíveis violações contratuais. **Se os abusos
continuarem, encerraremos o acesso público à API.** Nesse caso, as integrações
deverão usar uma [instância própria](../README.md#instalação-e-operação).

[Desenvolvedores](https://servidor3.lucas.inf.br/openclaw/radar/desenvolvedores.html) · [Política de uso](https://servidor3.lucas.inf.br/openclaw/radar/politica-de-uso.html) · [Licença dos dados](../LICENSE-DATA.md)

**Endereço da API:** <https://servidor3.lucas.inf.br/openclaw/radar/api.pse>

**Ajuda gerada pelo próprio código:**
<https://servidor3.lucas.inf.br/openclaw/radar/api.pse?rota=/api/v1/ajuda&formato=json>

Na entrada CGI, use `rota` na URL. Em POST, a API também aceita `rota`
no corpo quando a URL não especifica um caminho.

## GET e POST

As consultas aceitam GET com parâmetros na URL ou POST com parâmetros na
URL, em um objeto JSON ou em um formulário `application/x-www-form-urlencoded`.
Quando o mesmo filtro vem nos dois lugares, vale o corpo do POST.

```sh
curl --fail 'https://servidor3.lucas.inf.br/openclaw/radar/api.pse?rota=/api/v1/atualizacoes' \
  --data-urlencode 'fonte_id=24' --data-urlencode 'limite=10'
```

Os métodos originais continuam selecionando a operação nas rotas que
servem tanto para consulta quanto para escrita. Em `/api/v1/gestao/bloqueios`,
GET lista os bloqueios e POST cadastra um bloqueio. Para listar via POST,
envie `X-Radar-Metodo: GET`. Use o mesmo cabeçalho para consultar `/api/v1/radares`
via POST quando o cliente também envia `X-Api-Token`.

Clientes limitados a GET e POST podem indicar a operação original no
cabeçalho `X-Radar-Metodo`. Use `POST`, `PUT`, `PATCH` ou `DELETE`
conforme a ajuda da rota. Para escrita via GET, envie
`Content-Type: application/json` e os parâmetros no corpo JSON. Esse
modo requer um cliente que envie corpo em GET, como `curl`. Use as mesmas
credenciais e permissões da operação original. Envie senhas e chaves nos
campos ou cabeçalhos previstos para a operação.

O exemplo abaixo executa uma etapa do cruzamento em lote via GET com uma
credencial de moderador.

```sh
curl --fail --request GET \
  'https://radar.example.org/api.pse?rota=/api/v1/gestao/cruzamentos' \
  -H 'X-Radar-Metodo: POST' -H 'Content-Type: application/json' \
  -H "X-Api-Token: $RADAR_TOKEN" --data-binary '{"limite":1}'
```

```sh
curl --fail --request POST \
  'https://radar.example.org/api.pse?rota=/api/v1/gestao/radar/P-604' \
  -H 'X-Radar-Metodo: GET' -H "X-Api-Token: $RADAR_TOKEN"
```

A ajuda da API lista os métodos originais em `endpoints` e
`endpoints_administrativos`. O campo `metodos_transporte` inclui os
métodos aceitos com o cabeçalho de seleção.

## Consulta rápida de radares

[Exemplo em JSON](https://servidor3.lucas.inf.br/openclaw/radar/api.pse?rota=/api/v1/radares&lat=-16.32712&lon=-51.35782&raio=2000&formato=json)
· [NDJSON](https://servidor3.lucas.inf.br/openclaw/radar/api.pse?rota=/api/v1/radares&lat=-16.32712&lon=-51.35782&raio=2000&formato=ndjson)
· [XML](https://servidor3.lucas.inf.br/openclaw/radar/api.pse?rota=/api/v1/radares&lat=-16.32712&lon=-51.35782&raio=2000&formato=xml)
· [TXT](https://servidor3.lucas.inf.br/openclaw/radar/api.pse?rota=/api/v1/radares&lat=-16.32712&lon=-51.35782&raio=2000&formato=txt)

```sh
curl --fail --get 'https://servidor3.lucas.inf.br/openclaw/radar/api.pse' \
  --data-urlencode 'rota=/api/v1/radares' \
  --data-urlencode 'lat=-16.32712' \
  --data-urlencode 'lon=-51.35782' \
  --data-urlencode 'raio=2000' \
  --data-urlencode 'formato=json'
```

`lat` e `lon` são graus decimais WGS84. `raio` está em **metros**: `2000` significa
2 km. O raio padrão é de 1.000 metros. O teto público inicial é 100 km. Com chave, o máximo é 1.000 km.
Use ponto decimal nas consultas. As vírgulas aceitas pelo formulário não mudam
o contrato desses parâmetros da API.

## Endpoints de leitura

| Endpoint em `rota` | Uso |
| --- | --- |
| `/api/v1/radares` | Radares em torno de latitude/longitude, com raio e filtros. |
| `/api/v1/interface` | Configuração pública do mapa, limites e validade do cursor. |
| `/api/v1/radares/{id}` | Detalhe de um ponto, por exemplo `P-604`. |
| `/api/v1/radares/busca` | Busca cadastral por UF, município ou rodovia, sem exigir GPS. |
| `/api/v1/equipamentos/{id}` | Equipamento físico, por exemplo `E-604`. |
| `/api/v1/fontes` e `/api/v1/fontes/{id}` | Fontes e recursos de origem. |
| `/api/v1/atualizacoes` | Histórico das execuções de coleta. |
| `/api/v1/operacoes` | Operações de fiscalização publicadas. |
| `/api/v1/trechos` | Trechos elegíveis para fiscalização portátil. |
| `/api/v1/trafego` | Observações de tráfego; velocidade observada não é limite da via. |
| `/api/v1/status` | Estado da base, versão e cobertura. |
| `/api/v1/ajuda` | Parâmetros, campos, formatos e erros, gerados do código. |
| `/api/v1/status/estados` e `/api/v1/status/estados/{uf}` | Contagens e detalhes por estado. |
| `/api/v1/status/leituras` | Status público das fontes oficiais, com datas, contagens e links de publicação. |
| `/api/v1/status/coletores` | Diagnóstico de leitores com credencial de moderador. |
| `/api/v1/atualizacoes/status` | Relatório consolidado com credencial de moderador. |
| `/health/live` e `/health/ready` | Sinais de vida e prontidão. `live` informa `versao_api` e `revisao`, o commit gravado pelo instalador; `revisao` vem nulo fora de uma instalação. |

O equipamento em JSON inclui `situacao_metrologica_atual`, calculada pelas
verificações publicadas, e mantém as situações operacionais nas instalações.
O detalhe do ponto inclui `localizacao.fonte_posicao` quando há uma estimativa
com referência rastreável, como um arquivo de endereços do IBGE.

Em `fontes`, cada recurso do ponto ou trecho aparece uma vez, representado pelo artefato
mais recente. Os campos numéricos `recurso_id` e `artefato_id` identificam o
recurso e o arquivo. `id` continua identificando a fonte. A lista é ordenada pela última
confirmação bem-sucedida do artefato. `ultima_coleta` é a maior dessas
datas. `dados_por_fonte` conserva as publicações e evidências históricas.

Os IDs dependem da base consultada; os exemplos não reservam um ID específico.

### Parâmetros de `/radares`

| Parâmetro | Significado |
| --- | --- |
| `lat`, `lon` | Obrigatórios; latitude -90..90, longitude -180..180. |
| `raio` | Inteiro em metros. Consulte `raio_publico_m` na interface. |
| `formato` | `json`, `ndjson`, `xml`, `txt`, `dif`, `edi` ou `edifact`. Padrão `json`. |
| `limite` | Use `0` para todos os resultados a partir do cursor. Valores positivos de 1 a 200 seguem o teto da instância. Padrão 100. |
| `cursor` | Cursor devolvido na página anterior. Acima do limite público, exige uma chave de leitura autorizada. |
| `uf` | Sigla, por exemplo `GO`. |
| `municipio_ibge` | Código IBGE do município, com 7 dígitos. |
| `rodovia` | Código da via, por exemplo `GO-060` ou `BR-277`. |
| `tipo_radar` | Tipo cadastrado: `fixo`, `portatil`, `movel`, `desconhecido`. |
| `sentido` | Código cadastrado do sentido. |
| `modalidade` | Código cadastrado da modalidade de fiscalização. |
| `fiscalizacao_pontual` | Booleano; registros sem essa informação ficam fora do filtro explícito. |
| `incluir_inativos` | Booleano; padrão `false`. |
| `incluir_operacoes` | Booleano; padrão `true`. |
| `incluir_trechos` | Booleano; padrão `false`; devolve coleção separada. |
| `delimitador` | Um caractere, somente no TXT; padrão `\|`. |

Use `true`/`false` nos parâmetros booleanos. A ajuda pública informa os domínios
e a lista completa das opções de cada endpoint.

### Busca sem coordenadas

Use `/api/v1/radares/busca` para consultar
cadastros sem GPS. Ao filtrar por UF, informe também `rodovia` ou `municipio_ibge`. Para a UF inteira, use uma chave.

```sh
curl --fail --get 'https://radar.example.org/api.pse' \
  --data-urlencode 'rota=/api/v1/radares/busca' \
  --data-urlencode 'uf=GO' \
  --data-urlencode 'rodovia=BR-060' \
  --data-urlencode 'limite=200' \
  --data-urlencode 'formato=json' \
  --output goias-pagina-1.json
```

## Formatos de exportação

Todas as rotas da API aceitam os seis formatos, inclusive saúde, interface,
histórico, status, cadastro, ingestão, gestão e intercâmbio. Há sete valores
porque `edi` e `edifact` produzem o mesmo formato. Sem `formato`, a saída é
JSON. Por exemplo, `api.pse?rota=/api/v1/interface&formato=xml` devolve os
limites públicos em XML.

O parâmetro escolhe apenas a **resposta**. Continuam valendo a autenticação,
os limites, a paginação e o tipo de conteúdo exigido para a **entrada**.
Use a URL para escolher a saída quando o corpo for uma lista ou um documento
do protocolo de rede. Em consultas POST, o parâmetro no objeto ou formulário
tem precedência sobre a URL. O serviço valida a escolha antes de executar
qualquer escrita. O intercâmbio automático entre instâncias continua pedindo
JSON por padrão.

Cada leitura devolve ao programa colunas e valores. Os serializadores da
aplicação montam o arquivo ou a mensagem sem consultas complementares.

| `formato` | Content-Type | Estrutura de `/radares` |
| --- | --- | --- |
| `json` | `application/json; charset=utf-8` | Envelope com metadados e `resultado.pontos`. |
| `ndjson` | `application/x-ndjson; charset=utf-8` | Uma linha de metadados, um ponto por linha e uma linha de fechamento. |
| `xml` | `application/xml; charset=utf-8` | Raiz `radar_brasil`, metadados e `resultado/pontos/ponto`. |
| `txt` | `text/plain; charset=utf-8` | Uma linha por ponto; 32 colunas fixas, sem cabeçalho, delimitador configurável. |
| `dif` | `text/plain; charset=utf-8` | Data Interchange Format; mesmas 32 colunas do TXT. |
| `edi` ou `edifact` | `application/EDIFACT; charset=utf-8` | Mensagem no perfil bilateral EDIFACT do projeto. São aliases. |

A exportação mantém dados estruturados de equipamento, faixas, velocidades,
fontes e documentos. Um ponto pode conter mais de um equipamento: não trate a
contagem de linhas de pontos como número de instrumentos físicos.

### Objetos sem tabela própria

Na interface, saúde, gestão, status, histórico, fontes, intercâmbio, recibos e
erros, JSON preserva o objeto e NDJSON o representa em uma linha. Em XML,
a raiz é `radar_brasil`. Uma chave inadequada como nome de elemento XML,
por exemplo uma URL, aparece em `<campo chave="...">`.

Para esses objetos, TXT, DIF e EDIFACT compartilham três colunas.
`caminho` usa JSON Pointer, com índices a partir de zero, `~0` para til
e `~1` para barra. `tipo` distingue texto, inteiro, real, booleano, nulo,
lista vazia e objeto vazio. `valor` traz o dado. Por exemplo, o TXT de
`/health/live` é `/status|texto|live`. A ajuda mantém o texto legível e usa
linhas de texto no DIF e segmentos FTX no EDIFACT. As rotas com tabela
própria conservam suas colunas indicadas na ajuda.

### JSON

Dados estão em `resultado.pontos`; os demais campos descrevem a consulta, a base,
a paginação e a cobertura. Campos ausentes usam `null` quando apropriado.

```sh
curl --fail --get 'https://servidor3.lucas.inf.br/openclaw/radar/api.pse' \
  --data-urlencode 'rota=/api/v1/radares' \
  --data-urlencode 'lat=-16.32712' --data-urlencode 'lon=-51.35782' \
  --data-urlencode 'raio=2000' --data-urlencode 'formato=json' \
  --output radares.json
```

### NDJSON: como ler corretamente

Em `/api/v1/radares` e `/api/v1/radares/{id}`, **cada linha é um JSON completo**.
O arquivo inteiro não é um único array JSON. Exemplo reduzido da estrutura:

```ndjson
{"tipo_registro":"meta","sucesso":true,"resultado":{"retornados":1,"proximo_cursor":null,"status":"parcial"},"base":{},"cobertura":{}}
{"tipo_registro":"ponto_fiscalizacao","id":"P-123","localizacao":{"latitude":-16.32712,"longitude":-51.35782},"equipamentos":[]}
{"tipo_registro":"fechamento","retornados":1}
```

- `meta`: consulta, versão, cobertura, base e `resultado.proximo_cursor`.
- `ponto_fiscalizacao`: um radar/ponto por linha, com suas coleções internas.
- `fechamento`: número de pontos efetivamente devolvidos nesta página.

Mesmo uma página sem pontos tem as linhas `meta` e `fechamento`. Ao juntar
páginas, haverá um par de metadados/fechamento por página. O consumidor distingue
as linhas por `tipo_registro`.

```sh
curl --fail --get 'https://servidor3.lucas.inf.br/openclaw/radar/api.pse' \
  --data-urlencode 'rota=/api/v1/radares' \
  --data-urlencode 'lat=-16.32712' --data-urlencode 'lon=-51.35782' \
  --data-urlencode 'raio=2000' --data-urlencode 'formato=ndjson' \
  --output radares.ndjson
```

Leitura em Python, sem carregar todas as linhas na memória do consumidor:

```python
import json

with open("radares.ndjson", encoding="utf-8") as arquivo:
    for linha in arquivo:
        registro = json.loads(linha)
        tipo = registro.get("tipo_registro")
        if tipo == "meta":
            proximo_cursor = registro["resultado"].get("proximo_cursor")
        elif tipo == "ponto_fiscalizacao":
            print(registro["id"], registro.get("localizacao"))
        elif tipo == "fechamento":
            print("Pontos nesta página:", registro["retornados"])
```

**Diferença importante entre endpoints:** a busca cadastral `/radares/busca` e os
endpoints tabulares como `/atualizacoes`, `/trechos` e `/operacoes` usam atualmente
NDJSON de envelope: uma linha JSON com a coleção dentro de `resultado`, em vez
de linhas `meta`/ponto/fechamento. Ajuda e status também serializam o objeto
inteiro em uma linha. Use o contrato do endpoint consultado ao escrever o leitor.

### XML

```sh
curl --fail --get 'https://servidor3.lucas.inf.br/openclaw/radar/api.pse' \
  --data-urlencode 'rota=/api/v1/radares' \
  --data-urlencode 'lat=-16.32712' --data-urlencode 'lon=-51.35782' \
  --data-urlencode 'formato=xml' --output radares.xml
```

O XML usa UTF-8, valores nulos como `xsi:nil="true"` e coleções aninhadas. Em
`/radares`, os pontos ficam em `resultado/pontos/ponto`. Não obtenha XML por
substituição de texto sobre JSON: use o serializador da API.

### TXT delimitado e importação em planilha

```sh
curl --fail --get 'https://servidor3.lucas.inf.br/openclaw/radar/api.pse' \
  --data-urlencode 'rota=/api/v1/radares' \
  --data-urlencode 'lat=-16.32712' --data-urlencode 'lon=-51.35782' \
  --data-urlencode 'formato=txt' --data-urlencode 'delimitador=;' \
  --output radares.txt
```

São **32 colunas, sem linha de cabeçalho**, com uma linha física por ponto:

- `\N` sem aspas representa nulo; a string literal `\N` vem entre aspas.
- Aspas internas são duplicadas; células contendo o delimitador ficam entre aspas.
- Quebras de linha internas são representadas por `\r` e `\n` literais.
- Coleções/objetos ficam em células com JSON compacto.

A ordem das colunas é fixa e está na tabela abaixo e na ajuda da API. Para
importar como CSV, use `formato=txt&delimitador=,` ou `;`, informando ao leitor
que não há cabeçalho. **Não existe `formato=csv` nem `formato=xlsx`** nesta API.
Salvar o TXT como `.csv` não muda as regras de nulos e células JSON.

| Posição | Coluna | Significado |
| --- | --- | --- |
| 1 | `id` | Identificador canonico do ponto (PK da API). |
| 2 | `tipo_registro` | Sempre 'ponto_fiscalizacao'. |
| 3 | `situacao_operacional` | Estado operacional (nao e validade metrologica). |
| 4 | `latitude` | Latitude WGS84 (graus). |
| 5 | `longitude` | Longitude WGS84 (graus). |
| 6 | `distancia_metros` | Distancia calculada ao ponto consultado (Haversine). |
| 7 | `precisao_metros` | Precisao declarada da posicao, em metros. |
| 8 | `uf` | Sigla da UF. |
| 9 | `municipio` | Nome do municipio. |
| 10 | `codigo_ibge` | Codigo IBGE (7 digitos) do municipio. |
| 11 | `via_codigo` | Codigo da via/rodovia. |
| 12 | `km` | Marcador quilometrico da via. |
| 13 | `tipo_pista` | Tipo de pista conforme a fonte. |
| 14 | `tipos_radar_presentes_json` | JSON: tipos de radar presentes no ponto. |
| 15 | `fiscalizacao_pontual` | Triestado derivado: true/false/null. |
| 16 | `regimes_json` | JSON: regimes de fiscalizacao. |
| 17 | `faixas_json` | JSON: faixas de fiscalizacao. |
| 18 | `limites_velocidade_json` | JSON: limites de velocidade. |
| 19 | `equipamentos_json` | JSON: equipamentos instalados. |
| 20 | `operacoes_json` | JSON: operacoes publicadas. |
| 21 | `documentos_json` | JSON: documentos oficiais. |
| 22 | `fontes_json` | JSON: proveniencia/publicacao. |
| 23 | `conflitos_json` | JSON: conflitos entre fontes. |
| 24 | `confianca` | alta/media/baixa/conflitante/nao_avaliada. |
| 25 | `atualizacao_json` | JSON: marcos temporais de atualizacao. |
| 26 | `endereco_json` | JSON: endereco estruturado. |
| 27 | `organizacoes_json` | JSON: organizacoes e papeis. |
| 28 | `localizacao_metadados_json` | JSON: qualidade/metodo da posicao. |
| 29 | `observacoes` | Observacoes textuais. |
| 30 | `proveniencia_campos_json` | JSON: proveniencia por campo. |
| 31 | `estado_temporal_json` | JSON: inicio/inativacao/motivo/situacao original. |
| 32 | `quantidade_faixas_declarada` | Contagem agregada publicada (sem inventar faixas). |

### DIF e EDI/EDIFACT

Troque o parâmetro `formato` para `dif`, `edi` ou `edifact`:

```sh
curl --fail --get 'https://servidor3.lucas.inf.br/openclaw/radar/api.pse' \
  --data-urlencode 'rota=/api/v1/radares' \
  --data-urlencode 'lat=-16.32712' --data-urlencode 'lon=-51.35782' \
  --data-urlencode 'formato=dif' --output radares.dif
```

DIF tem cabeçalho de tabela e mantém nulos por `NA`. EDI/EDIFACT usa o perfil
bilateral definido em [seu serializador](../core/serializers/edifact_ser.py), com
campos e escapes específicos. Integrações EDIFACT precisam combinar esse perfil
com o consumidor. Para paginação, processe cada documento; concatenar arquivos
DIF/EDIFACT completos não produz automaticamente uma única tabela/mensagem válida.

## Atribuição

A compilação do projeto segue a [CC BY 4.0](../LICENSE-DATA.md). Preserve a
atribuição ao Bunda de Urso e às fontes, seus links e a indicação de alterações.
O acesso não concede permissão irrestrita para redistribuir conteúdo de
terceiros. Verifique os termos por origem, inclusive para uso comercial.
Os [termos do MapaRadar](https://maparadar.com/termos.html) restringem a
redistribuição em aplicativos e APIs mesmo sem fins lucrativos. Confira também
a [atribuição do OpenStreetMap](https://www.openstreetmap.org/copyright). O uso do código
permanece sujeito à [licença do software](../LICENSE).

## Limites da instância

Veja a política e o guia em `/api/v1/ajuda`. Consulte `resultado` em
`/api/v1/interface` para conhecer `limite_consulta`, `cursor_publico_max`,
`raio_publico_m`, `cursor_ttl` e `timeout_consulta_segundos`.

O orçamento depende do volume entregue, raio, paginação e abrangência da busca.
Ao receber HTTP 429, interrompa os pedidos pelo número de segundos em
`Retry-After`. Reincidência pode causar HTTP 403. O JSON informa
`erro.codigo`, `erro.mensagem` e `erro.politica_url`.
[Configuração do controle](CONFIGURACAO.md#política-de-acesso-da-instância-pública)

## Leitura com Bearer na sua instância

Se o operador configurou [o Bearer de leitura](CONFIGURACAO.md#uma-chave-bearer-por-integração),
envie a chave diretamente no cabeçalho de cada consulta GET ou POST.
Mantenha a chave fora da URL, do JavaScript público e do repositório.

```sh
curl -H "Authorization: Bearer $RADAR_BEARER" \
  "$RADAR_API?rota=/api/v1/radares/busca&uf=PR&limite=1"
```

Nas consultas sujeitas à política de leitura, um Bearer inválido recebe 401.
O operador pode definir rotas, filtros, formatos, prazos e cotas por chave.
Use a credencial inteira, inclusive o prefixo de identificação quando houver
(`minha-ia.<segredo>`). Uma consulta fora do escopo recebe 403. Respeite
`Retry-After` ao receber 429. O Bearer de leitura não substitui credenciais
de gestão, ingestão ou intercâmbio.

## Paginação e consultas sem teto

`limite=0` mantém todos os resultados a partir do cursor e respeita os filtros.
O orçamento inclui o custo de página grande e o volume entregue. Uma recusa
atinge a consulta inteira. Exemplo de recorte permitido em baixo volume
`rota=/api/v1/radares/busca&uf=GO&rodovia=BR-060&limite=0`.

Na primeira consulta omita `cursor`. Depois envie o valor opaco de
`resultado.proximo_cursor`, sem fazer aritmética. Em `status/estados/{uf}`
use `proximo_depois` como `depois`. Mantenha a rota, os filtros, o prefixo
de rede e o mesmo User-Agent. Com Bearer de leitura, mantenha a mesma chave
desde a primeira página e os mesmos filtros. Nesse caso, o IP e o User-Agent
podem mudar se o perfil permitir. Valores numéricos, adulterados ou vencidos
recebem HTTP 422. Reinicie a busca quando o cursor expirar (padrão de 5 minutos).
Se `exige_chave` for verdadeiro, use `X-Radar-Leitura` ou reinicie com um Bearer autorizado.
O deslocamento público máximo inicial é 400 registros. Acima dele a API
retorna HTTP 401 sem a chave. A chave não autoriza acesso à gestão.

O exemplo abaixo exporta o cadastro de Goiás de uma instância própria.
Preencha `RADAR_API` com o endereço completo da sua API e `RADAR_BEARER`
com uma chave autorizada para o recorte e a paginação do exemplo.

```python
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen

api = os.environ["RADAR_API"]
parametros = {"rota": "/api/v1/radares/busca", "uf": "GO", "limite": 200, "formato": "json"}

with open("goias.ndjson", "w", encoding="utf-8") as destino:
    while True:
        pedido = Request(api + "?" + urlencode(parametros),
                         headers={"Authorization": "Bearer " + os.environ["RADAR_BEARER"]})
        with urlopen(pedido, timeout=60) as resposta:
            pagina = json.load(resposta)
        if not pagina.get("sucesso"):
            raise RuntimeError(pagina.get("erro"))
        for ponto in pagina["resultado"]["pontos"]:
            destino.write(json.dumps(ponto, ensure_ascii=False) + "\n")
        cursor = pagina["resultado"].get("proximo_cursor")
        if cursor is None:
            break
        parametros["cursor"] = cursor
```

Esse arquivo do cliente contém apenas pontos. Ele é diferente da exportação
NDJSON nativa de `/radares`, que inclui metadados e fechamento.

## Status, cobertura e erros

Uma consulta válida sem pontos devolve HTTP 200. Confira o resultado e a cobertura:

- `resultado.encontrado`, `total_pontos`, `total_equipamentos` e `retornados`.
- `resultado.status`: a busca pode ser `parcial` ou `sem_cobertura`.
- `cobertura.completude_confirmada`: não presuma que é `true` só porque houve resultado.
- `base.idade_snapshot_segundos` mede a idade da publicação local.
  `base.ultima_sincronizacao_valida` usa a última coleta bem-sucedida.
  `base.idade_publicacao_origem_segundos` só é preenchido quando o artefato
  traz a data da publicação original.
- `base.status_cache` distingue `sem_cache`, `parcial` e `disponivel`.
  `cobertura.fontes_indisponiveis` e `cobertura.limitacoes` informam as
  falhas recentes e os recursos sem coleta registrada.

Os cabeçalhos `X-Radar-Snapshot-ID`, `X-Radar-Base-Updated-At`,
`X-Radar-Cache-Age-Seconds`, `X-Radar-Coverage-Status`, `X-Radar-Total-Points`,
`X-Radar-Total-Equipment` e `X-Radar-Response-Schema-Version` também ajudam a
auditar a resposta, especialmente no TXT. As contagens de cabeçalho não substituem
a paginação descrita acima.

Erros de parâmetros usam HTTP 400 ou 422. As rotas de diagnóstico retornam
401 sem credencial. O bloqueio de leitura pode retornar 403 ou 429, e a cota
de páginas grandes retorna 429 com `Retry-After`. Ponto inexistente retorna
404 e base indisponível retorna 503. Confira o código HTTP e o
`Content-Type` antes de ler o arquivo. A API representa o erro no formato solicitado, mantendo
o status HTTP. Um formato desconhecido gera HTTP 400 em JSON. Falhas antes
da inicialização da API, por exemplo configuração ausente, podem ocorrer
antes de o serviço conhecer o formato.

## Cadastro, gestão e intercâmbio

- `/api/v1/radares/submeter`: contribuição pública. Com `Prefer: respond-async`,
  retorna 202/protocolo; veja [fila de cadastros](FILA_CADASTROS.md).
- `/api/v1/gestao/*`: sessão ou token de gestão e escopo apropriado.
- `POST /api/v1/radares` com a chave de escrita alimenta o cadastro próprio
  da instalação. [Bundita de Urso](BUNDITA_DE_URSO.md)
- Troca entre sistemas: [Intercâmbio de Instâncias](INTERCAMBIO_INSTANCIAS.md).
- Rede de radares: [Traseiro de Urso](TRASEIRO_DE_URSO.md).

A página de status usa `GET /api/v1/status/leituras` para mostrar as leituras de
fontes oficiais sem login. A opção “Diagnóstico da equipe” consulta erros
detalhados e os endereços usados pelo servidor com uma sessão de moderador.
O campo `resumo` conta os leitores ativos e agendados pelo estado da última
leitura. Os desativados contam em `desativado` e os que não têm agenda
automática em `fora_da_agenda`; todos permanecem em `coletores`, com `ativo`,
`agendado`, `estado` e `ultima_tentativa`. `atencao` indica erro no relatório
da coleta ou leitura atrasada.

A consulta `GET /api/v1/status/coletores` inclui `fonte_id`, `localidades` por leitor
e a relação `estados` das 27 UFs para navegação territorial. Cada local informa
`uf`, `nome_uf`, `municipio_ibge`, `municipio` e `origem`; a UF de uma abrangência
municipal cadastrada é obtida por `LEFT JOIN` com `MUNICIPIO`. As localidades vêm
da abrangência vigente cadastrada ou do catálogo explícito do conector, inclusive
para fontes documentais e nunca lidas. Local vazio não elimina o leitor.
Esses metadados organizam a fonte; não comprovam cobertura integral nem mudam
a esfera de um radar. Uma fonte com várias abrangências pode aparecer em
vários lugares da árvore; contagens gerais de leitores não a duplicam.


### Histórico de atualizações do ponto

O detalhe `/api/v1/radares/{id}` inclui `historico_atualizacoes`. A rota
`/api/v1/radares/{id}/historico` retorna os eventos com data, fonte e campos
`antes` e `depois`. Atualizações de coleta incluem `registro_fonte_id` para
rastrear a publicação original. O histórico reúne os eventos dos aliases do
ponto e preserva as mudanças de localização, situação, velocidade e aferição
que constam nos registros conservados pela instância.
