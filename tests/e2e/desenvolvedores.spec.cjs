const {test,expect} = require('./fixtures.cjs');
const {preparar} = require('./home-layout-ajuda.cjs');

test('do rodapé ao guia, consulta pontual, download e política de uso', async ({page,baseURL}) => {
  await preparar(page,1);
  await page.unroute('**/api.pse?**');
  await page.route('**/api.pse?rota=/api/v1/radares/download', route => {
    expect(route.request().method()).toBe('HEAD');
    return route.fulfill({status:200,headers:{'Content-Length':'13500000',
      'Last-Modified':'Mon, 14 Dec 2026 01:23:00 GMT'}});
  });
  await page.getByRole('link',{name:'Desenvolvedores'}).click();
  await expect(page.locator('#valores')).toContainText('200 registros');
  await expect(page.locator('#valores')).toContainText('12 a cada 600 segundos');
  await expect(page.locator('#cota-download')).toContainText('Após 2 transferências iniciadas');
  await expect(page.locator('#cota-download')).toContainText('HEAD e respostas 304');
  await expect(page.locator('#download')).toContainText('If-None-Match: "abc123"');
  await expect(page.locator('#download')).toContainText('429 · Download bloqueado');
  await expect(page.locator('#arquivo')).toContainText('13,5 MB');
  await expect(page.locator('#arquivo')).toContainText('14/12/2026');
  await expect(page.locator('.baixar')).toHaveAttribute('href','api.pse?rota=/api/v1/radares/download');
  await expect(page.locator('#api')).toHaveText(baseURL+'api.pse');
  const link = await page.getByText('Abrir exemplo em JSON').getAttribute('href');
  const exemplo = await page.request.get(link);
  await expect(exemplo).toBeOK();
  expect((await exemplo.json()).resultado.pontos.length).toBeGreaterThan(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.getByRole('navigation',{name:'Nesta página'}).getByText('Política de uso').click();
  await expect(page.locator('article')).toContainText('baixo volume diário');
  await expect(page.locator('article')).toContainText('Downloads repetidos da mesma versão serão bloqueados');
  await expect(page.locator('article')).toContainText('If-None-Match');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.getByText('limites da instância').click();
  await expect(page).toHaveURL(/desenvolvedores\.html#limites$/);
});

test('guia preserva a documentação se a API estiver indisponível', async ({page}) => {
  await page.route('**/api.pse?**', r=>r.fulfill({status:503}));
  await page.goto('desenvolvedores.html');
  await expect(page.locator('#arquivo')).toContainText('indisponível');
  await expect(page.locator('.baixar')).toBeHidden();
  await expect(page.locator('#valores a')).toHaveAttribute('href','api.pse?rota=/api/v1/interface');
  await expect(page.getByText('API e formatos de exportação')).toBeVisible();
});
