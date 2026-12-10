import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect, type Page, type Locator } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { readFileSync } from 'node:fs';
import { openStockMenu } from '../e2e/site-helpers';
const INITIAL_IPOS = JSON.parse(readFileSync(new URL('../../config/ipo-watch.json', import.meta.url), 'utf8'));
const now = '2026-11-04T22:30:00Z';
const snapshot = { version: 1, symbol: 'AAPL', checkedAt: now, source: 'Nasdaq 公開快照（非即時）', pre: { status: 'ok', price: 99, asOf: '2026-11-04T14:00:00Z' }, post: { status: 'ok', price: 102, asOf: '2026-11-04T21:45:00Z' } };
async function setup(page: Page, inline: boolean, clockTime = now) {
  await page.clock.install({ time: new Date(clockTime) });
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({
    contentType: 'application/json', body: readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url)),
  }));
  await page.route('**/atlas/valuation/us.json', route => route.fulfill({ json: { version: 1, market: 'US', items: { AAPL: { epsAnnual: 100 / 77.6, epsTtm: 100 / 41.4, fiscalYear: 2025, source: 'SEC frames' } } } }));
  const raw = (batch = false) => {
    const value = yahooChart('AAPL', '1d'), row = value.chart.result[0]!;
    row.timestamp = ['2026-11-03T14:30:00Z', '2026-11-04T14:30:00Z'].map(t => Date.parse(t) / 1000);
    row.indicators.quote = [{ open: [99, 100], high: [100, 101], low: [98, 99], close: [99, 100], volume: [100, 200] }];
    Object.assign(row.meta, { regularMarketPrice: 100, regularMarketTime: Date.parse('2026-11-04T21:00:00Z') / 1000, ...(inline && batch ? { postMarketPrice: 105, postMarketTime: Date.parse('2026-11-04T22:00:00Z') / 1000 } : {}) });
    return value;
  };
  await page.route('https://edge.test/functions/v1/market-chart**', route => route.fulfill({ json: new URL(route.request().url()).searchParams.has('quotes') ? { results: { AAPL: raw(true) }, errors: {} } : raw() }));
  await page.route('**/report/trending-stocks.json', route => route.fulfill({ json: { version: 1, source: 'line', fetchedAt: now, sentAt: now, symbols: ['AAPL'] } }));
}
async function separate(elements: Locator[]) {
  const boxes = await Promise.all(elements.map(async e => { await expect(e).toBeVisible(); return (await e.boundingBox())!; }));
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const a = boxes[i]!, b = boxes[j]!;
    expect(Math.max(0, Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y))).toBe(0);
  }
}
// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

for (const inline of [false, true]) test(`A3 direct extended price, in-flow details and 88px phone rows (newer batch=${inline})`, async ({ page }, info) => {
  await setup(page, inline);
  let staticRequests = 0;
  await page.route('**/report/extended-quotes/AAPL.json', route => { staticRequests++; return route.fulfill({ json: snapshot }); });
  await page.goto('./?page=chart&symbol=AAPL');
  const line = page.getByTestId('extended-quotes-toggle');
  await expect(line).toHaveText(inline ? '盤後 105.00 +5.00%（17:00 紐約）' : '盤後 102.00 +2.00%（16:45 紐約）');
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('100.00');
  await expect(page.getByTestId('valuation')).toContainText('77.6');
  await expect(page.getByTestId('valuation')).toContainText('41.4');
  // Phone/tablet: 資料說明 is a row of the header's 更多 (⋯) menu, so its toggle takes that place in the header.
  const compact = await page.getByTestId('stock-more-toggle').isVisible();
  // This is one New York session: its regular close lands on the next calendar date in Taipei.
  const regularClose = compact ? page.locator('.ws-live-short') : page.getByTestId('live-time');
  await expect(regularClose).toBeVisible();
  await expect(regularClose).toHaveText(compact ? '收盤 11/05 05:00 台北' : '已收盤 · 最後成交 11/05 05:00 台北');
  const headerParts = [page.getByTestId('valuation').locator('div').nth(0), page.getByTestId('valuation').locator('div').nth(1), page.getByTestId('valuation-help-toggle'), ...await page.locator('.ws-header-actions > button').all(), page.getByTestId(compact ? 'stock-more-toggle' : 'source-info-toggle'), line];
  await settleLayout(page);
  await separate(headerParts);
  for (const element of headerParts) {
    const b = (await element.boundingBox())!;
    expect(b.x).toBeGreaterThanOrEqual(0);
    expect(b.x + b.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  }
  await page.screenshot({ path: info.outputPath('a3-direct-header.png') });
  await line.click();
  const details = page.getByRole('region', { name: '盤前盤後報價', exact: true });
  await expect(details).toContainText('非即時');
  expect(await details.evaluate(el => getComputedStyle(el).position)).toBe('static');
  await separate([details, page.locator('.ws-stock-controls'), page.getByTestId('chart')]);
  expect(staticRequests).toBe(1);
  await page.screenshot({ path: info.outputPath('a3-expanded-source.png') });
  await line.click();
  await page.goto('./?page=watchlist');
  const row = page.locator('.wb-row');
  await expect(row.getByTestId('board-extended-quote')).toContainText(inline ? '盤後 105.00 +5.00%' : '盤後 102.00 +2.00%');
  await expect(row.locator('.wb-quote b')).toHaveText('100.00');
  await settleLayout(page);
  const rowHeight = (await row.boundingBox())!.height;
  if (await page.locator('.site-tabbar').isVisible()) {
    expect(rowHeight).toBeGreaterThanOrEqual(87);
    expect(rowHeight).toBeLessThanOrEqual(89);
  } else {
    expect(rowHeight).toBeLessThanOrEqual(56);
  }
  await separate([row.locator('.wb-name'), row.locator('.wb-spark'), row.locator('.wb-quote')]);
  const quote = (await row.locator('.wb-quote').boundingBox())!, extended = (await row.getByTestId('board-extended-quote').boundingBox())!;
  expect(extended.x).toBeGreaterThanOrEqual(quote.x);
  expect(extended.x + extended.width).toBeLessThanOrEqual(quote.x + quote.width);
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBe(0);
  await page.screenshot({ path: info.outputPath('a3-extended-board.png') });
});
test('A3 missing extended data reserves no space; source details retain the explicit failure reason', async ({ page }) => {
  await setup(page, false);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/report/extended-quotes/AAPL.json', async route => { await pending; return route.fulfill({ status: 404 }); });
  await page.goto('./?page=chart&symbol=AAPL');
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('100.00');
  const height = await page.locator('.ws-price-block').evaluate(el => el.clientHeight);
  const response = page.waitForResponse('**/report/extended-quotes/AAPL.json');
  release(); await response;
  await expect(page.getByTestId('extended-quotes-toggle')).toHaveCount(0);
  expect(await page.locator('.ws-price-block').evaluate(el => el.clientHeight)).toBe(height);
  await openStockMenu(page);
  await page.getByTestId('source-info-toggle').click();
  await expect(page.getByRole('region', { name: '行情資料說明', exact: true })).toContainText('此股票尚未收錄延長時段快照');
});
test('A3 an actually empty monthly IPO calendar is explained without losing curated filings', async ({ page }) => {
  await mockSite(page);
  await page.route('**/report/ipo-watch.json', route => route.fulfill({ json: { version: 1, generatedAt: now, reason: '本月行事曆暫無資料', companies: INITIAL_IPOS } }));
  await page.goto('./?page=watchlist');
  await expect(page.getByRole('heading', { name: '自選', exact: true })).toBeVisible();
  if (await page.locator('.site-tabbar').isVisible()) await page.getByRole('button', { name: '搜尋股票', exact: true }).click();
  const input = page.getByRole('combobox', { name: '搜尋股票', exact: true });
  await input.fill('ANT');
  await expect(page.getByRole('option', { name: /ANT.*Anthropic/ })).toBeVisible();
  await expect(page.getByText('本月行事曆暫無資料', { exact: true })).toBeVisible();
});

test('returning to the visible chart picks up a newer published extended trade without reloading', async ({ page }) => {
  await setup(page, false);
  let requests = 0;
  await page.route('**/report/extended-quotes/AAPL.json', route => {
    requests++;
    return route.fulfill({ json: { ...snapshot, post: requests === 1 ? snapshot.post :
      { status: 'ok', price: 107, asOf: '2026-11-04T22:31:00Z' } } });
  });
  await page.goto('./?page=chart&symbol=AAPL');
  const line = page.getByTestId('extended-quotes-toggle');
  await expect(line).toContainText('盤後 102.00');
  await page.clock.setSystemTime(new Date('2026-11-04T22:37:00Z'));
  await page.evaluate(() => {
    window.dispatchEvent(new Event('focus'));
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await expect(line).toContainText('盤後 107.00', { timeout: 5000 });
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('100.00');
  expect(requests).toBe(2);
});


test('ANT retained November trade is not a current quote in either the chart header or watchlist on December 10', async ({ page }) => {
  await setup(page, false);
  const checkedAt = '2026-12-10T12:10:00Z';
  await page.clock.setSystemTime(new Date(checkedAt));
  await page.route('**/report/trending-stocks.json', route => route.fulfill({ json: {
    version: 1, source: 'line', fetchedAt: checkedAt, sentAt: checkedAt, symbols: ['ANT'],
  } }));
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const raw = yahooChart('ANT', '1d');
    const row = raw.chart.result[0]!;
    row.timestamp = ['2026-12-08T14:30:00Z', '2026-12-09T14:30:00Z'].map(t => Date.parse(t) / 1000);
    row.indicators.quote = [{ open: [116, 117], high: [118, 119], low: [115, 116], close: [117, 118], volume: [100, 200] }];
    Object.assign(row.meta, { regularMarketPrice: 118, regularMarketTime: Date.parse('2026-12-09T21:00:00Z') / 1000 });
    return route.fulfill({ json: new URL(route.request().url()).searchParams.has('quotes') ? { results: { ANT: raw }, errors: {} } : raw });
  });
  await page.route('**/report/extended-quotes/ANT.json', route => route.fulfill({ json: {
    ...snapshot, symbol: 'ANT', checkedAt: '2026-11-26T04:20:29Z', pre: { status: 'unavailable' },
    post: { status: 'ok', price: 84.2681, asOf: '2026-11-26T00:59:58Z' },
  } }));
  for (const [route, regular, extended] of [
    ['chart&symbol=ANT', '[data-testid="header-quote"] b', 'extended-quotes-toggle'],
    ['watchlist', '.wb-row .wb-quote b', 'board-extended-quote'],
  ] as const) {
    const loaded = Promise.all(['**/report/market-calendar.json', '**/report/extended-quotes/ANT.json']
      .map(url => page.waitForResponse(url)));
    await page.goto('./?page=' + route);
    await loaded;
    await expect(page.locator(regular).first()).toHaveText('118.00');
    await settleLayout(page);
    await expect(page.getByTestId(extended)).toHaveCount(0);
    await expect(page.getByText('84.27', { exact: true })).toHaveCount(0);
  }
});


test('premarket line expires at the regular open even without a new extended quote', async ({ page }) => {
  await setup(page, false, '2026-11-04T14:29:50Z');
  await page.clock.pauseAt(new Date('2026-11-04T14:29:55Z'));
  let requests = 0;
  await page.route('**/report/extended-quotes/AAPL.json', route => {
    requests++;
    return route.fulfill({ json: { ...snapshot, post: { status: 'unavailable' }, pre: { status: 'ok', price: 99, asOf: '2026-11-04T14:20:00Z' } } });
  });
  await page.goto('./?page=chart&symbol=AAPL');
  const line = page.getByTestId('extended-quotes-toggle');
  await expect(line).toContainText('盤前 99.00');
  await page.clock.fastForward(5000);
  await expect(line).toHaveCount(0);
  expect(requests).toBe(1);
});
