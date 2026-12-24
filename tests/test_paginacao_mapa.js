// ##-- BUNDITA DE URSO #{23} -- Verificar paginas completas e consultas concorrentes evita ocultar marcacoes na interface. ##
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const trecho = html.slice(html.indexOf("  var consultaAtual = null;"),
  html.indexOf("  function usarLocalizacao(){"));

function resposta(ids, proximo = null, total = ids.length, cursorMaximo) {
  return {ok: true, json: async () => ({sucesso: true,
    resultado: {pontos: ids.map(id => ({id})), total_pontos: total,
      proximo_cursor: proximo, retornados: ids.length, cursor_publico_max: cursorMaximo}})};
}
function contexto(fetch) {
  const renders = [], festas = [], avisos = [];
  const ctx = {fetch, AbortController, API: "/api", renders, festas, avisos,
    elRes: {}, elBarra: {}, camadaPts: {clearLayers() {}}, marcaEu: null,
    map: {removeLayer() {}}, ultimo: null,
    L: {circleMarker: () => ({addTo() {return this;}, bindPopup() {return this;}})},
    atualizarLinksConsulta() {return "";},
    desenharCirculo() {}, enquadrar() {}, escapeHtml: String,
    render: (meta, pontos) => renders.push({meta, pontos}),
    festa: () => festas.push(true), problemaCowboy: n => avisos.push(n)};
  vm.runInNewContext(trecho, ctx);
  return ctx;
}

async function main() {
  const ids = Array.from({length: 2005}, (_, i) => "P-" + i);
  const urls = [];
  const ctx = contexto(async url => {
    urls.push(url);
    const cursor = Number(new URL(url, "https://exemplo.invalid").searchParams.get("cursor") || 0);
    return resposta(ids.slice(cursor, cursor + 100), cursor + 100 < ids.length ? String(cursor + 100) : null, ids.length, 2000);
  });
  await ctx.consultar(-23.55, -46.63, 200000);
  assert.equal(urls.length, 21);
  assert.ok(urls.every(url => !new URL(url, "https://exemplo.invalid").searchParams.has("limite")));
  assert.equal(ctx.renders.at(-1).pontos.length, 2005);
  assert.equal(ctx.renders.at(-1).meta.retornados, 2005);
  assert.equal(ctx.renders.at(-1).meta.proximo_cursor, null);
  assert.deepEqual(ctx.avisos, [2005]);

  // Com o limite publicado pela instalação, todas as páginas pedem o mesmo tamanho.
  const maiores = [];
  const amplo = contexto(async url => {
    maiores.push(url);
    const cursor = Number(new URL(url, "https://exemplo.invalid").searchParams.get("cursor") || 0);
    return resposta(ids.slice(cursor, cursor + 200), cursor + 200 < 450 ? String(cursor + 200) : null, 450, 2000);
  });
  amplo.limitePagina = 200;
  await amplo.consultar(-23.55, -46.63, 200000);
  assert.equal(maiores.length, 3);
  assert.ok(maiores.every(url => new URL(url, "https://exemplo.invalid").searchParams.get("limite") === "200"));

  let chamadasPublicas = 0;
  const limitado = contexto(async () => { chamadasPublicas++; return resposta(["A"], "201", 500, 200); });
  const recorte = await limitado.carregarPaginas("/api?", () => {}, new AbortController().signal);
  assert.equal(chamadasPublicas, 1);
  assert.equal(recorte.meta.proximo_cursor, "201");

  let assinadas = 0;
  const paginado = contexto(async url => {
    assinadas++;
    if (assinadas === 1) return resposta(["A"], "opaco-A", 3);
    assert.equal(new URL(url, "https://exemplo.invalid").searchParams.get("cursor"), "opaco-A");
    const doc = await resposta(["B"], "opaco-B", 3).json();
    doc.resultado.exige_chave = true;
    return {ok:true, json: async () => doc};
  });
  const publico = await paginado.carregarPaginas("/api?", () => {}, new AbortController().signal);
  assert.equal(assinadas, 2);
  assert.equal(publico.pontos.length, 2);
  assert.equal(publico.meta.exige_chave, true);

  let pagina = 0;
  const repetidos = contexto(async () => pagina++ === 0 ? resposta(["A", "B"], "2", 3) : resposta(["B", "C"], null, 3));
  const unido = await repetidos.carregarPaginas("/api?", () => {}, new AbortController().signal);
  assert.deepEqual(Array.from(unido.pontos, p => p.id), ["A", "B", "C"]);

  const ciclo = contexto(async () => resposta(["A"], "1", 2));
  await assert.rejects(ciclo.carregarPaginas("/api?", () => {}, new AbortController().signal), /repetiu/);

  const http = contexto(async () => ({ok: false, status: 503}));
  await assert.rejects(http.carregarPaginas("/api?", () => {}, new AbortController().signal), /HTTP 503/);

  let liberar;
  const abortada = contexto(() => new Promise(resolve => {liberar = resolve;}));
  const controller = new AbortController();
  let chamadas = 0;
  const pendente = abortada.carregarPaginas("/api?", () => {chamadas++;}, controller.signal);
  controller.abort(); liberar(resposta(["VELHA"]));
  await assert.rejects(pendente, e => e.name === "AbortError");
  assert.equal(chamadas, 0);

  let antiga;
  let requisicoes = 0;
  const concorrentes = contexto(() => ++requisicoes === 1 ? new Promise(resolve => {antiga = resolve;}) : Promise.resolve(resposta(["NOVA"])));
  const primeira = concorrentes.consultar(0, 0, 1000);
  await concorrentes.consultar(1, 1, 1000);
  antiga(resposta(["VELHA"])); await primeira;
  assert.deepEqual(concorrentes.renders.map(r => Array.from(r.pontos, p => p.id)), [["NOVA"]]);
  assert.deepEqual(concorrentes.avisos, [1]);

  let n = 0;
  const parcial = contexto(async () => ++n === 1 ? resposta(["A"], "1", 2) : {ok: false, status: 500});
  await parcial.consultar(0, 0, 1000);
  assert.equal(parcial.renders.length, 1);
  assert.equal(parcial.renders[0].meta.proximo_cursor, "1");
  assert.deepEqual(parcial.avisos, []);
  assert.deepEqual(parcial.festas, []);
  assert.match(parcial.elRes.innerHTML, /HTTP 500/);
  let encontrados=[];
  const transicoes=contexto(async()=>resposta(encontrados));
  await transicoes.consultar(0,0,200);
  await transicoes.consultar(0,0,500);
  assert.equal(transicoes.festas.length,1);
  encontrados=['RADAR'];
  await transicoes.consultar(0,0,1000);
  encontrados=['RADAR','OUTRO'];
  await transicoes.consultar(0,0,2000);
  assert.deepEqual(transicoes.avisos,[1]);
  encontrados=[];
  await transicoes.consultar(0,0,500);
  await transicoes.consultar(0,0,200);
  assert.equal(transicoes.festas.length,2);
  encontrados=['RADAR'];
  await transicoes.consultar(0,0,1000);
  assert.deepEqual(transicoes.avisos,[1,1]);
  console.log("Mapa: paginacao, concorrencia e avisos por transicao ao aumentar/diminuir o raio passaram.");
}
main().catch(error => {console.error(error); process.exitCode = 1;});
