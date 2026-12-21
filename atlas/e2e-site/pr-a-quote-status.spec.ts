import { expectInspectionDate } from '../e2e-support/inspection-format';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { asxQuoteFixture, asxSymbol } from '../tests/fixtures/asx-quote';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { openStockMenu, closeStockMenu } from '../e2e/site-helpers';

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

for (const phase of ['open', 'closed'] as const) test(`A2 ${phase}: header and source retain their status; the board labels the closing date`, async ({ page }, info) => {
  const now = phase === 'open' ? '2026-11-04T16:00:00Z' : '2026-11-04T22:00:00Z';
  await page.clock.install({ time: new Date(now) });
  await mockSite(page);
  const ts = (iso: string) => Date.parse(iso) / 1000;
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: {
    version: 1, generatedAt: now, validFrom: '2026-11-03', validTo: '2026-11-05',
    markets: {
      US: { timezone: 'America/New_York', sessions: Object.fromEntries(['2026-11-03', '2026-11-04'].map(day => [
        day, { open: ts(day + 'T14:30:00Z'), close: ts(day + 'T21:00:00Z'), earlyClose: false },
      ])) },
      TW: { timezone: 'Asia/Taipei', sessions: { '2026-11-04': { open: ts('2026-11-04T01:00:00Z'), close: ts('2026-11-04T05:30:00Z'), earlyClose: false } } },
    },
  } }));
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
  const expected = phase === 'open' ? /^延遲報價 · 更新於 00:00:\d{2} 台北$/ : '已收盤 · 最後成交 11/05 05:00 台北';
  const stamp = page.getByTestId('live-time');
  await expect(stamp).toBeVisible();
  if (phase === 'closed' && await page.locator('.ws-header-compact').isVisible()) {
    await expect(stamp).toHaveText('收盤 11/05 05:00 台北');
    await expect(stamp).toHaveAttribute('title', expected as string);
    await expect(page.locator('.ws-header-compact .ws-price-meta')).not.toContainText('收盤價');
    await expect(page.getByTestId('header-quote').getByTestId('chart-data-state')).toHaveText('收盤價');
  } else await expect(stamp).toHaveText(expected);
  await openStockMenu(page);
  await page.getByTestId('source-info-toggle').click();
  const source = page.locator('.data-source');
  await expect(source).toContainText(phase === 'open' ? '延遲報價 · 更新於 00:00:' : expected as string);
  await page.getByTestId('source-info-toggle').click();
  await closeStockMenu(page);
  await page.screenshot({ path: info.outputPath(`a2-${phase}-header.png`) });
  await page.goto('./?page=watchlist');
  await expect(page.getByTestId('board-live-time')).toHaveText(phase === 'open' ? expected : '已收盤 · 11/04 收盤（紐約）');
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

test('Nikkei quote can advance without an OHLC row for the new session', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-08T07:00:00Z'));
  await mockSite(page);
  const raw = yahooChart('^N225', '1d'), row = raw.chart.result[0]!;
  Object.assign(row.meta, { currency: 'JPY', exchangeTimezoneName: 'Asia/Tokyo',
    regularMarketTime: Date.parse('2026-12-08T06:45:00Z') / 1000, regularMarketPrice: 60012.33 });
  row.timestamp = ['2026-12-04', '2026-12-07'].map(day => Date.parse(day + 'T00:00:00Z') / 1000);
  row.indicators.quote = [{ open: [59000, 59200], high: [59700, 59900], low: [58000, 59100],
    close: [59210, 59623.36], volume: [0, 0] }];
  await page.route('https://edge.test/functions/v1/market-chart**', route => new URL(route.request().url()).searchParams.has('quotes')
    ? route.fulfill({ json: { results: { '^N225': raw }, errors: {} } }) : route.fulfill({ json: raw }));
  await page.goto('./?page=chart&symbol=%5EN225&tf=1D');
  await expect(page.getByTestId('pending-index-candle')).toContainText('報價日 2026-12-08 的日 K 尚未顯示');
  await expectInspectionDate(page, page.getByTestId('ohlc-header'), '2026-12-07 日K');
  await expect(page.getByTestId('ohlc-header')).toContainText('C 59,623.36');
  await openStockMenu(page);
  await page.getByTestId('source-info-toggle').click();
  await expect(page.getByTestId('source-label')).toContainText('指數報價 12/08 14:45 台北');
  await expect(page.getByTestId('source-label')).toContainText('最後 K 棒 2026-12-07');
  await expect(page.getByTestId('source-label')).not.toContainText('最新');
});
