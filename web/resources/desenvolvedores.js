'use strict';

document.querySelector('#api').textContent = new URL('api.pse', document.baseURI).href;

async function exibirLimites() {
  const resposta = await fetch('api.pse?rota=/api/v1/interface');
  if (!resposta.ok) return;
  const {resultado} = await resposta.json();
  if (!resultado) return;
  const {limite_consulta, cursor_publico_max, raio_publico_m, cursor_ttl} = resultado;
  if (![limite_consulta, cursor_publico_max, raio_publico_m, cursor_ttl].every(Number.isInteger)) return;
  document.querySelector('#valores').textContent =
    `Peça até ${limite_consulta} registros por página. Sem chave, use um raio de até ${raio_publico_m/1000} km. ` +
    `A última página pública pode começar após ${cursor_publico_max} registros. O cursor vale ${cursor_ttl} segundos.`;
}
exibirLimites().catch(() => { /* mantém a referência pública */ });
