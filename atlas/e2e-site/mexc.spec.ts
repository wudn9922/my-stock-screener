import { historyFixtures } from '../tests/fixtures/mexc/history';
import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';
import { installLineAccount, mockEmptyCloudDrawings } from './account-fixture';
import { researchFixtureBody } from './research-fixtures';
import { createMexcFixture, MEXC_USER, TEST_KEY, TEST_SECRET } from '../tests/fixtures/mexcHarness';
import {
  futuresResponses,
  documentedFuturesResponses,
  preciseFuturesResponses,
  manyFuturesResponses,
  assetsPath,
  detailPath,
  positionsPath,
  tickerPath,
} from '../tests/fixtures/mexc/futures';
const panel = (page: Page) => page.getByRole('region', { name: '持股', exact: true });
const mexc = (page: Page) => panel(page).getByRole('region', { name: 'MEXC 自動同步' });
async function setup(page: Page, mode: 'cloud' | 'device' | 'none' = 'cloud') {
  const fixture = createMexcFixture(mode),
    request = fixture.handler();
  await page.clock.install({ time: fixture.now() });
  await installLineAccount(page, MEXC_USER);
  if (mode === 'cloud') await mockEmptyCloudDrawings(page);
  await mockSite(page, { fundamentals: true });
  await page.route('**/report/research/**', (route) =>
    route.fulfill({
      contentType: 'application/json',
      body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!).toString(),
    }),
  );
  const bodies: Record<string, unknown>[] = [],
    urls: string[] = [];
  page.on('request', (request) => urls.push(request.url()));
  await page.route('**/functions/v1/user-settings', async (route) => {
    const body = route.request().postDataJSON();
    bodies.push(body);
    const result = await request(body);
    await route.fulfill({
      status: result.status,
      headers: Object.fromEntries(result.headers.entries()),
      json: result.body,
    });
  });
  await page.goto('./?page=watchlist');
  await page
    .getByRole('group', { name: '自選檢視' })
    .getByRole('button', { name: '持股', exact: true })
    .click();
  await panel(page).getByRole('button', { name: '新增帳戶', exact: true }).click();
  await panel(page).getByRole('combobox', { name: '新增方式' }).selectOption('api');
  await panel(page).getByRole('combobox', { name: 'API 服務' }).selectOption('mexc');
  return { ...fixture, bodies, urls };
}
async function enterKeys(page: Page) {
  await panel(page).getByRole('button', { name: '使用 MEXC API 連線' }).click();
  await expect(mexc(page).getByLabel('MEXC API Key', { exact: true })).toHaveAttribute('type', 'password');
  await mexc(page).getByLabel('MEXC API Key', { exact: true }).fill(TEST_KEY);
  await mexc(page).getByLabel('MEXC Secret Key', { exact: true }).fill(TEST_SECRET);
  await expect(mexc(page).getByRole('button', { name: /^連接並讀取 MEXC/ })).toBeDisabled();
  await mexc(page)
    .getByRole('checkbox', { name: /我確認只開讀取權限/ })
    .check();
  await mexc(page)
    .getByRole('button', { name: /^連接並讀取 MEXC/ })
    .click();
}
async function confirmCosts(page: Page, extra: Record<string, string> = {}) {
  await expect(mexc(page)).toContainText('已連線');
  await mexc(page).getByRole('textbox', { name: 'BTC 平均成本', exact: true }).fill('50000');
  await mexc(page).getByRole('textbox', { name: 'ETH 平均成本', exact: true }).fill('3000');
  await mexc(page).getByRole('textbox', { name: 'USDT 平均成本', exact: true }).fill('1');
  for (const [asset, cost] of Object.entries(extra))
    await mexc(page).getByRole('textbox', { name: `${asset} 平均成本`, exact: true }).fill(cost);
  await mexc(page).getByRole('checkbox', { name: '已補上新增餘額的成本，並核對所有平均成本' }).check();
  await mexc(page).getByRole('button', { name: '確認成本並套用同步餘額' }).click();
  await expect(panel(page).locator('.holdings-position')).toHaveCount(3 + Object.keys(extra).length);
}
async function tick(page: Page, fixture: ReturnType<typeof createMexcFixture>, ms = 31000) {
  fixture.advance(ms);
  await page.clock.fastForward(ms);
}
async function privateStorage(page: Page) {
  const storage = await page.evaluate(() =>
    JSON.stringify({ local: { ...localStorage }, session: { ...sessionStorage } }),
  );
  expect(storage).not.toContain(TEST_KEY);
  expect(storage).not.toContain(TEST_SECRET);
  expect(storage).not.toContain('holdings:v1');
}

test('[mexc-chart] opens US stock charts and keeps spot and futures K-lines distinct', async ({ page }) => {
  const f = await setup(page);
  f.setBalances([
    { asset: 'BTC', free: '0.1', locked: '0' },
    { asset: 'ETH', free: '2', locked: '0' },
    { asset: 'USDT', free: '100', locked: '0' },
    { asset: 'AAPLX', free: '1', locked: '0' },
    { asset: 'SOL', free: '3', locked: '0' },
  ]);
  f.setTickers([
    { symbol: 'BTCUSDT', price: '65000' },
    { symbol: 'ETHUSDT', price: '3500' },
    { symbol: 'AAPLXUSDT', price: '240' },
    { symbol: 'SOLUSDT', price: '100' },
  ]);
  const futures = futuresResponses();
  const position = (futures[positionsPath] as Record<string, unknown>[])[0]!;
  f.setFutures({
    ...futures,
    [positionsPath]: ['BTC_USDT', 'SOL_USDT', 'AAPLSTOCK_USDT'].map(symbol => ({ ...position, symbol })),
    [detailPath]: [
      { symbol: 'BTC_USDT', contractSize: '0.0001' },
      { symbol: 'SOL_USDT', contractSize: '0.1' },
      { symbol: 'AAPLSTOCK_USDT', contractSize: '1' },
    ],
    [tickerPath]: [
      { symbol: 'BTC_USDT', fairPrice: '59000' },
      { symbol: 'SOL_USDT', fairPrice: '100' },
      { symbol: 'AAPLSTOCK_USDT', fairPrice: '240' },
    ],
  });
  const candles: { market: string; pair: string }[] = [];
  let failEth = true;
  await page.route((url) => url.pathname.endsWith('/market-chart') && url.searchParams.has('mexcMarket'), (route) => {
    const params = new URL(route.request().url()).searchParams;
    const market = params.get('mexcMarket') ?? '';
    const pair = params.get('mexcPair') ?? '';
    candles.push({ market, pair });
    expect(route.request().method()).toBe('GET');
    expect(route.request().url()).not.toContain(TEST_KEY);
    expect(route.request().headers()).not.toHaveProperty('x-mexc-apikey');
    if (pair === 'ETH/USDT' && failEth) return route.fulfill({ status: 502, json: { error: 'upstream' } });
    const time = [1792972800, 1793059200, 1793145600];
    const open = [60000, 61000, 63000], high = [62000, 64000, 64000], low = [59000, 60000, 62000];
    const close = market === 'futures' ? [61000, 63000, 63400] : [61000, 63000, 63600];
    const vol = [123, 456, 789];
    const upstream = market === 'spot'
      ? time.map((t, i) => [t * 1000, String(open[i]), String(high[i]), String(low[i]), String(close[i]), String(vol[i]), (t + 86400) * 1000 - 1, '123'])
      : { success: true, code: 0, data: { time, open, high, low, close, vol } };
    return route.fulfill({ json: upstream });
  });
  await enterKeys(page);
  await confirmCosts(page, { AAPLX: '220', SOL: '90' });
  const confirmed = structuredClone(f.documents);
  const futuresPanel = panel(page).getByRole('region', { name: '合約部位', exact: true });
  const spot = (symbol: string) => panel(page).getByRole('button', { name: symbol, exact: true });
  const contract = (symbol: string) => futuresPanel.getByRole('button', { name: symbol, exact: true });
  await expect(spot('USDT/USDT')).toBeDisabled();

  // BTC already has an Atlas chart; it opens there from spot and from the contract.
  for (const entry of [spot('BTC/USDT'), contract('BTC_USDT')]) {
    await expect(entry).toHaveAttribute('title', '開啟 BTC/USDT 圖表');
    await entry.click();
    await expect(page).toHaveURL(/page=chart/);
    await expect(page.getByTestId('active-symbol')).toHaveText('BTC/USDT');
    await expect(page.getByRole('navigation', { name: '清單切換' })).toHaveCount(0);
    await page.goBack();
  }

  const details = page.getByRole('img', { name: 'SOL/USDT MEXC 現貨日 K 線圖' });
  await spot('SOL/USDT').click();
  await expect(page).toHaveURL(/page=mexc&market=spot&pair=SOL%2FUSDT/);
  await expect(details).toBeVisible();
  const quote = page.locator('.mexc-quote-header');
  await expect(quote.getByText('最新價 63,600 USDT', { exact: true })).toBeVisible();
  await expect(quote.locator('.mexc-market-source')).toContainText('2026-10-28 · 擷取時尚未收盤');
  await settleLayout(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await page.goBack();
  await expect(spot('SOL/USDT')).toBeVisible();

  await contract('SOL_USDT').click();
  await expect(page).toHaveURL(/page=mexc&market=futures&pair=SOL_USDT/);
  await expect(page.getByRole('img', { name: 'SOL_USDT MEXC 合約日 K 線圖' })).toBeVisible();
  await expect(quote.getByText('最新價 63,400 USDT', { exact: true })).toBeVisible();
  await expect(quote.locator('.mexc-market-source')).toContainText('2026-10-28 · 擷取時尚未收盤');
  await expect(details).toHaveCount(0);
  await settleLayout(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await page.getByRole('button', { name: '返回', exact: true }).click();
  await expect(contract('SOL_USDT')).toBeVisible();

  await spot('AAPLX/USDT').click();
  await expect(page).toHaveURL(/page=chart&symbol=AAPL/);
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
  await page.goBack();
  await expect(page).toHaveURL(/page=watchlist/);
  await contract('AAPLSTOCK_USDT').click();
  await expect(page).toHaveURL(/page=chart&symbol=AAPL/);
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
  await page.goBack();
  await expect(page).toHaveURL(/page=watchlist/);

  await spot('ETH/USDT').click();
  await expect(page).toHaveURL(/page=mexc&market=spot&pair=ETH%2FUSDT/);
  await expect(page.getByText('MEXC K 線未載入')).toBeVisible();
  await expect(details).toHaveCount(0);
  failEth = false;
  await page.getByRole('button', { name: '重新載入', exact: true }).click();
  await expect(page.getByRole('img', { name: 'ETH/USDT MEXC 現貨日 K 線圖' })).toBeVisible();
  expect(candles).toEqual([
    { market: 'spot', pair: 'SOL/USDT' },
    { market: 'futures', pair: 'SOL_USDT' },
    { market: 'spot', pair: 'ETH/USDT' },
    { market: 'spot', pair: 'ETH/USDT' },
  ]);
  expect(f.documents).toEqual(confirmed);
  expect(f.urls.some((url) => url.startsWith('https://api.mexc.com/'))).toBe(false);
});

test('connected futures load on reopen, one sync completes the total, and a failed refresh keeps data/time and spot', async ({
  page,
}, info) => {
  const f = await setup(page);
  await enterKeys(page);
  await confirmCosts(page);
  f.setFutures(preciseFuturesResponses());
  let resume!: () => void;
  const gate = new Promise<void>((resolve) => {
    resume = resolve;
  });
  f.onUpstream(async (path) => {
    if (path === assetsPath) await gate;
  });
  await page.reload();
  await page
    .getByRole('group', { name: '自選檢視' })
    .getByRole('button', { name: '持股', exact: true })
    .click();
  const region = panel(page).getByRole('region', {
    name: '合約部位',
    exact: true,
  });
  await expect(region).toContainText('合約部位讀取中…');
  resume();
  f.onUpstream();
  await expect(region).toContainText('-0.12 USDT');
  await expect(region).toContainText('+1.25 USDT');
  const reads = () => f.bodies.filter((b) => b.action === 'holdings.mexc.futures').length;
  const syncs = () => f.bodies.filter((b) => b.action === 'holdings.mexc.sync').length;
  const total = panel(page).getByRole('region', { name: '帳戶本金摘要' })
    .locator('div').filter({ has: page.locator('dt', { hasText: '帳戶總值' }) }).locator('dd');
  expect(reads()).toBe(1);
  // The connection was saved moments ago, so the exchange cooldown still holds the first sync back.
  expect(syncs()).toBe(0);
  // The total must not wait for that sync: it comes from the saved spot snapshot and today's equity.
  await expect(total).toContainText('USDT');
  const summary = panel(page).getByRole('region', { name: '帳戶本金摘要' });
  await expect(summary).toContainText('總值依上次同步的現貨計算');
  const time = region.getByTestId('mexc-futures-time');
  const firstTime = (await time.textContent())!;
  await region.locator('header').evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.clock.runFor(100);
  await page.screenshot({
    path: info.outputPath('mexc-futures-auto-load.png'),
  });
  await tick(page, f, 31000); // The cooldown, not the next minute tick.
  await expect.poll(syncs).toBe(1); // Well inside five minutes of the saved sync.
  await expect(summary).not.toContainText('總值依上次同步的現貨計算');
  await expect(total).toContainText('USDT');
  await tick(page, f, 61000);
  await expect.poll(reads).toBe(2);
  await expect(time).not.toHaveText(firstTime); // Shown to the minute.
  const successfulTime = (await time.textContent())!;
  const previousDocuments = structuredClone(f.documents),
    previousConnections = structuredClone(f.connections);
  f.setFutures({ ...preciseFuturesResponses(), [assetsPath]: null });
  await tick(page, f, 61000);
  await expect.poll(reads).toBe(3);
  await expect(region).toContainText('合約資料暫時無法讀取，保留上次成功資料。');
  await expect(region).toContainText('-0.12 USDT');
  await expect(time).toHaveText(successfulTime);
  expect(f.documents).toEqual(previousDocuments);
  expect(f.connections).toEqual(previousConnections);
  expect(syncs()).toBe(1);
  await region.locator('header').evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await page.clock.runFor(100);
  await page.screenshot({ path: info.outputPath('mexc-futures-retained.png') });
  await privateStorage(page);
  const stored = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
  expect(stored).not.toMatch(/BTC_USDT|futuresUpdatedAt|0.12345679/);
});

test('automatic futures reads pause while hidden or on another page and resume without duplicate requests', async ({
  page,
}) => {
  const f = await setup(page);
  await enterKeys(page);
  await confirmCosts(page);
  f.setFutures(futuresResponses());
  const reads = () => f.bodies.filter((b) => b.action === 'holdings.mexc.futures').length;
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => 'hidden',
    });
    Object.defineProperty(document, 'hidden', {
      configurable: true,
      get: () => true,
    });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await tick(page, f, 61000);
  expect(reads()).toBe(0);
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => 'visible',
    });
    Object.defineProperty(document, 'hidden', {
      configurable: true,
      get: () => false,
    });
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('focus'));
  });
  await expect.poll(reads).toBe(1);
  await expect(panel(page).getByRole('region', { name: '合約部位', exact: true })).toContainText(
    '1,000.12 USDT',
  );
  await page
    .getByRole('navigation', { name: '主要頁面' })
    .getByRole('button', { name: '市場', exact: true })
    .click();
  await tick(page, f, 61000);
  expect(reads()).toBe(1);
  await page
    .getByRole('navigation', { name: '主要頁面' })
    .getByRole('button', { name: '自選', exact: true })
    .click();
  await expect.poll(reads).toBe(2);
});

test('futures count equity once in USDT totals, fit a phone and preserve spot subtotals across sync', async ({
  page,
}, info) => {
  const f = await setup(page);
  await enterKeys(page);
  await confirmCosts(page);
  const totals = panel(page).getByRole('region', { name: '持股總計', exact: true });
  await expect(totals).toContainText(/1 USD＝[\d.]+ TWD/);
  const spotTotals = totals.getByTestId('holdings-spot-subtotals');
  const previous = (await spotTotals.textContent())!;
  f.setFutures(futuresResponses());
  await tick(page, f);
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  const region = panel(page).getByRole('region', { name: '合約部位', exact: true });
  await expect(region).toContainText('合約權益計入美股總計');
  await expect(region).toContainText('1,000.12 USDT');
  await expect(totals.locator('[aria-label="USDT 分列總計"]')).toContainText('15,900.12 USDT');
  const long = region.getByRole('article', { name: 'BTC_USDT 多單 合約部位' });
  const short = region.getByRole('article', { name: 'ETH_USDT 空單 合約部位' });
  await expect(long).toContainText('0.0005 BTC');
  await expect(long).toContainText('10× · 逐倉');
  await expect(long).toContainText('-0.50 USDT');
  await expect(long).toContainText('-1.67%');
  await expect(long).toContainText('54,000 USDT');
  await expect(short).toContainText('5× · 全倉');
  await expect(short).toContainText('+1.25 USDT');
  await expect(short).toContainText('+6.25%');
  await expect(long.locator('.mexc-futures-long')).toHaveCSS('color', 'rgb(47, 189, 131)');
  await expect(short.locator('.mexc-futures-short')).toHaveCSS('color', 'rgb(244, 106, 117)');
  await expect(spotTotals).toHaveText(previous);
  expect(f.documents.get(MEXC_USER)!.accounts[0]!.holdings).toHaveLength(3);
  expect(JSON.stringify(f.documents.get(MEXC_USER))).not.toContain('BTC_USDT');
  await region.locator('header').scrollIntoViewIfNeeded();
  await page.clock.runFor(100);
  await page.screenshot({ path: info.outputPath('mexc-futures.png') });
  const changed = futuresResponses();
  (changed[assetsPath] as Record<string, unknown>[])[0]!.equity = '999999999999999.123456789012345678';
  (changed[positionsPath] as Record<string, unknown>[])[0]!.unRealizedPnl =
    '-999999999999999.123456789012345678';
  f.setFutures(changed);
  await tick(page, f, 301000);
  await expect(region).toContainText('999,999,999,999,999.12 USDT');
  await expect(region).toContainText('999999999999999.123456789012345678');
  await expect(spotTotals).toHaveText(previous);
  await region.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  expect(await region.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  await page.clock.runFor(100);
  await page.screenshot({ path: info.outputPath('mexc-futures-long-numbers.png') });
  await privateStorage(page);
});

test('documented futures without PnL retain valid rows, display unknown liquidation and recover on automatic sync', async ({
  page,
}, info) => {
  const f = await setup(page);
  await enterKeys(page);
  await confirmCosts(page);
  const totals = panel(page).getByRole('region', { name: '持股總計', exact: true });
  await expect(totals).toContainText(/1 USD＝[\d.]+ TWD/);
  const spotTotals = totals.getByTestId('holdings-spot-subtotals');
  const previous = (await spotTotals.textContent())!;
  const source = documentedFuturesResponses();
  const positions = source[positionsPath] as Record<string, unknown>[];
  positions.push({ ...positions[0], positionType: 9 });
  f.setFutures(source);
  await tick(page, f);
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  const region = panel(page).getByRole('region', { name: '合約部位', exact: true });
  const long = region.getByRole('article', { name: 'BTC_USDT 多單 合約部位' });
  const short = region.getByRole('article', { name: 'ETH_USDT 空單 合約部位' });
  await expect(region.getByRole('article')).toHaveCount(2);
  await expect(region.getByRole('note')).toContainText('有 1 筆合約資料格式不支援，未顯示。');
  await expect(long).toContainText('-0.50 USDT');
  await expect(long).toContainText('-1.67%');
  await expect(short).toContainText('+1.25 USDT');
  await expect(short).toContainText('+6.25%');
  for (const row of [long, short])
    await expect(
      row.locator('.mexc-position-grid').getByText('強平價', { exact: true }).locator('..'),
    ).toContainText('—');
  await expect(spotTotals).toHaveText(previous);
  expect(JSON.stringify(f.documents.get(MEXC_USER))).not.toContain('BTC_USDT');
  await region.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: info.outputPath('mexc-derived-pnl.png'), fullPage: true });

  const next = documentedFuturesResponses();
  (next[tickerPath] as Record<string, unknown>[])[0]!.fairPrice = '61000';
  (next[tickerPath] as Record<string, unknown>[])[1]!.fairPrice = '3550';
  f.setFutures(next);
  await tick(page, f, 301000);
  await expect(long).toContainText('+0.50 USDT');
  await expect(long).toContainText('+1.67%');
  await expect(short).toContainText('-1.25 USDT');
  await expect(short).toContainText('-6.25%');
  await expect(region.getByRole('note')).toHaveCount(0);
  await expect(spotTotals).toHaveText(previous);

  for (const p of next[positionsPath] as Record<string, unknown>[]) p.state = 9;
  f.setFutures(next);
  await tick(page, f);
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  await expect(region.getByRole('article')).toHaveCount(0);
  await expect(region).toContainText('有 2 筆合約資料格式不支援，未顯示。');
  await expect(region.getByRole('status')).toHaveText('目前沒有可顯示的合約持倉。');
  await expect(spotTotals).toHaveText(previous);
  await privateStorage(page);
});

test('futures permission, failure and empty-position notices preserve a successful spot portfolio', async ({
  page,
}) => {
  const f = await setup(page);
  await enterKeys(page);
  await confirmCosts(page);
  const region = panel(page).getByRole('region', { name: '合約部位', exact: true });
  await expect(region).toContainText(
    '這把 API Key 沒有合約讀取權限。請到 MEXC 編輯 Key，勾選『合約－讀取』（不要勾交易）後重新同步。',
  );
  const unavailable = futuresResponses();
  unavailable[assetsPath] = () => Response.json({ success: false, code: 500 });
  f.setFutures(unavailable);
  await tick(page, f);
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  await expect(region).toContainText('合約資料暫時無法讀取。');
  await expect(mexc(page).getByRole('alert')).toHaveCount(0);
  const empty = futuresResponses();
  empty[positionsPath] = [];
  f.setFutures(empty);
  await tick(page, f);
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  await expect(region).toContainText('目前沒有合約持倉。');
  await expect(region.getByRole('article')).toHaveCount(0);
  await expect(panel(page).locator('.holdings-position')).toHaveCount(3);
});

test('unsupported names are shown to the user on connect and automatic sync while other balances continue normally', async ({
  page,
}) => {
  const f = await setup(page);
  f.setBalances([
    { asset: 'bTc', free: '0.1', locked: '0.02' },
    { asset: 'ETH', free: '2', locked: '0' },
    { asset: 'USDT', free: '100', locked: '0' },
    { asset: 'PRIVATE-ASSET', free: '7', locked: '0' },
    { asset: 'VERYLONGPRIVATECOIN123456789', free: '8', locked: '0' },
  ]);
  await enterKeys(page);
  await expect(mexc(page).getByTestId('mexc-skipped-assets')).toHaveText(
    '有 2 個 MEXC 資產名稱格式不支援，未匯入：PRIVATE-ASSET、VERYLONGPRIVATECOIN123456789；其他持股已同步。',
  );
  await expect(mexc(page).getByRole('alert')).toHaveCount(0);
  // The names reach only this user's notice: never a URL or browser storage.
  expect(f.urls.join('\n')).not.toMatch(/PRIVATE-ASSET|VERYLONGPRIVATECOIN/);
  expect(
    await page.evaluate(() => JSON.stringify({ local: { ...localStorage }, session: { ...sessionStorage } })),
  ).not.toMatch(/PRIVATE-ASSET|VERYLONGPRIVATECOIN/);
  await confirmCosts(page);
  await expect(mexc(page)).toContainText('有 2 個 MEXC 資產名稱格式不支援');
  f.setBalances([
    { asset: 'btc', free: '0.1', locked: '0.02' },
    { asset: 'PRIVATE-ASSET', free: '7', locked: '0' },
  ]);
  await tick(page, f, 301000);
  await expect(mexc(page).getByTestId('mexc-skipped-assets')).toHaveText(
    '有 1 個 MEXC 資產名稱格式不支援，未匯入：PRIVATE-ASSET；其他持股已同步。',
  );
  await expect(panel(page).getByRole('article')).toHaveCount(1);
  f.setBalances([{ asset: 'BTC', free: '0.1', locked: '0.02' }]);
  await tick(page, f);
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  await expect(mexc(page)).not.toContainText('MEXC 資產名稱格式不支援');
  await expect(panel(page).getByRole('article')).toHaveCount(1);
  await privateStorage(page);
});

test('assets that cannot be listed no longer hide the account total', async ({ page }) => {
  const f = await setup(page);
  f.setFutures(documentedFuturesResponses());
  f.setBalances([
    { asset: 'bTc', free: '0.1', locked: '0' },
    { asset: 'BTC', free: '0.1', locked: '0' },
    { asset: 'PRIVATE-ASSET', free: '7', locked: '0' },
  ]);
  await enterKeys(page);
  const summary = panel(page).getByRole('region', { name: '帳戶本金摘要' });
  await expect(summary).toContainText('總值已含沒有列在持股的資產，約 6,500.00 USDT。');
  await expect(summary).toContainText('有 1 種資產在 MEXC 沒有 USDT 報價，未計入總值。');
  await expect(summary.locator('dt:text-is("帳戶總值") + dd')).toContainText('USDT');
  await privateStorage(page);
});

test('a contract-only account is converted with the exchange rates', async ({ page }) => {
  const f = await setup(page);
  await page.route('**/report/research/world-assets.json', (route) => {
    const body = JSON.parse(researchFixtureBody('world-assets.json').toString());
    const asset = { ...body.series[Object.keys(body.series)[0]!], status: 'ok', asOf: '2026-10-27', quoteCurrency: 'TWD' };
    body.series = {
      usdtwd: { ...asset, symbol: 'USDTWD', baseCurrency: 'USD', latest: 32 },
      usdttwd: { ...asset, symbol: 'USDTTWD', baseCurrency: 'USDT', latest: 31.68 },
    };
    return route.fulfill({ json: body });
  });
  f.setFutures(documentedFuturesResponses());
  f.setBalances([]);
  await enterKeys(page);
  await expect(mexc(page)).toContainText('已連線');
  const totals = panel(page).getByRole('region', { name: '持股總計', exact: true });
  await expect(totals).toContainText('換算基準：1 USDT＝0.990000 USD');
  await expect(totals.locator('[aria-label="USDT 分列總計"]')).toHaveCount(0);
  await expect(panel(page).getByText('讀取報價中，保留上次數值…')).toHaveCount(0);
});

test('an all-skipped snapshot connects successfully and displays the warning with an empty portfolio', async ({
  page,
}) => {
  const f = await setup(page);
  f.setBalances([{ asset: 'PRIVATE-ASSET', free: '7', locked: '0' }]);
  await enterKeys(page);
  await expect(mexc(page)).toContainText('已連線');
  await expect(mexc(page)).toContainText(
    '有 1 個 MEXC 資產名稱格式不支援，未匯入：PRIVATE-ASSET；其他持股已同步。',
  );
  await expect(mexc(page).getByRole('alert')).toHaveCount(0);
  await expect(panel(page).getByRole('article')).toHaveCount(0);
});

test('80-day key reminder and expired-key error preserve confirmed holdings and last successful sync', async ({
  page,
}, info) => {
  const f = await setup(page);
  await enterKeys(page);
  await confirmCosts(page);
  const saved = structuredClone(f.documents.get(MEXC_USER));
  const previous = structuredClone([...f.connections.values()][0]!);
  await expect(mexc(page).getByTestId('mexc-key-age-warning')).toHaveCount(0);
  f.advance(80 * 86400000);
  await page.clock.setFixedTime(f.now());
  await page.clock.runFor(1100);
  await expect(mexc(page).getByTestId('mexc-key-age-warning')).toHaveText(
    'MEXC 未綁 IP 的 Key 約 90 天到期，請準備更換',
  );
  await mexc(page).getByTestId('mexc-key-age-warning').scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('mexc-key-age.png') });
  f.setFailure('bad-key');
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  await expect(mexc(page).getByRole('alert')).toContainText(
    'MEXC API Key 已失效，請到 MEXC 重新建立唯讀 Key 後重新填入',
  );
  await expect(panel(page).getByRole('article')).toHaveCount(3);
  expect(f.documents.get(MEXC_USER)).toEqual(saved);
  expect([...f.connections.values()][0]!.syncedAt).toBe(previous.syncedAt);
  await expect(mexc(page)).toContainText('上次同步成功');
  await expect(mexc(page)).toContainText('自動同步已暫停');
  await expect(mexc(page).getByRole('button', { name: /^同步餘額/ })).toBeDisabled();
  await mexc(page).getByRole('button', { name: '更換 API 金鑰' }).click();
  await expect(mexc(page).getByRole('form', { name: '連接 MEXC API' })).toBeVisible();
  await expect(mexc(page).getByLabel('MEXC Secret Key', { exact: true })).toHaveValue('');
  await mexc(page).getByRole('alert').scrollIntoViewIfNeeded();
  expect(await page.locator('#main').evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(
    0,
  );
  expect(await page.locator('body').innerText()).not.toContain(TEST_KEY);
  expect(await page.locator('body').innerText()).not.toContain(TEST_SECRET);
  await privateStorage(page);
  await page.screenshot({ path: info.outputPath('mexc-key-expired.png') });
});

test('website connects a read-only MEXC key once, reviews costs and shows actual MEXC P&L at 390px', async ({
  page,
}) => {
  const f = await setup(page);
  await enterKeys(page);
  await expect(mexc(page)).toContainText('API Key 末四碼 9876');
  await expect(mexc(page)).toContainText('有新的餘額或數量增加');
  await expect(panel(page)).toContainText('暫不納入總計');
  await expect(panel(page).getByRole('article')).toHaveCount(0);
  await confirmCosts(page);
  const btc = panel(page).getByRole('article', { name: 'BTC/USDT 持股' });
  await expect(btc).toContainText('65,000.00');
  await expect(btc).toContainText('+1,800.00');
  await expect(btc).toContainText('MEXC 現貨');
  await expect(btc).toContainText('0.12');
  expect(f.bodies.filter((body) => body.action === 'holdings.mexc.connect')).toHaveLength(1);
  expect(f.urls.join('\n')).not.toMatch(/test-mexc|api\.mexc\.com/);
  expect(await page.locator('body').innerText()).not.toContain(TEST_KEY);
  expect(await page.locator('body').innerText()).not.toContain(TEST_SECRET);
  expect(JSON.stringify([...f.connections.values()])).not.toContain(TEST_SECRET);
  await privateStorage(page);
  await settleLayout(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  for (const button of await mexc(page).getByRole('button').all())
    if (await button.isVisible()) expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
  await btc.scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath('mexc-positions.png') });
});

test('increases require cost review, decreases preserve costs, and disconnect deletes the key while retaining holdings', async ({
  page,
}) => {
  const f = await setup(page);
  await enterKeys(page);
  await confirmCosts(page);
  await tick(page, f);
  f.setBalances([{ asset: 'BTC', free: '0.15', locked: '0' }]);
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  await expect(mexc(page).getByRole('textbox', { name: 'BTC 平均成本', exact: true })).toHaveValue('50000');
  await expect(panel(page).getByRole('article', { name: 'BTC/USDT 持股' })).toContainText('上次確認持股');
  await mexc(page).getByRole('textbox', { name: 'BTC 平均成本', exact: true }).fill('55000');
  await mexc(page).getByRole('checkbox', { name: '已補上新增餘額的成本，並核對所有平均成本' }).check();
  await mexc(page).getByRole('button', { name: '確認成本並套用同步餘額' }).click();
  await expect(panel(page).getByRole('article')).toHaveCount(1);
  await expect(panel(page).getByRole('article')).toContainText('+1,500.00');
  await tick(page, f);
  f.setBalances([{ asset: 'BTC', free: '0.06', locked: '0' }]);
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  await expect(panel(page).getByRole('article')).toContainText('0.06');
  await expect(panel(page).getByRole('article')).toContainText('55,000.00');
  page.once('dialog', (dialog) => dialog.accept());
  await mexc(page)
    .locator('summary')
    .filter({ hasText: /^MEXC 連線設定$/ })
    .click();
  await mexc(page).getByRole('button', { name: '中斷連線', exact: true }).click();
  await expect(mexc(page)).toContainText('已中斷連線並刪除伺服器金鑰');
  expect(f.connections.size).toBe(0);
  await expect(panel(page).getByRole('article')).toHaveCount(1);
  await privateStorage(page);
});

test('write-enabled keys fail clearly, clear both inputs and preserve the original portfolio', async ({
  page,
}) => {
  const f = await setup(page);
  f.setFailure('write-key');
  await enterKeys(page);
  await expect(mexc(page).getByRole('alert')).toContainText('只含讀取權限');
  await expect(mexc(page).getByLabel('MEXC API Key', { exact: true })).toHaveValue('');
  await expect(mexc(page).getByLabel('MEXC Secret Key', { exact: true })).toHaveValue('');
  expect(f.connections.size).toBe(0);
  expect(f.errorLogs).toEqual([]);
  await privateStorage(page);
});

test('a manual revision change during cost editing can be recovered without applying stale costs', async ({
  page,
}) => {
  const f = await setup(page);
  await enterKeys(page);
  await mexc(page).getByRole('textbox', { name: 'BTC 平均成本', exact: true }).fill('50000');
  f.documents.get(MEXC_USER)!.accounts[0]!.revision++;
  await panel(page).getByRole('button', { name: '重新載入持股', exact: true }).click();
  await expect(mexc(page)).toContainText('持股已手動修改');
  await mexc(page).getByRole('button', { name: '捨棄未儲存成本，準備重新同步' }).click();
  await tick(page, f);
  await mexc(page)
    .getByRole('button', { name: /^同步餘額/ })
    .click();
  await confirmCosts(page);
  expect(f.documents.get(MEXC_USER)!.accounts[0]!.holdings).toHaveLength(3);
});

for (const mode of ['none', 'device'] as const)
  test(`${mode} can still import MEXC manually but has no key entry or API synchronization`, async ({
    page,
  }) => {
    const f = await setup(page, mode);
    await expect(panel(page)).toContainText('自動讀取 MEXC 需要雲端儲存授權');
    await expect(panel(page).getByRole('button', { name: '使用 MEXC API 連線' })).toBeDisabled();
    await panel(page).getByRole('combobox', { name: '新增方式' }).selectOption('csv');
    await panel(page).getByRole('combobox', { name: '帳戶市場' }).selectOption('crypto');
    await panel(page).getByLabel('帳戶名稱', { exact: true }).fill('MEXC CSV');
    await panel(page).getByRole('button', { name: '繼續匯入' }).click();
    await expect(panel(page).getByRole('textbox', { name: '貼上庫存表格' })).toBeVisible();
    expect(f.bodies.filter((body) => String(body.action).startsWith('holdings.mexc.'))).toHaveLength(0);
    expect(f.upstream).toHaveLength(0);
  });

test('visible-page sync uses the stored key without resending it and pauses while hidden', async ({
  page,
}) => {
  const f = await setup(page);
  await enterKeys(page);
  await confirmCosts(page);
  const start = f.upstream.length;
  const spotReads = () => f.upstream.filter((c) => new URL(c.url).pathname === '/api/v3/account').length;
  const spotStart = spotReads();
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => 'hidden',
    });
  });
  await tick(page, f, 301000);
  expect(f.upstream.length).toBe(start);
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => 'visible',
    });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect.poll(spotReads).toBe(spotStart + 1);
  await expect.poll(() => f.documents.get(MEXC_USER)?.accounts[0]?.revision).toBe(3);
  await tick(page, f, 301000);
  await expect.poll(spotReads).toBe(spotStart + 2);
  expect(f.bodies.filter((body) => body.apiKey || body.apiSecret)).toHaveLength(1);
  await privateStorage(page);
});

test('automatic synchronization keeps the selected account when server order changes after a reload', async ({
  page,
}) => {
  const f = await setup(page);
  await enterKeys(page);
  await confirmCosts(page);
  const document = f.documents.get(MEXC_USER)!;
  const mexcId = document.accounts[0]!.account.id;
  document.accounts.push({
    account: {
      id: '22222222-2222-4222-8222-222222222222',
      name: '其他台股帳戶',
      broker: 'kgi',
      kind: 'tw-broker',
      currency: 'TWD',
    },
    holdings: [],
    revision: 1,
  });
  await page.reload();
  await page
    .getByRole('group', { name: '自選檢視' })
    .getByRole('button', { name: '持股', exact: true })
    .click();
  // 全部帳號 is the default now; pick the MEXC account explicitly (the account this test follows).
  await panel(page).getByRole('combobox', { name: '持股帳戶' }).selectOption(mexcId);
  await expect(mexc(page)).toContainText('已連線');
  const spotReads = () => f.upstream.filter((c) => new URL(c.url).pathname === '/api/v3/account').length;
  const count = spotReads();
  await tick(page, f, 301000);
  await expect.poll(spotReads).toBe(count + 1);
  await expect(panel(page).getByRole('combobox', { name: '持股帳戶' })).toHaveValue(mexcId);
  await expect(mexc(page)).toBeVisible();
  expect(f.bodies.filter((body) => body.apiSecret)).toHaveLength(1);
  page.once('dialog', (dialog) => dialog.accept());
  await panel(page).getByRole('button', { name: '刪除帳戶', exact: true }).click();
  // The deleted account was being viewed, so the view falls back to 全部帳號 (the other account still listed).
  await expect(panel(page).getByRole('combobox', { name: '持股帳戶' })).toHaveValue('all');
  await expect(panel(page).getByRole('region', { name: '持股總計' })).not.toContainText('總計尚未完整');
  expect(f.connections.size).toBe(0);
});

test('BB PnL stays visible throughout refresh and a successful batch missing its quote, then recovers', async ({
  page,
}) => {
  const f = await setup(page);
  f.setBalances([{ asset: 'BB', free: '5', locked: '0' }]);
  f.setTickers([{ symbol: 'BBUSDT', price: '3' }]);
  await enterKeys(page);
  await mexc(page).getByRole('textbox', { name: 'BB 平均成本', exact: true }).fill('2');
  await mexc(page).getByRole('checkbox', { name: '已補上新增餘額的成本，並核對所有平均成本' }).check();
  await mexc(page).getByRole('button', { name: '確認成本並套用同步餘額' }).click();
  const row = panel(page).getByRole('article', { name: 'BB/USDT 持股', exact: true });
  const pnl = row.locator('.holding-number').last();
  await expect(pnl).toContainText('+5.00');
  await expect(pnl).toContainText('+50.00%');
  let resume!: () => void;
  const gate = new Promise<void>((resolve) => {
    resume = resolve;
  });
  f.onUpstream(async (path) => {
    if (path === '/api/v3/ticker/price') await gate;
  });
  f.setTickers([]);
  await tick(page, f, 301000);
  await expect.poll(() => f.bodies.filter((b) => b.action === 'holdings.mexc.sync').length).toBe(1);
  await expect(pnl).toContainText('+5.00');
  resume();
  f.onUpstream();
  await expect(row).toContainText('沿用上次報價');
  await expect(row).toContainText('2026/10/28 18:00');
  await expect(pnl).toContainText('+5.00');
  expect(f.errorLogs).toEqual([]);
  f.setTickers([{ symbol: 'BBUSDT', price: '4' }]);
  await tick(page, f, 301000);
  await expect(pnl).toContainText('+10.00');
  await expect(pnl).toContainText('+100.00%');
  await expect(row.getByRole('status')).toHaveCount(0);
});

test('six compact futures fit the phone, total equity once, and keep connection operations below positions', async ({
  page,
}, info) => {
  const f = await setup(page);
  f.setFutures(manyFuturesResponses(6));
  await enterKeys(page);
  await confirmCosts(page);
  const region = panel(page).getByRole('region', { name: '合約部位', exact: true });
  await expect(region.getByRole('article')).toHaveCount(6);
  const settings = mexc(page).locator('.mexc-settings');
  await expect(settings).not.toHaveAttribute('open');
  const totals = panel(page).getByRole('region', { name: '持股總計', exact: true });
  await expect(totals.locator('[aria-label="USDT 分列總計"]')).toContainText('15,900.12 USDT');
  await expect(totals.locator('[aria-label="USDT 分列總計"]')).toContainText('13,112.46 USDT');
  await expect(totals.locator('[aria-label="USDT 分列總計"]')).toContainText('2,787.66 USDT');
  await expect(totals).not.toContainText('不含合約（暫時無法讀取）');
  await panel(page).evaluate(el => { for (let parent: HTMLElement | null = el as HTMLElement; parent; parent = parent.parentElement) parent.scrollTop = 0; window.scrollTo(0, 0); });
  await page.clock.runFor(100);
  await settleLayout(page);
  // What went in: the size at the entry price, beside the margin actually paid, without opening 更多.
  await expect(region.locator('.mexc-position-entry').first()).toHaveText('進場金額 30.00，其中保證金 30.00 USDT');
  await expect(panel(page).getByRole('article', { name: 'BTC/USDT 持股' }).locator('summary.holding-compact-row')).toContainText('進場 6,000.00');
  const boxes = await region.getByRole('article').evaluateAll((nodes) =>
    nodes.map((node) => {
      const r = node.getBoundingClientRect();
      return { top: r.top, bottom: r.bottom, height: r.height };
    }),
  );
  expect(boxes.every((b) => b.height <= 100)).toBe(true);
  expect(boxes[0]!.top).toBeGreaterThanOrEqual(0);
  if (info.project.name.includes('mobile') || info.project.name.includes('iphone')) {
    // The return comes first, as the owner asked; the first contracts still follow on the same screen.
    expect(boxes[1]!.bottom).toBeLessThanOrEqual(await page.evaluate(() => innerHeight - 64));
  }
  expect((await mexc(page).boundingBox())!.y).toBeGreaterThan((await region.boundingBox())!.y);
  const principal = panel(page).getByRole('region', { name: '帳戶本金摘要', exact: true });
  await expect(principal).toBeVisible();
  const positions = (await region.boundingBox())!;
  const top = (await principal.boundingBox())!;
  expect(positions.y).toBeGreaterThanOrEqual(top.y + top.height);
  await expect(principal.locator('dt').first()).toHaveText('本金報酬率');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: info.outputPath('holdings-compact-futures.png') });
  await totals.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('holdings-separated-totals.png') });
  const before = (await region.getByRole('article').first().textContent())!;
  let resume!: () => void;
  const gate = new Promise<void>((resolve) => {
    resume = resolve;
  });
  f.onUpstream(async (path) => {
    if (path === positionsPath) await gate;
  });
  await tick(page, f, 61000);
  await expect(region).toContainText('合約部位讀取中…');
  await expect(region.getByRole('article').first()).toHaveText(before);
  resume();
  f.onUpstream();
  await expect(region.getByText('合約部位讀取中…', { exact: true })).toHaveCount(0);
  f.setFutures({ ...manyFuturesResponses(6), [assetsPath]: null });
  await tick(page, f, 61000);
  await expect(totals).toContainText('不含合約（暫時無法讀取）');
  await expect(totals.locator('[aria-label="USDT 分列總計"]')).toContainText('14,900.00 USDT');
  await expect(region.getByRole('article').first()).toHaveText(before);
  await privateStorage(page);
});


test('display rounds money and low prices while More and hover preserve raw futures precision', async ({ page }) => {
  const f = await setup(page); const source = futuresResponses();
  const positions = source[positionsPath] as Record<string, unknown>[];
  positions[0]!.unRealizedPnl = '-0.534999123456';
  positions[0]!.holdAvgPrice = '0.0432123456';
  (source[tickerPath] as Record<string, unknown>[])[0]!.fairPrice = '0.000123456789';
  f.setFutures(source); await enterKeys(page); await confirmCosts(page);
  const row = panel(page).getByRole('article', { name: 'BTC_USDT 多單 合約部位' });
  await expect(row.locator('.mexc-position-head strong')).toHaveText('-0.53 USDT');
  await expect(row.locator('.mexc-position-head strong')).toHaveAttribute('title', '-0.534999123456');
  await expect(row.locator('.mexc-position-grid')).toContainText('0.04321');
  await expect(row.locator('.mexc-position-grid')).toContainText('0.0001235');
  await row.getByText('更多', { exact: true }).click();
  await expect(row.getByText(/原始精度/)).toContainText('-0.534999123456');
  await expect(row.locator('.mexc-position-more')).toContainText('0.0432123456 USDT');
  expect(JSON.stringify(f.documents.get(MEXC_USER))).not.toContain('0.0432123456');
});

test('[mexc-chart] opens BlackBerry, PayPal and the Russell 2000 without confusing BounceBit for a stock', async ({ page }) => {
  const f = await setup(page);
  f.setBalances([
    { asset: 'BTC', free: '0.1', locked: '0' },
    { asset: 'ETH', free: '2', locked: '0' },
    { asset: 'USDT', free: '100', locked: '0' },
    { asset: 'IWMON', free: '1', locked: '0' },
  ]);
  f.setTickers([
    { symbol: 'BTCUSDT', price: '65000' },
    { symbol: 'ETHUSDT', price: '3500' },
    { symbol: 'IWMONUSDT', price: '280' },
  ]);
  const futures = futuresResponses();
  const position = (futures[positionsPath] as Record<string, unknown>[])[0]!;
  const contracts = [
    { symbol: 'BBSTOCK_USDT', fairPrice: '9' },
    { symbol: 'BB_USDT', fairPrice: '0.05' },
    { symbol: 'PYPLSTOCK_USDT', fairPrice: '60' },
    { symbol: 'ANTHROPIC_USDT', fairPrice: '130' },
    { symbol: 'IWM_USDT', fairPrice: '280' },
    { symbol: 'SPY_USDT', fairPrice: '700' },
  ];
  f.setFutures({
    ...futures,
    [positionsPath]: contracts.map(({ symbol }) => ({ ...position, symbol })),
    [detailPath]: contracts.map(({ symbol }) => ({ symbol, contractSize: '1' })),
    [tickerPath]: contracts,
  });
  await enterKeys(page);
  await confirmCosts(page, { IWMON: '260' });
  for (const [holding, symbol, label] of [
    ['BBSTOCK_USDT', 'BB', '個股'],
    ['PYPLSTOCK_USDT', 'PYPL', '個股'],
    ['ANTHROPIC_USDT', 'ANT', '個股'],
    ['IWM_USDT', '^RUT', '指數'],
    ['IWMON/USDT', '^RUT', '指數'],
    ['SPY_USDT', '^GSPC', '指數'],
  ]) {
    const entry = panel(page).getByRole('button', { name: holding, exact: true });
    await expect(entry).toHaveAttribute('title', `開啟 ${symbol} ${label}圖表`);
    await entry.click();
    await expect.poll(() => {
      const params = new URL(page.url()).searchParams;
      return [params.get('page'), params.get('symbol')];
    }).toEqual(['chart', symbol]);
    await expect(page.getByTestId('active-symbol')).toHaveText(symbol);
    await expect(page.getByTestId('ohlc-header')).toHaveText(/O \d.*C \d/);
    if (symbol === '^RUT') await expect(page.getByTestId('rut-volume-unverified')).toBeVisible();
    await page.goBack();
  }
  expect(f.urls.some(url => new URL(url).searchParams.has('mexcMarket'))).toBe(false);
  const coin = panel(page).getByRole('button', { name: 'BB_USDT', exact: true });
  await expect(coin).toHaveAttribute('title', '開啟 MEXC 圖表（此合約沒有上市股票）');
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.has('mexcMarket'),
    route => route.fulfill({ json: { success: true, code: 0, data: {
      time: [1792972800], open: [0.05], high: [0.06], low: [0.04], close: [0.05], vol: [12],
    } } }));
  const coinQuote = page.waitForRequest(req => {
    const params = new URL(req.url()).searchParams;
    return params.get('mexcMarket') === 'futures' && params.get('mexcPair') === 'BB_USDT';
  });
  await coin.click();
  await coinQuote;
  await expect(page).toHaveURL(/page=mexc&market=futures&pair=BB_USDT/);
});

test('new MEXC stock futures use the underlying charts and deduplicated holding navigation', async ({ page }) => {
  const f = await setup(page);
  f.setBalances([
    { asset: 'BTC', free: '0.1', locked: '0' },
    { asset: 'ETH', free: '2', locked: '0' },
    { asset: 'USDT', free: '100', locked: '0' },
    { asset: 'NOKON', free: '20', locked: '0' },
  ]);
  f.setTickers([
    { symbol: 'BTCUSDT', price: '65000' },
    { symbol: 'ETHUSDT', price: '3500' },
    { symbol: 'NOKONUSDT', price: '8' },
  ]);
  const futures = futuresResponses();
  const position = (futures[positionsPath] as Record<string, unknown>[])[0]!;
  const contracts = [
    { symbol: 'NOKSTOCK_USDT', fairPrice: '8' },
    { symbol: 'GLWSTOCK_USDT', fairPrice: '100' },
    { symbol: 'IWM_USDT', fairPrice: '280' },
    { symbol: 'BTC_USDT', fairPrice: '59000' },
    { symbol: 'NOK_USDT', fairPrice: '9' }, // unverified, despite the matching marketing ticker
    { symbol: 'ARGXSTOCK_USDT', fairPrice: '500' }, // listed, but the reference share/market is unverified
  ];
  f.setFutures({
    ...futures,
    [positionsPath]: contracts.map(({ symbol, fairPrice }) => ({ ...position, symbol, holdAvgPrice: fairPrice })),
    [detailPath]: contracts.map(({ symbol }) => ({ symbol, contractSize: '1' })),
    [tickerPath]: contracts,
  });
  const candles: { market: string; pair: string }[] = [];
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.has('mexcMarket'), route => {
    const params = new URL(route.request().url()).searchParams;
    const market = params.get('mexcMarket') ?? '', pair = params.get('mexcPair') ?? '';
    candles.push({ market, pair });
    expect(route.request().method()).toBe('GET');
    expect(route.request().url()).not.toContain(TEST_KEY);
    expect(route.request().headers()).not.toHaveProperty('x-mexc-apikey');
    return route.fulfill({ json: { success: true, code: 0, data: {
      time: [1792972800, 1793059200, 1793145600],
      open: [10, 11, 12], high: [12, 13, 14], low: [9, 10, 11], close: [11, 12, 13], vol: [123, 456, 789],
    } } });
  });
  await enterKeys(page);
  await confirmCosts(page, { NOKON: '7' });
  const confirmed = structuredClone(f.documents);
  const futuresPanel = panel(page).getByRole('region', { name: '合約部位', exact: true });
  const holding = (pair: string) => panel(page).getByRole('button', { name: pair, exact: true });
  const contractButtons = futuresPanel.locator('.mexc-futures-positions .holdings-symbol');
  await expect(contractButtons).toHaveCount(6);
  const expectedTargets = new Map([
    ['NOKSTOCK_USDT', 'NOK'], ['GLWSTOCK_USDT', 'GLW'], ['IWM_USDT', '^RUT'],
  ]);
  // Use the observed holding order, but an independently specified set of stock targets.
  const order = (await contractButtons.allTextContents()).flatMap(pair => {
    const target = expectedTargets.get(pair.trim());
    return target ? [target] : [];
  });
  expect([...order].sort()).toEqual(['GLW', 'NOK', '^RUT']);
  const nav = page.getByRole('navigation', { name: '清單切換' });
  const previous = nav.getByRole('button', { name: '上一檔', exact: true });
  const next = nav.getByRole('button', { name: '下一檔', exact: true });
  const expectChart = async (symbol: string) => {
    await expect.poll(() => {
      const params = new URL(page.url()).searchParams;
      return [params.get('page'), params.get('symbol')];
    }).toEqual(['chart', symbol]);
    await expect(page.getByTestId('active-symbol')).toHaveText(symbol);
    await expect(nav).toContainText(`第 ${order.indexOf(symbol) + 1}／3 檔`);
  };
  await expect(holding('NOKSTOCK_USDT')).toHaveAttribute('title', '開啟 NOK 個股圖表');
  await holding('NOKSTOCK_USDT').click();
  await expectChart('NOK');
  // Walk the full displayed stock queue, including both ends; NOKON must not add a duplicate.
  for (let i = order.indexOf('NOK') - 1; i >= 0; i--) {
    await previous.click();
    await expectChart(order[i]!);
  }
  await expect(previous).toBeDisabled();
  for (let i = 1; i < order.length; i++) {
    await next.click();
    await expectChart(order[i]!);
  }
  await expect(next).toBeDisabled();
  await page.goBack();
  await expect(holding('NOKSTOCK_USDT')).toBeVisible();
  for (const [pair, symbol, label] of [
    ['GLWSTOCK_USDT', 'GLW', '個股'],
    ['IWM_USDT', '^RUT', '指數'],
    ['NOKON/USDT', 'NOK', '個股'],
  ]) {
    await expect(holding(pair)).toHaveAttribute('title', `開啟 ${symbol} ${label}圖表`);
    await holding(pair).click();
    await expectChart(symbol);
    await page.goBack();
    await expect(holding(pair)).toBeVisible();
  }
  expect(candles).toEqual([]);

  await holding('BTC_USDT').click();
  await expect(page.getByTestId('active-symbol')).toHaveText('BTC/USDT');
  await expect(nav).toHaveCount(0);
  await page.goBack();
  for (const pair of ['NOK_USDT', 'ARGXSTOCK_USDT']) {
    await expect(holding(pair)).toHaveAttribute('title', '開啟 MEXC 圖表（尚無可確認的上市股票對照）');
    await holding(pair).click();
    await expect.poll(() => {
      const params = new URL(page.url()).searchParams;
      return [params.get('page'), params.get('market'), params.get('pair')];
    }).toEqual(['mexc', 'futures', pair]);
    await expect(page.getByRole('img', { name: `${pair} MEXC 合約日 K 線圖` })).toBeVisible();
    await expect(nav).toHaveCount(0);
    await page.getByRole('button', { name: '返回', exact: true }).click();
    await expect(holding(pair)).toBeVisible();
  }
  expect(candles).toEqual([
    { market: 'futures', pair: 'NOK_USDT' },
    { market: 'futures', pair: 'ARGXSTOCK_USDT' },
  ]);
  expect(f.documents).toEqual(confirmed);
  expect(f.urls.some(url => url.startsWith('https://api.mexc.com/'))).toBe(false);
});

// Run the MEXC drawing cases on the same official browser targets as holdings.
import './mexc-drawing-cases';

test('[mexc-chart] prices stay provisional until the UTC daily candle closes', async ({ page }, info) => {
  if (info.project.name === 'desktop-chromium') await page.setViewportSize({ width: 600, height: 900 });
  await setup(page);
  const open = Date.parse('2026-12-15T00:00:00Z');
  await page.route((url) => url.pathname.endsWith('/market-chart') && url.searchParams.has('mexcMarket'), route =>
    route.fulfill({ json: [[open, '43000', '44000', '42000', '43971.84', '123', open + 86_400_000 - 1, '456']] }));
  await page.clock.setFixedTime(new Date('2026-12-16T07:59:59+08:00'));
  await page.goto('./?page=mexc&market=spot&pair=BTC%2FUSDT');
  const header = page.locator('.mexc-quote-header');
  await expect(header.getByText('最新價 43,971.84 USDT', { exact: true })).toBeVisible();
  await expect(header).toContainText('台北 08:00 換日');
  await expect(header).not.toContainText('收盤 43,971.84');
  if (info.project.name === 'desktop-chromium') {
    await page.screenshot({ path: info.outputPath('pwa-atlas-b15-018-600.png') });
  }
  await page.clock.setFixedTime(new Date('2026-12-16T08:00:00+08:00'));
  await page.reload();
  await expect(header.getByText('收盤 43,971.84 USDT', { exact: true })).toBeVisible();
});

test('[mexc-chart] held stock link updates from a public map without reconnecting and survives bad refreshes', async ({ page }) => {
  const f = await setup(page);
  const fixtures = futuresResponses();
  const position = (fixtures[positionsPath] as Record<string, unknown>[])[0]!;
  const pairs = ['ALKSSTOCK_USDT', 'BB_USDT', 'ARGXSTOCK_USDT', 'PCVXSTOCK_USDT'];
  f.setFutures({
    ...fixtures,
    [positionsPath]: pairs.map(symbol => ({ ...position, symbol })),
    [detailPath]: pairs.map(symbol => ({ symbol, contractSize: '1' })),
    [tickerPath]: pairs.map(symbol => ({ symbol, fairPrice: '19' })),
  });
  let state: 'missing' | 'valid' | 'invalid' | 'outage' = 'missing';
  const seen: string[] = [];
  const catalogUrl = '**/report/mexc-equity-catalog.json';
  await page.route(catalogUrl, route => {
    const request = route.request();
    expect(request.method()).toBe('GET');
    expect(new URL(request.url()).search).toBe('');
    expect(request.headers()).not.toHaveProperty('authorization');
    seen.push(state);
    if (state === 'missing' || state === 'outage') return route.fulfill({ status: state === 'missing' ? 404 : 503 });
    const rows = [
      { market: 'futures', pair: 'ALKSSTOCK_USDT', symbol: 'ALKS' },
      { market: 'futures', pair: 'PCVXSTOCK_USDT', symbol: null },
    ];
    if (state === 'invalid') rows.push({ ...rows[0]!, symbol: 'BB' });
    return route.fulfill({ json: { version: 1, asOf: '2026-10-28', rows } });
  });
  const symbol = (pair: string) => panel(page).getByRole('button', { name: pair, exact: true });
  await enterKeys(page);
  await confirmCosts(page);
  await expect(symbol('ALKSSTOCK_USDT')).toHaveAttribute('title', '開啟 MEXC 圖表（尚無可確認的上市股票對照）');
  await expect.poll(() => [...seen]).toEqual(['missing']);
  state = 'valid';
  await tick(page, f, 5 * 60_000 + 10);
  await expect(symbol('ALKSSTOCK_USDT')).toHaveAttribute('title', '開啟 ALKS 個股圖表');
  await expect(symbol('PCVXSTOCK_USDT')).toBeDisabled();
  await expect(symbol('BB_USDT')).toHaveAttribute('title', '開啟 MEXC 圖表（此合約沒有上市股票）');
  await expect(symbol('ARGXSTOCK_USDT')).toHaveAttribute('title', '開啟 MEXC 圖表（尚無可確認的上市股票對照）');
  for (const status of ['invalid', 'outage'] as const) {
    state = status;
    // The link already has the expected title. Wait for the body before advancing
    // the clock again, or the next refresh can reuse the still-pending request.
    const response = page.waitForResponse(catalogUrl);
    await tick(page, f, 5 * 60_000 + 10);
    const result = await response;
    expect(result.status()).toBe(status === 'invalid' ? 200 : 503);
    if (status === 'invalid') expect(await result.finished()).toBeNull();
    await expect.poll(() => seen.at(-1)).toBe(status);
    await expect(symbol('ALKSSTOCK_USDT')).toHaveAttribute('title', '開啟 ALKS 個股圖表');
  }
  await symbol('ALKSSTOCK_USDT').click();
  await expect(page).toHaveURL(/page=chart&symbol=ALKS(?:&|$)/);
  await expect(page.getByTestId('active-symbol')).toHaveText('ALKS');
});

test('[mexc-chart] open held stock contracts from portfolio totals as well as the account rows', async ({ page }) => {
  const f = await setup(page);
  const fixtures = futuresResponses();
  const position = (fixtures[positionsPath] as Record<string, unknown>[])[0]!;
  const pairs = ['WOLFSTOCK_USDT', 'ATISTOCK_USDT', 'VXUS_USDT', 'IVV_USDT', 'ALKSSTOCK_USDT', 'BB_USDT', 'PCVXSTOCK_USDT'];
  f.setFutures({
    ...fixtures,
    [positionsPath]: pairs.map(symbol => ({ ...position, symbol })),
    [detailPath]: pairs.map(symbol => ({ symbol, contractSize: '1' })),
    [tickerPath]: pairs.map(symbol => ({ symbol, fairPrice: '19' })),
  });
  await page.route('**/report/mexc-equity-catalog.json', route => route.fulfill({ json: {
    version: 1, asOf: '2026-10-28', rows: [
      { market: 'futures', pair: 'ALKSSTOCK_USDT', symbol: 'ALKS' },
      { market: 'futures', pair: 'PCVXSTOCK_USDT', symbol: null },
    ],
  } }));
  await enterKeys(page);
  await confirmCosts(page);
  const totals = panel(page).getByRole('region', { name: '持股總計的未平倉合約' });
  const summary = (pair: string) => totals.getByRole('button', { name: new RegExp(`^持股總計：${pair}，`) });
  await expect(totals.getByText('PCVXSTOCK_USDT', { exact: false })).toBeVisible();
  await expect(summary('PCVXSTOCK_USDT')).toHaveCount(0);
  await expect(summary('BB_USDT')).toHaveAttribute('title', /開啟 MEXC 圖表/);
  for (const [pair, ticker] of [['WOLFSTOCK_USDT','WOLF'], ['ATISTOCK_USDT','ATI'], ['VXUS_USDT','VXUS'],
    ['IVV_USDT','^GSPC'], ['ALKSSTOCK_USDT','ALKS']] as const) {
    const label = `開啟 ${ticker} ${ticker.startsWith('^') ? '指數' : '個股'}圖表`;
    await expect(summary(pair)).toHaveAttribute('title', label);
    await expect(panel(page).getByRole('button', { name: pair, exact: true })).toHaveAttribute('title', label);
  }
  // Exercise the rendered button, not just a helper or href. The public dynamic
  // receipt and the reviewed bare ETF ID share the same navigator/back behavior.
  for (const [pair, ticker] of [['ALKSSTOCK_USDT', 'ALKS'], ['VXUS_USDT', 'VXUS']] as const) {
    await summary(pair).click();
    await expect.poll(() => { const url = new URL(page.url()); return [url.searchParams.get('page'),url.searchParams.get('symbol')]; })
      .toEqual(['chart',ticker]);
    await expect(page.getByTestId('active-symbol')).toHaveText(ticker);
    await page.goBack();
    await expect(page).toHaveURL(/page=watchlist(?:&|$)/);
    await expect(summary(pair)).toBeVisible();
  }
});

test('[mexc-chart] a refused contract list still shows positions and the account total, and AT&T opens its stock page', async ({ page }) => {
  const f = await setup(page);
  const fixtures = documentedFuturesResponses(); // positions without their own PnL, as the real account returns them
  const position = (fixtures[positionsPath] as Record<string, unknown>[])[0]!;
  const pairs = ['TSTOCK_USDT', 'BTC_USDT'];
  f.setFutures({
    ...fixtures,
    [positionsPath]: pairs.map(symbol => ({ ...position, symbol, holdAvgPrice: '20', openAvgPrice: '20', holdVol: '30' })),
    [detailPath]: () => Response.json({ success: false, code: 510, message: 'Requests are too frequent' }),
    [tickerPath]: pairs.map(symbol => ({ symbol, fairPrice: '21' })),
  });
  await page.route('**/report/mexc-equity-catalog.json', route => route.fulfill({ json: {
    version: 1, asOf: '2026-10-28', rows: [{ market: 'futures', pair: 'ALKSSTOCK_USDT', symbol: 'ALKS' }],
    contractSizes: { TSTOCK_USDT: '0.1' },
  } }));
  await enterKeys(page);
  await expect(panel(page).getByRole('region', { name: '帳戶本金摘要' })).toContainText('15,900.12 USDT');
  await confirmCosts(page);
  const card = (pair: string) => panel(page).locator('article').filter({ has: page.getByRole('button', { name: pair, exact: true }) });
  await expect(card('TSTOCK_USDT')).toContainText('+3.00'); // 30 contracts × 0.1 × (21 − 20)
  await expect(card('BTC_USDT')).toContainText('數量（張）');
  await expect(card('TSTOCK_USDT')).toContainText('數量（T）');
  await panel(page).getByRole('button', { name: 'TSTOCK_USDT', exact: true }).click();
  await expect(page.getByTestId('active-symbol')).toHaveText('T');
});

test('[mexc-chart] a click before the public files arrive waits for them instead of opening the exchange chart', async ({ page }) => {
  const f = await setup(page);
  const fixtures = futuresResponses();
  const position = (fixtures[positionsPath] as Record<string, unknown>[])[0]!;
  const pairs = ['ALKSSTOCK_USDT', 'XAU_USDT', 'ETH_USDT'];
  f.setFutures({
    ...fixtures,
    [positionsPath]: pairs.map(symbol => ({ ...position, symbol })),
    [detailPath]: pairs.map(symbol => ({ symbol, contractSize: '1' })),
    [tickerPath]: pairs.map(symbol => ({ symbol, fairPrice: '19' })),
  });
  let deliver = () => {};
  const held = new Promise<void>(done => { deliver = done; });
  await page.route('**/report/mexc-equity-catalog.json', async route => {
    await held;
    await route.fulfill({ json: { version: 1, asOf: '2026-10-28', rows: [{ market: 'futures', pair: 'ALKSSTOCK_USDT', symbol: 'ALKS' }] } });
  });
  await enterKeys(page);
  await confirmCosts(page);
  const symbol = (pair: string) => panel(page).getByRole('button', { name: pair, exact: true });
  await expect(symbol('XAU_USDT')).toHaveAttribute('title', '開啟 黃金 圖表');
  await expect(symbol('ALKSSTOCK_USDT')).toHaveAttribute('title', /^開啟 MEXC 圖表/);
  await symbol('ALKSSTOCK_USDT').click();
  await expect(page).toHaveURL(/page=watchlist/);
  deliver();
  await expect(page.getByTestId('active-symbol')).toHaveText('ALKS');
  await page.goBack();
  await symbol('XAU_USDT').click();
  await expect(page).toHaveURL(/page=chart/);
  await expect(page.getByTestId('active-symbol')).toHaveText('GOLD');
  await page.goBack();
  await symbol('ETH_USDT').click(); // a coin without an Atlas chart
  await expect(page).toHaveURL(/page=mexc&market=futures&pair=ETH_USDT/);
});

test('C3: shows total equity, confirmed PnL and open contracts before spot cost review', async ({
  page,
}) => {
  const f = await setup(page);
  f.setFutures({ ...documentedFuturesResponses(), ...historyFixtures() });
  await enterKeys(page);
  const summary = panel(page).getByRole('region', { name: '帳戶本金摘要' });
  await expect(summary).toContainText('15,900.12 USDT');
  await expect(summary.locator('dt')).toHaveText(['本金報酬率', '賺賠', '帳戶總值', '本金']);
  await expect(summary).not.toContainText('未連結對帳單');
  const totals = panel(page).getByRole('region', { name: '持股總計', exact: true });
  await expect(totals.getByRole('region', { name: '持股總計的未平倉合約' })).toContainText('BTC_USDT');
  await expect(totals).toContainText('合約已實現損益（已同步紀錄） 0.22 USDT');
  await expect(mexc(page)).toContainText('有新的餘額或數量增加');
  const attempts = () => f.bodies.filter((x) => x.action === 'holdings.mexc.sync').length;
  const before = attempts();
  await tick(page, f, 301000);
  await expect.poll(attempts).toBe(before + 1);
  await expect(mexc(page)).toContainText('有新的餘額或數量增加');
  expect(f.bodies.filter((x) => x.action === 'holdings.mexc.apply')).toHaveLength(0);
  await privateStorage(page);
});

test('[mexc-chart] the entry calculator opens from a contract and a coin with MEXC prices, size and wallet', async ({ page }) => {
  const f = await setup(page);
  f.setFutures(futuresResponses());
  const today = Date.parse('2026-10-28T00:00:00Z') / 1000;
  await page.route((url) => url.pathname.endsWith('/market-chart') && url.searchParams.has('mexcMarket'), (route) => {
    const spot = new URL(route.request().url()).searchParams.get('mexcMarket') === 'spot', middle = spot ? 65000 : 59000;
    const time = Array.from({ length: 60 }, (_, i) => today - (59 - i) * 86400), all = (value: number) => time.map(() => value);
    return route.fulfill({ json: spot
      ? time.map((t) => [t * 1000, middle, middle + 500, middle - 500, middle, 1])
      : { success: true, code: 0, data: { time, open: all(middle), high: all(middle + 500), low: all(middle - 500), close: all(middle), vol: all(1) } } });
  });
  await enterKeys(page);
  await confirmCosts(page);
  const tool = page.getByRole('dialog', { name: /進場模擬計算器/ });
  const row = (label: string) => tool.locator('.risk-plan dl > div').filter({ has: page.getByText(label, { exact: true }) });
  const open = async (within: ReturnType<Page['locator']>) => {
    await within.getByRole('button', { name: '進場模擬計算器', exact: true }).click();
    await expect(tool).toBeVisible();
  };

  const contract = panel(page).getByRole('article', { name: 'BTC_USDT 多單 合約部位' });
  await contract.getByText('更多', { exact: true }).click();
  await open(contract);
  await expect(tool).toHaveAccessibleName(/BTC_USDT 多單/);
  await expect(row('總資金')).toContainText('15,900.12 USDT');
  await expect(row('進場價')).toContainText('59,000');
  await expect(row('停損價')).toContainText('58,115');
  await expect(row('停損價')).toContainText('−1.50%');
  await expect(row('可再開多')).toContainText('1,180 張（0.118 BTC）');
  await expect(row('可再開多')).toContainText('受 合約帳戶可用 700.12 USDT 限制，只看風險可再開多 1,685 張');
  await expect(row('保證金')).toContainText('696.20 USDT');
  await expect(row('保證金')).toContainText('10×，部位價值 6,962.00 USDT');
  await expect(row('打到停損會虧')).toContainText('111.34 USDT');
  await expect(row('整筆打到停損')).toContainText('虧 112.30 USDT');
  await tool.getByText('調整條件', { exact: true }).click();
  await tool.getByLabel('槓桿（倍）').fill('75');
  await expect(tool.getByRole('note')).toContainText('會比停損先發生');
  await tool.getByLabel('方向').selectOption('short');
  await expect(row('停損價')).toContainText('59,885');
  await expect(row('可開空')).toContainText('張');
  await expect(row('整筆打到停損')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(tool).toBeHidden();
  await expect(contract).toBeVisible();

  const coin = panel(page).getByRole('article', { name: 'BTC/USDT 持股' });
  await coin.locator('summary.holding-compact-row').click();
  await open(coin);
  await expect(row('進場價')).toContainText('65,000');
  await expect(row('停損價')).toContainText('64,025');
  await expect(row('可再買')).toContainText('0.001537 BTC');
  await expect(row('投入金額')).toContainText('99.95 USDT');
  await expect(row('整筆打到停損')).toContainText('賺 1,677.56 USDT');
  await settleLayout(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await privateStorage(page);
});
