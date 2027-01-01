import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { misOnlyChart, overlayMis, parseMisRow } from '../../supabase/functions/market-chart/twse-mis';
import { MIS_NOW, MIS_TODAY, misRows, misYahoo } from '../tests/fixtures/twse-mis';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';
import { openStockMenu, closeStockMenu } from '../e2e/site-helpers';

const LIVE_PRICE = 1234.5;

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

/** Answers `market-chart?quotes=` with the chart's own rows, the latest close moved to LIVE_PRICE. */
async function liveQuotes(page: Page, sourceTime?: number) {
  const batches: string[][] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', (route) => {
    const symbols = new URL(route.request().url()).searchParams.get('quotes');
    if (!symbols) return route.fallback();
    batches.push(symbols.split(','));
    const results = Object.fromEntries(symbols.split(',').map((symbol) => {
      const payload = yahooChart(symbol, '1d');
      const data = payload.chart.result[0]!,
        quote = data.indicators.quote[0]!,
        last = quote.close.length - 1;
      quote.close[last] = LIVE_PRICE;
      quote.high[last] = Math.max(quote.high[last]!, LIVE_PRICE);
      data.meta.regularMarketPrice = LIVE_PRICE;
      if (sourceTime) data.meta.regularMarketTime = sourceTime;
      return [symbol, payload];
    }));
    return route.fulfill({ json: { asOf: 0, results, errors: {} } });
  });
  return batches;
}

test('the open chart takes the fresh price at once, keeping its loaded history', async ({ page }) => {
  await mockSite(page);
  const batches = await liveQuotes(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('1,234.50');
  expect(batches).toContainEqual(['AAPL']);
});

test('leaving aborts the pending quote and pageshow refreshes it without a late request', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.clock.install({ time: new Date('2026-11-04T16:00:00Z') });
  await page.addInitScript(() => {
    const state = window as unknown as { quoteRequests: number; quoteAborts: number };
    state.quoteRequests = state.quoteAborts = 0;
    const fetcher = window.fetch.bind(window);
    window.fetch = (input, init) => {
      if (String(input).includes('/market-chart?quotes=')) {
        state.quoteRequests++;
        init?.signal?.addEventListener('abort', () => state.quoteAborts++, { once: true });
      }
      return fetcher(input, init);
    };
  });
  await mockSite(page);
  await liveQuotes(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  let requests = 0;
  await page.route('https://edge.test/functions/v1/market-chart?quotes=**', async route => {
    if (++requests === 1) await pending;
    return route.fallback();
  });
  try {
    await page.goto('./?page=chart&symbol=AAPL&tf=1D');
    await expect.poll(() => requests).toBe(1);
    const departing = await page.evaluate(() => {
      const state = window as unknown as { quoteRequests: number; quoteAborts: number };
      const event = new Event('beforeunload', { cancelable: true });
      window.dispatchEvent(event);
      return { requests: state.quoteRequests, aborted: state.quoteAborts, prompted: event.defaultPrevented };
    });
    expect(departing).toEqual({ requests: 1, aborted: 1, prompted: false });
    release();
    await page.clock.fastForward(1_000);
    expect(requests).toBe(1);
    await page.evaluate(() => window.dispatchEvent(new Event('pageshow')));
    await page.clock.fastForward(600);
    await expect(page.getByTestId('ohlc-header')).toContainText('1,234.50');
    expect(requests).toBe(2);
    expect(errors).toEqual([]);
  } finally {
    release();
  }
});

test('Taiwan opens with the MIS quote while intraday history is still loading', async ({ page }) => {
  await page.clock.install({ time: new Date(MIS_NOW) });
  await mockSite(page);
  let releaseLive!: () => void, releaseHistory!: () => void;
  const liveResponse = new Promise<void>(resolve => { releaseLive = resolve; });
  const historyResponse = new Promise<void>(resolve => { releaseHistory = resolve; });
  let requested = false;
  await page.route('https://edge.test/functions/v1/market-chart**', async (route) => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('quotes')?.split(',').includes('2330.TW')) {
      requested = true;
      await liveResponse;
      const stock = misRows().find(row => row.c === '2330')!;
      const row = parseMisRow({ ...stock, z: '1828' }, '2330.TW', MIS_NOW)!;
      return route.fulfill({ json: { results: { '2330.TW': overlayMis(misYahoo('2330.TW', true), row) } } });
    }
    if (params.get('symbol') === '2330.TW' && params.get('interval') === '5m') await historyResponse;
    return route.fallback();
  });
  try {
    await page.goto('./?page=chart&symbol=2330.TW&tf=5m');
    await expect.poll(() => requested).toBe(true);
    await expect(page.getByText('報價載入中…')).toBeVisible();
    releaseLive();
    await expect(page.getByTestId('header-quote').locator('b')).toHaveText('1,828');
    await expect(page.getByTestId('live-time')).toContainText('即時報價');
    releaseHistory();
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    await expect(page.getByTestId('header-quote').locator('b')).toHaveText('1,828');
  } finally {
    releaseLive();
    releaseHistory();
  }
});

test('watchlist rows on screen show the fresh price in one batched request', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-11-04T16:00:00Z') });
  await mockSite(page);
  await page.route('**/my-stock-screener/report/trending-stocks.json', (route) =>
    route.fulfill({ json: { version: 1, source: 'line', fetchedAt: '2026-10-27T01:00:00+08:00', sentAt: '2026-10-27T01:05:00+08:00', symbols: ['NVDA', 'AAPL'] } }));
  const batches = await liveQuotes(page);
  await page.goto('./?page=watchlist');
  const rows = page.getByRole('region', { name: '自選行情' }).getByRole('list', { name: '自選行情列表' }).getByRole('link');
  await expect(rows).toHaveCount(2);
  for (const row of await rows.all()) await expect(row.locator('.wb-quote b')).toHaveText(/1,?234\.50/);
  expect(batches.flat().sort()).toEqual(['AAPL', 'NVDA']);
  await expect(page.getByTestId('board-live-time')).toHaveText(/^延遲報價 · 更新於 \d{2}:\d{2}:\d{2} 台北$/);
});

test('during the session the chart price and its update time move again a minute later', async ({ page }) => {
  // Wednesday 2026-11-04 12:20 in Taipei: the Taiwan session is open.
  await page.clock.install({ time: new Date('2026-11-04T04:20:00Z') });
  await mockSite(page);
  await page.route('**/my-stock-screener/report/trending-stocks.json', (route) =>
    route.fulfill({ json: { version: 1, source: 'line', fetchedAt: '2026-10-27T01:00:00+08:00', sentAt: '2026-10-27T01:05:00+08:00', symbols: ['NVDA'] } }));
  let price = 1000;
  let printTime = Date.parse('2026-11-04T04:00:13Z') / 1000; // Received 20 minutes later.
  await page.route('https://edge.test/functions/v1/market-chart**', (route) => {
    const symbols = new URL(route.request().url()).searchParams.get('quotes');
    if (!symbols) return route.fallback();
    const results = Object.fromEntries(symbols.split(',').map((symbol) => {
      const payload = yahooChart(symbol, '1d');
      const data = payload.chart.result[0]!, quote = data.indicators.quote[0]!, last = quote.close.length - 1;
      quote.close[last] = price;
      quote.high[last] = Math.max(quote.high[last]!, price);
      quote.low[last] = Math.min(quote.low[last]!, price);
      data.timestamp[last] = Date.parse('2026-11-04T01:00:00Z') / 1000;
      data.meta.regularMarketPrice = price;
      data.meta.regularMarketTime = printTime;
      return [symbol, payload];
    }));
    return route.fulfill({ json: { asOf: 0, results, errors: {} } });
  });
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText('C 1,000');
  await expect(page.getByTestId('live-time')).toHaveText('延遲報價 · 更新於 12:00:13 台北');
  if (await page.getByTestId('stock-more-toggle').isVisible()) {
    await expect(page.locator('.ws-live-short')).toHaveText('12:00:13 台北');
  }
  price = 1010; printTime += 60;
  await page.clock.fastForward(61_000);
  await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText('C 1,010');
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('1,010');
  await expect(page.getByTestId('live-time')).toHaveText('延遲報價 · 更新於 12:01:13 台北');
  await page.screenshot({ path: test.info().outputPath('live-time-header.png') });
});

test('a US intraday chart keeps its header price on the minute feed instead of the price at opening', async ({ page }) => {
  // Wednesday 2026-11-04 10:00 in New York (23:00 in Taipei): the US session is open.
  await page.clock.install({ time: new Date('2026-11-04T15:00:00Z') });
  await mockSite(page);
  let price = 1000;
  await page.route('https://edge.test/functions/v1/market-chart**', (route) => {
    const symbols = new URL(route.request().url()).searchParams.get('quotes');
    if (!symbols) return route.fallback();
    const results = Object.fromEntries(symbols.split(',').map((symbol) => {
      const payload = yahooChart(symbol, '1d');
      const data = payload.chart.result[0]!, quote = data.indicators.quote[0]!, last = quote.close.length - 1;
      quote.close[last] = price;
      quote.high[last] = Math.max(quote.high[last]!, price);
      quote.low[last] = Math.min(quote.low[last]!, price);
      data.meta.regularMarketPrice = price;
      return [symbol, payload];
    }));
    return route.fulfill({ json: { asOf: 0, results, errors: {} } });
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=5m');
  await expect(page.getByTestId('header-quote')).toContainText('1,000.00');
  price = 1010;
  await page.clock.fastForward(61_000);
  await expect(page.getByTestId('header-quote')).toContainText('1,010.00');
  await expect(page.getByTestId('live-time')).toHaveText(/^延遲報價 · 更新於 23:01:\d{2} 台北$/);
});

test('market index cards follow the live refresh without rebuilding their chart', async ({ page }) => {
  // A Saturday fetch must show Friday's source observation, not Saturday's request time.
  await page.clock.install({ time: new Date('2026-12-12T10:00:00+08:00') });
  await mockSite(page);
  const batches = await liveQuotes(page, Date.parse('2026-12-11T13:33:00+08:00') / 1000);
  await page.goto('./?page=markets&market=tw');
  const card = page.locator('article.index-card').first();
  await expect(card).toBeVisible();
  await expect(card.locator('.index-card-quote b')).toHaveText(/1,?234\.50/);
  const stamp = card.getByTestId('index-observation');
  await expect(stamp).toHaveText('報價 2026/12/11 13:33 台北');
  await expect(stamp).toBeVisible();
  await expect(card.locator('.index-card-link').first()).toHaveAccessibleDescription('報價 2026/12/11 13:33 台北');
  expect(await stamp.evaluate(el => el.getBoundingClientRect().right <= document.documentElement.clientWidth)).toBe(true);
  await expect(card.locator('.mini-chart')).toHaveAttribute('data-status', 'ready');
  expect(batches.flat().length).toBeGreaterThan(0);
});

/** No test contacts TWSE: the Edge payload is built from synthetic MIS rows. */
for (const symbol of ['2330.TW', '6488.TWO', '^TWII', '^TWOII']) {
  test(`MIS ${symbol}: today's candle and source arrive through the existing minute feed`, async ({ page }, info) => {
    await page.clock.install({ time: new Date(MIS_NOW) });
    await mockSite(page);
    if (symbol === '^TWII') {
      const r = misYahoo(symbol).chart.result[0]!, q = r.indicators.quote[0]!;
      const csv = 'Date,Open,High,Low,Close,Volume\n' + r.timestamp.map((t, i) => [new Date(t * 1000).toISOString().slice(0, 10),
        q.open[i], q.high[i], q.low[i], q.close[i], q.volume[i]].join(',')).join('\n') + '\n';
      await page.route('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/**', route => {
        const url = route.request().url();
        if (url.endsWith('/index/tw/%255ETWII.json')) return route.fulfill({ json: archiveIndexFixture(symbol, { 2026: csv }) });
        if (url.endsWith('/tw/%5ETWII/2026.csv')) return route.fulfill({ body: csv, contentType: 'text/csv' });
        return route.fulfill({ status: 404 });
      });
    }
    if (symbol === '^TWOII') {
      await page.route('**/report/series/index.json', route => route.fulfill({ json: { symbols: ['^TWOII'] } }));
      await page.route('**/report/series/%5ETWOII.json', route => route.fulfill({ json: {
        symbol: '^TWOII', name: '櫃買指數', currency: 'TWD', source: 'TPEx 歷史', interval: '1D', asOf: MIS_TODAY - 86400,
        bars: misYahoo('^TWOII').chart.result[0]!.timestamp.map((time, i) => ({ time: time - 3600, open: 331, high: 335, low: 320, close: 330 + i, volume: 0 })),
      } }));
    }
    const codes = { '2330.TW': '2330', '6488.TWO': '6488', '^TWII': 't00', '^TWOII': 'o00' };
    const raw = misRows().find(row => row.c === codes[symbol as keyof typeof codes])!;
    let price = symbol === '2330.TW' ? 1828 : Number(raw.z);
    const requests: string[] = [];
    await page.route('https://edge.test/functions/v1/market-chart**', route => {
      const params = new URL(route.request().url()).searchParams, quotes = params.get('quotes');
      if (!quotes) return route.fallback();
      const results = Object.fromEntries(quotes.split(',').map(item => {
        if (item !== symbol) return [item, yahooChart(item, '1d')];
        requests.push(item);
        const row = parseMisRow({ ...raw, z: String(price) }, symbol, MIS_NOW)!;
        return [item, symbol === '^TWOII' ? misOnlyChart(row) : overlayMis(misYahoo(symbol, true), row)];
      }));
      return route.fulfill({ json: { results, errors: {} } });
    });
    await page.goto(`./?page=chart&symbol=${encodeURIComponent(symbol)}&tf=1D`);
    const digits = symbol.startsWith('^') ? 2 : 0;
    const formatted = (value: number) => value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
    await expect(page.getByTestId('header-quote').locator('b')).toHaveText(formatted(price));
    await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText('C ' + formatted(price));
    await expect(page.getByTestId('live-time')).toContainText('即時報價');
    await expect(page.getByTestId('chart-data-state')).toHaveText('即時');
    await openStockMenu(page);
    await page.getByTestId('source-info-toggle').click();
    await expect(page.locator('.data-source')).toContainText('證交所即時（非官方 API）');
    if (symbol === '^TWII') await expect(page.locator('.data-source')).toContainText('GitHub 永久封存');
    if (symbol === '^TWOII') await expect(page.locator('.data-source')).toContainText('TPEx 歷史');
    await expect(page.locator('.data-source')).toContainText(new Date(MIS_TODAY * 1000).toLocaleDateString('zh-TW', { timeZone: 'Asia/Taipei' }));
    await page.getByTestId('source-info-toggle').click();
    await closeStockMenu(page);
    price += symbol.startsWith('^') ? 0.1 : 1;
    await page.clock.fastForward(61_000);
    await expect(page.getByTestId('header-quote').locator('b')).toHaveText(formatted(price));
    await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText('C ' + formatted(price));
    expect(requests).toHaveLength(2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (symbol === '^TWII' || symbol === '2330.TW') await page.screenshot({ path: info.outputPath(`mis-${symbol === '^TWII' ? 'index' : 'stock'}.png`) });
  });
}

test('MIS failure keeps the newest price, then labels it delayed until Yahoo catches up', async ({ page }) => {
  await page.clock.install({ time: new Date(MIS_NOW) });
  await mockSite(page);
  let fail = false, caughtUp = false;
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (!params.has('quotes')) return route.fallback();
    const row = parseMisRow(misRows()[0], '^TWII', MIS_NOW)!;
    const raw = misYahoo('^TWII', true);
    if (caughtUp) {
      const result = raw.chart.result[0]!, q = result.indicators.quote[0]!;
      Object.assign(result.meta, { regularMarketPrice: 42311.11, regularMarketTime: MIS_NOW / 1000 + 60 });
      Object.assign(q, { open: [...q.open.slice(0, -1), 42400], high: [...q.high.slice(0, -1), 42500],
        low: [...q.low.slice(0, -1), 42000], close: [...q.close.slice(0, -1), 42311.11], volume: [...q.volume.slice(0, -1), 0] });
    }
    return route.fulfill({ json: { results: { '^TWII': fail ? raw : overlayMis(raw, row) }, errors: {} } });
  });
  await page.goto('./?page=chart&symbol=%5ETWII&tf=1D');
  await expect(page.getByTestId('live-time')).toContainText('即時報價');
  const price = page.getByTestId('header-quote');
  await expect(price).toContainText('42,306.23');
  fail = true;
  const missed = page.waitForResponse(response => response.url().includes('quotes='));
  await page.clock.fastForward(61_000);
  await missed;
  // The delayed source is on the previous session here: the page must not step back to it.
  await expect(page.getByTestId('live-time')).toContainText('即時報價');
  await expect(price).toContainText('42,306.23');
  for (let minute = 0; minute < 3; minute++) {
    const next = page.waitForResponse(response => response.url().includes('quotes='));
    await page.clock.fastForward(61_000);
    await next;
  }
  await expect(page.getByTestId('live-time')).toContainText('延遲報價');
  await expect(price).toContainText('42,306.23');
  caughtUp = true;
  await page.clock.fastForward(61_000);
  await expect(price).toContainText('42,311.11');
  await expect(page.getByTestId('live-time')).toContainText('延遲報價');
  await expect(page.getByTestId('chart-data-state')).toHaveText('延遲');
  await openStockMenu(page);
  await page.getByTestId('source-info-toggle').click();
  await expect(page.locator('.data-source')).not.toContainText('證交所即時');
  await expect(page.locator('.data-source')).toContainText('Yahoo');
  await expect(page.getByTestId('chart')).toBeVisible();
});
