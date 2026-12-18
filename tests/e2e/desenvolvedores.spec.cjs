const {test,expect} = require('./fixtures.cjs');
const {preparar} = require('./home-layout-ajuda.cjs');

async function conferirAviso(painel) {
  await expect(painel).toContainText('encerramos a distribuição da base completa');
  await expect(painel).toContainText('provedores responsáveis pelos IPs de origem');
  await expect(painel).toContainText('apurar se houve violação do contrato');
  await expect(painel).toContainText('Se os abusos continuarem, encerraremos o acesso público à API');
  await expect(painel.getByRole('link',{name:/instância própria/})).toHaveAttribute(
    'href','https://github.com/Challado/Bunda-de-Urso#instalação-e-operação');
}

test('do rodapé ao guia, consulta pontual, chave e política de uso', async ({page,baseURL}) => {
  await preparar(page,1);
  await page.unroute('**/api.pse?**');
  await page.getByRole('link',{name:'Desenvolvedores'}).click();
  await conferirAviso(page.locator('#uso-publico'));
  await expect(page.locator('#valores')).toContainText('200 registros');
  await expect(page.locator('#valores')).toContainText('100 km');
  await expect(page.locator('#valores')).toContainText('400 registros');
  await expect(page.locator('#chave')).toContainText('X-Radar-Leitura');
  await expect(page.locator('a[download],a[href*="/download"]')).toHaveCount(0);
  await expect(page.locator('#limites')).toContainText('Retry-After');
  await expect(page.locator('body')).not.toContainText('ETag');
  await expect(page.locator('#api')).toHaveText(baseURL+'api.pse');
  const link = await page.getByText('Abrir exemplo em JSON').getAttribute('href');
  const exemplo = await page.request.get(link);
  await expect(exemplo).toBeOK();
  expect((await exemplo.json()).resultado.pontos.length).toBeGreaterThan(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.getByRole('navigation',{name:'Nesta página'}).getByText('Política de uso').click();
  await conferirAviso(page.locator('article'));
  await expect(page.locator('article')).toContainText('baixo volume diário');
  await expect(page.locator('article')).toContainText('solicite uma chave de leitura');
  await expect(page.locator('article')).toContainText('Retry-After');
  await expect(page.locator('article')).not.toContainText('If-None-Match');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.getByText('limites da instância').click();
  await expect(page).toHaveURL(/desenvolvedores\.html#limites$/);
});

test('guia preserva a documentação se a API estiver indisponível', async ({page}) => {
  await page.route('**/api.pse?**', r=>r.fulfill({status:503}));
  await page.goto('desenvolvedores.html');
  await expect(page.locator('#chave')).toContainText('X-Radar-Leitura');
  await expect(page.locator('.baixar')).toBeHidden();
  await expect(page.locator('#valores a')).toHaveAttribute('href','api.pse?rota=/api/v1/interface');
  await expect(page.getByText('API e formatos de exportação')).toBeVisible();
});
