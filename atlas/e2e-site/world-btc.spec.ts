import { test } from '../e2e-support/test';
import { expect, type Page, type TestInfo } from '@playwright/test';
import { createHash } from 'node:crypto';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';
import { researchFixtureBody } from './research-fixtures';
import { buildReport, mockSite } from './mocks';
import { researchDrawingSymbol } from '../src/market-data/researchIdentity';
import { openStockMenu } from '../e2e/site-helpers';
import { BTC_TICKER_URL } from '../src/market-data/binanceTicker';

for (const savedOnly of [false, true]) {
  test(`commodities shows genuine BTC/USDT ${savedOnly ? 'from its dated retained source when the old index lacks BTC' : 'from the published world index'}`, async ({ page }, info) => {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await mockSite(page);
    await page.route('**/my-stock-screener/report/research/**', route => {
      const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
      let body = researchFixtureBody(path).toString();
      if (savedOnly && path === 'world-assets.json') {
        const index = JSON.parse(body);
        delete index.series.btcusdt;
        body = JSON.stringify(index);
      }
      return route.fulfill({ contentType: 'application/json', body });
    });
    await page.goto('./?page=world&view=commodities');
    await page.getByRole('button', { name: /連續看全部圖表/ }).click();
    const card = page.locator('.world-candle-card').filter({ has: page.getByRole('heading', { name: 'BTC/USDT', exact: true }) });
    await expect(card).toContainText('USDT/BTC');
    await expect(card).toContainText('成交量 BTC');
    await expect(card).toContainText('最近日 K 收盤 2026/10/25 08:00');
    if (savedOnly) await expect(card).toContainText('保存資料');
    await expect(async () => { await card.scrollIntoViewIfNeeded(); }).toPass({ timeout: 10000 });
    await expect(card.locator('.candle-ohlc')).toContainText('O ');
    const chart = card.locator('[data-chart-identity="world:CRYPTO-BTCUSDT"]');
    await expect(chart).toHaveAttribute('data-session-calendar', 'continuous-utc');
    await expect(chart.locator('canvas').first()).toBeVisible();
    await chart.getByRole('button', { name: '週K', exact: true }).click();
    await expect(chart.locator('.candle-ohlc')).toContainText('O ');
    await card.screenshot({ path: info.outputPath(`btc-usdt-${savedOnly ? 'retained' : 'published'}.png`) });
    expect(errors).toEqual([]);
  });
}

test('BTC list and gallery disclose an unpublished completed UTC session, not an intraday quote', async ({ page }) => {
  // Frozen BTC snapshot ends Sat Oct 24. At Mon 00:01 UTC Sunday's bar is closed.
  await page.clock.setFixedTime(new Date('2026-10-26T00:01:00Z'));
  await mockSite(page);
  await page.route('**/my-stock-screener/report/research/**', route => route.fulfill({
    contentType: 'application/json',
    body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!).toString(),
  }));
  await page.goto('./?page=world&view=commodities');
  const row = page.getByRole('button', { name: /BTC\/USDT.*USDT\/BTC/ });
  await expect(row).toContainText('已落後 1 根 UTC 日 K，非即時報價');
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  const card = page.locator('.world-candle-card').filter({ has: page.getByRole('heading', { name: 'BTC/USDT', exact: true }) });
  await expect(card).toContainText('最近日 K 收盤 2026/10/25 08:00');
  await expect(card).toContainText('已落後 1 根 UTC 日 K，非即時報價');
});

for (const mode of ['unavailable', 'invalid-candles', 'wrong-pair']) {
  test(`explicit published BTC ${mode} stays authoritative and never acquires the retained fallback`, async ({ page }) => {
    await mockSite(page);
    await page.route('**/my-stock-screener/report/research/**', route => {
      const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
      const body = JSON.parse(researchFixtureBody(path).toString());
      if (mode === 'unavailable' && path === 'world-assets.json') {
        delete body.series.btcusdt.candlePath;
        body.series.btcusdt.status = 'unavailable';
        body.series.btcusdt.missingReason = 'Binance source temporarily unavailable';
      }
      if (mode === 'invalid-candles' && path === 'candles/btcusdt.json') body.bars.at(-1)[4] = 9999999;
      if (mode === 'wrong-pair' && path === 'world-assets.json') body.series.btcusdt.quoteCurrency = 'USD';
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
    });
    await page.goto('./?page=world&view=commodities');
    await page.getByRole('button', { name: /連續看全部圖表/ }).click();
    const card = page.locator('.world-candle-card').filter({ has: page.getByRole('heading', { name: 'BTC/USDT', exact: true }) });
    await card.scrollIntoViewIfNeeded();
    if (mode === 'unavailable') await expect(card).toContainText('尚未取得真正的開高低收資料');
    else if (mode === 'wrong-pair') await expect(card).toContainText('來源商品或報價幣別不符');
    else await expect(card).toContainText('Invalid OHLC bounds');
    await expect(card).not.toContainText('保存資料');
    if (mode === 'wrong-pair') await expect(card.locator('.candle-ohlc')).toHaveCount(0);
    else await expect(card.locator('.candle-ohlc')).not.toContainText('O ');
  });
}

test('retained currency on its full chart is not presented as a fresh quote', async ({ page }) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/research/**', route => {
    const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
    const body = JSON.parse(researchFixtureBody(path).toString());
    if (path === 'world-assets.json') {
      Object.assign(body.series.usdjpy, { status: 'stale', fetchedAt: null });
    }
    return route.fulfill({ json: body });
  });
  await page.goto('./?page=world&view=fx');
  const yen = page.getByRole('button', { name: /1 美元兌日圓.*沿用有效報價/ });
  await expect(yen).toBeVisible();
  await yen.click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  const stamp = page.getByTestId('world-quote-stamp');
  await expect(stamp).toBeVisible();
  await expect(stamp).toHaveText('資料日 2026-10-22 · 沿用有效報價');
  await expect(page.getByTestId('header-quote')).toContainText('JPY／USD');
  await openStockMenu(page);
  await page.getByTestId('source-info-toggle').click();
  const detail = page.getByRole('region', { name: '行情資料說明', exact: true }).locator('.data-source');
  await expect(detail).toContainText('沿用有效報價');
  await expect(detail).toContainText('舊資料');
  await expect(detail).not.toContainText('· 最新 ·');
  await expect(detail).toContainText('取得 —');
  await expect(detail).toContainText(/最後 K 棒 \d{4}-\d{2}-\d{2}$/);
});

test('EUR/USD exposes its retained Dec 9 quote beside the price without inventing a trade time', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-11T09:10:00Z'));
  await mockSite(page);
  const requests: string[] = [];
  await page.route('**/my-stock-screener/report/research/**', route => {
    const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
    requests.push(path);
    if (path === 'candles/eurusd.json') return route.fulfill({ json: { version: 1, symbol: 'FX-EURUSD', interval: '1D', bars: [
      ['2026-12-08', 1.0871, 1.09, 1.08, 1.0871, null],
      ['2026-12-09', 1.0871, 1.09, 1.08, 1.0866, null],
    ] } });
    const body = JSON.parse(researchFixtureBody(path).toString());
    if (path === 'world-assets.json') Object.assign(body.series.eurusd,
      { status: 'stale', asOf: '2026-12-09', latest: 1.0866, fetchedAt: '2026-12-11T08:00:00Z' });
    return route.fulfill({ json: body });
  });
  // Direct link isolates full-chart requests; the FX overview intentionally loads all five mini charts.
  await page.goto('./?page=chart&symbol=' + encodeURIComponent(researchDrawingSymbol('world:FX-EURUSD')) + '&tf=1D');
  const price = page.getByTestId('header-quote'), stamp = page.getByTestId('world-quote-stamp');
  await expect(price).toContainText('1.0866');
  await expect(price).toContainText('-0.05%');
  await expect(price).toContainText('USD／EUR');
  await expect(stamp).toHaveText('資料日 2026-12-09 · 沿用有效報價');
  await expect(stamp).toBeInViewport();
  expect(await stamp.evaluate(el => el.getBoundingClientRect().right <= innerWidth)).toBe(true);
  expect([...new Set(requests)].sort()).toEqual(['candles/eurusd.json', 'world-assets.json']);
});

test('world lists keep verified prices through tab changes and round each currency pair', async ({ page }) => {
  await mockSite(page);
  let silverReads = 0;
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/my-stock-screener/report/research/**', async route => {
    const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
    if (path === 'candles/silver.json' && ++silverReads > 1) await pending;
    return route.fulfill({ contentType: 'application/json', body: researchFixtureBody(path).toString() });
  });
  await page.goto('./?page=world&view=commodities');
  const silver = page.locator('.asset-list-row').filter({ hasText: 'SILVER' });
  await expect(silver).toContainText('54.764');
  await expect(silver).toContainText('USD/金衡盎司');
  const original = await silver.textContent();
  await page.getByRole('button', { name: '匯率', exact: true }).click();
  for (const [pair, value] of [['1 美元兌韓元', '1,325.59'], ['1 美元兌日圓', '158.13'], ['1 歐元兌美元', '1.1235']]) {
    await expect(page.locator('.asset-list-row').filter({ hasText: pair })).toContainText(value);
  }
  try {
    await page.getByRole('button', { name: '原物料', exact: true }).click();
    await expect.poll(() => silverReads).toBeGreaterThan(1);
    await expect(silver).toHaveText(original!);
  } finally { release(); }
});


test('shows the Binance rolling 24-hour snapshot only while valid and keeps the dated daily fallback on failure', async ({ page }) => {
  const now = new Date('2026-10-26T00:01:00Z');
  await page.clock.setFixedTime(now);
  await mockSite(page);
  await page.route('**/my-stock-screener/report/research/**', route => route.fulfill({
    contentType: 'application/json',
    body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!).toString(),
  }));
  let mode: 'fresh' | 'stale' | 'network' = 'fresh';
  await page.route(BTC_TICKER_URL, route => {
    if (mode === 'network') return route.abort();
    const closeTime = now.getTime() - (mode === 'stale' ? 6 * 60_000 : 1_000);
    return route.fulfill({ headers: { 'access-control-allow-origin': '*' },
      json: { symbol: 'BTCUSDT', lastPrice: '123456.78', priceChangePercent: '-2.25',
        openTime: closeTime - 86_400_000, closeTime } });
  });
  await page.goto('./?page=world&view=commodities');
  const region = page.getByRole('region', { name: '加密現貨', exact: true });
  const ticker = region.getByRole('status');
  const daily = region.getByRole('button', { name: /BTC\/USDT.*USDT\/BTC/ });
  await expect(ticker).toContainText('123,456.78 USDT');
  await expect(ticker).toContainText('近 24 小時 -2.25%');
  await expect(ticker).toContainText('截至 2026/10/26 08:00（台北）');
  await expect(daily).toContainText('最近完成日 K 2026/10/25 08:00（台北）');
  await expect(daily).not.toContainText('123,456.78');
  for (const next of ['stale', 'network'] as const) {
    mode = next;
    const request = page.waitForRequest(BTC_TICKER_URL);
    await page.getByRole('button', { name: '重新讀取快照' }).click();
    await request;
    await expect(ticker).toContainText('24 小時快照目前無法確認');
    await expect(ticker).not.toContainText('123,456.78');
    await expect(daily).toContainText('最近完成日 K 2026/10/25 08:00（台北）');
  }
});

const phase = 'after';
async function capture(page: Page, info: TestInfo, screen: string) {
  if (info.project.name !== 'mobile-chromium') return;
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  const name = `g5-${screen}-${phase}-390.png`;
  const png = await page.screenshot({ path: info.outputPath(name), scale: 'css', animations: 'disabled' });
  await info.attach(name, { body: png, contentType: 'image/png' });
  const encoded = png.toString('base64');
  const chunks = encoded.match(/.{1,2400}/g)!;
  console.log(`B45G5-META ${name} ${chunks.length} ${createHash('sha256').update(png).digest('hex')}`);
  chunks.forEach((part, i) => console.log(`B45G5-PNG ${name} ${i} ${part}`));
}

async function fixture(page: Page) {
  const report = buildReport(1);
  report.reportDate = '2026-12-30';
  const indices = report.worldIndices as { symbol: string; asOf: string }[];
  for (const item of indices) item.asOf = '2026-12-30';
  await mockSite(page, { report });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-12-30T12:30:00Z'));
  const rawRoot = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
  const dates = ['2026-09-30', '2026-10-01', '2026-11-30', '2026-12-22', '2026-12-28', '2026-12-29'];
  await page.route(rawRoot + '**', async route => {
    const path = route.request().url().slice(rawRoot.length);
    const found = /^index\/(tw|us|global)\/([^/]+)\.json$/.exec(path) ?? /^(tw|us|global)\/([^/]+)\/2026\.csv$/.exec(path);
    if (!found) return route.fallback();
    const symbol = decodeURIComponent(decodeURIComponent(found[2]!));
    const pos = indices.findIndex(item => item.symbol === symbol);
    if (pos < 0) return route.fallback();
    const csv = 'Date,Open,High,Low,Close,Volume\n' + dates.map((day, i) => {
      const close = 100 + i * (pos % 4 - 1) + i * i / 5;
      return `${day},${close},${close + 1},${close - 1},${close},1000\n`;
    }).join('');
    return path.endsWith('.json')
      ? route.fulfill({ json: archiveIndexFixture(symbol, { 2026: csv }, found[1] === 'global' ? 'global' : undefined) })
      : route.fulfill({ contentType: 'text/csv', body: csv });
  });
  await page.route('**/report/research/**', route => route.fulfill({ contentType: 'application/json',
    body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!).toString() }));
  const history = { dates: ['2026-12-25'], series: { JGB10: [2.586], BOJ_TARGET: [.75] } };
  await page.route('**/report/jp-rates.json', route => route.fulfill({ json: {
    version: 1, generatedAt: '2026-12-30T09:34:00Z', asOf: '2026-12-25',
    tenYear: { value: 2.586, date: '2026-12-25', source: 'MOF' },
    policy: { value: .75, date: '2026-10-01', source: 'BOJ' },
    daily: history, weekly: history, missing: [],
  } }));
}

test('world comparison starts with the published indices and shows their return dates', async ({ page }, info) => {
  await fixture(page);
  await page.goto('./?page=world&view=indices');
  const legend = page.getByRole('list', { name: '圖例（點選顯示或隱藏）' });
  const taiwan = legend.getByRole('button', { name: '台灣加權指數', exact: true });
  await expect(taiwan).toHaveAttribute('data-status', 'ready');
  await expect(page.getByRole('table').locator('tbody')).toHaveAttribute('aria-busy', 'false');
  await expect(legend.locator('button[aria-pressed="true"]')).toHaveCount(6);
  await legend.evaluate(node => node.scrollIntoView({ block: 'start', behavior: 'instant' }));
  await capture(page, info, 'indices');
  const pressed = legend.locator('button[aria-pressed="true"] .legend-name');
  expect((await pressed.allTextContents()).sort()).toEqual([
    '台灣加權指數', '美國標普500', '美國那斯達克', '美國費城半導體', '日經225', '韓國綜合',
  ].sort());
  const sp = legend.getByRole('button', { name: '美國標普500', exact: true });
  const otc = legend.getByRole('button', { name: '台灣櫃買指數(OTC)', exact: true });
  await sp.click();
  await otc.click();
  await page.reload();
  await expect(sp).toHaveAttribute('aria-pressed', 'false');
  await expect(otc).toHaveAttribute('aria-pressed', 'true');
  await expect(legend.locator('.world-legend-range').first()).toHaveText(/起點 \d{4}\/\d{2}\/\d{2} · 至 2026\/12\/29/);
  await expect(page.locator('.world-table-card tbody')).not.toContainText(/\d{4}-\d{2}-\d{2}/);
});

test('Japan observation and daily report are independently dated', async ({ page }, info) => {
  await fixture(page);
  let jpRequests = 0;
  page.on('request', request => { if (new URL(request.url()).pathname.endsWith('/jp-rates.json')) jpRequests++; });
  await page.goto('./?page=world&view=jp-bonds');
  await expect(page.getByText(/日本 10 年期殖利率觀測日/)).toContainText('2026/12/25');
  await expect(page.locator('.world-page .page-head')).toContainText('2026/12/30');
  await expect(page.locator('.world-page .page-head')).toContainText('日債資料日 2026/12/25 · 每日報告日 2026/12/30');
  await expect(page.getByText(/快照產生於/)).toContainText('台北時間');
  expect(jpRequests).toBe(1);
  await capture(page, info, 'jp-bonds');
  await page.getByRole('button', { name: '匯率', exact: true }).click();
  await expect(page.locator('.world-page .page-head')).not.toContainText('日債資料日');
  await expect(page.locator('.world-page .page-head')).toContainText('每日報告日 2026/12/30');
});

test('world commodities count matches the assets available in continuous viewing', async ({ page }, info) => {
  await fixture(page);
  await page.goto('./?page=world&view=commodities');
  const list = page.getByRole('region', { name: '原物料清單' });
  await expect(list.getByRole('button')).toHaveCount(6);
  await expect(list.getByRole('button').first()).toContainText('資料日');
  await expect(page.locator('.world-crypto .world-asset-row')).toContainText('BTC/USDT');
  await expect(page.getByRole('button', { name: '連續看全部圖表（7）' })).toBeVisible();
  await expect(list.getByRole('button').first()).toContainText(/資料日 \d{4}\/\d{2}\/\d{2}/);
  await capture(page, info, 'commodities');
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  await expect(page.locator('.world-candle-card')).toHaveCount(7);
  const source = page.locator('.world-candle-card .research-provenance').first();
  await source.locator('summary').click();
  await expect(source).not.toContainText(/\d{4}-\d{2}-\d{2}/);
});

test('an empty saved selection stays empty; missing report symbols never become legend rows', async ({ page }) => {
  await fixture(page);
  await page.addInitScript(() => {
    const key = 'atlas.world.indices.visible.v1';
    if (localStorage.getItem(key) === null) localStorage.setItem(key, JSON.stringify(['^NOT_IN_REPORT']));
  });
  await page.goto('./?page=world&view=indices');
  const legend = page.getByRole('list', { name: '圖例（點選顯示或隱藏）' });
  await expect(legend.getByRole('button', { name: '台灣加權指數' })).toBeEnabled();
  await expect(legend.locator('button[aria-pressed="true"]')).toHaveCount(0);
  await expect(legend).not.toContainText('NOT_IN_REPORT');
  await legend.getByRole('button', { name: '台灣加權指數' }).click();
  await expect(legend.locator('button[aria-pressed="true"]')).toHaveCount(1);
  await page.evaluate(() => localStorage.setItem('atlas.world.indices.visible.v1', '[]'));
  await page.reload();
  await expect(legend.getByRole('button', { name: '台灣加權指數' })).toHaveAttribute('aria-pressed', 'false');
  await expect(legend.locator('button[aria-pressed="true"]')).toHaveCount(0);
});

test('malformed or unavailable storage does not prevent index comparisons', async ({ page }) => {
  await fixture(page);
  await page.addInitScript(() => {
    localStorage.setItem('atlas.world.indices.visible.v1', '{');
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key === 'atlas.world.indices.visible.v1') throw new DOMException('blocked', 'QuotaExceededError');
      return original.call(this, key, value);
    };
  });
  await page.goto('./?page=world&view=indices');
  const sp = page.getByRole('button', { name: '美國標普500', exact: true });
  await expect(sp).toHaveAttribute('aria-pressed', 'true');
  await expect(sp).toHaveAttribute('data-status', 'ready');
  await sp.click();
  await expect(sp).toHaveAttribute('aria-pressed', 'false');
});
