'use strict';

document.querySelector('#api').textContent = new URL('api.pse', document.baseURI).href;

async function exibirLimites() {
  const resposta = await fetch('api.pse?rota=/api/v1/interface');
  if (!resposta.ok) return;
  const {resultado} = await resposta.json();
  if (!resultado) return;
  const {limite_consulta, cursor_publico_max, timeout_consulta_segundos, cota_paginas} = resultado;
  if (![limite_consulta, cursor_publico_max, timeout_consulta_segundos].every(Number.isInteger)) return;
  const maximo = resultado.download?.max_downloads_por_etag;
  if (Number.isInteger(maximo)) {
    document.querySelector('#cota-download').textContent = maximo === 0
      ? 'O bloqueio por repetição de downloads está desativado nesta instalação.'
      : `Após ${maximo} ${maximo === 1 ? 'transferência iniciada' : 'transferências iniciadas'} da mesma versão, a API bloqueia novos downloads até a meia-noite UTC ou até o arquivo mudar. A cota vale por chave de leitura válida ou por IP. Pedidos HEAD e respostas 304 não entram na contagem.`;
  }
  let texto = `Peça até ${limite_consulta} registros por página. Sem chave, use um cursor de até ${cursor_publico_max}. Cada consulta pode levar no máximo ${timeout_consulta_segundos} segundos.`;
  if (cota_paginas && cota_paginas.max_paginas_grandes > 0) {
    const {pagina_grande_min, max_paginas_grandes, janela_segundos} = cota_paginas;
    texto += ` Pedidos de ${pagina_grande_min} registros ou mais contam como páginas grandes. A cota é de ${max_paginas_grandes} a cada ${janela_segundos} segundos por chave ou rede de origem.`;
  }
  document.querySelector('#valores').textContent = texto;
}

async function exibirArquivo() {
  const link = document.querySelector('.baixar');
  const aviso = document.querySelector('#arquivo');
  const resposta = await fetch(link.href, {method: 'HEAD'});
  if (resposta.status === 503 || resposta.status === 403 || resposta.status === 429) {
    link.hidden = true;
    aviso.textContent = resposta.status === 503 ? 'Arquivo indisponível no momento. Tente mais tarde.'
      : 'Acesso ao arquivo restrito. Consulte a política de uso.';
    return;
  }
  if (!resposta.ok) return;
  const tamanho = Number(resposta.headers.get('Content-Length'));
  const data = Date.parse(resposta.headers.get('Last-Modified'));
  if (tamanho > 0 && Number.isFinite(data)) {
    const mb = (tamanho / 1e6).toLocaleString('pt-BR', {maximumFractionDigits: 2});
    aviso.textContent = `JSON compactado · ${mb} MB · Atualizado em ${new Date(data).toLocaleString('pt-BR', {timeZone:'UTC'})} UTC`;
  }
}

// Os links estáticos continuam úteis se uma das consultas falhar.
exibirLimites().catch(() => {});
exibirArquivo().catch(() => {});
