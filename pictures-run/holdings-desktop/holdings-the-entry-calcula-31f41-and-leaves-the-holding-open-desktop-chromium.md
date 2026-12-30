# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: holdings.spec.ts >> the entry calculator opens over a holding, works out adding to it and leaves the holding open
- Location: e2e-site/holdings.spec.ts:306:1

# Error details

```
Error: expect(locator).toContainText(expected) failed

Locator: getByRole('dialog', { name: /進場模擬計算器.*2330/ }).locator('.risk-plan dl > div').filter({ has: getByText('整筆打到停損', { exact: true }) })
Expected substring: "只算原有持股"
Received string:    "整筆打到停損賺 163,707 TWD只算原有的持股"
Timeout: 10000ms

Call log:
  - Expect "toContainText" getByRole('dialog', { name: /進場模擬計算器.*2330/ }).locator('.risk-plan dl > div').filter({ has: getByText('整筆打到停損', { exact: true }) }) with timeout 10000ms
  - waiting for getByRole('dialog', { name: /進場模擬計算器.*2330/ }).locator('.risk-plan dl > div').filter({ has: getByText('整筆打到停損', { exact: true }) })
    24 × locator resolved to <div>…</div>
       - unexpected value "整筆打到停損賺 163,707 TWD只算原有的持股"

```

```yaml
- term: 整筆打到停損
- definition: 賺 163,707 TWD 只算原有的持股
```

# Test source

```ts
  220 |   await expect(panel(page)).toContainText('USD 市值');
  221 |   await layout(page);
  222 | });
  223 | 
  224 | test('unsupported crypto stays unquoted rather than guessed and USDT is kept separate', async ({ page }) => {
  225 |   await open(page);
  226 |   await create(page, 'mexc');
  227 |   await paste(page, 'Symbol,Quantity,Avg Cost\nNOTQUOTED/USDT,0.05,2');
  228 |   await save(page);
  229 |   await expect(panel(page).getByRole('article')).toContainText('無報價');
  230 |   const position = panel(page).getByRole('article');
  231 |   await position.locator('.holding-compact-row').click();
  232 |   await position.locator('summary').filter({ hasText: '完整精度' }).click();
  233 |   await expect(position.locator('.holdings-muted').filter({ hasText: '報酬率' })).toContainText('報酬率 — ·');
  234 |   await expect(panel(page)).toContainText('無 USDT/TWD 匯率');
  235 |   await expect(panel(page)).toContainText('總計尚未完整');
  236 |   await layout(page);
  237 | });
  238 | 
  239 | test('BTC uses the existing actual USDT quote and opens its existing commodity chart', async ({ page }) => {
  240 |   await open(page);
  241 |   await create(page, 'mexc');
  242 |   await paste(page, 'Symbol,Quantity,Avg Cost\nBTC/USDT,0.001,60000');
  243 |   await save(page);
  244 |   const position = panel(page).getByRole('article');
  245 |   await expect(position).not.toContainText('無報價');
  246 |   await expect(position).toContainText('Binance');
  247 |   await position.getByRole('button', { name: 'BTC/USDT' }).click();
  248 |   await expect(page).toHaveURL(/page=world&view=commodities/);
  249 | });
  250 | 
  251 | test('cloud import sends normalized positions only and reloads from the server without a local copy', async ({
  252 |   page,
  253 | }) => {
  254 |   await installLineAccount(page);
  255 |   let document = { version: 1, accounts: [] as unknown[] };
  256 |   const positions: Record<string, unknown>[] = [];
  257 |   await page.route('**/functions/v1/user-settings', (route) => {
  258 |     const body = route.request().postDataJSON();
  259 |     if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
  260 |     if (body.action.startsWith('holdings.')) {
  261 |       positions.push(body);
  262 |       if (body.action === 'holdings.replaceAccount')
  263 |         document = { version: 1, accounts: [{ account: body.account, holdings: body.holdings, revision: 1 }] };
  264 |       return route.fulfill({ json: { ok: true, data: document } });
  265 |     }
  266 |     return route.fulfill({ json: { ok: true, data: [] } });
  267 |   });
  268 |   await open(page);
  269 |   await create(page);
  270 |   await paste(page, '代號,股數,平均成本,私人備註\n2330,1000,800,RAW-FILE-MUST-NOT-UPLOAD');
  271 |   await save(page);
  272 |   expect(JSON.stringify(positions)).not.toContain('RAW-FILE-MUST-NOT-UPLOAD');
  273 |   expect(positions.filter((body) => body.action === 'holdings.replaceAccount')).toHaveLength(1);
  274 |   expect(await page.evaluate(() => JSON.stringify({ ...localStorage }))).not.toContain('holdings:v1');
  275 |   await page.reload();
  276 |   await selectHoldings(page);
  277 |   await expect(panel(page).getByRole('article')).toHaveCount(1);
  278 | });
  279 | 
  280 | 
  281 | test('six compact stock rows precede totals and operations, with full details on expansion', async ({ page }, info) => {
  282 |   await open(page); await create(page, 'kgi');
  283 |   await paste(page, '代號,股數,平均成本\n2330,1000,100\n2317,1000,100\n2454,1000,100\n2308,1000,100\n2881,1000,100\n6488,1000,100');
  284 |   await save(page);
  285 |   const rows = panel(page).locator('.holdings-position');
  286 |   await expect(rows).toHaveCount(6);
  287 |   await expect(rows.first().locator('details:has(> summary.holding-compact-row)')).not.toHaveAttribute('open');
  288 |   await expect(rows.first().locator('summary.holding-compact-row').getByText('均價 100.00', { exact: true })).toBeVisible();
  289 |   await layout(page);
  290 |   await panel(page).evaluate(el => { for (let parent: HTMLElement | null = el as HTMLElement; parent; parent = parent.parentElement) parent.scrollTop = 0; window.scrollTo(0, 0); });
  291 |   await settleLayout(page);
  292 |   const boxes = await rows.evaluateAll(nodes => nodes.map(node => { const r=node.getBoundingClientRect(); return { bottom:r.bottom, height:r.height }; }));
  293 |   expect(boxes.every(b => b.height <= 72)).toBe(true);
  294 |   if (info.project.name.includes('mobile') || info.project.name.includes('iphone'))
  295 |     expect(boxes[4]!.bottom).toBeLessThanOrEqual(await page.evaluate(() => innerHeight - 64));
  296 |   const totals = panel(page).getByRole('region', { name: '持股總計', exact: true });
  297 |   expect((await totals.boundingBox())!.y).toBeGreaterThan((await rows.last().boundingBox())!.y);
  298 |   await page.screenshot({ path: info.outputPath('holdings-compact-stocks.png') });
  299 |   await rows.first().locator('summary.holding-compact-row').click();
  300 |   await expect(rows.first().getByText('平均成本／股', { exact: true })).toBeVisible();
  301 |   await expect(rows.first().getByText('今日損益', { exact: true })).toBeVisible();
  302 |   await expect(rows.first().getByRole('button', { name: '隱藏', exact: true })).toBeVisible();
  303 |   await layout(page);
  304 | });
  305 | 
  306 | test('the entry calculator opens over a holding, works out adding to it and leaves the holding open', async ({ page }) => {
  307 |   await page.clock.setFixedTime(new Date('2026-10-09T06:00:00Z')); // The mocked daily bars end on 2026-10-08.
  308 |   await mockMarketLogin(page); // Prices need a login; the holding itself stays in memory.
  309 |   await open(page); await create(page, 'kgi');
  310 |   await paste(page, '代號,股數,平均成本\n2330,1000,100');
  311 |   await save(page);
  312 |   const holding = panel(page).locator('.holdings-position').first();
  313 |   await holding.locator('summary.holding-compact-row').click();
  314 |   await expect(holding.locator('dl > div').filter({ hasText: '進場金額' })).toContainText('100,000.00');
  315 |   await holding.getByRole('button', { name: '進場模擬計算器', exact: true }).click();
  316 |   const tool = page.getByRole('dialog', { name: /進場模擬計算器.*2330/ });
  317 |   const row = (label: string) => tool.locator('.risk-plan dl > div').filter({ has: page.getByText(label, { exact: true }) });
  318 |   await expect(row('停損價')).toContainText(/−\d+\.\d+%/);
  319 |   // Before any money is entered it already says what the shares held would do at that stop.
> 320 |   await expect(row('整筆打到停損')).toContainText('只算原有持股');
      |                               ^ Error: expect(locator).toContainText(expected) failed
  321 |   await tool.getByLabel('總資金（TWD）').fill('100000000');
  322 |   await expect(row('可再買')).toContainText('張');
  323 |   await expect(row('加碼後均價')).toContainText(/共 [\d,]+ 股/);
  324 |   await tool.getByRole('button', { name: '關閉計算器' }).click();
  325 |   await expect(tool).toBeHidden();
  326 |   await expect(holding.getByText('平均成本／股', { exact: true })).toBeVisible();
  327 |   await layout(page);
  328 | });
  329 | 
  330 | test('compact holding rows contain long symbols and extreme average costs at 390px', async ({ page }, info) => {
  331 |   await page.setViewportSize({ width: 390, height: 844 });
  332 |   await open(page);
  333 |   await create(page, 'mexc');
  334 |   await paste(page, [
  335 |     'Symbol,Quantity,Avg Cost',
  336 |     'LONGESTCOINTICKER123/USDT,1000,0.0000000012345',
  337 |     'BTC/USDT,999999999999999,999999999999999',
  338 |     'ETH/USDT,1,3000',
  339 |   ].join('\n'));
  340 |   await save(page);
  341 | 
  342 |   const rows = panel(page).locator('.holding-compact-row');
  343 |   await expect(rows).toHaveCount(3);
  344 |   await expect(rows.getByText('均價 0.000000001235', { exact: true })).toBeVisible();
  345 |   await expect(rows.getByText('均價 999,999,999,999,999.00', { exact: true })).toBeVisible();
  346 |   await layout(page);
  347 |   const boxes = await rows.evaluateAll(elements => elements.map(row => ({
  348 |     height: row.getBoundingClientRect().height,
  349 |     overflow: row.scrollWidth - row.clientWidth,
  350 |     identityWidth: row.firstElementChild!.getBoundingClientRect().width,
  351 |   })));
  352 |   expect(boxes.every(box => box.height <= 71 && box.overflow <= 0 && box.identityWidth > 0)).toBe(true);
  353 | 
  354 |   if (info.project.name === 'iphone-webkit') {
  355 |     await panel(page).evaluate(el => {
  356 |       for (let parent: HTMLElement | null = el as HTMLElement; parent; parent = parent.parentElement) parent.scrollTop = 0;
  357 |       window.scrollTo(0, 0);
  358 |     });
  359 |     await page.screenshot({ path: info.outputPath('holdings-compact-390.png'), scale: 'css' });
  360 |   }
  361 | 
  362 |   const btc = panel(page).getByRole('article', { name: 'BTC/USDT 持股' });
  363 |   await btc.locator('summary.holding-compact-row').click();
  364 |   await expect(btc.locator('dd[title="999999999999999"]').first()).toHaveText('999,999,999,999,999.00');
  365 | });
  366 | 
  367 | 
  368 | test('account creation offers CSV markets and only supported API connections', async ({ page }, info) => {
  369 |   // SinoPac API sync is offered to the administrator only (sinopac.spec covers everyone else).
  370 |   await mockDeviceAccount(page, true);
  371 |   await open(page);
  372 |   await panel(page).getByRole('button', { name: '新增帳戶', exact: true }).click();
  373 |   await expect(panel(page).getByLabel('新增方式').getByRole('option')).toHaveText(['API 自動同步', '匯入 CSV']);
  374 |   await expect(panel(page).getByRole('button', { name: '繼續匯入', exact: true })).toBeDisabled();
  375 |   await expect(panel(page)).toContainText('永豐美股請用匯入 CSV');
  376 |   await panel(page).getByLabel('新增方式').selectOption('api');
  377 |   await panel(page).getByLabel('API 服務').selectOption('sinopac');
  378 |   await expect(panel(page).getByRole('region', { name: '永豐台股自動同步' })).toContainText('不勾「交易」');
  379 |   await expect(panel(page).getByRole('button', { name: '同步', exact: true })).toBeDisabled();
  380 |   await expect(importer(page)).toHaveCount(0);
  381 |   await page.screenshot({ path: info.outputPath('account-methods-390.png') });
  382 |   await panel(page).getByLabel('新增方式').selectOption('csv');
  383 |   await panel(page).getByLabel('帳戶名稱', { exact: true }).fill('永豐美股');
  384 |   await panel(page).getByLabel('帳戶市場').selectOption('us');
  385 |   await panel(page).getByRole('button', { name: '繼續匯入', exact: true }).click();
  386 |   await paste(page, 'Symbol,Quantity,Avg Cost\nAAPL,10,150');
  387 |   await save(page);
  388 |   await expect(panel(page).getByRole('article', { name: 'AAPL 持股' })).toBeVisible();
  389 |   const saved = await page.evaluate(() => Object.entries(localStorage).filter(([key]) => key.endsWith(':holdings:v1')).map(([, value]) => JSON.parse(value)));
  390 |   expect(saved[0].accounts[0].account).toMatchObject({ broker: 'other', kind: 'us-broker', currency: 'USD', name: '永豐美股' });
  391 | });
  392 | 
  393 | const liveStart = Date.parse('2026-11-27T11:43:03+08:00');
  394 | const finalClose = Date.parse('2026-11-27T13:30:00+08:00');
  395 | const previousCloses = { '2330.TW': 2145, '6488.TWO': 518 };
  396 | type LiveSymbol = keyof typeof previousCloses;
  397 | 
  398 | async function seedHoldings(page: Page, accounts: { name: string; principal?: string; positions: [LiveSymbol, string, string][] }[]) {
  399 |   const uuid = (index: number) => '10000000-0000-4000-8000-' + String(index).padStart(12, '0');
  400 |   const entries = accounts.map(({ name, principal, positions }, index) => {
  401 |     const accountId = uuid(index + 1);
  402 |     return {
  403 |       account: { id: accountId, name, kind: 'tw-broker', broker: 'other', currency: 'TWD', ...(principal === undefined ? {} : { principal }) }, revision: 1,
  404 |       holdings: positions.map(([symbol, quantity, averageCost], n) => ({
  405 |         id: uuid(101 + index * 100 + n), accountId, symbol, quantity, averageCost, market: 'TW',
  406 |         costCurrency: 'TWD', source: 'manual', updatedAt: '2026-11-26T09:00:00Z',
  407 |       })),
  408 |     };
  409 |   });
  410 |   await page.addInitScript(({ key, document }) => localStorage.setItem(key, JSON.stringify(document)), {
  411 |     key: accountPreference('holdings:v1'), document: { version: 1, accounts: entries },
  412 |   });
  413 | }
  414 | 
  415 | function dailyPayload(symbol: LiveSymbol) {
  416 |   const previous = previousCloses[symbol];
  417 |   const close = [previous - 5, previous];
  418 |   return { chart: { result: [{
  419 |     meta: { symbol, currency: 'TWD', exchangeTimezoneName: 'Asia/Taipei', gmtoffset: 28800,
  420 |       regularMarketPrice: previous, regularMarketTime: Date.parse('2026-11-26T13:30:00+08:00') / 1000 },
```