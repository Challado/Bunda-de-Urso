'use strict';

document.querySelector('#api').textContent = new URL('api.pse', document.baseURI).href;

async function exibirLimites() {
  const resposta = await fetch('api.pse?rota=/api/v1/interface');
  if (!resposta.ok) return;
  const {resultado} = await resposta.json();
  if (!resultado) return;
  const {limite_consulta, cursor_publico_max, timeout_consulta_segundos, cota_paginas} = resultado;
  if (![limite_consulta, cursor_publico_max, timeout_consulta_segundos].every(Number.isInteger)) return;
  let texto = `Limite positivo de até ${limite_consulta} registros por página. Cursor sem chave até ${cursor_publico_max}. Prazo por consulta de ${timeout_consulta_segundos} segundos.`;
  if (cota_paginas && cota_paginas.max_paginas_grandes > 0) {
    const {pagina_grande_min, max_paginas_grandes, janela_segundos} = cota_paginas;
    texto += ` Nas buscas de radares, pedidos de ${pagina_grande_min} registros ou mais contam na cota de páginas grandes (${max_paginas_grandes} a cada ${janela_segundos} segundos por chave ou rede de origem).`;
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
