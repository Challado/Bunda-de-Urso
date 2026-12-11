# Limitações e status do Radar Brasil

O [painel de fontes](STATUS.md) mostra a cobertura disponível e o resultado das
últimas coletas. A ausência de resultado em uma consulta indica que a base
publicada não encontrou um ponto dentro dos filtros. A cobertura é parcial e
varia por órgão, município e período.

## O que está disponível

- O serviço usa Python 3 com SQLite ou PostgreSQL. PostgreSQL requer
  `psycopg`, e alguns documentos usam ferramentas externas como `pdftotext`
  e Tesseract. Os dois esquemas são gerados por `tools/build_schema.py`.
- Os adaptadores registrados em `coletor/sync.py` incluem fontes federais,
  estaduais e municipais, como Curitiba, Recife e Teresina. Para ver
  as fontes da instalação, execute `./api.pse sync --help`.
- O MapaRadar tem ingestão comunitária habilitada por padrão. Os pontos são
  liberados automaticamente com procedência própria. Sugestões de correspondência
  com fontes oficiais ficam disponíveis no detalhe. [Configuração](CONFIGURACAO.md)
- Os pontos publicados usam o último snapshot disponível. A consulta informa
  sua idade e fontes indisponíveis quando há evidências de falha. O JSON
  compactado da base aceita requisições HTTP condicionais. Os coletores
  locais detectam conteúdo repetido por SHA-256. [API](API_E_EXPORTACAO.md)
- O painel administrativo usa as rotas de gestão e a CLI da API para
  sincronização e manutenção. [Referência técnica](README_TECNICO.md)

## Limitações das fontes e dos formatos

- Tráfego da ANTT (F03) ainda não tem conector. Velocidade de passagem,
  velocidade nominal do instrumento e limite regulamentado têm significados
  distintos.
- Documentos oficiais podem listar apenas uma latitude, endereço ou trecho.
  Em Teresina, uma posição faltante pode ser estimada quando o endereço, o
  sentido e a latitude do PDF correspondem a um único trecho do OpenStreetMap.
  Outros registros sem localização suficiente ficam sem marcador.
- A cobertura estadual e municipal pode ser parcial mesmo quando há um
  conector. `config/fontes_nacionais_27ufs.json` e `coletor/catalogo_ufs.json`
  registram o mesmo estado de integração para as 27 UFs. O estado implementado
  indica a existência de um conector de cadastro. Sondas documentais
  continuam no inventário com seu estado pendente. O painel informa o resultado
  das coletas e agrupa as fontes municipais pela UF do município.
- EDIFACT e DIF usam perfis do projeto. A interoperabilidade com leitores
  externos depende da compatibilidade com esses perfis. [EDIFACT](EDIFACT_PERFIL.md)
