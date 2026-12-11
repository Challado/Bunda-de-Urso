const {test,expect}=require('./fixtures.cjs');

async function carregarLeafletLocal(page){
  await page.route('https://unpkg.com/leaflet@1.9.4/dist/leaflet.js',r=>r.fulfill({path:require.resolve('leaflet/dist/leaflet.js'),contentType:'application/javascript'}));
  await page.route('https://unpkg.com/leaflet@1.9.4/dist/leaflet.css',r=>r.fulfill({path:require.resolve('leaflet/dist/leaflet.css'),contentType:'text/css'}));
  await page.route('https://*.tile.openstreetmap.org/**',r=>r.fulfill({status:204}));
}

test('home abre no prefixo do site e usa resources apenas para arquivos de apoio',async({page})=>{
  await carregarLeafletLocal(page);
  const respostas=[];
  page.on('response',r=>{if(r.url().includes('/openclaw/radar/'))respostas.push(r);});
  const resposta=await page.goto('./');
  expect(resposta.status()).toBe(200);
  await expect(page).toHaveURL(/\/openclaw\/radar\/$/);
  await expect(page).toHaveTitle(/Radar Brasil/);
  await expect(page.locator('img.logo')).toHaveAttribute('src','resources/bunda-de-urso.png');
  await expect.poll(()=>page.locator('img.logo').evaluate(img=>img.complete&&img.naturalWidth>0)).toBe(true);
  expect((await page.request.get('resources/municipios.json')).status()).toBe(200);
  await page.getByRole('link',{name:'Cadastrar radar'}).click();
  await expect(page).toHaveURL(/\/openclaw\/radar\/cadastro.html$/);
  await expect(page.locator('#bt')).toBeVisible();
  expect(respostas.filter(r=>r.status()>=400).map(r=>r.url())).toEqual([]);
});

test('contribuição pública do Bundita aparece em roxo na home e no detalhe',async({page,request})=>{
  const cadastro=await request.post('api.pse?rota=/api/v1/radares/submeter',{
    data:{latitude:-24.9574,longitude:-53.4552,velocidade_geral:60,situacao:'ativo'},
  });
  expect(cadastro.status()).toBe(201);
  const {id}=(await cadastro.json()).resultado.cadastros[0];

  await carregarLeafletLocal(page);
  await page.goto('./?lat=-24.9556&lon=-53.4552&raio=500');
  await expect(page.locator('#resultado tbody tr')).toHaveCount(2);
  const aviso=page.locator('#problema');
  await expect(aviso).toBeVisible();
  await aviso.click({position:{x:5,y:5}});

  const oficial=page.locator('#mapa path[stroke="#c0392b"]');
  const bundita=page.locator('#mapa path[stroke="#6d28d9"]');
  await expect(oficial).toHaveAttribute('fill','#ffe08a');
  await expect(bundita).toHaveAttribute('fill','#c4b5fd');
  await bundita.click();
  const popup=page.locator('.leaflet-popup-content');
  await expect(popup.locator('b')).toHaveText(id);
  await expect(popup.locator('.selo-nosso')).toHaveText('Bundita de Urso · contribuição pública');

  await page.goto('detalhe.html?id='+encodeURIComponent(id));
  await expect(page.locator('.pill.nosso')).toHaveText('Bundita de Urso · contribuição pública');
  await expect(page.locator('#mapa path[stroke="#6d28d9"]')).toHaveAttribute('fill','#c4b5fd');
});

test('uma leitura do MapaRadar conserva sua origem no mapa e no detalhe',async({page,request})=>{
  const modelo=await (await request.get('api.pse?rota=/api/v1/radares/P-1')).json();
  const fonte={nome:'MapaRadar',natureza:'comunitaria',registros:[]};
  const ponto={...modelo.resultado.pontos[0],id:'P-82290',procedencia:'colaborativo',
    verificacao_status:'nao_verificado',fontes:[fonte],dados_por_fonte:[fonte],
    localizacao:{latitude:-24.9533,longitude:-53.4552,qualidade:'nao_confirmada'}};
  await carregarLeafletLocal(page);
  await page.route('**/api.pse?**',async rota=>{
    const caminho=new URL(rota.request().url()).searchParams.get('rota');
    if(caminho==='/api/v1/radares' || caminho==='/api/v1/radares/P-82290'){
      await rota.fulfill({json:{...modelo,resultado:{...modelo.resultado,pontos:[ponto]}}});
    }else await rota.continue();
  });
  await page.goto('./?lat=-24.9556&lon=-53.4552&raio=500');
  const marcador=page.locator('#mapa path[stroke="#075985"]');
  await expect(marcador).toHaveAttribute('fill','#7dd3fc');
  const aviso=page.locator('#problema');
  if(await aviso.isVisible()) await aviso.click({position:{x:5,y:5}});
  await marcador.click();
  await expect(page.locator('.leaflet-popup-content .selo-origem')).toHaveText('MapaRadar');
  await expect(page.locator('.leaflet-popup-content .selo-nosso')).toHaveCount(0);

  await page.goto('detalhe.html?id=P-82290');
  await expect(page.locator('.resumo .pill.origem')).toHaveText('MapaRadar');
  await expect(page.locator('.pill.nosso')).toHaveCount(0);
  await expect(page.locator('details.fonte summary')).toContainText('Fonte comunitária externa');
});
