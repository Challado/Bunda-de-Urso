const {test,expect}=require('./fixtures.cjs');
const {preparar,medidas,conferirMapas,abrirEVoltar}=require('./home-layout-ajuda.cjs');

function tela(info){return info.project.metadata.tela;}
async function acionar(locator,info){if(tela(info).toque)await locator.tap();else await locator.click();}
async function semOverflowHorizontal(page){
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1);
}
async function capturar(page,info,nome){
  // Lista mobile inteira pode ultrapassar o limite de imagem do WebKit em DPR 3.
  await page.screenshot({path:info.outputPath(nome+'.png'),fullPage:true,scale:'css'});
  await info.attach(nome+'-medidas',{body:Buffer.from(JSON.stringify({tela:tela(info),...(await medidas(page))},null,2)),contentType:'application/json'});
}
async function estabilizarRolagem(lista){
  await lista.evaluate(el=>new Promise((resolve,reject)=>{
    let anterior=el.scrollTop,estavel=0;
    const limite=performance.now()+5000;
    function quadro(){
      const atual=el.scrollTop;
      estavel=Math.abs(atual-anterior)<.5?estavel+1:0;
      anterior=atual;
      if(estavel>=4)return resolve();
      if(performance.now()>limite)return reject(new Error('Rolagem nao estabilizou apos o gesto'));
      requestAnimationFrame(quadro);
    }
    requestAnimationFrame(quadro);
  }));
}
async function rolarPagina(page,browserName,info){
  if(browserName==='chromium'&&tela(info).toque){
    const cdp=await page.context().newCDPSession(page);
    try{
      const y=Math.round(page.viewportSize().height*.75);
      await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:4,y}]});
      for(let passo=1;passo<=8;passo++){
        await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x:4,y:y-120*passo/8}]});
        await new Promise(resolve=>setTimeout(resolve,16));
      }
      await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    }finally{await cdp.detach();}
  }else if(browserName==='webkit'&&tela(info).toque){
    await page.touchscreen.tap(4,4);
    await page.keyboard.press('PageDown');
  }else{
    await page.mouse.move(4,4);
    await page.mouse.wheel(0,450);
  }
}
async function rolarLista(page,browserName,info){
  const lista=page.locator('#resultado');
  await lista.scrollIntoViewIfNeeded();
  const pos=await lista.boundingBox();
  const y=Math.min(pos.y+pos.height/2,page.viewportSize().height-10);
  const antes=await page.evaluate(()=>scrollY);
  if(browserName==='chromium'&&tela(info).toque){
    const cdp=await page.context().newCDPSession(page);
    try{
      const x=Math.round(pos.x+pos.width/2);
      await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y:Math.round(y)}]});
      for(let passo=1;passo<=8;passo++){
        await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x,y:Math.round(y-120*passo/8)}]});
        await new Promise(resolve=>setTimeout(resolve,16));
      }
      await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    }finally{await cdp.detach();}
  }else if(browserName==='webkit'&&tela(info).toque){
    // Playwright nao oferece roda do mouse no WebKit mobile; usa teclado real.
    await lista.focus();
    await page.keyboard.press('PageDown');
  }else{
    await lista.hover({position:{x:pos.width/2,y:pos.height/2}});
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    await page.mouse.wheel(0,350);
  }
  await expect.poll(()=>lista.evaluate(el=>el.scrollTop)).toBeGreaterThan(10);
  await estabilizarRolagem(lista);
  // Rolar a lista nao deve mover a pagina por tras dela.
  await expect.poll(()=>page.evaluate(()=>scrollY)).toBe(antes);
}

test('um radar, controles e links cabem na largura e preservam mapa legivel',async({page},info)=>{
  const estado=await preparar(page,1);
  await conferirMapas(page.locator("#mapasConsulta"),-24.9556,-53.4552);
  await expect(page.locator("#barra")).toHaveText("Snapshot 2026-10-25T15:16:38+00:00");
  const radar=page.locator('.leaflet-overlay-pane path[stroke="#c0392b"]').first();
  await radar.scrollIntoViewIfNeeded();
  await acionar(radar,info);
  const popup=page.locator('.leaflet-popup');
  const mapas=popup.locator('.links-mapas');
  await conferirMapas(mapas,-24.9556,-53.4552);
  await expect.poll(()=>popup.evaluate(el=>{
    const caixa=el.getBoundingClientRect();
    const conteudo=el.querySelector('.leaflet-popup-content');
    return caixa.left>=-1&&caixa.right<=innerWidth+1&&conteudo.scrollWidth<=conteudo.clientWidth+1;
  })).toBe(true);
  const mapillary=mapas.getByRole('link',{name:'Mapillary',exact:true});
  await mapillary.scrollIntoViewIfNeeded();
  await expect(mapillary).toBeInViewport();
  await abrirEVoltar(page,page.locator('.leaflet-popup-content a.detalhe'),'topo',el=>acionar(el,info));
  const fechar=popup.locator('.leaflet-popup-close-button');
  await expect(fechar).toBeInViewport({ratio:1});
  await acionar(fechar,info);
  await expect(popup).toBeHidden();
  await semOverflowHorizontal(page);
  if(tela(info).width>=768&&tela(info).height>=720)await expect(page.locator('#painelResultados')).not.toHaveClass(/recolhivel/);
  const m=await medidas(page);
  expect(m.mapa).toBeGreaterThanOrEqual(179);
  if(!tela(info).rolaPagina)expect(m.pagina).toBeLessThanOrEqual(m.tela+3);
  await acionar(page.locator('#btConsultar'),info);
  await expect(page.locator('#resultado tbody tr')).toHaveCount(estado.quantidade);
  await page.context().grantPermissions(['geolocation']);
  await page.context().setGeolocation({latitude:-24.9556,longitude:-53.4552});
  for(const id of ['btLocal','btAqui']){
    const resposta=page.waitForResponse(r=>new URL(r.url()).searchParams.get('rota')==='/api/v1/radares');
    await acionar(page.locator('#'+id),info);
    expect((await resposta).status()).toBe(200);
    await expect(page.locator('#barra')).toContainText('Snapshot');
    await expect(page.locator('#resultado tbody tr')).toHaveCount(1);
    await expect(page.locator('#problema')).toBeHidden();
  }
  await abrirEVoltar(page,page.locator('#resultado a.detalhe').first(),'fim',el=>acionar(el,info));
  await capturar(page,info,'home-um-radar');
});

test('lista longa rola na pagina mobile ou na regiao do PC sem perder radares',async({page,browserName},info)=>{
  await preparar(page,60);
  if(tela(info).rolaPagina){
    await expect(page.locator('#painelResultados')).not.toHaveClass(/recolhivel/);
    await expect(page.locator('#tituloResultados')).toBeHidden();
    await expect(page.locator('#resultado')).not.toHaveAttribute('tabindex');
    const m=await medidas(page);
    expect(m.mapa).toBeGreaterThanOrEqual(Math.max(180,Math.min(480,m.tela*.5))-1);
    expect(m.pagina).toBeGreaterThan(m.tela);
    expect(m.conteudo).toBeLessThanOrEqual(m.lista+1);
    await page.locator('#resultado').evaluate(el=>el.scrollIntoView({block:'start'}));
    const antes=await page.evaluate(()=>scrollY);
    await rolarPagina(page,browserName,info);
    await expect.poll(()=>page.evaluate(()=>scrollY)).toBeGreaterThan(antes);
    const ultimo=page.locator('#resultado tbody tr').last();
    await ultimo.locator('a').scrollIntoViewIfNeeded();
    await expect(ultimo.locator('a')).toBeInViewport();
    await ultimo.locator('td').last().scrollIntoViewIfNeeded();
    await expect(ultimo.locator('td').last()).toBeInViewport();
    await expect(page.locator('#resultado tbody tr')).toHaveCount(60);
    await semOverflowHorizontal(page);
    await capturar(page,info,'home-lista-pagina-mobile');
    return;
  }
  await expect(page.locator('#painelResultados')).toHaveClass(/recolhivel/);
  await expect.poll(async()=>{const m=await medidas(page);return m.conteudo>m.lista;}).toBe(true);
  await semOverflowHorizontal(page);
  const m=await medidas(page);
  expect(m.mapa).toBeGreaterThanOrEqual(Math.max(180,m.util*.5)-1);
  if(tela(info).rolaPagina)expect(m.pagina).toBeGreaterThan(m.tela);
  else expect(m.pagina).toBeLessThanOrEqual(m.tela+3);
  await rolarLista(page,browserName,info);
  const lista=page.locator('#resultado');
  await lista.focus();
  const antes=await lista.evaluate(el=>el.scrollTop);
  // Recalcular a altura nao pode jogar o leitor de volta ao inicio da lista.
  await page.evaluate(()=>new Promise(resolve=>{window.dispatchEvent(new Event('resize'));requestAnimationFrame(()=>requestAnimationFrame(resolve));}));
  await expect.poll(async()=>Math.abs(await lista.evaluate(el=>el.scrollTop)-antes)).toBeLessThanOrEqual(1);
  await page.keyboard.press('PageDown');
  await expect.poll(()=>lista.evaluate(el=>el.scrollTop)).toBeGreaterThan(antes);
  await estabilizarRolagem(lista);
  // Ultimo cadastro continua alcancavel pela rolagem da regiao.
  const ultimo=lista.locator('tbody tr').last();
  await ultimo.locator('a').scrollIntoViewIfNeeded();
  await expect(ultimo.locator('a')).toBeInViewport();
  await ultimo.locator('td').last().scrollIntoViewIfNeeded();
  await expect(ultimo.locator('td').last()).toBeInViewport();
  await acionar(page.locator('#tituloResultados'),info);
  await expect(lista).toBeHidden();
  await acionar(page.locator('#tituloResultados'),info);
  await expect(lista).toBeVisible();
  await expect(lista.locator('tbody tr')).toHaveCount(60);
  await capturar(page,info,'home-lista-longa');
});

test('pagina so rola quando necessario e rodape permanece alcancavel',async({page,browserName},info)=>{
  await preparar(page,60);
  // O gesto ocorre nos resultados, fora da area interativa de arrastar o mapa.
  if(tela(info).rolaPagina)await page.locator('#resultado').evaluate(el=>el.scrollIntoView({block:'start'}));
  const antes=await page.evaluate(()=>scrollY);
  await rolarPagina(page,browserName,info);
  if(tela(info).rolaPagina)await expect.poll(()=>page.evaluate(()=>scrollY)).toBeGreaterThan(antes);
  else await expect.poll(()=>page.evaluate(()=>scrollY)).toBe(0);
  const contato=page.getByRole('link',{name:'Contato',exact:true});
  await contato.scrollIntoViewIfNeeded();
  await expect(contato).toBeInViewport();
  await expect(contato).toHaveAttribute('href','https://servidor.lucas.inf.br/site/contato');
  await semOverflowHorizontal(page);
});

test('zerar a busca limpa lista, muda aviso e recupera espaco do mapa',async({page},info)=>{
  const estado=await preparar(page,60);
  estado.quantidade=0;
  await acionar(page.locator('#btConsultar'),info);
  await expect(page.locator('#festa')).toBeVisible();
  await page.locator('#festa').click({position:{x:5,y:5}});
  await expect(page.locator('#painelResultados')).not.toHaveClass(/recolhivel/);
  await expect(page.locator('#tituloResultados')).toBeHidden();
  await expect(page.locator('#resultado')).toBeEmpty();
  await expect(page.locator('#barra')).toHaveText('Snapshot 2026-10-25T15:16:38+00:00');
  const consulta=page.locator('.leaflet-overlay-pane path[stroke="#12508f"][stroke-width="3"]');
  await consulta.scrollIntoViewIfNeeded();
  await acionar(consulta,info);
  await conferirMapas(page.locator('.leaflet-popup-content'),-24.9556,-53.4552);
  await page.locator('.leaflet-popup-close-button').click();
  estado.quantidade=60;
  await page.locator('#raio').press('ArrowRight');
  await expect(page.locator('#problema')).toBeVisible();
  await page.locator('#problema').click({position:{x:5,y:5}});
  estado.quantidade=61;
  await page.locator('#raio').press('ArrowRight');
  await expect(page.locator('#resultado tbody tr')).toHaveCount(61);
  await expect(page.locator('#problema')).toBeHidden();
  await semOverflowHorizontal(page);
});

test('orientacao, viewport reduzido e configuracao personalizada recalculam o mapa',async({page},info)=>{
  const original=page.viewportSize();
  await preparar(page,60,{mapa_min_percentual:65,mapa_min_altura_px:220});
  for(const tamanho of [{width:original.height,height:original.width},{width:original.width,height:Math.max(300,Math.floor(original.height*.55))},original]){
    await page.setViewportSize(tamanho);
    await expect.poll(async()=>{const m=await medidas(page);return Math.abs(m.mapa-Math.max(220,m.natural?Math.min(480,m.tela*.65):m.util*.65))<2;}).toBe(true);
    if((await medidas(page)).natural)await expect(page.locator('#painelResultados')).not.toHaveClass(/recolhivel/);
    await expect(page.locator('#resultado tbody tr')).toHaveCount(60);
    await semOverflowHorizontal(page);
  }
  await capturar(page,info,'home-apos-redimensionar');
});

test('falhas da configuracao e consulta mantem controles e recuperacao funcionais',async({page},info)=>{
  const estado=await preparar(page,60,null);
  await expect.poll(async()=>{const m=await medidas(page);return Math.abs(m.mapa-Math.max(180,m.natural?Math.min(480,m.tela*.5):m.util*.5))<2;}).toBe(true);
  estado.erroConsulta=true;
  await acionar(page.locator('#btConsultar'),info);
  await expect(page.locator('#resultado')).toContainText('Erro de rede');
  await expect(page.locator('#painelResultados')).not.toHaveClass(/recolhivel/);
  await expect(page.locator('#lat')).toHaveValue('-24.9556');
  await expect(page.locator('#btConsultar')).toBeEnabled();
  estado.erroConsulta=false;
  await acionar(page.locator('#btConsultar'),info);
  await expect(page.locator('#resultado tbody tr')).toHaveCount(60);
  if(tela(info).rolaPagina)await expect(page.locator('#painelResultados')).not.toHaveClass(/recolhivel/);
  else await expect(page.locator('#painelResultados')).toHaveClass(/recolhivel/);
  await semOverflowHorizontal(page);
});

test('cadastro simplificado recebe protocolo e permite abrir os detalhes em cada tela',async({page},info)=>{
  await preparar(page,1);
  await acionar(page.getByRole('link',{name:'Cadastrar radar',exact:true}),info);
  await expect(page).toHaveURL(/\/cadastro.html$/);
  await expect(page.locator('#camposExpert')).toBeHidden();
  await page.locator('[name=latitude]').fill('-24,9555');
  await page.locator('[name=longitude]').fill('-53,4552');
  await page.locator('[name=velocidade_geral]').fill('60');
  const resposta=page.waitForResponse(r=>r.url().includes('/api/v1/radares/submeter')&&r.request().method()==='POST');
  await acionar(page.getByRole('button',{name:'Enviar cadastro',exact:true}),info);
  const recebida=await resposta;
  expect(recebida.status()).toBe(202);
  const protocolo=(await recebida.json()).resultado.protocolo;
  await expect.poll(async()=>{
    const r=await page.request.get('api.pse?rota=/api/v1/radares/envios/'+protocolo);
    return (await r.json()).resultado.estado;
  }).toBe('processado');
  const atual=await (await page.request.get('api.pse?rota=/api/v1/radares/envios/'+protocolo)).json();
  await page.goto('detalhe.html?id='+atual.resultado.resultado.cadastros[0].id);
  await expect(page.locator('h1')).toContainText('Radar');
  for(const nome of ['Bing Mapas','Bing Streetside','Mapillary']){
    const link=page.locator('.mapas-principais').getByRole('link',{name:nome,exact:true});
    await link.scrollIntoViewIfNeeded();
    await expect(link).toBeInViewport();
  }
  await semOverflowHorizontal(page);
  await semOverflowHorizontal(page);
  await acionar(page.getByRole('link',{name:'Voltar à home',exact:true}),info);
  await expect(page).toHaveURL(/\/openclaw\/radar\/$/);
});

test('status permite rolar estados, abrir detalhes e recolher leitores',async({page},info)=>{
  await preparar(page,1);
  await page.goto('status.html');
  await expect(page.locator('#estados tr')).toHaveCount(27);
  await page.getByRole('searchbox',{name:'Estado ou UF'}).fill('parana');
  await expect(page.locator('#estados tr')).toHaveCount(1);
  await expect(page.locator('#resumo-estados')).toContainText('1 de 27');
  await page.getByLabel('Ordenar por',{exact:true}).selectOption('sem_coordenadas');
  await acionar(page.getByRole('button',{name:'Decrescente',exact:true}),info);
  await expect(page.locator('#tabela-estados th[aria-sort="descending"]')).toContainText('Sem coordenadas');
  await semOverflowHorizontal(page);
  const estado=page.getByRole('link',{name:'Paraná (PR)'});
  await estado.scrollIntoViewIfNeeded();
  const nova=page.waitForEvent('popup');
  await acionar(estado,info);
  const aba=await nova;
  await expect(aba.locator('#nome-estado')).toHaveText('Paraná (PR)');
  await semOverflowHorizontal(aba);
  await aba.close();
  const resumo=page.locator('#leituras>summary');
  await acionar(resumo,info);
  await expect(page.locator('#filtro-leitores')).toBeHidden();
  await acionar(resumo,info);
  await expect(page.locator('#filtro-leitores')).toBeVisible();
  await expect(page.locator('.estado-leitores')).toHaveCount(27);
  const pendentes=page.locator('.territorio-federal > summary')
    .getByRole('button',{name:/^\d+ pendentes$/});
  await acionar(pendentes,info);
  await expect(pendentes).toHaveAttribute('aria-pressed','true');
  await expect(page.locator('.leitor:visible').first()).toHaveAttribute('data-categoria','pendentes');
  await expect(page.locator('.leitor:visible:not([data-categoria="pendentes"])')).toHaveCount(0);
  await acionar(page.getByRole('button',{name:'Limpar filtros'}),info);
  await expect(pendentes).toHaveAttribute('aria-pressed','false');
  await page.locator('#filtro-leitores').fill('Fortaleza');
  const ce=page.locator('.estado-leitores[data-uf="CE"]');
  const municipio=ce.locator('.municipio-leitores[data-municipio="2304400"]');
  await expect(municipio).toBeVisible();
  await expect(municipio.locator(':scope > summary')).toContainText('Fortaleza');
  const leitor=municipio.locator('.leitor').filter({hasText:'(GeoJSON)'});
  await acionar(leitor.locator(':scope > summary'),info);
  await expect(leitor).toContainText('Última tentativa');
  await expect(leitor.locator('.urls a').first()).toHaveAttribute('href',/fortaleza/);
  await require('./caixas-status.cjs').validarCaixasStatus(page);
  await semOverflowHorizontal(page);
  const tituloCe=ce.locator(':scope > summary > .titulo-grupo');
  await expect(ce).toHaveAttribute('open','');
  await acionar(tituloCe,info);
  await expect(ce).not.toHaveAttribute('open');
  await expect(ce.locator(':scope > summary button[aria-pressed="true"]')).toHaveCount(0);
  await expect(municipio).toBeHidden();
  await page.locator('#filtro-leitores').clear();
  await acionar(page.locator('#expandir-leitores'),info);
  await expect(page.locator('#coletores details:not([open])')).toHaveCount(0);
  await semOverflowHorizontal(page);
  await acionar(page.locator('#recolher-leitores'),info);
  await expect(page.locator('.territorio-federal')).not.toHaveAttribute('open');
});
