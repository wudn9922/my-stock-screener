import { settleLayout } from './layout';
import { openListActions } from './archive-fixture';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { dailyBars, mockSite, yahooChart } from './mocks';
import { accessEnvelope, accountPreference, installLineAccount, mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { researchFixtureBody } from './research-fixtures';
import { overlayMis, parseMisRow } from '../../supabase/functions/market-chart/twse-mis';

const panel = (page: Page) => page.getByRole('region', { name: '持股', exact: true });
const importer = (page: Page) => panel(page).getByRole('region', { name: '匯入持股', exact: true });
const fixture = (name: string) => new URL(`../tests/fixtures/holdings/${name}`, import.meta.url).pathname;
async function selectHoldings(page: Page) {
  const toolbar = page.locator('.watchlist-board .wb-toolbar');
  await toolbar.waitFor({ state: 'visible' });
  const sheet = page.getByRole('dialog', { name: '清單操作' });
  if (await sheet.isVisible()) await page.getByRole('button', { name: '關閉清單操作' }).click();
  if (await page.locator('.site-tabbar').isVisible()) {
    // On phones 持股 is the fourth underline tab; desktop retains the original view switch.
    await toolbar.getByRole('button', { name: '持股', exact: true }).click();
  } else {
    await page.getByRole('group', { name: '自選檢視' }).getByRole('button', { name: '持股', exact: true }).click();
  }
}
async function open(page: Page, afterMocks?: () => Promise<unknown>) {
  await mockSite(page, { fundamentals: true });
  await page.route('**/report/research/**', (route) =>
    route.fulfill({
      contentType: 'application/json',
      body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!).toString(),
    }),
  );
  await afterMocks?.();
  await page.goto('./?page=watchlist');
  await selectHoldings(page);
  await expect(panel(page)).toBeVisible();
}
async function create(page: Page, broker = 'cathay') {
  await panel(page).getByRole('button', { name: '新增帳戶', exact: true }).click();
  await panel(page).getByRole('combobox', { name: '帳戶市場' }).selectOption(broker === 'mexc' ? 'crypto' : (broker.endsWith('-us') || broker === 'firstrade') ? 'us' : 'tw');
  await panel(page).getByRole('textbox', { name: '帳戶名稱' }).fill('PRIVATE-LOCAL-ONLY');
  await panel(page).getByRole('button', { name: '繼續匯入', exact: true }).click();
}
async function paste(page: Page, value: string) {
  await importer(page).getByRole('textbox', { name: '貼上庫存表格' }).fill(value);
  await importer(page).getByRole('button', { name: '辨識貼上內容' }).click();
}
async function save(page: Page) {
  await importer(page).getByRole('button', { name: '用這份資料取代此帳戶持股' }).click();
  await expect(importer(page)).not.toBeVisible();
  await expect(panel(page).getByRole('region', { name: '帳戶損益' })).toBeVisible();
}
async function layout(page: Page) {
  await settleLayout(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  for (const button of await panel(page).getByRole('button').all())
    if (await button.isVisible()) expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
}

test('guest paste previews errors, supports correction/skip, shows P&L and leaks no private input', async ({
  page,
}) => {
  const requests: string[] = [],
    logs: string[] = [];
  page.on('request', (request) => requests.push(request.url() + (request.postData() ?? '')));
  page.on('console', (message) => logs.push(message.text()));
  // Quotes come from market-chart, which needs a LINE login; storage stays guest-only (no grant).
  await mockMarketLogin(page);
  await open(page);
  await create(page);
  await expect(panel(page)).toContainText('重新開啟就會消失');
  await paste(page, '代號\t股數\t平均成本\n2330\t123.4567890123\t815.252525252525\n6488\t錯誤\t100\n9999\t2\t1');
  await expect(importer(page).getByRole('button', { name: '用這份資料取代此帳戶持股' })).toBeDisabled();
  await importer(page).getByRole('textbox', { name: '第 3 列股數' }).fill('2000');
  await importer(page).getByRole('checkbox', { name: '略過此列' }).nth(2).check();
  await layout(page);
  await save(page);
  await expect(panel(page).getByRole('article')).toHaveCount(2);
  const position = panel(page).getByRole('article', { name: '2330.TW 持股' });
  await expect(position).toContainText('0.1234567890123 張');
  await expect(position).not.toContainText('無報價');
  await expect(position).toContainText('今日損益');
  await expect(position.locator('dd').nth(3)).toHaveText(/[\d,]+\.\d{2}/);
  await position.scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath('holdings-overview.png'), fullPage: true });
  expect(requests.join('\n')).not.toMatch(/PRIVATE-LOCAL-ONLY|123\.4567890123|815\.252525252525/);
  expect(logs.join('\n')).not.toMatch(/PRIVATE-LOCAL-ONLY|123\.4567890123|815\.252525252525/);
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage }))).not.toContain('holdings:v1');
  const sources = page.getByRole('group', { name: '行情來源' });
  await expect(sources.getByRole('button')).toHaveText(['我的清單', 'LINE 熱門', '突破訊號']);
  await expect(sources.getByRole('button', { pressed: true })).toHaveCount(0);
  await expect(page.locator('.watchlist-board .wb-list-toolbar')).toHaveCount(0);
  await sources.getByRole('button', { name: '我的清單', exact: true }).click();
  await expect(sources.getByRole('button', { name: '我的清單', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await openListActions(page);
  await expect(page.getByRole('button', { name: '建立手動清單', exact: true })).toBeVisible();
  await selectHoldings(page);
  await expect(panel(page).getByRole('article')).toHaveCount(2);
  await page.reload();
  await selectHoldings(page);
  await expect(panel(page)).toContainText('尚未匯入持股');
});

test('CSV upload replaces the selected device account, survives reload, and opens the stock chart', async ({
  page,
}) => {
  await mockDeviceAccount(page);
  await open(page);
  await create(page, 'kgi');
  await importer(page).getByLabel('上傳 CSV／XLSX').setInputFiles(fixture('inventory.csv'));
  await expect(importer(page)).toContainText('預覽確認');
  await save(page);
  await expect(panel(page).getByRole('article')).toHaveCount(2);
  await panel(page).getByRole('button', { name: '匯入持股', exact: true }).click();
  await expect(panel(page).getByRole('button', { name: '修正持股', exact: true })).toBeDisabled();
  await expect(panel(page).getByRole('button', { name: '新增帳戶', exact: true })).toBeDisabled();
  await paste(page, '代號,股數,平均成本\n2330,4500,800');
  await save(page);
  await expect(panel(page).getByRole('article')).toHaveCount(1);
  await expect(panel(page).getByRole('article')).toContainText('4.5 張');
  await panel(page).locator('summary').filter({ hasText: '台股賣出成本試算' }).click();
  await panel(page).getByRole('checkbox', { name: '扣除預估賣出成本' }).check();
  await panel(page).getByRole('textbox', { name: '手續費折扣' }).fill('0.28');
  await expect(panel(page).getByRole('article')).toContainText('預估賣出成本');
  await page.reload();
  await selectHoldings(page);
  await expect(panel(page).getByRole('article')).toHaveCount(1);
  await layout(page);
  await panel(page)
    .getByRole('button', { name: /2330.TW/ })
    .click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'chart');
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
});

test('manual column mapping is retained for this account and invalid rows stay editable', async ({ page }) => {
  await mockDeviceAccount(page);
  await open(page);
  await create(page, 'pocket');
  const input = '證券編碼\t持有數\t購入價\n2330\t壞資料\t800';
  await paste(page, input);
  await expect(importer(page).getByRole('heading', { name: '欄位對應' })).toBeVisible();
  await importer(page).getByRole('combobox', { name: '代號欄位' }).selectOption('0');
  await importer(page).getByRole('combobox', { name: '股數欄位' }).selectOption('1');
  await importer(page).getByRole('combobox', { name: '均價欄位' }).selectOption('2');
  await importer(page).getByRole('button', { name: '預覽解析結果' }).click();
  await expect(importer(page).getByRole('alert')).toContainText('股數');
  await importer(page).getByRole('textbox', { name: '第 2 列股數' }).fill('1000');
  await save(page);
  await panel(page).getByRole('button', { name: '匯入持股', exact: true }).click();
  await paste(page, input.replace('壞資料', '2000'));
  await expect(importer(page).getByRole('heading', { name: /預覽確認/ })).toBeVisible();
  await save(page);
  await expect(panel(page).getByRole('article')).toContainText('2 張');
});

test('fake KGI Excel requires missing costs to be supplied and converts lots to shares', async ({ page }) => {
  await open(page);
  await create(page, 'kgi');
  await importer(page).getByLabel('上傳 CSV／XLSX').setInputFiles(fixture('kgi-inventory.xlsx'));
  await expect(importer(page).getByRole('heading', { name: '欄位對應' })).toBeVisible();
  await importer(page).getByRole('combobox', { name: '代號欄位' }).selectOption('1');
  await importer(page).getByRole('combobox', { name: '股數欄位' }).selectOption('2');
  await importer(page).getByRole('combobox', { name: '數量單位' }).selectOption('lots');
  await importer(page).getByRole('button', { name: '預覽解析結果' }).click();
  await expect(importer(page).getByRole('button', { name: '用這份資料取代此帳戶持股' })).toBeDisabled();
  await expect(importer(page).getByRole('textbox', { name: '第 2 列股數' })).toHaveValue('1000');
  await importer(page).getByRole('textbox', { name: '第 2 列均價' }).fill('800');
  await importer(page).getByRole('textbox', { name: '第 3 列均價' }).fill('1000');
  await save(page);
  await expect(panel(page).getByRole('article')).toHaveCount(2);
  await layout(page);
});

test('Firstrade CSV rebuilds current shares and costs with an explicit skipped-rows review', async ({ page }) => {
  await open(page);
  await create(page, 'firstrade');
  await importer(page).getByLabel('上傳 CSV／XLSX').setInputFiles(fixture('firstrade-transactions.csv'));
  await expect(importer(page)).toContainText('略過 1 筆非交易列');
  await expect(importer(page).getByRole('textbox', { name: '第 4 列股數' })).toHaveValue('15');
  await expect(importer(page).getByRole('textbox', { name: '第 4 列均價' })).toHaveValue('110.1');
  await expect(importer(page).getByRole('button', { name: '用這份資料取代此帳戶持股' })).toBeDisabled();
  await importer(page).getByRole('checkbox', { name: '已核對券商庫存與略過的非交易列' }).check();
  await save(page);
  await expect(panel(page).getByRole('article')).toHaveCount(1);
  await expect(panel(page).getByRole('article')).toContainText('15 股');
  await expect(panel(page)).toContainText('匯率日期');
});

test('undeployed cloud holdings fail clearly and never fall back to device persistence', async ({ page }) => {
  await installLineAccount(page);
  await page.route('**/functions/v1/user-settings', (route) => {
    const body = route.request().postDataJSON();
    return body.action === 'access.get'
      ? route.fulfill({ json: accessEnvelope(undefined, 'cloud') })
      : route.fulfill({ status: 503, json: { ok: false, error: 'schema missing' } });
  });
  await open(page);
  await expect(panel(page).getByRole('alert')).toContainText('無法載入雲端持股');
  await expect(panel(page).getByRole('button', { name: '新增帳戶', exact: true })).toBeDisabled();
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage }))).not.toContain('holdings:v1');
});

test('a Taiwan broker 複委託 account holds US stocks in USD', async ({ page }) => {
  await mockMarketLogin(page); // quotes come from market-chart, which needs a LINE login
  await open(page);
  await panel(page).getByRole('button', { name: '新增帳戶', exact: true }).click();
  await expect(panel(page)).toContainText('永豐美股請用匯入 CSV');
  await expect(panel(page).getByRole('combobox', { name: '帳戶市場' }).getByRole('option')).toHaveText(['台股', '美股', '加密貨幣']);
  await panel(page).getByRole('button', { name: '取消', exact: true }).click();
  await create(page, 'cathay-us');
  await paste(page, 'Symbol,Quantity,Avg Cost\nAAPL,10,150\n2330,1,500');
  // A US-stock account resolves US tickers only; a Taiwan code is flagged instead of guessed.
  await expect(importer(page)).toContainText('代號找不到');
  await importer(page).getByRole('checkbox', { name: '略過此列' }).nth(1).check();
  await save(page);
  const position = panel(page).getByRole('article', { name: 'AAPL 持股' });
  await expect(position).toBeVisible();
  await expect(position).not.toContainText('無報價');
  await expect(panel(page)).toContainText('USD 市值');
  await layout(page);
});

test('unsupported crypto stays unquoted rather than guessed and USDT is kept separate', async ({ page }) => {
  await open(page);
  await create(page, 'mexc');
  await paste(page, 'Symbol,Quantity,Avg Cost\nNOTQUOTED/USDT,0.05,2');
  await save(page);
  await expect(panel(page).getByRole('article')).toContainText('無報價');
  const position = panel(page).getByRole('article');
  await position.locator('.holding-compact-row').click();
  await position.locator('summary').filter({ hasText: '完整精度' }).click();
  await expect(position.locator('.holdings-muted').filter({ hasText: '報酬率' })).toContainText('報酬率 — ·');
  await expect(panel(page)).toContainText('無 USDT/TWD 匯率');
  await expect(panel(page)).toContainText('總計尚未完整');
  await layout(page);
});

test('BTC uses the existing actual USDT quote and opens its existing commodity chart', async ({ page }) => {
  await open(page);
  await create(page, 'mexc');
  await paste(page, 'Symbol,Quantity,Avg Cost\nBTC/USDT,0.001,60000');
  await save(page);
  const position = panel(page).getByRole('article');
  await expect(position).not.toContainText('無報價');
  await expect(position).toContainText('Binance');
  await position.getByRole('button', { name: 'BTC/USDT' }).click();
  await expect(page).toHaveURL(/page=world&view=commodities/);
});

test('cloud import sends normalized positions only and reloads from the server without a local copy', async ({
  page,
}) => {
  await installLineAccount(page);
  let document = { version: 1, accounts: [] as unknown[] };
  const positions: Record<string, unknown>[] = [];
  await page.route('**/functions/v1/user-settings', (route) => {
    const body = route.request().postDataJSON();
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    if (body.action.startsWith('holdings.')) {
      positions.push(body);
      if (body.action === 'holdings.replaceAccount')
        document = { version: 1, accounts: [{ account: body.account, holdings: body.holdings, revision: 1 }] };
      return route.fulfill({ json: { ok: true, data: document } });
    }
    return route.fulfill({ json: { ok: true, data: [] } });
  });
  await open(page);
  await create(page);
  await paste(page, '代號,股數,平均成本,私人備註\n2330,1000,800,RAW-FILE-MUST-NOT-UPLOAD');
  await save(page);
  expect(JSON.stringify(positions)).not.toContain('RAW-FILE-MUST-NOT-UPLOAD');
  expect(positions.filter((body) => body.action === 'holdings.replaceAccount')).toHaveLength(1);
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage }))).not.toContain('holdings:v1');
  await page.reload();
  await selectHoldings(page);
  await expect(panel(page).getByRole('article')).toHaveCount(1);
});


test('six compact stock rows precede totals and operations, with full details on expansion', async ({ page }, info) => {
  await open(page); await create(page, 'kgi');
  await paste(page, '代號,股數,平均成本\n2330,1000,100\n2317,1000,100\n2454,1000,100\n2308,1000,100\n2881,1000,100\n6488,1000,100');
  await save(page);
  const rows = panel(page).locator('.holdings-position');
  await expect(rows).toHaveCount(6);
  await expect(rows.first().locator('details:has(> summary.holding-compact-row)')).not.toHaveAttribute('open');
  await expect(rows.first().locator('summary.holding-compact-row').getByText('均價 100.00', { exact: true })).toBeVisible();
  await layout(page);
  await panel(page).evaluate(el => { for (let parent: HTMLElement | null = el as HTMLElement; parent; parent = parent.parentElement) parent.scrollTop = 0; window.scrollTo(0, 0); });
  await settleLayout(page);
  const boxes = await rows.evaluateAll(nodes => nodes.map(node => { const r=node.getBoundingClientRect(); return { bottom:r.bottom, height:r.height }; }));
  expect(boxes.every(b => b.height <= 72)).toBe(true);
  if (info.project.name.includes('mobile') || info.project.name.includes('iphone'))
    expect(boxes[4]!.bottom).toBeLessThanOrEqual(await page.evaluate(() => innerHeight - 64));
  const totals = panel(page).getByRole('region', { name: '持股總計', exact: true });
  expect((await totals.boundingBox())!.y).toBeGreaterThan((await rows.last().boundingBox())!.y);
  await page.screenshot({ path: info.outputPath('holdings-compact-stocks.png') });
  await rows.first().locator('summary.holding-compact-row').click();
  await expect(rows.first().getByText('平均成本／股', { exact: true })).toBeVisible();
  await expect(rows.first().getByText('今日損益', { exact: true })).toBeVisible();
  await expect(rows.first().getByRole('button', { name: '隱藏', exact: true })).toBeVisible();
  await layout(page);
});

test('the entry calculator opens over a holding, works out adding to it and leaves the holding open', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-09T06:00:00Z')); // The mocked daily bars end on 2026-10-08.
  await mockMarketLogin(page); // Prices need a login; the holding itself stays in memory.
  await open(page); await create(page, 'kgi');
  await paste(page, '代號,股數,平均成本\n2330,1000,100');
  await save(page);
  const holding = panel(page).locator('.holdings-position').first();
  await holding.locator('summary.holding-compact-row').click();
  await expect(holding.locator('dl > div').filter({ hasText: '進場金額' })).toContainText('100,000.00');
  await holding.getByRole('button', { name: '進場模擬計算器', exact: true }).click();
  const tool = page.getByRole('dialog', { name: /進場模擬計算器.*2330/ });
  const row = (label: string) => tool.locator('.risk-plan dl > div').filter({ has: page.getByText(label, { exact: true }) });
  await expect(row('停損價')).toContainText(/−\d+\.\d+%/);
  // Before any money is entered it already says what the shares held would do at that stop.
  await expect(row('整筆打到停損')).toContainText('只算原有的持股');
  await tool.getByLabel('總資金（TWD）').fill('100000000');
  await expect(row('可再買')).toContainText('張');
  await expect(row('加碼後均價')).toContainText(/共 [\d,]+ 股/);
  await tool.getByRole('button', { name: '關閉計算器' }).click();
  await expect(tool).toBeHidden();
  await expect(holding.getByText('平均成本／股', { exact: true })).toBeVisible();
  await layout(page);
});

test('compact holding rows contain long symbols and extreme average costs at 390px', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page);
  await create(page, 'mexc');
  await paste(page, [
    'Symbol,Quantity,Avg Cost',
    'LONGESTCOINTICKER123/USDT,1000,0.0000000012345',
    'BTC/USDT,999999999999999,999999999999999',
    'ETH/USDT,1,3000',
  ].join('\n'));
  await save(page);

  const rows = panel(page).locator('.holding-compact-row');
  await expect(rows).toHaveCount(3);
  await expect(rows.getByText('均價 0.000000001235', { exact: true })).toBeVisible();
  await expect(rows.getByText('均價 999,999,999,999,999.00', { exact: true })).toBeVisible();
  await layout(page);
  const boxes = await rows.evaluateAll(elements => elements.map(row => ({
    height: row.getBoundingClientRect().height,
    overflow: row.scrollWidth - row.clientWidth,
    identityWidth: row.firstElementChild!.getBoundingClientRect().width,
  })));
  expect(boxes.every(box => box.height <= 71 && box.overflow <= 0 && box.identityWidth > 0)).toBe(true);

  if (info.project.name === 'iphone-webkit') {
    await panel(page).evaluate(el => {
      for (let parent: HTMLElement | null = el as HTMLElement; parent; parent = parent.parentElement) parent.scrollTop = 0;
      window.scrollTo(0, 0);
    });
    await page.screenshot({ path: info.outputPath('holdings-compact-390.png'), scale: 'css' });
  }

  const btc = panel(page).getByRole('article', { name: 'BTC/USDT 持股' });
  await btc.locator('summary.holding-compact-row').click();
  await expect(btc.locator('dd[title="999999999999999"]').first()).toHaveText('999,999,999,999,999.00');
});


test('account creation offers CSV markets and only supported API connections', async ({ page }, info) => {
  // SinoPac API sync is offered to the administrator only (sinopac.spec covers everyone else).
  await mockDeviceAccount(page, true);
  await open(page);
  await panel(page).getByRole('button', { name: '新增帳戶', exact: true }).click();
  await expect(panel(page).getByLabel('新增方式').getByRole('option')).toHaveText(['API 自動同步', '匯入 CSV']);
  await expect(panel(page).getByRole('button', { name: '繼續匯入', exact: true })).toBeDisabled();
  await expect(panel(page)).toContainText('永豐美股請用匯入 CSV');
  await panel(page).getByLabel('新增方式').selectOption('api');
  await panel(page).getByLabel('API 服務').selectOption('sinopac');
  await expect(panel(page).getByRole('region', { name: '永豐台股自動同步' })).toContainText('不勾「交易」');
  await expect(panel(page).getByRole('button', { name: '同步', exact: true })).toBeDisabled();
  await expect(importer(page)).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('account-methods-390.png') });
  await panel(page).getByLabel('新增方式').selectOption('csv');
  await panel(page).getByLabel('帳戶名稱', { exact: true }).fill('永豐美股');
  await panel(page).getByLabel('帳戶市場').selectOption('us');
  await panel(page).getByRole('button', { name: '繼續匯入', exact: true }).click();
  await paste(page, 'Symbol,Quantity,Avg Cost\nAAPL,10,150');
  await save(page);
  await expect(panel(page).getByRole('article', { name: 'AAPL 持股' })).toBeVisible();
  const saved = await page.evaluate(() => Object.entries(localStorage).filter(([key]) => key.endsWith(':holdings:v1')).map(([, value]) => JSON.parse(value)));
  expect(saved[0].accounts[0].account).toMatchObject({ broker: 'other', kind: 'us-broker', currency: 'USD', name: '永豐美股' });
});

const liveStart = Date.parse('2026-11-27T11:43:03+08:00');
const finalClose = Date.parse('2026-11-27T13:30:00+08:00');
const previousCloses = { '2330.TW': 2145, '6488.TWO': 518 };
type LiveSymbol = keyof typeof previousCloses;

async function seedHoldings(page: Page, accounts: { name: string; principal?: string; positions: [LiveSymbol, string, string][] }[]) {
  const uuid = (index: number) => '10000000-0000-4000-8000-' + String(index).padStart(12, '0');
  const entries = accounts.map(({ name, principal, positions }, index) => {
    const accountId = uuid(index + 1);
    return {
      account: { id: accountId, name, kind: 'tw-broker', broker: 'other', currency: 'TWD', ...(principal === undefined ? {} : { principal }) }, revision: 1,
      holdings: positions.map(([symbol, quantity, averageCost], n) => ({
        id: uuid(101 + index * 100 + n), accountId, symbol, quantity, averageCost, market: 'TW',
        costCurrency: 'TWD', source: 'manual', updatedAt: '2026-11-26T09:00:00Z',
      })),
    };
  });
  await page.addInitScript(({ key, document }) => localStorage.setItem(key, JSON.stringify(document)), {
    key: accountPreference('holdings:v1'), document: { version: 1, accounts: entries },
  });
}

function dailyPayload(symbol: LiveSymbol) {
  const previous = previousCloses[symbol];
  const close = [previous - 5, previous];
  return { chart: { result: [{
    meta: { symbol, currency: 'TWD', exchangeTimezoneName: 'Asia/Taipei', gmtoffset: 28800,
      regularMarketPrice: previous, regularMarketTime: Date.parse('2026-11-26T13:30:00+08:00') / 1000 },
    timestamp: ['2026-11-25', '2026-11-26'].map(date => Date.parse(`${date}T09:00:00+08:00`) / 1000),
    indicators: { quote: [{ open: close, high: close, low: close, close, volume: [100, 100] }] },
  }], error: null } };
}

function recordedMis(symbol: LiveSymbol, phase: 'first' | 'second') {
  // Nested trades from the official Nov 27 11:43 and 11:44 MIS batches.
  const raw = symbol === '2330.TW'
    ? { c: '2330', ex: 'tse', o: '2145', h: '2175', l: '2135', y: '2145', v: '16465',
        trade: { z: phase === 'first' ? '2165' : '2170', t: phase === 'first' ? '11:40:45' : '11:43:20' } }
    : { c: '6488', ex: 'otc', o: '517', h: '526', l: '505', y: '518', v: '3627',
        trade: { z: '506', t: '11:35:33' } };
  const t = phase === 'first' ? '11:42:05' : '11:44:05';
  const row = parseMisRow({ ...raw, t, d: '20261127', z: '-' }, symbol,
    liveStart + (phase === 'first' ? 0 : 79_000))!;
  return overlayMis(dailyPayload(symbol), row);
}

function recordedClosingPrice() {
  // Regular-market Yahoo response collected after the Nov 27 session, when the proxy no longer uses MIS.
  const payload = dailyPayload('2330.TW');
  const result = payload.chart.result[0]!;
  const quote = result.indicators.quote[0]!;
  const closingBar = { open: 2145, high: 2180, low: 2135, close: 2180, volume: 38_980_378 };
  result.meta.regularMarketPrice = closingBar.close;
  result.meta.regularMarketTime = finalClose / 1000 + 2;
  result.timestamp.push(Date.parse('2026-11-27T09:00:00+08:00') / 1000);
  for (const key of Object.keys(closingBar) as (keyof typeof closingBar)[]) quote[key] = [...quote[key], closingBar[key]];
  return payload;
}

test('W3 principal setting validates, persists across import and correction, and clears', async ({ page }) => {
  await mockDeviceAccount(page);
  await open(page);
  await create(page, 'kgi');
  await paste(page, '代號,股數,平均成本\n2330,1000,800');
  await save(page);
  const principal = panel(page).getByRole('region', { name: '帳戶本金摘要' });
  const input = panel(page).getByRole('textbox', { name: '台股總資金（TWD）' });
  const submit = panel(page).getByRole('button', { name: '儲存總資金', exact: true });
  await expect(principal).toHaveCount(0);
  await input.fill('0');
  await submit.click();
  await expect(panel(page).getByRole('form', { name: '本金設定' }).getByRole('alert')).toBeVisible();
  await input.fill('500000');
  await submit.click();
  await expect(principal).toContainText('台股總資金小於持股成本');
  await expect(principal).toContainText('-300,000.00');
  await input.fill('1000000');
  await submit.click();
  await expect(principal).toContainText('200,000.00');
  await expect(principal).not.toContainText('台股總資金小於持股成本');
  await expect(principal).toContainText('總資金報酬率依帳戶總值與台股總資金計算');
  await panel(page).getByRole('button', { name: '匯入持股', exact: true }).click();
  await paste(page, '代號,股數,平均成本\n2330,500,800');
  await expect(importer(page).getByRole('region', { name:'這次持股變化' })).toContainText('減碼 500 股');
  await importer(page).getByRole('checkbox',{name:'這不是賣出，只修正庫存'}).check();
  await save(page);
  await expect(principal).toContainText('600,000.00');
  await panel(page).getByRole('button', { name: '修正持股', exact: true }).click();
  await save(page);
  await expect(principal).toContainText('600,000.00');
  await page.reload();
  await selectHoldings(page);
  await panel(page).getByRole('combobox', { name: '持股帳戶' }).selectOption({ label: 'PRIVATE-LOCAL-ONLY · TWD' });
  await expect(input).toHaveValue('1000000');
  await expect(principal).toContainText('600,000.00');
  await layout(page);
  await panel(page).getByRole('button', { name: '清除總資金', exact: true }).click();
  await expect(principal).toHaveCount(0);
  await expect(input).toHaveValue('');
  await page.reload();
  await selectHoldings(page);
  await expect(principal).toHaveCount(0);
});

test('received MIS prints update holding, account and market totals and preserve the final close', async ({ page }, info) => {
  await page.clock.install({ time: liveStart });
  await mockDeviceAccount(page);
  await seedHoldings(page, [{ name: '測試台股', principal: '3000000', positions: [['2330.TW', '1000', '2000']] }]);
  const accountChoice = panel(page).getByRole('combobox', { name: '持股帳戶' });
  type Phase = 'first' | 'second' | 'expired' | 'close';
  let phase: Phase = 'first';
  const gate = () => {
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    return { pending, release };
  };
  const first = gate(), expired = gate(), closing = gate();
  const requests: Phase[] = [];
  type QuoteProgress = { started: number; consumed: number; aborted: number };
  // A fulfilled route alone does not prove the browser has read the body and the
  // serial feed has scheduled its next poll. Observe body consumption, then a
  // browser task (not a fake-clock timer) after the promise continuations drain.
  await page.addInitScript(() => {
    const progress: QuoteProgress = { started: 0, consumed: 0, aborted: 0 };
    (window as unknown as { holdingsMisProgress: QuoteProgress }).holdingsMisProgress = progress;
    const fetcher = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const url = new URL(typeof input === 'string' || input instanceof URL ? input : input.url, location.href);
      if (url.origin !== 'https://edge.test' || url.pathname !== '/functions/v1/market-chart'
        || !url.searchParams.get('quotes')?.split(',').includes('2330.TW')) return fetcher(input, init);
      progress.started++;
      init?.signal?.addEventListener('abort', () => progress.aborted++, { once: true });
      const response = await fetcher(input, init);
      const json = response.json.bind(response);
      response.json = async () => {
        const body = await json();
        const channel = new MessageChannel();
        channel.port1.onmessage = () => {
          progress.consumed++;
          channel.port1.close();
          channel.port2.close();
        };
        channel.port2.postMessage(null);
        return body;
      };
      return response;
    };
  });
  const progress = () => page.evaluate(() => (window as unknown as { holdingsMisProgress: QuoteProgress }).holdingsMisProgress);
  const pending = async () => {
    const state = await progress();
    return state.started - state.consumed;
  };
  const waitForSettled = async (step: string) => {
    await expect.poll(async () => {
      const state = await progress();
      return { pending: state.started - state.consumed, aborted: state.aborted };
    }, { message: step + ': quote body consumed, without aborting the batch' }).toEqual({ pending: 0, aborted: 0 });
  };
  await open(page, () => page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('symbol') === '2330.TW' && params.get('interval') === '1d')
      return route.fulfill({ json: dailyPayload('2330.TW') });
    if (!params.get('quotes')?.split(',').includes('2330.TW')) return route.fallback();
    // Capture the phase at request time, not after a slow fixture is released.
    const requestedPhase = phase;
    requests.push(requestedPhase);
    if (requestedPhase === 'first') await first.pending;
    if (requestedPhase === 'expired') await expired.pending;
    if (requestedPhase === 'close') await closing.pending;
    const result = requestedPhase === 'close' ? recordedClosingPrice() : recordedMis('2330.TW', requestedPhase === 'expired' ? 'second' : requestedPhase);
    return route.fulfill({ json: { results: { '2330.TW': result }, errors: {} } });
  }));
  await accountChoice.selectOption({ label: '測試台股 · TWD' });
  const position = panel(page).getByRole('article', { name: '2330.TW 持股' });
  await position.locator('summary.holding-compact-row').click();
  const account = panel(page).locator('details').filter({ has: page.locator('summary', { hasText: /^帳戶小計$/ }) });
  const market = panel(page).getByTestId('holdings-spot-subtotals');
  const total = panel(page).getByRole('region', { name: '台股總計' });
  try {
    await expect.poll(() => requests.includes('first')).toBe(true);
    await expect(position.getByText('2,145.00', { exact: true })).toBeVisible();
    await expect(position).toContainText('非即時');
    first.release();
    await expect(position.getByText('2,165.00', { exact: true })).toBeVisible();
    await expect(position).toContainText('證交所即時');
    await expect(position).toContainText('+165,000.00');
    await expect(position).toContainText('+20,000.00');
    await expect(total).toContainText('2,165,000.00 TWD');
    await expect(total).toContainText('165,000.00 TWD');
    const principal = panel(page).getByRole('region', { name: '帳戶本金摘要' });
    await expect(principal).toContainText('3,165,000.00');
    await expect(principal).toContainText('5.50%');
    await expect(total).toContainText('5.50%');
    await account.locator('summary').click();
    await expect(account).toContainText('TWD 市值 2,165,000.00');
    await expect(account).toContainText('今日損益 +20,000.00');
    await market.locator('summary').click();
    await expect(market).toContainText('未實現損益 +165,000.00');
    await expect(market).toContainText('今日損益 +20,000.00');
    await waitForSettled('first MIS');
    phase = 'second';
    await page.clock.fastForward(80_000);
    await expect(position.getByText('2,170.00', { exact: true })).toBeVisible();
    await expect(position).toContainText('+170,000.00');
    await expect(total).toContainText('2,170,000.00 TWD');
    await expect(account).toContainText('今日損益 +25,000.00');
    await expect(market).toContainText('未實現損益 +170,000.00');
    await expect(principal).toContainText('3,170,000.00');
    await expect(principal).toContainText('5.67%');
    await expect(total).toContainText('5.67%');
    await expect(market).toContainText('5.67%');
    if (info.project.name === 'iphone-webkit' && process.env.ATLAS_HOLDINGS_PRINCIPAL_SCREENSHOT) {
      await page.setViewportSize({ width: 390, height: 844 });
      await principal.scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath('holdings-principal-390.png'), scale: 'css' });
    }
    if (info.project.name === 'iphone-webkit' && process.env.ATLAS_HOLDINGS_LIVE_SCREENSHOT) {
      await page.setViewportSize({ width: 390, height: 844 });
      await position.scrollIntoViewIfNeeded();
      await page.screenshot({ path: process.env.ATLAS_HOLDINGS_LIVE_SCREENSHOT, scale: 'css' });
    }
    await waitForSettled('second MIS');
    phase = 'expired';
    await page.clock.fastForward(32 * 60_000);
    await expect.poll(() => requests.includes('expired'), { message: 'expired MIS request started' }).toBe(true);
    // Force the slow-CI ordering: the expiry timer clears the live quote even
    // though the previous poll is still blocked and no close request has started.
    await expect(position).toContainText('非即時');
    await expect(total).toContainText('2,145,000.00 TWD');
    await expect.poll(pending).toBeGreaterThan(0);
    expect(requests).not.toContain('close');
    expired.release();
    await waitForSettled('expired MIS before advancing to close');

    phase = 'close';
    await page.clock.fastForward(finalClose + 10 * 60_000 - await page.evaluate(() => Date.now()));
    await expect.poll(() => requests.includes('close'), { message: 'closing quote request started within the close grace period' }).toBe(true);
    // A close request being sent is distinct from a close being applied.
    await expect.poll(pending).toBeGreaterThan(0);
    await expect(total).toContainText('2,145,000.00 TWD');
    closing.release();
    await waitForSettled('closing Yahoo response');
    await expect(total).toContainText('2,180,000.00 TWD');
    await expect(position).toContainText(/2026-11-27 · Yahoo 延遲行情.*（非即時）/);
    await expect(account).toContainText('今日損益 +35,000.00');
    await page.clock.fastForward(31 * 60_000);
    await expect(total).toContainText('2,180,000.00 TWD');
  } finally { first.release(); expired.release(); closing.release(); }
});

test('holdings poll only visible positions in the active account and stop when backgrounded, left, or signed out', async ({ page }) => {
  await page.clock.install({ time: liveStart });
  await mockDeviceAccount(page);
  await seedHoldings(page, [
    { name: '帳戶甲', positions: [['6488.TWO', '100', '500'], ['2330.TW', '0.0464', '2000']] },
    { name: '帳戶乙', positions: [['2330.TW', '1', '2000']] },
  ]);
  const batches: LiveSymbol[][] = [];
  await open(page, () => page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    const symbol = params.get('symbol') as LiveSymbol;
    if (Object.hasOwn(previousCloses, symbol) && params.get('interval') === '1d')
      return route.fulfill({ json: dailyPayload(symbol) });
    const symbols = (params.get('quotes') ?? '').split(',').filter((item): item is LiveSymbol => Object.hasOwn(previousCloses, item));
    if (!symbols.length) return route.fallback();
    batches.push(symbols);
    const results = Object.fromEntries(symbols.map(item => [item, recordedMis(item, 'first')]));
    return route.fulfill({ json: { results, errors: {} } });
  }));

  const position = (symbol: LiveSymbol) => panel(page).getByRole('article', { name: `${symbol} 持股` });
  const choice = panel(page).getByRole('combobox', { name: '持股帳戶' });
  const hidden = panel(page).getByRole('region', { name: '已隱藏持股', exact: true });
  const navigation = page.getByRole('navigation', { name: '主要頁面' }).filter({ visible: true });
  const goto = (name: string) => navigation.getByRole('button', { name, exact: true }).click();
  await expect(position('6488.TWO')).toBeVisible();
  await expect(position('2330.TW')).toHaveCount(1);
  await position('2330.TW').locator('summary.holding-compact-row').click();
  await expect(position('2330.TW')).toContainText('證交所即時');
  // The 0.0464-share lot crosses TWD 100 at the live price but not at the confirmed close.
  await expect(panel(page).getByRole('region', { name: '帳戶甲 帳戶損益' }).getByRole('article')).toHaveCount(1);

  const pollOnce = async () => {
    const start = batches.length;
    await page.clock.fastForward(65_000);
    await expect.poll(() => batches.length).toBeGreaterThan(start);
    return batches.slice(start).flat();
  };
  const noPoll = async () => {
    const start = batches.length;
    await page.clock.fastForward(65_000);
    await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => resolve())));
    expect(batches).toHaveLength(start);
  };

  await choice.selectOption({ label: '帳戶甲 · TWD' });
  await expect(position('2330.TW')).toHaveCount(0);
  await expect(hidden.locator('summary')).toHaveText('已隱藏 1 檔');
  expect(new Set(await pollOnce())).toEqual(new Set(['6488.TWO']));
  await position('6488.TWO').locator('summary.holding-compact-row').click();
  await expect(position('6488.TWO')).toContainText('證交所即時');
  await position('6488.TWO').getByRole('button', { name: '隱藏', exact: true }).click();
  await expect(panel(page).getByRole('article')).toHaveCount(0);
  await noPoll();
  await hidden.locator('summary').click();
  await hidden.getByRole('listitem', { name: '6488.TWO 已隱藏' }).getByRole('button', { name: '取消隱藏' }).click();
  await position('6488.TWO').locator('summary.holding-compact-row').click();
  await expect(position('6488.TWO')).toContainText('證交所即時');

  const setHidden = (value: boolean) => page.evaluate(background => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: background });
    document.dispatchEvent(new Event('visibilitychange'));
  }, value);
  await setHidden(true);
  await expect(position('6488.TWO')).toContainText('非即時');
  await noPoll();
  await setHidden(false);
  await expect(position('6488.TWO')).toContainText('證交所即時');

  await goto('我的');
  await expect(panel(page)).not.toBeVisible();
  await noPoll();
  await goto('自選');
  if (!await panel(page).isVisible()) await selectHoldings(page);
  await expect(position('6488.TWO')).toBeVisible();
  expect(await pollOnce()).toContain('6488.TWO');
  await goto('我的');
  await page.getByRole('button', { name: '登出 Atlas', exact: true }).click();
  await goto('自選');
  if (!await panel(page).isVisible()) await selectHoldings(page);
  await expect(panel(page)).toContainText('尚未匯入持股');
  await noPoll();
});


test('Taiwan dividend cashflow converts imported lots once and stays local', async ({ page }, info) => {
  await page.clock.setFixedTime(new Date('2026-12-09T16:05:00Z')); // Taipei Dec 10, one day newer than the snapshot.
  await mockMarketLogin(page);
  const requests: string[] = [];
  let publishWindow = true;
  await open(page, async () => {
    await page.route('**/report/tw-cash-dividends.json', route => {
      requests.push(route.request().url() + (route.request().postData() ?? ''));
      const checked = '2026-12-09';
      // Deliberately different from a re-derived offset window: use the reported dates verbatim.
      const window = publishWindow ? { start: '2025-12-01', end: '2027-03-20' } : undefined;
      return route.fulfill({ json: { version: 1, generatedAt: '2026-12-09T01:27:32Z', window, stocks: {
        '2330.TW': { checked, events: [
          { exDate: '2026-07-16', paymentDate: null, perShare: 25.5, perCurrentShare: 2.55, year: '2026' },
          { exDate: '2026-12-10', paymentDate: null, perShare: 20, year: '2026' },
        ] },
        '6488.TWO': { checked, events: [] },
        '2454.TW': { checked, events: [{ exDate: 'bad', perShare: 3 }] },
      } } });
    });
  });
  await create(page);
  await paste(page, '代號\t張數\t平均成本\n2330\t1\t812.34567\n6488\t1\t100\n2454\t1\t100');
  await expect(importer(page).getByRole('textbox', { name: '第 2 列股數' })).toHaveValue('1000');
  await save(page);
  const summary = panel(page).locator('summary').filter({ hasText: '台股股息現金流' });
  await summary.click();
  const card = panel(page).locator('details').filter({ has: page.locator('summary', { hasText: '台股股息現金流' }) });
  await expect(card).toContainText('20,000.00');
  await expect(card).toContainText('422.00');
  await expect(card).toContainText('發放日未公告');
  const yields = card.getByRole('region', { name: '個人殖利率' });
  const emptyRecord = yields.getByRole('listitem').filter({ hasText: '6488.TWO' });
  const missingRecord = yields.getByRole('listitem').filter({ hasText: '2454.TW' });
  await expect(emptyRecord).toContainText('顯示期間（2025/12/01–2027/03/20）內無除息');
  await expect(missingRecord).toContainText('股利資料未涵蓋');
  await expect(missingRecord).not.toContainText('內無除息');
  await expect(yields.getByRole('listitem').filter({ hasText: '2330.TW' })).not.toContainText('內無除息');
  await expect(yields.getByRole('listitem').filter({ hasText: '2330.TW' })).toContainText('0.31%');
  await expect(yields).toContainText('完整歷史另行保存。');
  expect(requests).toHaveLength(1);
  expect(requests[0]).not.toMatch(/2330|2454|6488|812\.34567|PRIVATE-LOCAL-ONLY|quantity/);
  await layout(page);
  if (info.project.name === 'mobile-chromium' && page.viewportSize()?.width === 390) {
    await card.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('dividend-cashflow-390.png') });
  }
  publishWindow = false;
  await summary.click();
  await expect(yields).not.toBeVisible();
  await summary.click();
  await expect(emptyRecord).toContainText('本次快照未收錄除息事件（未提供顯示期間）');
  await expect(emptyRecord).not.toContainText('顯示期間（');
  await expect(card).toContainText('20,000.00');
  expect(requests).toHaveLength(2);
  expect(requests[1]).toBe(requests[0]);
});

test('private position history: weekly exits remain separate from inventory, optional open positions and other accounts', async ({ page }) => {
  await installLineAccount(page);
  const ids = ['10000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000002'];
  const entry = (id: string, i: number) => ({ account: { id, name: '範例帳戶' + i, kind: 'us-broker', currency: 'USD', broker: 'cathay' }, holdings: [], revision: 1 });
  const scopes: unknown[] = [];
  const tracking=new Set<string>();
  await page.route('**/functions/v1/user-settings', route => {
    const b = route.request().postDataJSON();
    if (b.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    if (b.action === 'holdings.list') return route.fulfill({ json: { ok: true, data: { version: 1, accounts: ids.map(entry) } } });
    if (b.action === 'holdings.historySettings') return route.fulfill({json:{ok:true,data:{tracking:[...tracking],mexc:[]}}});
    if (b.action === 'holdings.historyClosed') return route.fulfill({json:{ok:true,data:{rows:[],next:null}}});
    if (b.action === 'holdings.historyLatest') return route.fulfill({json:{ok:true,data:{day:null}}});
    if (b.action === 'holdings.historyCapture') {
      if (b.enabled) tracking.add(b.accountId); else tracking.delete(b.accountId);
      return route.fulfill({json:{ok:true,data:{saved:true}}});
    }
    if (b.action === 'holdings.historyWeek') {
      scopes.push(b.accountId);
      const row = { accountId: ids[0], day:b.week, quantity:'2', currency:'USD' };
      const rows = b.accountId === ids[1] ? [] : [
        { ...row, kind:'trade',symbol:'EXIT',key:'c',side:'sell',amount:'30',outcome:'closed' },
        { ...row, kind:'trade',symbol:'PART',key:'p',side:'sell',amount:'10',outcome:'partial' },
        { ...row, kind:'observation',symbol:'MOVE',key:'m',quantity:'0' },
        { ...row, kind:'open',symbol:'OPEN',key:'o',averageCost:'20' },
      ];
      return route.fulfill({ json: { ok:true,data:{rows,next:null,tracking:[...tracking]} } });
    }
    return route.fulfill({json:{ok:true, data:[]}});
  });
  await open(page);
  const history = panel(page).getByText('持倉歷史與每週回顧', {exact:true});
  await expect(history).toBeVisible();
  await expect(panel(page).getByRole('button',{name:'開始保存庫存歷史 · 範例帳戶0'})).toBeVisible();
  expect(scopes).toEqual([]);
  await history.click();
  const region=panel(page).getByRole('region',{name:'私人持倉回顧'});
  await expect(region).toContainText('本週已平倉 · 1 筆');
  await expect(region.getByText('EXIT', {exact:true})).toBeVisible();
  await expect(region.getByText('OPEN', {exact:true})).toBeVisible();
  await panel(page).getByRole('checkbox',{name:'納入仍持有部位的評論'}).uncheck();
  await expect(region.getByText('OPEN',{exact:true})).toHaveCount(0);
  await region.getByText('其他成交（含待核對） · 1 筆').click();
  await expect(region).toContainText('部分減碼，成交後仍有庫存');
  await region.getByText('庫存變更 · 1 筆').click();
  await expect(region).toContainText('單憑庫存變動不能判定是賣出');
  await panel(page).getByRole('button',{name:'上一週'}).click();
  await expect.poll(() => scopes.length).toBe(2);
  await panel(page).getByRole('combobox',{name:'持股帳戶'}).selectOption(ids[1]!);
  await expect(region).toContainText('本週已平倉 · 0 筆');
  await expect(region.getByText('EXIT',{exact:true})).toHaveCount(0);
  expect([...tracking]).toEqual([]);
  await expect(region.getByRole('heading',{name:'庫存歷史保存設定'})).toBeVisible();
  await region.getByRole('button',{name:'開始保存庫存歷史 · 範例帳戶1'}).click();
  await expect.poll(() => [...tracking]).toEqual([ids[1]]);
  await expect(region).toContainText('範例帳戶1：保存中');
  expect(scopes.at(-1)).toBe(ids[1]);
  expect(await page.evaluate(() => JSON.stringify({...localStorage}))).not.toContain('EXIT');
});

test('private position history: date tracks week buttons; confirmed clear survives a failed refresh only for that account', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-11T18:10:00Z'));
  await installLineAccount(page);
  const ids = ['10000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000002'];
  const accounts = ids.map((id, i) => ({
    account: { id, name: '範例帳戶' + i, kind: 'us-broker', currency: 'USD', broker: 'cathay' }, holdings: [], revision: 1,
  }));
  const clears: string[] = [];
  let failRead = false;
  await page.route('**/functions/v1/user-settings', route => {
    const b = route.request().postDataJSON();
    if (b.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    if (b.action === 'holdings.list') return route.fulfill({ json: { ok: true, data: { version: 1, accounts } } });
    if (b.action === 'holdings.historySettings') return route.fulfill({json:{ok:true,data:{tracking:ids,mexc:[]}}});
    if (b.action === 'holdings.historyClosed') return route.fulfill({json:{ok:true,data:{rows:[],next:null}}});
    if (b.action === 'holdings.historyCapture' && b.enabled === false) {
      clears.push(b.accountId);
      failRead = clears.length === 2;
      return route.fulfill({ json: { ok: true, data: { saved: failRead } } });
    }
    if (b.action === 'holdings.historyWeek') {
      if (failRead) return route.fulfill({ status: 503, json: { ok: false } });
      const base = { accountId: ids[0], day: b.week, quantity: '47', currency: 'USD' };
      const rows = [
        { ...base, key: 'private', symbol: 'GONE', kind: 'observation' },
        { ...base, key: 'position', symbol: 'GONE', kind: 'open' },
        { ...base, key: 'trade', symbol: 'EXIT', kind: 'trade', quantity: '2', side: 'sell', amount: '30', outcome: 'closed' },
        { ...base, key: 'other', symbol: 'KEEP', accountId: ids[1], kind: 'observation', quantity: '8' },
      ];
      return route.fulfill({ json: { ok: true, data: { rows, next: null, tracking: ids } } });
    }
    return route.fulfill({ json: { ok: true, data: [] } });
  });
  await open(page);
  await panel(page).getByText('持倉歷史與每週回顧', { exact: true }).click();
  const region = panel(page).getByRole('region', { name: '私人持倉回顧' });
  const date = panel(page).getByLabel('查看日期');
  await expect(date).toHaveValue('2026-12-12');
  await date.fill('2026-11-04');
  await expect(region).toContainText('2026-11-02');
  await panel(page).getByRole('button', { name: '上一週' }).click();
  await expect(date).toHaveValue('2026-10-28');
  await expect(panel(page)).toContainText('2026-10-26 ～ 2026-11-01');
  await expect(region).toContainText('2026-10-26');
  await panel(page).getByRole('button', { name: '下一週' }).click();
  await expect(date).toHaveValue('2026-11-04');
  await expect(region).toContainText('2026-11-02');
  await expect(region.getByRole('heading',{name:'庫存歷史保存設定'})).toBeVisible();
  const clear = region.getByRole('button', { name: '停止並清除庫存歷史 · 範例帳戶0' });
  page.on('dialog', dialog => dialog.accept());
  await clear.click();
  await expect(region.getByRole('alert')).toContainText('未能確認變更');
  await expect(region).toContainText('最近觀察 47 單位');
  await clear.click();
  await expect(region.getByRole('alert')).toContainText('無法載入本週回顧');
  expect(clears).toEqual([ids[0], ids[0]]);
  await expect(region).not.toContainText('GONE');
  await expect(region).not.toContainText('47 單位');
  await expect(region).toContainText('本週已平倉 · 0 筆');
  await region.getByText('庫存變更 · 1 筆').click();
  await expect(region.getByText('KEEP', { exact: true })).toBeVisible();
  await region.getByText('其他成交（含待核對） · 1 筆').click();
  await expect(region.getByText('EXIT', { exact: true })).toBeVisible();
  await expect(region).toContainText('不判定平倉');
});


test('holdings keeps the same selectable quote tabs on a phone and returns to the chosen Watchlist source', async ({ page }) => {
  await page.setViewportSize({ width: 600, height: 958 });
  await open(page);
  const bar = page.locator('.watchlist-board .wb-toolbar');
  const sources = bar.getByRole('group', { name: '行情來源' });
  await expect(sources.getByRole('button')).toHaveText(['我的清單', 'LINE 熱門', '突破訊號']);
  await expect(bar.getByRole('button', { name: '持股', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(sources.getByRole('button', { pressed: true })).toHaveCount(0);
  await expect(page.locator('.watchlist-board .wb-list-toolbar')).toHaveCount(0);
  await sources.getByRole('button', { name: '突破訊號', exact: true }).click();
  await expect(sources.getByRole('button', { name: '突破訊號' })).toHaveAttribute('aria-pressed', 'true');
  await expect(bar.getByRole('button', { name: '持股', exact: true })).toHaveAttribute('aria-pressed', 'false');
  await selectHoldings(page);
  await expect(sources.getByRole('button')).toHaveText(['我的清單', 'LINE 熱門', '突破訊號']);
  await expect(sources.getByRole('button', { pressed: true })).toHaveCount(0);
  await expect(page.locator('.watchlist-board .wb-list-toolbar')).toHaveCount(0);
  await sources.getByRole('button', { name: '突破訊號', exact: true }).click();
  await expect(sources.getByRole('button', { name: '突破訊號' })).toHaveAttribute('aria-pressed', 'true');
});

test('F4 reconciled cash and negative adjustment fit desktop, iPad and phone', async ({page})=>{
  await installLineAccount(page);
  const accountId='c6729953-265c-477b-a250-8a3fadeaab5d';
  const account={id:accountId,name:'現金帳測試',kind:'tw-broker',currency:'TWD',broker:'sinopac',
    principal:'1000000',principalSetAt:'2026-12-17T03:00:00.000Z',principalOpening:[['2330.TW','1000','100']]};
  let revision=7;
  let cashAdjustments: Record<string,unknown>[]=[];
  const purchasedOldAccount=()=>({version:1,accounts:[{
    account:{...account,cashAdjustments},holdings:[],revision,
  }]});
  await open(page,()=>page.route('**/functions/v1/user-settings', route=>{
    const body=route.request().postDataJSON();
    if (body.action==='access.get') return route.fulfill({json:accessEnvelope(undefined,'cloud',true)});
    // The cloud shell starts these explicit, read-only side requests. This
    // fixture has no notification inbox, cloud lists/parameters or API sync.
    if (body.action==='push.inbox.status') return route.fulfill({json:{ok:true,data:{enabled:false}}});
    if (body.action==='stocks.list' || body.action==='watchlists.list') return route.fulfill({json:{ok:true,data:[]}});
    if (body.action==='holdings.mexc.status') return route.fulfill({json:{ok:true,data:{connections:[],retryAt:null,configured:false}}});
    if (body.action==='holdings.sinopac.status') return route.fulfill({status:403,json:{ok:false,error:'此帳號無永豐同步權限。'}});
    if (body.action==='holdings.historySettings') return route.fulfill({json:{ok:true,data:{tracking:[accountId],mexc:[]}}});
    if (body.action==='holdings.list') return route.fulfill({json:{ok:true,data:purchasedOldAccount()}});
    if (body.action==='holdings.statement.status') return route.fulfill({json:{ok:true,data:{
      links:[{accountId,broker:'sinopac',market:'TW',pending:0}],messages:[],unlinkedPending:0,
    }}});
    if (body.action==='holdings.statement.cashLedger') return route.fulfill({json:{ok:true,data:{accounts:[{
      revision,accountId,status:'ready',trades:[{id:'sinopac:TW:fixture-sale',accountId,symbol:'2330.TW',
        tradeDate:'2026-12-21',appliedAt:'2026-12-21T09:00:00Z',quantity:'1000',amount:'120000',
        side:'sell',currency:'TWD',before:'1000',after:'0'}],
    }]}}});
    if (body.action==='holdings.adjustCash') {
      expect(body.accountId).toBe(accountId);
      expect(body.expectedRevision).toBe(revision);
      cashAdjustments=[{...body.adjustment,at:'2026-12-22T09:00:00.000Z'}];
      revision++;
      return route.fulfill({json:{ok:true,data:purchasedOldAccount()}});
    }
    return route.fallback();
  }));
  await panel(page).getByRole('combobox',{name:'持股帳戶'}).selectOption(accountId);
  const principal=panel(page).getByRole('region',{name:'帳戶本金摘要'});
  await expect(principal).toContainText('1,020,000.00 TWD');
  await expect(principal).toContainText('已實現損益');
  await expect(principal).toContainText('20,000.00 TWD');
  const adjust=panel(page).getByRole('form',{name:'調整現金'});
  await adjust.getByLabel('現金調整（TWD）').fill('-500');
  await adjust.getByLabel('現金調整備註').fill('帳戶管理費');
  await adjust.getByLabel('這筆錢是').selectOption('income');
  await adjust.getByRole('button',{name:'調整現金'}).click();
  await expect(principal).toContainText('1,019,500.00 TWD');
  // A fee is a cost, not a withdrawal: the capital stays and the return falls.
  await expect(principal).toContainText('1,000,000.00 TWD');
  await expect(principal).toContainText('1.95%');
  expect(cashAdjustments[0]!.note).toBe('損益：帳戶管理費');
  for(const [width,height] of [[1440,900],[1194,834],[834,1194],[390,844]] as const){
    await page.setViewportSize({width,height});
    await settleLayout(page);
    const box=await adjust.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.width).toBeGreaterThan(200);
    expect(box!.x+box!.width).toBeLessThanOrEqual(width);
    expect((await adjust.getByRole('button',{name:'調整現金'}).boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(0);
  }
});

test('B21 broker opening cash and last active week through the holdings page', async({page})=>{
  await installLineAccount(page);
  const id='c6729953-265c-477b-a250-8a3fadeaab5d', at='2026-09-30T12:00:00.000Z';
  const old='2025-10-09', week='2025-10-06';
  let receipt='', attempts=0, late=false;
  const included:Record<string,boolean>={};
  const revision=()=>2+(receipt?1:0)+Object.keys(included).length;
  const lateTrades=()=>[{side:'buy',amount:'100',before:'0',after:'1'},{side:'sell',amount:'130',before:'1',after:'0'}]
    .map(t=>({id:'sinopac:TW:'+t.side,accountId:id,quantity:'1',symbol:'2330.TW',currency:'TWD',tradeDate:'2026-09-30',appliedAt:'2026-09-30T13:00:00Z',
      openingCashIncluded:included['sinopac:TW:'+t.side],...t}));
  const document=()=>({version:1,accounts:[{account:{id,name:'範例台股',kind:'tw-broker',broker:'sinopac',currency:'TWD',
    principal:'1000000',...(receipt?{principalSetAt:at,principalOpening:[],cashAdjustments:[{id:receipt,at,opening:true,amount:'23000',note:'券商起始現金'}]}:{})},holdings:[],revision:revision()}]});
  const envelope=(data:unknown)=>({json:{ok:true,data}});
  await open(page,()=>page.route('**/functions/v1/user-settings',route=>{
    const b=route.request().postDataJSON();
    switch(b.action){
      case 'access.get':return route.fulfill({json:accessEnvelope(undefined,'cloud',true)});
      case 'holdings.list':return route.fulfill(envelope(document()));
      case 'holdings.historySettings':return route.fulfill(envelope({tracking:[id],mexc:[]}));
      case 'holdings.statement.status':return route.fulfill(envelope({links:[{accountId:id,broker:'sinopac',market:'TW',pending:0}],messages:[],unlinkedPending:0}));
      case 'holdings.statement.cashLedger':return route.fulfill(envelope({accounts:[{accountId:id,revision:revision(),status:'ready',trades:late?lateTrades():[]}]}));
      case 'holdings.initializeCash':
        attempts++;
        expect({cash:b.cash,rev:b.expectedRevision,id:b.accountId}).toEqual({cash:'1023000',rev:2,id});
        expect(b.receiptId).toMatch(/^[a-f\d-]{36}$/i);
        receipt=b.receiptId;return route.fulfill(envelope(document()));
      case 'holdings.confirmCashBoundary':
        expect(b.since).toBe(at);
        expect(b.expectedRevision).toBe(revision());
        expect(b.accountId).toBe(id);
        included[b.tradeId]=b.included;return route.fulfill(envelope(document()));
      case 'holdings.historyLatest':return route.fulfill(envelope({day:old}));
      case 'holdings.historyWeek':return route.fulfill(envelope({tracking:[id],next:null,rows:b.week!==week?[]:[{
        key:'real',symbol:'XYZ',kind:'trade',day:old,accountId:id,quantity:'2',currency:'TWD',side:'sell',amount:'33',outcome:'unknown'}]}));
      case 'holdings.historyClosed': return route.fulfill(envelope({rows:[{key:'x',symbol:'XYZ',currency:'TWD',opened:null,closed:old,quantity:'2',buyAvg:null,sellAvg:'17',profit:null,days:null,reliable:true}],next:null}));
      default:return route.fulfill(envelope([]));
    }
  }));
  const p=panel(page).getByRole('region',{name:'帳戶本金摘要'});
  await expect(p).toContainText('輸入一次即可開始記帳');
  await expect(p).not.toContainText('固定起算點');
  await p.getByLabel('輸入券商目前的現金餘額（TWD，不含持股）').fill('1023000');
  await p.getByRole('button',{name:'設定現金起點'}).click();
  await expect(p.getByText('1,023,000.00 TWD',{exact:true})).toHaveCount(3);
  await expect(p).toContainText('0.00%');await expect(p).toContainText('0.00 TWD');expect(attempts).toBe(1);
  await expect(panel(page).getByRole('button',{name:/停止並清除庫存歷史/})).toBeVisible();
  await panel(page).getByText('持倉歷史與每週回顧',{exact:true}).click();
  await expect(panel(page).getByLabel('查看日期')).toHaveValue(old);
  await expect(panel(page).getByRole('region',{name:'已平倉紀錄'})).toContainText('買進成本未知');
  await panel(page).getByRole('button',{name:'下一週'}).click();
  await expect(panel(page).getByLabel('查看日期')).toHaveValue('2025-10-16');

  // A late date-only statement must not freeze this ledger forever or count the same cash twice.
  late=true; await page.reload();await selectHoldings(page);
  const verify=p.getByRole('region',{name:'核對起算日成交'});
  await expect(verify).toContainText('2026-09-30');
  await verify.getByRole('button',{name:'已含在起始現金',exact:true}).first().click();
  await expect(verify.getByRole('button',{name:'尚未計入起始現金',exact:true})).toHaveCount(1);
  await verify.getByRole('button',{name:'尚未計入起始現金',exact:true}).click();
  await expect(p.getByText('1,023,130.00 TWD',{exact:true})).toHaveCount(2);
  await expect(p.getByText('1,023,100.00 TWD',{exact:true})).toHaveCount(1);
  await expect(p.getByText('30.00 TWD',{exact:true})).toBeVisible();
  expect(included).toEqual({'sinopac:TW:buy':true,'sinopac:TW:sell':false});
  await expect(verify).toHaveCount(0);
});

for (const from of ['summary button', 'settings form'] as const) test('a total typed as broker cash is corrected from the ' + from, async ({ page }) => {
  await installLineAccount(page);
  const id = '10000000-0000-4000-8000-000000000021', started = '2026-12-22T13:08:41.000Z', reset = '2026-12-23T07:00:00.000Z';
  const lots = [['2330.TW', '250', '91.69']]; // 22,922.50 held.
  let account: Record<string, unknown> = { id, name: '範例台股', kind: 'tw-broker', broker: 'sinopac', currency: 'TWD', principal: '300000',
    principalSetAt: started, principalOpening: lots, cashAdjustments: [{ id: '20000000-0000-4000-8000-000000000021', at: started, opening: true, amount: '22922.5', openingCash: '300000', note: '券商起始現金' }] };
  let revision = 2;
  let lost = from === 'summary button';
  const writes: unknown[] = [];
  const envelope = (data: unknown) => ({ json: { ok: true, data } });
  const saved = () => ({ version: 1, accounts: [{ revision, account, holdings: [{ id: '30000000-0000-4000-8000-000000000021', accountId: id, symbol: '2330.TW', market: 'TW',
    quantity: '250', averageCost: '91.69', costCurrency: 'TWD', source: 'import', updatedAt: started }] }] });
  await open(page, () => page.route('**/functions/v1/user-settings', route => {
    const b = route.request().postDataJSON();
    if (b.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud', true) });
    if (b.action === 'holdings.statement.status') return route.fulfill(envelope({ links: [{ accountId: id, broker: 'sinopac', market: 'TW', pending: 0 }], messages: [], unlinkedPending: 0 }));
    if (b.action === 'holdings.statement.cashLedger') return route.fulfill(envelope({ accounts: [{ accountId: id, revision, status: 'ready', trades: [] }] }));
    if (b.action === 'holdings.setPrincipal') {
      if (lost) { lost = false; return route.abort(); }
      expect(b.expectedRevision).toBe(revision);
      writes.push(b.principal);
      // Like atlas_holdings_action: an unchanged amount keeps the old start.
      if ((account.principal ?? null) !== b.principal) {
        account = { ...account, principal: undefined, principalOpening: undefined, principalSetAt: reset, ...(b.principal === null ? {} : { principal: b.principal, principalOpening: lots }) };
      }
      revision++;
    }
    return route.fulfill(envelope(b.action === 'holdings.list' || b.action === 'holdings.setPrincipal' ? saved() : []));
  }));
  const summary = panel(page).getByRole('region', { name: '帳戶本金摘要' });
  await expect(summary.getByText('322,922.50 TWD', { exact: true })).toBeVisible(); // Cash and holdings counted twice.
  if (from === 'summary button') {
    const fix = summary.getByRole('button', { name: '300,000.00 已包含持股，改成台股總資金' });
    await fix.click();
    // The request never arrives: the saved amount and start stay, and the same button can be used again.
    await expect(summary.getByRole('alert')).toContainText('未能確認修改');
    await expect(summary.getByText('322,922.50 TWD', { exact: true })).toBeVisible();
    expect(account).toMatchObject({ principal: '300000', principalSetAt: started });
    await fix.click();
  }
  else await panel(page).getByRole('button', { name: '儲存總資金', exact: true }).click();
  await expect(summary.getByText('300,000.00 TWD', { exact: true })).toBeVisible();
  await expect(summary.getByText('277,077.50 TWD', { exact: true })).toBeVisible();
  await expect(summary.getByText('0.00 TWD', { exact: true })).toBeVisible();
  await expect(summary.getByRole('button', { name: /已包含持股/ })).toHaveCount(0);
  expect(writes).toEqual(['300000.0']); // One update; the saved amount is never cleared first.
  await expect(panel(page).getByRole('textbox', { name: '台股總資金（TWD）' })).toHaveValue('300000');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test('B21 disconnected MEXC closure history pages separately and falls back to its latest confirmed Taipei trading week', async({page})=>{
  await installLineAccount(page);
  const id='10000000-0000-4000-8000-000000000001',week='2025-10-06';
  const calls:{accountId:string;week?:string;page:number}[]=[];
  const row={id:'position-1',symbol:'RECENT_USDT',side:'short',leverage:'2',quantity:'5',entryPrice:'20',exitPrice:'18',
    realized:'9.75',fees:'-0.05',funding:null,openedAt:'2025-10-02T10:00:00Z',closedAt:'2025-10-05T16:02:00Z',updatedAt:'2025-10-06T14:00:00Z'};
  const envelope=(data:unknown)=>({json:{ok:true,data}});
  await open(page,()=>page.route('**/functions/v1/user-settings',route=>{
    const b=route.request().postDataJSON();
    switch(b.action){
      case 'access.get': return route.fulfill({json:accessEnvelope(undefined,'cloud',true)});
      case 'holdings.list':return route.fulfill(envelope({version:1,accounts:[{account:{id,name:'交易所範例',kind:'crypto-exchange',currency:'USDT',broker:'mexc'},revision:0,holdings:[]}]}));
      case 'holdings.historySettings':return route.fulfill(envelope({tracking:[id],mexc:[]}));
      case 'holdings.mexc.status':return route.fulfill(envelope({connections:[],retryAt:null,configured:false}));
      case 'holdings.historyWeek':return route.fulfill(envelope({rows:[],tracking:[id],next:null}));
      case 'holdings.historyLatest':return route.fulfill(envelope({day:null}));
      case 'holdings.mexc.closed':
        calls.push({accountId:b.accountId,page:b.page,week:b.week});
        return route.fulfill(envelope({latestClosedDay:week,rows:b.week?(b.week===week?[row]:[]):b.page===0?[row]:
          [{...row,id:'position-2',symbol:'UNDATED_USDT',closedAt:null}],more:!b.week&&b.page===0}));
      default:return route.fulfill(envelope([]));
    }
  }));
  await panel(page).getByText('持倉歷史與每週回顧',{exact:true}).click();
  const all=panel(page).getByRole('region',{name:'已平倉紀錄',exact:true});
  await expect(all).toContainText('手續費 -0.05');
  await expect(all).toContainText('資金費 待核對');
  await expect(all).toContainText('平倉 2025-10-06');
  await expect(panel(page).getByLabel('查看日期')).toHaveValue(week);
  await expect(panel(page).getByRole('region',{name:'本週合約平倉'})).toContainText('RECENT_USDT · 2025-10-06 · 已實現 9.75 USDT');
  await all.getByRole('button',{name:'下一頁平倉紀錄'}).click();
  await expect(all).toContainText('UNDATED_USDT');
  await expect(all).toContainText('交易所更新 2025-10-06（平倉時間待確認）');
  await expect(all).not.toContainText('RECENT_USDT');
  await all.getByRole('button',{name:'上一頁平倉紀錄'}).click(); await expect(all).toContainText('RECENT_USDT');
  expect(calls.every(c=>c.accountId===id)).toBe(true);
  expect(calls.some(c=>c.week===week&&c.page===0)).toBe(true);
  expect(calls.some(c=>c.week===undefined&&c.page===1)).toBe(true);
});

test('B21 broker review suggests the recent broker week even when MEXC history is unavailable', async({page})=>{
  await page.clock.setFixedTime(new Date('2026-12-15T02:00:00Z'));
  await installLineAccount(page);
  const broker='10000000-0000-4000-8000-000000000001',mexc='10000000-0000-4000-8000-000000000002';
  const recent='2026-12-11',week='2026-12-07';
  const entry=(id:string,name:string,kind:string,source:string,currency:string)=>({
    account:{id,name,kind,broker:source,currency},revision:0,holdings:[],
  });
  const ok=(data:unknown)=>({json:{ok:true,data}});
  await open(page,()=>page.route('**/functions/v1/user-settings',route=>{
    const b=route.request().postDataJSON();
    switch(b.action){
      case 'access.get':return route.fulfill({json:accessEnvelope(undefined,'cloud',true)});
      case 'holdings.list':return route.fulfill(ok({version:1,accounts:[
        entry(broker,'券商範例','us-broker','cathay','USD'),entry(mexc,'交易所範例','crypto-exchange','mexc','USDT')]}));
      case 'holdings.historySettings':return route.fulfill(ok({tracking:[broker,mexc]}));
      case 'holdings.mexc.status':return route.fulfill(ok({connections:[],retryAt:null,configured:false}));
      case 'holdings.historyClosed':return route.fulfill(ok({rows:[],next:null}));
      case 'holdings.historyLatest':return route.fulfill(ok({day:recent}));
      case 'holdings.historyWeek':return route.fulfill(ok({tracking:[broker,mexc],next:null,rows:b.week===week?[{
        key:'exit',symbol:'BROKEREXIT',kind:'trade',day:recent,accountId:broker,quantity:'2',currency:'USD',side:'sell',amount:'33',outcome:'closed',
      }]:[]}));
      case 'holdings.mexc.closed':return route.fulfill({status:503,json:{ok:false}});
      default:return route.fulfill(ok([]));
    }
  }));
  await panel(page).getByText('持倉歷史與每週回顧',{exact:true}).click();
  await expect(panel(page).getByLabel('查看日期')).toHaveValue(recent);
  await expect(panel(page).getByText('BROKEREXIT',{exact:true})).toBeVisible();
  await expect(panel(page).getByRole('region',{name:'私人持倉回顧'}).getByRole('note')).toContainText('先顯示有券商紀錄的最近一週');
  const contracts=panel(page).getByRole('region',{name:'本週合約平倉'});
  await expect(contracts.getByRole('alert')).toContainText('未能讀取本週合約');
  await expect(contracts).not.toContainText('本週沒有可核對平倉日期的合約');
});

test('波段持股檢查：打開才計算，跌破排最前，同一檔多帳戶分列，手機不溢出', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-09T06:00:00Z'));
  await mockDeviceAccount(page);
  await mockMarketLogin(page);
  await open(page, () => page.route('https://edge.test/functions/v1/market-chart**', (route) => {
    const params = new URL(route.request().url()).searchParams;
    const ticker = params.get('symbol'), interval = params.get('interval');
    if ((ticker !== 'AAPL' && ticker !== 'MSFT') || (interval !== '1d' && interval !== '1mo')) return route.fallback();
    // The same $5 drop is real for AAPL, but entirely explained by MSFT's own cash dividend.
    const packet = yahooChart(ticker, interval);
    const raw = packet.chart.result[0]!, q = raw.indicators.quote[0]!, last = raw.timestamp.length - 1;
    if (ticker === 'MSFT') Object.assign(raw, { events: { dividends: { [raw.timestamp[last]!]: { date: raw.timestamp[last], amount: 5 } } } });
    q.open = q.open.map(() => 100);
    q.high = q.high.map(() => 101);
    q.low = q.low.map((_, i) => (i === last ? 94 : 99));
    q.close = q.close.map((_, i) => (i === last ? 95 : 100));
    raw.meta.regularMarketPrice = 95;
    return route.fulfill({ json: packet });
  }));
  const add = async (market: string, name: string, table: string) => {
    await panel(page).getByRole('button', { name: '新增帳戶', exact: true }).click();
    await panel(page).getByRole('combobox', { name: '帳戶市場' }).selectOption(market);
    await panel(page).getByRole('textbox', { name: '帳戶名稱' }).fill(name);
    await panel(page).getByRole('button', { name: '繼續匯入', exact: true }).click();
    await paste(page, table);
    await save(page);
  };
  await add('tw', '台股帳戶', '代號\t股數\t平均成本\n2330\t1000\t500');
  await add('us', '美股甲', 'Symbol,Quantity,Avg Cost\nAAPL,10,90\nMSFT,2,100');
  await add('us', '美股乙', 'Symbol,Quantity,Avg Cost\nAAPL,5,120');
  await panel(page).getByRole('combobox', { name: '持股帳戶' }).selectOption('all');
  const card = panel(page).locator('.swing-check'), rows = card.getByRole('listitem');
  await expect(rows).toHaveCount(0);
  await card.locator('summary').click();
  await expect(rows).toHaveCount(4);
  await expect(card.getByText('讀取日 K 中…')).toHaveCount(0);
  for (const index of [0, 1]) await expect(rows.nth(index)).toContainText(/AAPL.*已跌破/);
  const first = rows.filter({ hasText: '美股甲' }).filter({ hasText: 'AAPL' });
  await expect(first).toContainText('98.5');
  await expect(first).toContainText('+85.00');
  await expect(first).toContainText('10/08 收盤跌破停損價');
  await expect(rows.filter({ hasText: '美股乙' })).toContainText('-107.50');
  const msft = rows.filter({ hasText: 'MSFT' });
  await expect(msft).toContainText('93.58');
  await expect(msft).not.toContainText('已跌破');
  await expect(rows.filter({ hasText: '2330.TW' })).toContainText(/接近停損|鎖住獲利|正常/);
  await expect(card).toContainText('不是投資建議');
  await page.setViewportSize({ width: 390, height: 844 });
  await layout(page);
  if (process.env.SWING_SHOT) await card.screenshot({ path: process.env.SWING_SHOT });
  await panel(page).getByRole('combobox', { name: '持股帳戶' }).selectOption({ label: '美股乙 · USD' });
  await expect(rows).toHaveCount(1);
});

test('trade review shows swing statistics first and sends only anonymous numbers when AI is pressed', async({page})=>{
  await page.clock.setFixedTime(new Date('2026-10-09T02:00:00Z'));
  await installLineAccount(page);
  const tw='10000000-0000-4000-8000-000000000001',mexc='10000000-0000-4000-8000-000000000002';
  const symbols=['2330.TW','2317.TW','2454.TW'];
  // Fills at the mocked daily closes, so the comparison with daily bars is real.
  const rows=Array.from({length:12},(_,i)=>{
    const symbol=symbols[i%3]!,bars=dailyBars(symbol),end=bars.length-4-i*9,start=end-3-i%5;
    const day=(n:number)=>new Date(bars[n]!.time*1000).toLocaleDateString('sv-SE',{timeZone:'Asia/Taipei'});
    const buy=bars[start]!.close,sell=bars[end]!.close;
    return {key:`${day(end)}|${symbol}`,symbol,currency:'TWD',opened:day(start),closed:day(end),quantity:'987',buyAvg:String(buy),sellAvg:String(sell),
      profit:String((sell-buy)*987),days:Math.round((Date.parse(day(end))-Date.parse(day(start)))/86400000),reliable:true};
  });
  const contract={id:'1',symbol:'BTC_USDT',side:'short',leverage:'20',quantity:'5',entryPrice:'100',exitPrice:'104',realized:'-4',fees:null,funding:null,
    openedAt:'2026-10-01T02:00:00Z',closedAt:'2026-10-03T02:00:00Z',updatedAt:'2026-10-03T02:00:00Z'};
  const sent:Record<string,unknown>[]=[]; let unconfigured=true;
  const ok=(data:unknown)=>({json:{ok:true,data}});
  await open(page,()=>page.route('**/functions/v1/user-settings',route=>{
    const b=route.request().postDataJSON();
    switch(b.action){
      case 'access.get':return route.fulfill({json:accessEnvelope(undefined,'cloud',true)});
      case 'holdings.list':return route.fulfill(ok({version:1,accounts:[
        {account:{id:tw,name:'PRIVATE 券商',kind:'tw-broker',broker:'sinopac',currency:'TWD'},revision:0,holdings:[]},
        {account:{id:mexc,name:'PRIVATE 交易所',kind:'crypto-exchange',broker:'mexc',currency:'USDT'},revision:0,holdings:[]}]}));
      case 'holdings.historySettings':return route.fulfill(ok({tracking:[]}));
      case 'holdings.mexc.status':return route.fulfill(ok({connections:[],retryAt:null,configured:false}));
      case 'holdings.historyClosed':return route.fulfill(ok({next:null,rows:[...rows,
        {key:'x',symbol:'2603.TW',currency:'TWD',opened:null,closed:'2026-09-01',quantity:'2',buyAvg:null,sellAvg:'17',profit:null,days:null,reliable:true}]}));
      case 'holdings.mexc.closed':return route.fulfill(ok({rows:b.week?[]:[contract],more:false,latestClosedDay:null}));
      case 'holdings.historyWeek':return route.fulfill(ok({rows:[],tracking:[],next:null}));
      case 'holdings.historyLatest':return route.fulfill(ok({day:null}));
      case 'holdings.review':
        sent.push(b);
        return unconfigured ? route.fulfill({status:503,json:{ok:false,error:'AI 尚未設定，統計仍可正常使用。'}}) : route.fulfill(ok({provider:'gemini',review:{
          findings:[{market:'TW',stat:'lossDays',text:'虧損單和獲利單抱得差不多久，停損沒有比較快。樣本少，只能當線索。'}],
          rules:['進場當天先寫下停損價，跌破就出場。','出場後 5 日回頭看一次，記錄是否賣得太早。'],limits:['看不出當時為什麼進場。']}}));
      default:return route.fulfill(ok([]));
    }
  }));
  await panel(page).getByText('持倉歷史與每週回顧',{exact:true}).click();
  const review=panel(page).getByRole('group',{name:'交易檢討',exact:true});
  await expect(review.getByRole('region')).toHaveCount(0);
  await review.getByText('交易檢討',{exact:true}).click();
  const stock=review.getByRole('region',{name:'台股（TWD）交易統計'});
  await expect(stock).toContainText('12 筆');
  await expect(stock).toContainText('少於 20 筆，樣本偏少');
  await expect(stock).toContainText('未納入：成本未知 1 筆');
  await expect(stock).toContainText('出場後 5 日');
  await expect(stock.getByRole('table')).toBeVisible();
  await expect(review.getByRole('region',{name:'永續合約（USDT）交易統計'})).toContainText('-4.00%');
  const ai=review.getByRole('region',{name:'AI 檢討'});
  await expect(ai).toContainText('不含代號、帳戶、日期、股數與金額');
  expect(sent).toHaveLength(0);
  await ai.getByRole('button',{name:'AI 檢討',exact:true}).click();
  await expect(ai.getByRole('alert')).toHaveText('AI 尚未設定，統計仍可正常使用。');
  unconfigured=false;
  await ai.getByRole('button',{name:'AI 檢討',exact:true}).click();
  await expect(ai).toContainText('進場當天先寫下停損價');
  await expect(ai).toContainText('依據：台股（TWD） 虧損單持有天數中位數');
  expect(sent).toHaveLength(2);
  expect(Object.keys(sent[1]!.review as object).sort()).toEqual(['groups','period','trades']);
  expect(JSON.stringify(sent[1]!.review)).not.toMatch(/PRIVATE|2330|2317|2454|BTC|987|2026|10000000/);
  await layout(page);
  // Reopening shows the saved review for the same numbers without another request; other numbers do not reuse it.
  await review.getByText('交易檢討',{exact:true}).click();
  await expect(ai).toHaveCount(0);
  await review.getByText('交易檢討',{exact:true}).click();
  await expect(ai).toContainText('進場當天先寫下停損價');
  await review.getByRole('button',{name:'全部',exact:true}).click();
  await expect(ai.getByRole('button',{name:'AI 檢討',exact:true})).toBeVisible();
  await expect(ai).not.toContainText('進場當天先寫下停損價');
  expect(sent).toHaveLength(2);
});

test('one Taiwan amount is shared by every Taiwan account', async ({ page }) => {
  await installLineAccount(page);
  const accounts = [['10000000-0000-4000-8000-000000000011', '甲台股', 'sinopac', '1000'], ['10000000-0000-4000-8000-000000000012', '乙台股', 'kgi', '500']] as const;
  let principal: string | null = null, revision = 1;
  const document = () => ({ version: 1, accounts: accounts.map(([id, name, broker, quantity], i) => ({ revision: i ? 1 : revision,
    account: { id, name, kind: 'tw-broker', broker, currency: 'TWD', ...(!i && principal ? { principal, principalSetAt: '2026-12-22T03:00:00.000Z' } : {}) },
    holdings: [{ id: id.replace(/^1/, '2'), accountId: id, symbol: '2330.TW', market: 'TW', quantity, averageCost: '100', costCurrency: 'TWD', source: 'import', updatedAt: '2026-12-22T03:00:00.000Z' }] })) });
  await open(page, () => page.route('**/functions/v1/user-settings', route => {
    const body = route.request().postDataJSON();
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud', true) });
    if (body.action === 'holdings.setPrincipal') { principal = body.principal; revision++; }
    return route.fulfill({ json: { ok: true, data: body.action === 'holdings.list' || body.action === 'holdings.setPrincipal' ? document()
      : body.action === 'holdings.statement.status' ? { links: [], messages: [], unlinkedPending: 0 } : [] } });
  }));
  const picker = panel(page).getByRole('combobox', { name: '持股帳戶' });
  const summary = panel(page).getByRole('region', { name: '帳戶本金摘要' });
  await picker.selectOption({ label: '甲台股 · TWD' });
  await panel(page).getByRole('textbox', { name: '台股總資金（TWD）' }).fill('250000');
  await panel(page).getByRole('button', { name: '儲存總資金', exact: true }).click();
  await expect(summary).toContainText('250,000.00 TWD');
  await expect(summary).toContainText('100,000.00 TWD'); // 250,000 less the cost held in both accounts.
  await expect(summary).toContainText('其他 1 個台股帳戶');
  await picker.selectOption({ label: '乙台股 · TWD' });
  await expect(panel(page)).toContainText('已填在「甲台股」，這裡不用再填');
  await expect(panel(page).getByRole('button', { name: '儲存總資金', exact: true })).toHaveCount(0);
});

test('manual import saves sale proceeds and realized gain atomically', async ({ page },info) => {
  await page.setViewportSize({ width:390,height:844 });
  await page.clock.setFixedTime(new Date('2026-12-29T15:00:00+08:00'));
  await mockDeviceAccount(page);
  // mockDeviceAccount already provides LINE identity and keeps device persistence enabled.
  await open(page, () => page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params=new URL(route.request().url()).searchParams;
    const symbol=params.get('symbol');
    if (params.get('interval')!=='1d' || (symbol!=='2330.TW' && symbol!=='2317.TW')) return route.fallback();
    const price=symbol==='2330.TW'?2140:229;
    const packet=dailyPayload('2330.TW'), base=packet.chart.result[0]!;
    const raw={...base,meta:{...base.meta,symbol}};
    raw.meta.regularMarketPrice=price;
    raw.meta.regularMarketTime=Date.parse('2026-12-29T13:30:00+08:00')/1000;
    raw.timestamp=['2026-12-28','2026-12-29'].map(date=>Date.parse(date+'T09:00:00+08:00')/1000);
    const q=raw.indicators.quote[0]!;
    q.open=q.high=q.low=q.close=[price,price];
    return route.fulfill({json:{chart:{result:[raw],error:null}}});
  }));
  await create(page);
  await paste(page,'代號,股數,平均成本\n2330,1000,1900\n2317,2000,210');
  await save(page);
  const settings = panel(page).getByRole('region', { name:'帳戶設定' });
  await panel(page).getByRole('link', { name:'本金與帳戶設定' }).click();
  await expect(settings).toBeFocused();
  await settings.getByRole('textbox', {name:'台股總資金（TWD）'}).fill('3000000');
  await settings.getByRole('button', {name:'儲存總資金'}).click();
  const initialSummary=panel(page).getByRole('region', {name:'帳戶本金摘要'});
  await expect(initialSummary).toContainText('680,000.00');
  await expect(initialSummary).toContainText('3,278,000.00');
  await expect(initialSummary).toContainText('9.27%');
  await expect(panel(page).getByRole('region', {name:'持股總計'})).not.toContainText('匯率日期');
  const snapshotFromTop = async (name: string, height = 844) => {
    if (info.project.name !== 'mobile-chromium') return;
    await panel(page).evaluate(el => {
      for (let parent: HTMLElement | null = el as HTMLElement; parent; parent = parent.parentElement) parent.scrollTop = 0;
      window.scrollTo(0,0);
    });
    await settleLayout(page);
    await page.screenshot({ path: info.outputPath(name), scale:'css', clip:{x:0,y:0,width:390,height} });
  };
  const accountSelect = panel(page).getByRole('combobox',{name:'持股帳戶'});
  const sortSelect = panel(page).getByRole('combobox',{name:'持股排序'});
  const shortcut = panel(page).getByRole('link',{name:'匯入與設定'});
  await expect(shortcut).toBeVisible();
  const accountBox=(await accountSelect.boundingBox())!, sortBox=(await sortSelect.boundingBox())!, shortcutBox=(await shortcut.boundingBox())!;
  expect(shortcutBox.y).toBeGreaterThanOrEqual(Math.max(accountBox.y+accountBox.height, sortBox.y+sortBox.height)+4);
  expect(accountBox.width).toBeGreaterThan(sortBox.width);
  expect(shortcutBox.x+shortcutBox.width).toBeLessThanOrEqual(390);
  await snapshotFromTop('watchlist-layout-pr1215-top-actions-after.png',500);
  await shortcut.click();
  await expect(panel(page).locator('#holdings-account-actions')).toBeFocused();
  await panel(page).getByRole('button', {name:'匯入持股',exact:true}).click();
  await expect(importer(page).getByRole('heading', {name:/匯入持股/})).toBeInViewport();
  await paste(page,'代號,股數,平均成本\n2330,1000,1900');
  const changes = importer(page).getByRole('region', { name:'這次持股變化' });
  await expect(changes).toContainText(/2317\s+.*?移除 2 張/);
  const salePrice=changes.getByRole('textbox', {name:'2317.TW 賣出價'});
  await expect(salePrice).toHaveValue('229');
  await salePrice.fill('200');
  await expect(changes).toContainText('已實現損益 -20,000.00');
  await salePrice.fill('229');
  await expect(changes).toContainText('賣出收入 458,000.00');
  await expect(changes).toContainText('已實現損益 38,000.00');
  await expect(importer(page).getByRole('button', {name:'用這份資料取代此帳戶持股'})).toBeEnabled();
  await expect(panel(page).getByRole('article')).toHaveCount(2);
  await changes.scrollIntoViewIfNeeded();
  await page.screenshot({ path:info.outputPath('watchlist-layout-b43-holdings-import-390.png') });
  await save(page);
  await expect(panel(page).getByRole('article')).toHaveCount(1);
  const summary=panel(page).getByRole('region',{name:'帳戶本金摘要'});
  await expect(summary).toContainText('1,138,000.00');
  await expect(summary).toContainText('3,278,000.00');
  await expect(summary).toContainText('9.27%');
  await expect(summary).toContainText('已實現損益（手動記錄）+38,000.00');
  await expect(panel(page)).toContainText('賣款與持股已同時儲存。');
  await snapshotFromTop('watchlist-layout-pr1215-after-save-after.png');
  const stored = await page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? 'null') as {
    accounts: Array<{account:{cashAdjustments: Array<{amount:string}>};holdings:Array<{symbol:string}>}>
  } | null, accountPreference('holdings:v1'));
  expect(stored?.accounts[0]?.account.cashAdjustments.map(row=>row.amount)).toEqual(['458000','-420000']);
  expect(stored?.accounts[0]?.holdings.map(row=>row.symbol)).toEqual(['2330.TW']);
  await page.reload();
  await selectHoldings(page);
  await panel(page).getByRole('combobox',{name:'持股帳戶'}).selectOption({label:'PRIVATE-LOCAL-ONLY · TWD'});
  await expect(summary).toContainText('3,278,000.00');
  await expect(summary).toContainText('9.27%');
});
