import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { asxQuoteFixture, asxSymbol } from '../tests/fixtures/asx-quote';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { openStockMenu, closeStockMenu } from '../e2e/site-helpers';

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

for (const phase of ['open', 'closed'] as const) test(`A2 ${phase}: header, source and board show the same regular-session status`, async ({ page }, info) => {
  const now = phase === 'open' ? '2026-11-04T16:00:00Z' : '2026-11-04T22:00:00Z';
  await page.clock.install({ time: new Date(now) });
  await mockSite(page);
  const trade = Date.parse(phase === 'open' ? '2026-11-04T15:45:00Z' : '2026-11-04T21:00:00Z') / 1000;
  const payload = () => {
    const raw = yahooChart('AAPL', '1d'), row = raw.chart.result[0]!;
    const times = [Date.parse('2026-11-03T14:30:00Z') / 1000, Date.parse('2026-11-04T14:30:00Z') / 1000];
    row.timestamp = times;
    row.indicators.quote = [{ open: [100, 101], high: [101, 103], low: [99, 100], close: [100, 102], volume: [100, 200] }];
    row.meta.regularMarketTime = trade;
    row.meta.regularMarketPrice = 102;
    return raw;
  };
  await page.route('https://edge.test/functions/v1/market-chart**', route => new URL(route.request().url()).searchParams.has('quotes')
    ? route.fulfill({ json: { results: { AAPL: payload() }, errors: {} } }) : route.fulfill({ json: payload() }));
  await page.route('**/report/trending-stocks.json', route => route.fulfill({ json: { version: 1, source: 'line', fetchedAt: now, sentAt: now, symbols: ['AAPL'] } }));
  await page.goto('./?page=chart&symbol=AAPL');
  const expected = phase === 'open' ? /^延遲報價 · 更新於 00:00:\d{2}$/ : '已收盤 · 最後成交 11/05 05:00 台北';
  await expect(page.getByTestId('live-time')).toHaveText(expected);
  await openStockMenu(page);
  await page.getByTestId('source-info-toggle').click();
  const source = page.locator('.data-source');
  await expect(source).toContainText(phase === 'open' ? '延遲報價 · 更新於 00:00:' : expected as string);
  await page.getByTestId('source-info-toggle').click();
  await closeStockMenu(page);
  await page.screenshot({ path: info.outputPath(`a2-${phase}-header.png`) });
  await page.goto('./?page=watchlist');
  await expect(page.getByTestId('board-live-time')).toHaveText(expected);
  await expect(page.locator('.wb-quote b')).toHaveText('102.00');
  expect(await page.locator('#main').evaluate(e => e.scrollWidth - e.clientWidth)).toBe(0);
  await page.screenshot({ path: info.outputPath(`a2-${phase}-board.png`) });
});

test('ASX daily header compares the Dec 4 Sydney quote with Dec 3, not its own candle', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-04T05:15:00Z'));
  await mockSite(page);
  const raw = asxQuoteFixture();
  await page.route('**/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams;
    if (query.has('quotes')) return route.fulfill({ json: { results: { [asxSymbol]: raw }, errors: {} } });
    return query.get('symbol') === asxSymbol ? route.fulfill({ json: raw }) : route.fallback();
  });
  await page.goto('./?page=chart&symbol=%5EAXJO&tf=1D');
  const header = page.getByTestId('header-quote').filter({ visible: true });
  await expect(header).toContainText('9,161.90');
  await expect(header).toContainText(/40\.30\d*.*0\.44%/);
});
