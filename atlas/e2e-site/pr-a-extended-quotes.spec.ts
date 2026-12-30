import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect, type Page, type Locator } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { readFileSync } from 'node:fs';
import { openStockMenu } from '../e2e/site-helpers';
const INITIAL_IPOS = JSON.parse(readFileSync(new URL('../../config/ipo-watch.json', import.meta.url), 'utf8'));
const calendar = JSON.parse(readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8'));
const now = '2026-11-04T22:30:00Z';
const snapshot = { version: 1, symbol: 'AAPL', checkedAt: now, source: 'Nasdaq 公開快照（非即時）', pre: { status: 'ok', price: 99, asOf: '2026-11-04T14:00:00Z' }, post: { status: 'ok', price: 102, asOf: '2026-11-04T21:45:00Z' } };
async function setup(page: Page, inline: boolean) {
  await page.clock.install({ time: new Date(now) });
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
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
    const across = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
    const down = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
    // Touching boxes can differ by one browser layout unit (1/64 px) of rounding; anything more is a real overlap.
    expect(Math.min(across, down)).toBeLessThanOrEqual(1 / 64 + 1e-3);
  }
}
// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

for (const inline of [false, true]) test(`A3 direct extended price, in-flow details and a row tall enough for all quote lines (newer batch=${inline})`, async ({ page }, info) => {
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
  const extendedLine = row.getByTestId('board-extended-quote');
  const close = row.locator('.wb-quote > b');
  await expect(extendedLine).toContainText(inline ? '盤後 105.00 +5.00%' : '盤後 102.00 +2.00%');
  await expect(extendedLine.locator('time')).toHaveText(inline ? '11/05 06:00 台北' : '11/05 05:45 台北');
  await expect(close).toHaveText('100.00');
  await settleLayout(page);
  const phone = await page.locator('.site-tabbar').isVisible();
  const minHeight = phone ? 88 : 56;
  await expect(row).toHaveCSS('box-sizing', 'border-box');
  const layout = await row.evaluate(element => {
    const row = element as HTMLElement;
    const box = row.getBoundingClientRect();
    const quote = row.querySelector('.wb-quote')!;
    const priceBox = quote.getBoundingClientRect();
    const within = (child: DOMRect, parent: DOMRect) =>
      child.top >= parent.top && child.bottom <= parent.bottom &&
      child.left >= parent.left && child.right <= parent.right;
    const css = getComputedStyle(row);
    const verticalInset = parseFloat(css.paddingTop) + parseFloat(css.paddingBottom) +
      parseFloat(css.borderTopWidth) + parseFloat(css.borderBottomWidth);
    return {
      height: row.offsetHeight,
      naturalHeight: priceBox.height + verticalInset,
      marginTop: priceBox.top - box.top,
      marginBottom: box.bottom - priceBox.bottom,
      inside: within(priceBox, box) && row.scrollHeight === row.clientHeight &&
        Array.from(quote.querySelectorAll('b, .wb-quote-detail, .wb-extended, .wb-extended-value, time'))
          .every(part => {
            const partBox = part.getBoundingClientRect();
            return partBox.width > 0 && partBox.height > 0 && within(partBox, priceBox);
          }),
    };
  });
  // Preserve the compact height when it fits, and never conceal an overflow
  // behind a larger fixed guess. offsetHeight avoids DOMRect subpixel noise.
  expect(layout.height).toBe(Math.max(minHeight, Math.round(layout.naturalHeight)));
  expect(layout.marginTop).toBeGreaterThanOrEqual(3);
  expect(layout.marginBottom).toBeGreaterThanOrEqual(3);
  expect(layout.inside).toBe(true);
  await separate([row.locator('.wb-name'), row.locator('.wb-spark'), row.locator('.wb-quote')]);
  await separate([close, row.locator('.wb-quote-detail'), extendedLine]);
  const quote = (await row.locator('.wb-quote').boundingBox())!, extended = (await extendedLine.boundingBox())!;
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
test('closed intraday chart distinguishes the header trade from its last candle', async ({ page }) => {
  await setup(page, false);
  await page.goto('./?page=chart&symbol=AAPL&tf=5m');
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('100.00');
  const regularClose = page.getByTestId('live-time');
  await expect(regularClose).toBeVisible();
  if (await page.locator('.ws-header-compact').isVisible()) {
    await expect(regularClose).toHaveText('收盤 11/05 05:00 台北');
    await expect(regularClose).toHaveAttribute('title', '已收盤 · 最後成交 11/05 05:00 台北');
  } else await expect(regularClose).toHaveText('已收盤 · 最後成交 11/05 05:00 台北');
  await openStockMenu(page);
  await page.getByTestId('source-info-toggle').click();
  const source = page.getByRole('region', { name: '行情資料說明', exact: true }).locator('.data-source');
  await expect(source).toContainText('已收盤');
  await expect(source).toContainText('最後 K 棒');
  await expect(source).not.toContainText('最後成交');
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

for (const closeSource of ['missing', 'direct', 'history'] as const) test(`NVDA after-hours chart and watchlist use only the matched NY close (${closeSource})`, async ({ page }) => {
  const checkedAt = '2026-12-05T01:00:00Z';
  const trade = '2026-12-05T00:59:59Z';
  await page.clock.install({ time: new Date(checkedAt) });
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
  const quoteReply = (currentClose: boolean) => {
    const raw = yahooChart('NVDA', '1d');
    const result = raw.chart.result[0]!;
    const dates = currentClose ? ['2026-12-03', '2026-12-04'] : ['2026-12-02', '2026-12-03'];
    const price = currentClose ? 138.81 : 150.57;
    result.timestamp = dates.map(date => Date.parse(date + 'T14:30:00Z') / 1000);
    Object.assign(result.meta, { regularMarketPrice: price, regularMarketTime: Date.parse(dates[1] + 'T21:00:00Z') / 1000 });
    result.indicators.quote = [{ open: [150, price], high: [151, price + 2], low: [149, price - 2],
      close: [150, price], volume: [100, 200] }];
    return raw;
  };
  await page.route('https://edge.test/functions/v1/market-chart**', route => route.fulfill({
    json: new URL(route.request().url()).searchParams.has('quotes')
      ? { results: { NVDA: quoteReply(closeSource === 'direct') }, errors: {} }
      : quoteReply(closeSource !== 'missing'),
  }));
  await page.route('**/report/extended-quotes/NVDA.json', route => route.fulfill({
    json: { version: 1, symbol: 'NVDA', checkedAt, source: 'Nasdaq', pre: { status: 'unavailable' },
      post: { status: 'ok', price: 133.6251, asOf: trade } },
  }));
  await page.route('**/report/trending-stocks.json', route => route.fulfill({
    json: { version: 1, source: 'line', fetchedAt: checkedAt, sentAt: checkedAt, symbols: ['NVDA'] },
  }));
  const quoteArrived = page.waitForResponse(response => new URL(response.url()).searchParams.get('quotes') === 'NVDA');
  await page.goto('./?page=chart&symbol=NVDA');
  await quoteArrived;
  const header = page.getByTestId('extended-quotes-toggle');
  const regularClose = closeSource === 'missing' ? '150.57' : '138.81';
  const regularDay = closeSource === 'missing' ? '2026-12-03' : '2026-12-04';
  await expect(page.getByTestId('header-quote')).toHaveAttribute('title', `紐約交易日 ${regularDay} 收盤`);
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText(regularClose);
  await expect(page.getByTestId('ohlc-header')).toContainText(`C ${regularClose}`);
  const percent = closeSource === 'missing' ? '' : ' -3.74%';
  const time = closeSource === 'missing' ? '12/04 19:59' : '19:59';
  const closeNote = closeSource === 'missing' ? ' · 12/04 收盤尚未載入' : '';
  await expect(header).toHaveText(`盤後 133.63${percent}（${time} 紐約）${closeNote}`);
  await header.click();
  const details = page.getByRole('region', { name: '盤前盤後報價', exact: true });
  await expect(details).toContainText('133.63 USD');

  await page.goto('./?page=watchlist');
  const row = page.locator('.wb-row');
  await expect(row.locator('.wb-quote b')).toHaveText(closeSource === 'missing' ? '150.57' : '138.81');
  const extended = row.getByTestId('board-extended-quote');
  await expect(extended.locator(".wb-extended-value")).toHaveText(`盤後 133.63${percent}`);
  await expect(extended.locator("time")).toHaveText("12/05 08:59 台北");
  await expect(extended).toHaveAttribute('title', /19:59紐約/);
});

test('the open chart polls the live 1-minute prepost bars and shows the last traded post-market price as Yahoo delayed data', async ({ page }) => {
  await setup(page, false);
  await page.route('**/report/extended-quotes/AAPL.json', route => route.fulfill({ json: snapshot }));
  const minute: URL[] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('interval') !== '1m') return route.fallback();
    minute.push(url);
    const value = yahooChart('AAPL', '1d'), row = value.chart.result[0]!;
    // 17:20 traded; the 17:21 zero-volume bar repeats nothing and is skipped.
    row.timestamp = ['2026-11-04T22:20:00Z', '2026-11-04T22:21:00Z'].map(t => Date.parse(t) / 1000);
    row.indicators.quote = [{ open: [106, 150], high: [106, 150], low: [106, 150], close: [106, 150], volume: [300, 0] }];
    return route.fulfill({ json: value });
  });
  await page.goto('./?page=chart&symbol=AAPL');
  const line = page.getByTestId('extended-quotes-toggle');
  await expect(line).toHaveText('盤後 106.00 +6.00%（17:20 紐約）');
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('100.00');
  expect(Object.fromEntries(minute[0]!.searchParams)).toMatchObject({ symbol: 'AAPL', interval: '1m', range: '1d', prepost: '1' });
  await line.click();
  await expect(page.getByRole('region', { name: '盤前盤後報價', exact: true })).toContainText('Yahoo 延遲行情');
});

// Confirm a post-market *axis badge*, not text that happens to equal a regular tick.
test('the shared after-hours header trade paints only its numeric price on the right scale', async ({ page }) => {
  await setup(page, false);
  let reads = 0;
  await page.route('**/report/extended-quotes/AAPL.json', route => {
    reads++;
    return route.fulfill({ json: { ...snapshot, post: { ...snapshot.post, price: 100.53 } } });
  });
  await page.addInitScript(() => {
    const labels = new Set<string>();
    Object.defineProperty(window, 'paintedRightPrices', { value: () => [...labels] });
    const draw = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function (text, ...args: [number, number, number?]) {
      const chart = this.canvas.closest('.chart-host')?.getBoundingClientRect();
      if (chart) {
        const canvas = this.canvas.getBoundingClientRect();
        if (canvas.width < chart.width / 2 && Math.abs(canvas.right - chart.right) < 2) labels.add(text.trim());
      }
      return draw.call(this, text, ...args);
    };
  });
  await page.goto('./?page=chart&symbol=AAPL');
  await expect(page.getByTestId('extended-quotes-toggle')).toContainText('盤後 100.53');
  await expect.poll(() => page.evaluate(() =>
    (window as Window & { paintedRightPrices?: () => string[] }).paintedRightPrices?.())).toContain('100.53');
  expect(reads).toBe(1);
});

test('a retained 08:29 premarket trade moves to details at the 09:30 open without a new regular print', async ({page}) => {
  await mockSite(page);
  await page.clock.install({time:new Date('2026-12-11T14:29:30Z')});
  await page.route('**/report/market-calendar.json', route => route.fulfill({json:calendar}));
  const raw = yahooChart('NVDA','1d');
  const result = raw.chart.result[0]!;
  result.timestamp = ['2026-12-09','2026-12-10'].map(day => Date.parse(day+'T14:30Z') / 1000);
  result.indicators.quote = [{open:[100,100],high:[101,101],low:[99,99],close:[100,100],volume:[100,100]}];
  Object.assign(result.meta,{regularMarketTime:Date.parse('2026-12-10T21:00Z')/1000,regularMarketPrice:100});
  await page.route('https://edge.test/functions/v1/market-chart**', route => route.fulfill({
    json:new URL(route.request().url()).searchParams.has('quotes') ? {results:{NVDA:raw},errors:{}} : raw,
  }));
  await page.route('**/report/extended-quotes/NVDA.json', route => route.fulfill({json:{...snapshot,symbol:'NVDA',
    checkedAt:'2026-12-11T13:30:00Z',pre:{status:'ok',price:103.25,asOf:'2026-12-11T13:29:00Z'},post:{status:'unavailable'}}}));
  await page.goto('./?page=chart&symbol=NVDA');
  const header = page.getByTestId('extended-quotes-toggle');
  await expect(header).toContainText('盤前 103.25');
  const regular = page.getByTestId('header-quote').locator('b');
  await expect(regular).toHaveText('100.00');
  await page.clock.fastForward(31_000);
  await expect(header).toHaveText('查看歷史延長時段報價');
  await page.clock.fastForward(220*60_000);
  await expect(header).not.toContainText('103.25');
  await header.click();
  await expect(page.getByRole('region',{name:'盤前盤後報價'})).toContainText('103.25 USD');
  await expect(regular).toHaveText('100.00');
});
