const {expect}=require('./fixtures.cjs');

async function preparar(page,quantidade,config={mapa_min_percentual:50,mapa_min_altura_px:180}){
  await page.context().route('https://unpkg.com/leaflet@1.9.4/dist/leaflet.js',r=>r.fulfill({path:require.resolve('leaflet/dist/leaflet.js'),contentType:'application/javascript'}));
  await page.context().route('https://unpkg.com/leaflet@1.9.4/dist/leaflet.css',r=>r.fulfill({path:require.resolve('leaflet/dist/leaflet.css'),contentType:'text/css'}));
  await page.context().route('https://*.tile.openstreetmap.org/**',r=>r.fulfill({status:204}));
  const resposta=await page.request.get('api.pse?rota=/api/v1/radares&lat=-24.9556&lon=-53.4552&raio=2000');
  await expect(resposta).toBeOK();
  const doc=await resposta.json();
  const ponto=doc.resultado.pontos[0];
  expect(ponto?.procedencia).toBe('oficial');
  const estado={quantidade,erroConsulta:false};
  await page.route('**/api.pse?**',async r=>{
    const rota=new URL(r.request().url()).searchParams.get('rota');
    if(rota==='/api/v1/interface')return r.fulfill({status:config?200:503,json:config?{sucesso:true,resultado:config}:{sucesso:false}});
    if(rota==='/api/v1/radares'&&estado.erroConsulta)return r.fulfill({status:503,json:{sucesso:false,erro:{mensagem:'Falha simulada na consulta'}}});
    if(rota==='/api/v1/radares')return r.fulfill({json:{sucesso:true,consultado_em:"2026-10-25T15:16:38+00:00",resultado:{...doc.resultado,
      pontos:Array.from({length:estado.quantidade},(_,i)=>({...ponto,id:'P-'+(i+1)})),
      total_pontos:estado.quantidade,total_equipamentos:estado.quantidade,retornados:estado.quantidade,proximo_cursor:null}}});
    await r.continue();
  });
  await page.goto('./?lat=-24.9556&lon=-53.4552&raio=2000');
  await expect(page.locator('#resultado tbody tr')).toHaveCount(quantidade);
  const aviso=page.locator(quantidade?'#problema':'#festa');
  await expect(aviso).toBeVisible();
  await aviso.click({position:{x:5,y:5}});
  return estado;
}
async function medidas(page){return page.evaluate(()=>{
  const painel=document.querySelector('#painelResultados'),r=document.querySelector('#resultado');
  const fixos=['header','#controles','#legenda','#barra','footer'].reduce((n,s)=>n+document.querySelector(s).getBoundingClientRect().height,0);
  return {natural:matchMedia('(max-width: 1023px), (pointer: coarse)').matches,
    mapa:document.querySelector('#mapa').getBoundingClientRect().height,util:innerHeight-fixos-2,
    pagina:document.documentElement.scrollHeight,tela:innerHeight,lista:r.clientHeight,conteudo:r.scrollHeight,aberto:painel.open};
});}

async function conferirMapas(container,lat,lon){
  const posicao=lat+','+lon;
  const destinos=[
    ['OpenStreetMap','https://www.openstreetmap.org','/',{mlat:String(lat),mlon:String(lon)}],
    ['Google Maps','https://www.google.com','/maps/search/',{api:'1',query:posicao}],
    ['Google Satélite','https://www.google.com','/maps/@',{api:'1',map_action:'map',center:posicao,zoom:'19',basemap:'satellite'}],
    ['Street View','https://www.google.com','/maps/@',{api:'1',map_action:'pano',viewpoint:posicao}],
    ['Waze','https://www.waze.com','/ul',{ll:posicao,zoom:'17'}],
    ['Apple Mapas','https://maps.apple.com','/',{ll:posicao,q:'Radar'}],
    ['Bing Mapas','https://www.bing.com','/maps',{cp:lat+'~'+lon,style:'r'}],
    ['Bing Streetside','https://www.bing.com','/maps',{cp:lat+'~'+lon,style:'x'}],
    ['Mapillary','https://www.mapillary.com','/app/',{lat:String(lat),lng:String(lon),z:'17'}],
  ];
  await expect(container.locator('a')).toHaveCount(9);
  await expect(container.locator('a')).toHaveText(destinos.map(([nome])=>nome));
  for(const [nome,origem,caminho,parametros] of destinos){
    const link=container.getByRole('link',{name:nome,exact:true});
    await expect(link).toBeVisible();
    await expect.poll(async()=>Object.fromEntries(new URL(await link.getAttribute('href')).searchParams))
      .toMatchObject(parametros);
    const url=new URL(await link.getAttribute('href'));
    expect(url.origin).toBe(origem);
    expect(url.pathname).toBe(caminho);
    expect(Object.fromEntries(url.searchParams)).toMatchObject(parametros);
    await expect(link).toHaveAttribute('target','_blank');
    await expect(link).toHaveAttribute('rel','noopener noreferrer');
  }
}

async function abrirEVoltar(page,link,posicao,acionar=el=>el.click()){
  await link.scrollIntoViewIfNeeded();
  const estado=await page.evaluate(()=>({url:location.href,lat:document.querySelector('#lat').value,
    lon:document.querySelector('#lon').value,raio:document.querySelector('#raio').value,
    linhas:document.querySelector('#resultado').innerHTML,rolagem:scrollY}));
  await expect(link).toHaveAttribute('target','_blank');
  await expect(link).toHaveAttribute('rel','noopener noreferrer');
  const nova=page.waitForEvent('popup');
  await acionar(link);
  const detalhe=await nova;
  await expect(detalhe.locator('#titulo')).toHaveText('Radar P-1 — detalhes');
  await expect(detalhe.locator('.mapas-principais a')).toHaveCount(9);
  const botoes=detalhe.getByRole('link',{name:'Voltar à consulta',exact:false});
  await expect(botoes).toHaveCount(2);
  const voltar=posicao==='topo'?botoes.first():botoes.last();
  await voltar.scrollIntoViewIfNeeded();
  await expect(voltar).toBeInViewport();
  const fechada=detalhe.waitForEvent('close');
  await Promise.all([fechada,acionar(voltar).catch(erro=>{
    // Firefox pode encerrar a pagina antes de devolver a confirmacao do clique.
    if(!detalhe.isClosed())throw erro;
  })]);
  await expect(page).toHaveURL(estado.url);
  await expect(page.locator('#lat')).toHaveValue(estado.lat);
  await expect(page.locator('#lon')).toHaveValue(estado.lon);
  await expect(page.locator('#raio')).toHaveValue(estado.raio);
  expect(await page.locator('#resultado').innerHTML()).toBe(estado.linhas);
  await expect.poll(()=>page.evaluate(()=>scrollY)).toBe(estado.rolagem);
}

module.exports={preparar,medidas,conferirMapas,abrirEVoltar};
