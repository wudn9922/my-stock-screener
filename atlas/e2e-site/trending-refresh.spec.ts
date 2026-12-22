import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { buildReport, mockSite, yahooChart, NO_LIVE_QUOTES } from './mocks';
import { mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { openStockMenu } from '../e2e/site-helpers';

const trending = {
  version: 1, source: 'Yahoo Finance US trending · LINE 財經報告',
  fetchedAt: '2026-10-27T09:00:00Z', sentAt: '2026-10-27T09:05:00Z',
  symbols: ['NVDA', 'AAPL', 'AMD', 'TSLA', 'MSFT'],
};

test('hot stocks open a chart and repeated updates request only that stock; failure retains the chart', async ({ page }, testInfo) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page, { fundamentals: true });
  await page.route('**/report/us-hot.json', route => route.fulfill({ json: {
    ...hot, rows: trending.symbols.map((symbol, i) => hotRow(i + 1, symbol)),
  } }));
  await page.goto('./?page=screener');
  // Phone and tablet show one market's chips at a time; the 台股｜美股 switch brings up the US row.
  if (page.viewportSize()!.width < 1100) await page.getByRole('group', { name: '市場', exact: true }).getByRole('button', { name: '美股', exact: true }).click();
  await page.getByRole('button', { name: /^美股熱門/ }).click();
  const list = page.getByRole('list', { name: '美股熱門篩選結果', exact: true });
  await expect(list.locator('.row-id b')).toHaveText(trending.symbols);
  await list.getByRole('link').filter({ hasText: 'NVDA' }).click();
  const update = page.getByRole('button', { name: '更新 NVDA K 線', exact: true });
  // Phone/tablet: 更新 K 線 is in the chart header's 更多 (⋯) menu.
  await openStockMenu(page);
  await expect(update).toBeEnabled();
  const header = page.getByTestId('header-quote');
  const originalPrice = (await header.textContent())!;
  const refreshed: URL[] = [];
  let fail = false;
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const url = new URL(route.request().url());
    if (url.searchParams.has('quotes')) return route.fulfill({ json: NO_LIVE_QUOTES });
    if (url.searchParams.has('_refresh')) refreshed.push(url);
    if (fail) return route.fulfill({ status: 502, json: { error: 'upstream error' } });
    const body = yahooChart('NVDA', url.searchParams.get('interval')!);
    const result = body.chart.result[0];
    result.meta.regularMarketPrice += 10;
    const quotes = result.indicators.quote[0];
    for (const values of [quotes.open, quotes.high, quotes.low, quotes.close]) {
      for (let i = 0; i < values.length; i++) values[i] += 10;
    }
    return route.fulfill({ json: body });
  });
  await update.click();
  await expect(page.getByRole('status').filter({ hasText: 'NVDA 1D：最後一根價量已更新，尚無更新時段' })).toBeVisible();
  await expect(header).not.toHaveText(originalPrice);
  // Phone/tablet: the menu closes so the result notice is visible; reopen it for the next refresh.
  await openStockMenu(page);
  await expect(update).toBeEnabled();
  await update.click();
  await expect.poll(() => refreshed.length).toBe(2);
  await expect(page.getByRole('status').filter({ hasText: 'NVDA 1D：已重新查詢，沒有較新的 K 線；最後一根' })).toBeVisible();
  expect(refreshed.every(url => url.searchParams.get('symbol') === 'NVDA')).toBe(true);
  const price = (await header.textContent())!;
  await openStockMenu(page);
  await expect(update).toBeEnabled();
  fail = true;
  await update.click();
  await expect(page.getByRole('status').filter({ hasText: 'NVDA 更新失敗，保留原有 K 線' })).toBeVisible();
  await expect(header).toHaveText(price);
  await expect(page.getByTestId('chart')).toBeVisible();
  await expect(page.locator('.chart-loading.error')).toHaveCount(0);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: testInfo.outputPath('single-stock-refresh.png') });
});

test('Yageo 5m manual refresh reports unchanged coverage, then a genuinely newer bucket', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  await page.clock.setFixedTime(new Date('2026-12-08T04:20:38Z'));
  let hasLater = false;
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === '2327.TW'
    && url.searchParams.get('interval') === '5m', route => {
    const raw = yahooChart('2327.TW', '5m'), row = raw.chart.result[0]!;
    const times = ['11:50', '11:55', ...(hasLater ? ['12:00'] : [])];
    row.timestamp = times.map(t => Date.parse('2026-12-08T' + t + ':00+08:00') / 1000);
    const prices = times.map(() => 100);
    row.indicators.quote = [{ open: prices, high: prices, low: prices, close: prices, volume: times.map(() => 500) }];
    row.meta.regularMarketTime = Date.parse('2026-12-08T04:20:00Z') / 1000;
    row.meta.regularMarketPrice = 100;
    return route.fulfill({ json: raw });
  });
  await page.goto('./?page=chart&symbol=2327.TW&tf=5m');
  await expect(page.getByTestId('tw-candle-coverage')).toContainText('11:55–12:00');
  await openStockMenu(page);
  const refresh = page.getByRole('button', { name: '更新 2327.TW K 線', exact: true });
  const status = page.getByRole('status');
  await refresh.click();
  await expect(status.filter({ hasText: /沒有較新的 K 線.*11:55–12:00 台北/ })).toBeVisible();
  hasLater = true;
  await openStockMenu(page);
  await refresh.click();
  await expect(status.filter({ hasText: /已有較新的 K 線.*12:00–12:05 台北/ })).toBeVisible();
});

const hotRow = (rank: number, symbol: string, extra: Record<string, unknown> = {}) => ({
  rank, symbol, name: `${symbol} Inc.`, close: 100, changePct: 1.5, theme: null, industry: 'Semiconductors',
  reasons: ['成交金額是 20 日均的 2.3 倍', '21 日贏大盤 12.0%'], trending: false, state: '趨勢中', ...extra,
});
const hot = {
  version: 1, market: 'US', asOf: '2026-10-08',
  rows: [hotRow(1, 'NVDA', { state: '剛突破', trending: true }), hotRow(2, 'NOTFOUND', { state: '已漲太多' }), hotRow(3, 'AAPL')],
};
const symbols = hot.rows.map(row => row.symbol);

test('美股熱門 is US-only, keeps the published order and shows the tag, reason and Yahoo badge', async ({ page }, testInfo) => {
  await mockSite(page, { fundamentals: true });
  await page.route('**/report/us-hot.json', route => route.fulfill({ json: hot }));
  await page.goto('./?page=screener');
  const rows = page.locator('.group-chips .chip-row');
  await expect(rows.nth(0).getByRole('button', { name: /美股熱門/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: /LINE 熱門/ })).toHaveCount(0);
  // Phone and tablet show one market's chips at a time; the 台股｜美股 switch brings up the US row.
  if (page.viewportSize()!.width < 1100) await page.getByRole('group', { name: '市場', exact: true }).getByRole('button', { name: '美股', exact: true }).click();
  await expect(rows.nth(1).getByRole('button').nth(1)).toHaveText('美股熱門');
  await rows.nth(1).getByRole('button', { name: /美股熱門/ }).click();
  await expect(page).toHaveURL(/group=us-hot/);
  const list = page.getByRole('list', { name: '美股熱門篩選結果', exact: true });
  await expect(list.locator('.row-id b')).toHaveText(symbols);
  const first = list.getByRole('link').filter({ hasText: 'NVDA' });
  await expect(first.locator('.row-hot')).toContainText('剛突破');
  await expect(first.locator('.row-hot')).toContainText('Yahoo 熱搜');
  await expect(first.locator('.row-hot')).toContainText('成交金額是 20 日均的 2.3 倍 · 半導體');
  await expect(list.locator('.hot-trending')).toHaveCount(1);
  await expect(page.locator('.us-hot-meta')).toContainText('資料日 2026/10/08 · 這是資金與強勢集中的名單，不是買進訊號。');
  // Rows never overlap: each one ends before the next begins.
  await settleLayout(page);
  const boxes = await list.locator('.screener-row').evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().toJSON()));
  for (let i = 1; i < boxes.length; i++) expect(boxes[i]!.top).toBeGreaterThanOrEqual(boxes[i - 1]!.bottom - 1);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: testInfo.outputPath('us-hot.png') });
  await list.getByRole('link').filter({ hasText: 'AAPL' }).click();
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
});

test('the old LINE link opens 美股熱門; a missing or invalid file is explained and retry recovers', async ({ page }) => {
  await mockSite(page, { fundamentals: true });
  let response: 'missing' | 'invalid' | 'ok' = 'missing';
  await page.route('**/report/us-hot.json', route => response === 'missing'
    ? route.fulfill({ status: 404 }) : route.fulfill({ json: response === 'ok' ? hot : { version: 99 } }));
  await page.goto('./?page=screener&group=line-trending-us');
  for (const value of ['missing', 'invalid'] as const) {
    response = value;
    if (value !== 'missing') await page.reload();
    await expect(page.getByRole('button', { name: /^美股熱門/ })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('.screener-body .page-state')).toContainText(value === 'missing'
      ? '美股熱門名單尚未產生，下次資料更新後提供。' : '美股熱門名單格式無效，請稍後重試。');
    await expect(page.getByRole('button', { name: '存成自選清單', exact: true })).toBeDisabled();
  }
  response = 'ok';
  await page.locator('.screener-body .page-state').getByRole('button', { name: '重新載入', exact: true }).click();
  await expect(page.getByRole('list', { name: '美股熱門篩選結果' }).locator('.row-id b')).toHaveText(symbols);
});

test('switching report groups keeps an unconfigured roster distinct from unavailable US hot data', async ({ page }) => {
  const report = buildReport(20);
  const groupsFixture = report.groups as { key: string; items: unknown[]; configuredCount?: number }[];
  const lowPe = groupsFixture.find(group => group.key === 'us_g2')!;
  lowPe.configuredCount = 0;
  lowPe.items = [];
  await mockSite(page, { report });
  await page.route('**/report/us-hot.json', route => route.fulfill({ status: 404 }));
  await page.goto('./?page=screener&group=us_g2');

  const groups = page.getByRole('group', { name: '美股選股群組', exact: true });
  const fixedGroup = groups.getByRole('button', { name: /^低本益比/ });
  const hotGroup = groups.getByRole('button', { name: /^美股熱門/ });
  const body = page.locator('.screener-body');
  const result = body.locator('.list-empty');
  const management = result.getByRole('button', { name: '管理自選清單', exact: true });
  const pageState = body.locator('.page-state');
  for (let cycle = 0; cycle < 2; cycle += 1) {
    await expect(fixedGroup).toHaveAttribute('aria-pressed', 'true');
    await expect(result).toHaveText('這個群組還沒有股票，可以到「管理自選清單」加入。');
    await expect(management).toBeVisible();
    await expect(pageState).toHaveCount(0);

    await hotGroup.click();
    await expect(page).toHaveURL(/group=us-hot/);
    await expect(hotGroup).toHaveAttribute('aria-pressed', 'true');
    await expect(pageState).toContainText('美股熱門名單尚未產生，下次資料更新後提供。');
    await expect(pageState.getByRole('button', { name: '重新載入', exact: true })).toBeEnabled();
    await expect(result).toHaveCount(0);
    await expect(management).toHaveCount(0);
    await fixedGroup.click();
    await expect(page).toHaveURL(/group=us_g2/);
  }
});

test('美股熱門 shares filters and saves only its symbols as a manual watchlist', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page, { fundamentals: true });
  await page.route('**/report/us-hot.json', route => route.fulfill({ json: { ...hot, rows: [hot.rows[0], { ...hot.rows[2], rank: 2 }] } }));
  await page.goto('./?page=screener&group=us-hot&f=vol:100000');
  const list = page.getByRole('list', { name: '美股熱門篩選結果' });
  await expect(list.locator('.row-id b').first()).toBeVisible();
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toContainText('20 日均量');
  await page.getByRole('button', { name: '存成自選清單', exact: true }).click();
  await page.getByRole('textbox', { name: '自選清單名稱' }).fill('熱門追蹤');
  await page.getByRole('button', { name: '儲存並追蹤清單' }).click();
  const result = page.getByRole('region', { name: '清單追蹤結果' });
  await expect(result).toContainText('熱門追蹤');
  for (const symbol of ['NVDA', 'AAPL']) await expect(result).toContainText(symbol);
});

test('switching symbols while refreshing cancels the result for the old chart', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page);
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  const update = page.getByRole('button', { name: '更新 NVDA K 線', exact: true });
  // Phone/tablet: 更新 K 線 is in the chart header's 更多 (⋯) menu.
  await openStockMenu(page);
  await expect(update).toBeEnabled();
  let release!: () => void;
  let started = false;
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const url = new URL(route.request().url());
    if (url.searchParams.has('quotes')) return route.fulfill({ json: NO_LIVE_QUOTES });
    if (url.searchParams.has('_refresh')) {
      started = true;
      await new Promise<void>(resolve => { release = resolve; });
    }
    await route.fulfill({ json: yahooChart(url.searchParams.get('symbol')!, url.searchParams.get('interval')!) }).catch(() => {});
  });
  await update.click();
  await expect.poll(() => started).toBe(true);
  // Route navigation within the mounted app, without reloading the document.
  await page.evaluate(() => {
    history.pushState(null, '', '?page=chart&symbol=AAPL&tf=1D');
    dispatchEvent(new PopStateEvent('popstate'));
  });
  const nextUpdate = page.getByRole('button', { name: '更新 AAPL K 線', exact: true });
  await openStockMenu(page);
  await expect(nextUpdate).toBeEnabled();
  await expect(page.getByRole('status').filter({ hasText: 'NVDA 1D：正在重新抓取' })).toHaveCount(0);
  const nextPrice = (await page.getByTestId('header-quote').textContent())!;
  release();
  await expect(page.getByTestId('header-quote')).toHaveText(nextPrice);
  await expect(page.getByRole('status').filter({ hasText: '已更新 NVDA' })).toHaveCount(0);
});
