# Console — o `api.pse` no terminal do servidor

O **mesmo** `api.pse` serve a web e o terminal. Rodando sob o nginx ele é CGI;
rodando na linha de comando (sem `GATEWAY_INTERFACE`/`REQUEST_METHOD`) ele
**percebe que está no console do servidor** e abre as opções de console.

```bash
cd /var/www/html/openclaw/radar
./api.pse                 # menu interativo
./api.pse ajuda           # lista os comandos
```

A lógica do console fica em `core/console_api.py` e usa a mesma camada de
governança da API. No servidor3, execute os comandos operacionais com o
usuário da aplicação. Por exemplo, como root use
`runuser -u www-data -- ./api.pse pendentes`.

## Comandos

```bash
./api.pse pendentes                 # cadastros nao verificados (a fila)
./api.pse cadastro P-1130           # detalhes de um cadastro (aceita --json)
./api.pse usuarios                  # usuarios do painel
./api.pse senha admin               # define nova senha (pede e confirma, min. 8)
./api.pse resetar-senha admin       # gera temporaria (aparece 1x; troca obrigatoria)
./api.pse desativar-usuario <login> # inativa (ativo=0)
./api.pse ativar-usuario <login>    # reativa (ativo=1)
./api.pse excluir-usuario <login>   # exclui em definitivo (pede confirmacao)
./api.pse tokens                    # tokens de API (so prefixo)
./api.pse bloqueios                 # bloqueios geograficos (--todos inclui inativos)
./api.pse historico P-1130          # historico/auditoria do ponto (--publico)
```

O menu (sem argumentos, num terminal) é um atalho para os mesmos itens.

Exemplo:

```
Radar Brasil — modo console (servidor)
  1) Cadastros pendentes (nao verificados)
  2) Detalhes de um cadastro
  3) Trocar senha de um usuario
  4) Resetar senha (gera temporaria)
  5) Listar usuarios
  6) Tokens de API
  7) Bloqueios geograficos
  8) Historico de um ponto
  9) Desativar usuario
 10) Reativar usuario
 11) Excluir usuario
  0) Sair
Opcao:
```

## Senha — as três portas

1. **Painel web:** em `gestao.html`, botão **Trocar senha** (ou o link no aviso de
   senha temporária). Exige a atual + uma nova de **mínimo 8 caracteres**.
2. **Console (este):** `./api.pse senha <login>` — define a nova senha (não exige a
   atual, pois quem está no servidor já tem acesso ao banco; use com cuidado).
3. **Senha temporária:** `./api.pse resetar-senha <login>` gera uma senha
   temporária e exige a troca no próximo acesso. A mesma operação está
   disponível em `./api.pse ferramenta radar_admin reset-senha <login>`.

Regras: login web é genérico (`401`, sem revelar se o login existe); nova senha com
menos de 8 caracteres → `senha_fraca`.

## Consultas HTTP

Exemplos de consultas individuais.

```bash
curl -s 'https://servidor3.lucas.inf.br/openclaw/radar/api.pse?rota=/api/v1/ajuda'
curl -s 'https://servidor3.lucas.inf.br/openclaw/radar/api.pse?rota=/api/v1/radares&lat=-23.55&lon=-46.63&raio=1000&formato=json'
```

A detecção é só o ambiente: com `GATEWAY_INTERFACE`/`REQUEST_METHOD` presentes →
CGI; sem eles → console.
