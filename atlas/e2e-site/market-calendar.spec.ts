import { readFileSync } from 'node:fs';
import { mockMarketLogin } from './account-fixture';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite, yahooChart } from './mocks';
import { openPanel } from '../e2e/site-helpers';

const calendar = JSON.parse(readFileSync(resolve(import.meta.dirname, '../tests/fixtures/market-calendar.json'), 'utf8'));

async function setup(page: Page, date: string, options: { symbol?: string; calendar?: '404' | 'invalid'; failQuote?: boolean } = {}) {
  await page.clock.install({ time: new Date(date) });
  await mockSite(page);
  let calendarReads = 0;
  await page.route('**/my-stock-screener/report/market-calendar.json', route => {
    calendarReads++;
    return route.fulfill(options.calendar === '404' ? { status: 404 }
      : { json: options.calendar === 'invalid' ? { version: 1, markets: {} } : calendar });
  });
  const batches: string[][] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const symbols = new URL(route.request().url()).searchParams.get('quotes');
    if (!symbols) return route.fallback();
    batches.push(symbols.split(','));
    if (options.failQuote) return route.fulfill({ status: 502 });
    const results = Object.fromEntries(symbols.split(',').map(symbol => {
      const payload = yahooChart(symbol, '1d'), raw = payload.chart.result[0]!, rows = raw.indicators.quote[0]!;
      const last = rows.close.length - 1, price = 1200 + batches.length;
      rows.close[last] = price; rows.high[last] = Math.max(rows.high[last]!, price);
      raw.meta.regularMarketPrice = price;
      return [symbol, payload];
    }));
    return route.fulfill({ json: { results, errors: {} } });
  });
  await page.goto(`./?page=chart&symbol=${options.symbol ?? 'AAPL'}&tf=1D`);
  await expect(page.getByTestId('chart')).toBeVisible();
  await expect.poll(() => batches.length).toBe(1);
  return { batches, reads: () => calendarReads };
}

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

for (const [name, date, symbol] of [
  ['台股國慶補假', '2026-10-09T03:00:00Z', '2330.TW'],
  ['台股農曆年', '2027-02-08T03:00:00Z', '2330.TW'],
  ['美股感恩節', '2026-11-26T16:00:00Z', 'AAPL'],
] as const) test(`D1 ${name} keeps the initial close and does not poll`, async ({ page }) => {
  const state = await setup(page, date, { symbol });
  await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText(symbol === '2330.TW' ? 'C 1,201' : 'C 1,201.00');
  await page.clock.fastForward(181_000);
  await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText(symbol === '2330.TW' ? 'C 1,201' : 'C 1,201.00');
  expect(state.batches).toHaveLength(1); expect(state.reads()).toBe(1);
});

test('D1 early-close day updates before 13:00 NY then stops exactly at the close', async ({ page }, info) => {
  const state = await setup(page, '2026-11-27T17:57:00Z');
  await expect(page.getByTestId('ohlc-header')).toContainText('1,201.00');
  await page.clock.fastForward(61_000);
  await expect(page.getByTestId('ohlc-header')).toContainText('1,202.00');
  expect(state.batches).toHaveLength(2);
  await page.clock.fastForward(121_000); // 13:00:02 NY; no ordinary final-print grace on early closes.
  await page.clock.fastForward(600_000);
  await expect(page.getByTestId('ohlc-header')).toContainText('1,202.00');
  expect(state.batches).toHaveLength(2); expect(state.reads()).toBe(1);
  await page.screenshot({ path: info.outputPath('calendar-early-close.png') });
});

for (const failure of ['404', 'invalid'] as const) test(`D1 ${failure} calendar preserves weekday minute refresh fallback`, async ({ page }) => {
  const state = await setup(page, '2026-11-26T16:00:00Z', { calendar: failure });
  await expect(page.getByTestId('ohlc-header')).toContainText('1,201.00');
  await page.clock.fastForward(61_000);
  await expect(page.getByTestId('ohlc-header')).toContainText('1,202.00');
  expect(state.batches).toHaveLength(2);
});

test('D1 unsuccessful initial holiday quote never starts periodic retries', async ({ page }) => {
  const state = await setup(page, '2026-11-26T16:00:00Z', { failQuote: true });
  await page.clock.fastForward(301_000);
  expect(state.batches).toHaveLength(1);
  await expect(page.getByTestId('chart')).toBeVisible();
});

for (const mode of ['holiday', 'early-close', 'fallback'] as const) test(`D1 intraday ${mode} uses the same calendar without another polling loop`, async ({ page }) => {
  await page.clock.install({ time: new Date(mode === 'early-close' ? '2026-11-27T17:57:00Z' : '2026-11-26T16:00:00Z') });
  await mockSite(page);
  let calendarReads = 0;
  await page.route('**/my-stock-screener/report/market-calendar.json', route => {
    calendarReads++;
    return route.fulfill(mode === 'fallback' ? { status: 404 } : { json: calendar });
  });
  let intervals = 0;
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    if (new URL(route.request().url()).searchParams.get('interval') !== '5m') return route.fallback();
    intervals++;
    return route.fulfill({ json: yahooChart('AAPL', '5m') });
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=5m');
  await expect(page.getByTestId('chart')).toBeVisible();
  await expect.poll(() => intervals).toBe(1);
  // Other components can warm the calendar before the 5m response arrives.
  // The refresh clock starts only once the first series is loaded.
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect.poll(() => calendarReads).toBe(1);
  await page.clock.runFor(1000);
  await page.clock.fastForward(61_000);
  if (mode === 'holiday') expect(intervals).toBe(1);
  else await expect.poll(() => intervals).toBe(2);
  if (mode === 'early-close') {
    await page.clock.fastForward(121_000);
    await page.clock.fastForward(600_000);
    expect(intervals).toBe(2);
  }
  await expect(page.getByTestId('chart')).toBeVisible();
});

for (const [date, expectedBars] of [
  ['2026-11-27T17:59:00Z', 2],
  ['2026-11-27T18:05:00Z', 3],
] as const) test(`D1 backtest uses observed US closing candles on the half-day at ${date}`, async ({ page }) => {
  await page.clock.setFixedTime(new Date(date));
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('symbol') !== 'AAPL' || params.get('interval') !== '1d') return route.fallback();
    const payload = yahooChart('AAPL', '1d');
    const result = payload.chart.result[0]!;
    result.timestamp = ['2026-11-24', '2026-11-25', '2026-11-27'].map(day => Date.parse(day + 'T14:30:00Z') / 1000);
    result.meta.regularMarketTime = Date.parse(date) / 1000;
    result.meta.regularMarketPrice = 358.54;
    result.meta.chartPreviousClose = 356;
    result.indicators.quote[0] = {
      open: [350, 351, 358.44], high: [355, 358, 359.5], low: [348, 350, 355.64],
      close: [352, 356, 358.54], volume: [20000000, 21000000, 22683910],
    };
    return route.fulfill({ json: payload });
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('358.54');
  await openPanel(page, 'backtest');
  const panel = page.locator('.backtest-panel');
  await panel.getByLabel('參考均線週期').fill('2');
  await panel.getByRole('button', { name: '執行回測', exact: true }).click();
  await expect(panel).toContainText(`已選用 ${expectedBars} 根已收盤 K 棒`);
});

test('US early-close NVDA hourly legend uses the native 12:30 half hour, never the mixed 13:00 row', async ({ page }) => {
  const close = Date.parse('2026-12-24T18:00:00Z') / 1000;
  await page.clock.install({time: new Date((close + 600) * 1000)});
  await mockSite(page);
  await page.route('**/my-stock-screener/report/market-calendar.json', route => route.fulfill({json:calendar}));
  let halfReads = 0;
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams, tf = query.get('interval');
    if (query.get('symbol') !== 'NVDA' || (tf !== '30m' && tf !== '60m')) return route.fallback();
    if (tf === '30m') halfReads++;
    const bar = (time: number, price: number) => [time, price, price, price, price, 100];
    // Source observation: 12:30 native 60m has no values; 13:00 mixes in after-hours.
    const rows = tf === '60m'
      ? [bar(close - 12600, 140.1), bar(close - 9000, 141.0), bar(close - 5400, 141.4),
         [close-1800, null, null, null, null, null], [close, 142.37, 142.37, 140.85, 140.85, 0]]
      : [[close-1800, 141.52, 141.99, 141.44, 141.83, 100], [close, 142, 142, 140.85, 140.85, 0]];
    return route.fulfill({json:{chart:{result:[{
      meta:{...yahooChart('NVDA', tf).chart.result[0]!.meta, dataGranularity:tf,
        regularMarketTime:close, regularMarketPrice:141.83, currentTradingPeriod:{regular:{start:close-12600,end:close}}},
      timestamp:rows.map(r=>r[0]), indicators:{quote:[{open:rows.map(r=>r[1]),high:rows.map(r=>r[2]),
        low:rows.map(r=>r[3]),close:rows.map(r=>r[4]),volume:rows.map(r=>r[5])}]},
    }]}}});
  });
  // On WebKit the route and the lazy chart can mount at different times. Begin
  // checking the painted legend after its actual missing-half-hour response, not at navigation.
  await Promise.all([
    page.waitForResponse(response => {
      const url = new URL(response.url());
      return url.origin === 'https://edge.test' && url.searchParams.get('symbol') === 'NVDA'
        && url.searchParams.get('interval') === '30m' && response.ok();
    }),
    page.goto('./?page=chart&symbol=NVDA&tf=1H'),
  ]);
  const legend = page.getByTestId('ohlc-header');
  await expect(legend).toContainText('O 141.52');
  await expect(legend).toContainText('C 141.83');
  await expect(legend).not.toContainText('140.85');
  expect(halfReads).toBe(1);
});
