import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { mockMarketLogin } from './account-fixture';
import { mockSite } from './mocks';

const DAY = '2026-11-27';
const REGULAR = Date.parse(DAY + 'T11:20:00+08:00');
const CLOSE = Date.parse(DAY + 'T13:30:00+08:00') / 1000;
const file = (underlying: string, warrants: ReturnType<typeof warrant>[]) => ({
  version: 1, underlying, asOf: { TWSE: '2026-11-26', TPEx: '2026-11-26' }, warrants,
});
const warrant = (code: string, type = 'call', expiryDate = '2027-01-08', market = 'TWSE') => ({
  code, symbol: code + (market === 'TPEx' ? '.TWO' : '.TW'), name: '測試權證 ' + code, type,
  strikePrice: 1285.7, exerciseRatio: 0.01, expiryDate, lastTradingDate: expiryDate, issuer: '測試券商', market,
});
const book = (bid: number | null, ask: number | null, quoteTime: number | null, status = 'available') => ({
  status, bid, ask, bidSize: bid == null ? null : 10, askSize: ask == null ? null : 10, quoteTime,
});
const reply = (asOf: number, session: 'regular' | 'closed', results: Record<string, ReturnType<typeof book>>) => ({
  asOf, source: 'twse-mis', session, results,
});

async function site(page: Page, instant: number) {
  await page.clock.install({ time: instant });
  await mockMarketLogin(page);
  await mockSite(page);
  await page.setViewportSize({ width: 390, height: 844 });
}

const list = (page: Page) => page.getByLabel('權證清單').getByRole('article');
const row = (page: Page, symbol: string) => list(page).and(page.getByRole('article', { name: symbol, exact: true }));
const section = (page: Page, name: string) => page.getByRole('navigation', { name: '市場分頁' }).getByRole('link', { name, exact: true });

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>(complete => { resolve = complete; });
  return { promise, resolve };
}

test('the MIS session and each failed book show distinct, safe reasons with an older-proxy fallback', async ({ page }) => {
  await site(page, REGULAR);
  const reasons = ['timeout', 'queue_timeout', 'http_error', 'parse_error', 'network_error', 'unknown', undefined];
  const rows = reasons.map((_, i) => warrant(String(66186 + i).padStart(6, '0')));
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', rows) }));
  await page.route('**/functions/v1/market-chart**', route => {
    if (!new URL(route.request().url()).searchParams.has('warrantQuotes')) return route.fallback();
    return route.fulfill({ json: reply(REGULAR / 1000, 'regular', Object.fromEntries(rows.map(({ symbol }, i) => [
      symbol, { ...book(null, null, null, 'source_unavailable'), reason: reasons[i] },
    ]))) });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText(/證交所 MIS · 交易時段即時掛價/)).toBeVisible();
  await expect(page.getByText(/0 檔有來源結果 · 0 檔可比較/)).toBeVisible();
  await expect(list(page).locator('p.muted')).toHaveText([
    '證交所回應逾時', '報價請求排隊逾時', '證交所回傳錯誤', '無法解析證交所報價', '無法連線至證交所', '來源暫不可用', '來源暫不可用',
  ]);
});

test('the warrant underlying search resolves the official bare Taiwan ETF code', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  for (const underlying of ['2330.TW', '0050.TW']) {
    await page.route(`**/report/warrants/${underlying}.json`, route => route.fulfill({ json: file(underlying, []) }));
  }
  await page.goto('./?page=warrants&symbol=2330.TW');
  const controls = page.getByRole('region', { name: '權證篩選' });
  const search = controls.getByRole('combobox').and(controls.locator('input[type=search]'));
  await search.fill('0050');
  await expect(controls.getByRole('option').filter({ hasText: '元大台灣50' })).toHaveAttribute('aria-selected', 'true');
  await search.press('Enter');
  await expect(page).toHaveURL(/page=warrants&symbol=0050\.TW(?:&|$)/);
  await expect(controls).toContainText('元大台灣50 0050');
});

test('guest lists public warrant terms in symbol order without querying or claiming missing quotes', async ({ page }) => {
  await page.clock.install({ time: REGULAR });
  await mockSite(page);
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({
    json: file('2330.TW', [warrant('066208'), warrant('066186')]),
  }));
  const requests: string[] = [];
  page.on('request', request => {
    if (new URL(request.url()).searchParams.has('warrantQuotes')) requests.push(request.url());
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText('符合 2 檔。目前依權證代號排序。')).toBeVisible();
  await expect(list(page)).toHaveCount(2);
  await expect(list(page).first()).toHaveAttribute('aria-label', '066186.TW');
  await expect(list(page).last()).toHaveAttribute('aria-label', '066208.TW');
  await expect(list(page).getByText('買賣報價需登入')).toHaveCount(2);
  await expect(list(page).getByText('尚未取得報價')).toHaveCount(0);
  await expect(list(page).getByText('最佳買價')).toHaveCount(0);
  await expect(list(page).getByText('最佳賣價')).toHaveCount(0);
  await expect(list(page).getByText('買量／賣量')).toHaveCount(0);
  await expect(list(page).locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-08', { exact: true })).toHaveCount(2);
  await expect(list(page).getByText('履約價')).toHaveCount(2);
  expect(requests).toEqual([]);
});

test('ranks every matching warrant across sequential quote batches before paging', async ({ page }, info) => {
  await site(page, CLOSE * 1_000 + 30 * 60_000);
  const rows = Array.from({ length: 24 }, (_, i) => warrant(
    String(66186 + i).padStart(6, '0'), i === 20 ? 'put' : 'call', i === 20 ? '2027-02-12' : '2027-01-08',
  ));
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({
    json: file('2330.TW', [...rows, warrant('066300', 'call', '2026-11-26')]),
  }));
  const requests: string[][] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
    if (query === null) return route.fallback();
    const symbols = query.split(',');
    requests.push(symbols);
    return route.fulfill({ json: reply(CLOSE + 1800, 'closed', Object.fromEntries(symbols.map(symbol => [
      symbol, symbol === '066209.TW' ? book(0.68, 0.69, CLOSE)
        : symbol === '066206.TW' ? book(1, null, CLOSE)
        : symbol === '066207.TW' ? book(0, 0.80, CLOSE)
        : symbol === '066208.TW' ? book(null, null, CLOSE - 300, 'stale')
        : book(0.65, 0.70, CLOSE),
    ]))) });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(section(page, '權證')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByText(/已查詢 20／24 檔/)).toBeVisible();
  await expect(page.getByText('分批載入中，排序尚未完成')).toBeVisible();
  expect(requests.map(request => request.length)).toEqual([20]);

  await page.clock.fastForward(4_100);
  await expect(page.getByText('全部結果已查詢，依目前可比較價差率排序')).toBeVisible();
  await expect(list(page).first()).toHaveAttribute('aria-label', '066209.TW');
  await expect(list(page).first()).toContainText('1.46%');
  await expect(list(page).first().getByText('1,285.70', { exact: true })).toBeVisible();
  await expect(list(page).first().locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-08', { exact: true })).toBeVisible();
  await expect(page.getByText(/已查詢 24／24 檔 · 24 檔有來源結果 · 21 檔可比較/)).toBeVisible();
  expect(requests.map(request => request.length)).toEqual([20, 4]);
  expect(requests.flat()).not.toContain('066300.TW');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  if (info.project.name === 'iphone-webkit' && process.env.ATLAS_WARRANT_SCREENSHOT === '1') {
    await list(page).first().scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('warrants-390.png'), scale: 'css' });
  }

  await page.getByRole('button', { name: '下一頁' }).click();
  await expect(list(page)).toHaveCount(4);
  const single = row(page, '066206.TW');
  await expect(single.locator('.warrant-book dd')).toHaveText(['1.00', '—', '—']);
  await expect(row(page, '066207.TW').locator('.warrant-book dd')).toHaveText(['—', '0.80', '—']);
  await expect(row(page, '066208.TW')).toContainText('過期報價');
  await expect(row(page, '066208.TW').locator('.warrant-book dd')).toHaveText(['—', '—', '—']);
  expect(requests).toHaveLength(2);

  await page.getByLabel('認購／認售').selectOption('put');
  await expect(list(page)).toHaveCount(1);
  await expect(list(page).first()).toHaveAttribute('aria-label', '066206.TW');
  await page.getByLabel('到期日自').fill('2027-02-13');
  await expect(page.getByText('沒有符合條件的權證。')).toBeVisible();
  await page.getByLabel('到期日至').fill('2027-01-01');
  await expect(page.getByRole('alert').filter({ hasText: '開始日期不可晚於結束日期。' })).toBeVisible();
  await expect(page.getByText(/^符合 \d+ 檔。/)).toHaveCount(0);
  await expect(page.getByText('沒有符合條件的權證。')).toHaveCount(0);
  const callsWithEmptyFilter = requests.length;
  await page.clock.fastForward(4_100);
  expect(requests).toHaveLength(callsWithEmptyFilter);
});

test('on Saturday only the last official close contributes to the spread and carries its own snapshot label', async ({ page }) => {
  const saturday = Date.parse('2026-11-28T15:00:00+08:00');
  await site(page, saturday);
  const calendar = readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8');
  await page.route('**/report/market-calendar.json', route => route.fulfill({ contentType: 'application/json', body: calendar }));
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({
    json: file('2330.TW', [warrant('066186'), warrant('066187')]),
  }));
  const prior = (time: number) => ({ ...book(null, null, time, 'stale'), closeCandidate: { bid: 0.68, ask: 0.69, bidSize: 10, askSize: 10 } });
  await page.route('https://edge.test/functions/v1/market-chart**', route =>
    new URL(route.request().url()).searchParams.has('warrantQuotes') ? route.fulfill({ json: reply(saturday / 1000, 'closed', {
      '066186.TW': prior(CLOSE), '066187.TW': prior(CLOSE - 86400),
    }) }) : route.fallback());
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText(/1 檔可比較 · 雙邊掛價 1 · 單邊 0/)).toBeVisible();
  await expect(page.getByText(/收盤快照 · 報價時間（台北）.*13:30:00/)).toBeVisible();
  await expect(row(page, '066186.TW')).not.toContainText('收盤快照');
  await expect(row(page, '066186.TW').locator('.warrant-book dd')).toHaveText(['0.68', '0.69', '1.46%']);
  await expect(row(page, '066187.TW')).toContainText('過期報價');
});

test('closed large scan keeps static rows and resumes at open; regular no-book is not closure', async ({ page }) => {
  const beforeOpen = Date.parse(DAY + 'T08:58:30+08:00');
  await site(page, beforeOpen);
  const rows = Array.from({ length: 220 }, (_, i) => warrant(String(66000 + i).padStart(6, '0')));
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', rows) }));
  const requests: string[][] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const symbols = new URL(route.request().url()).searchParams.get('warrantQuotes')?.split(',');
    if (!symbols) return route.fallback();
    const at = Math.floor(await page.evaluate(() => Date.now()) / 1000);
    requests.push(symbols);
    return route.fulfill({ json: reply(at, at < beforeOpen / 1000 + 90 ? 'closed' : 'regular',
      Object.fromEntries(symbols.map(s => [s, book(null, null, null, 'no_book')]))) });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText(/本頁已查詢 20／20 檔 · 20 檔有來源結果 · 0 檔可比較/)).toBeVisible();
  await expect(page.getByText(/非交易時段／收盤快照/)).toBeVisible();
  await page.clock.fastForward(65_000);
  expect(requests).toHaveLength(1);
  await expect(page.getByText(/符合 220 檔。清單依代號分頁/)).toBeVisible();
  await page.getByRole('button', { name: '下一頁' }).click();
  await expect(list(page).first()).toHaveAttribute('aria-label', '066020.TW');
  await expect.poll(() => requests.length).toBe(2);
  await expect(page.getByText(/非交易時段／收盤快照/)).toBeVisible();
  await page.clock.fastForward(61_000);
  await expect(page.getByText(/交易時段即時掛價/)).toBeVisible();
  expect(requests).toEqual([rows.slice(0, 20).map(w => w.symbol), ...Array.from({ length: 2 }, () => rows.slice(20, 40).map(w => w.symbol))]);
});

test('large scopes rank only stable code pages, preserve fresh prices while refreshing and narrow without scanning the universe', async ({ page }) => {
  await site(page, REGULAR);
  const rows = Array.from({ length: 1_365 }, (_, i) => warrant(String(66000 + i).padStart(6, '0'), i < 1_362 ? 'call' : 'put'));
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', [...rows].reverse()) }));
  const requests: string[][] = [];
  const refreshing = deferred();
  await page.route('**/functions/v1/market-chart**', async route => {
    const symbols = new URL(route.request().url()).searchParams.get('warrantQuotes')?.split(',');
    if (!symbols) return route.fallback();
    requests.push(symbols);
    if (requests.length === 2) await refreshing.promise;
    const now = await page.evaluate(() => Math.floor(Date.now() / 1000));
    return route.fulfill({ json: reply(now, 'regular', Object.fromEntries(symbols.map((symbol, i) => [
      symbol, i === 0 ? book(1, 2, now - 61) : i === 1 ? book(null, null, null, 'no_book') : book(1, 1.2 - i * 0.01, requests.length === 1 ? now - 27 : now),
    ]))) });
  });
  const coverage = page.locator('.warrant-coverage');
  const codes = (start: number, end: number) => rows.slice(start, end).map(w => w.symbol);
  const visible = () => list(page).evaluateAll(items => items.map(el => el.getAttribute('aria-label')).sort());
  try {
    await page.goto('./?page=warrants&symbol=2330.TW');
    await expect(page.getByText(/只比較本頁價差，不是全部權證排名/)).toBeVisible();
    await expect(coverage).toContainText('本頁已查詢 20／20 檔 · 20 檔有來源結果 · 18 檔可比較');
    await expect(coverage).toContainText('雙邊掛價 18 · 單邊 0');
    await expect(coverage).toContainText('更新時間（台北）');
    await expect(row(page, rows[0]!.symbol)).toContainText('過期報價');
    await expect(row(page, rows[1]!.symbol)).toContainText('無掛單');
    await expect(list(page).first()).toHaveAttribute('aria-label', rows[19]!.symbol);
    expect(await visible()).toEqual(codes(0, 20));
    await page.clock.fastForward(30_100);
    await expect.poll(() => requests.length).toBe(2);
    await expect(row(page, rows[19]!.symbol)).toContainText('有掛單');
    await page.clock.fastForward(7_000);
    await expect(coverage).toContainText('0 檔可比較');
    await expect(row(page, rows[19]!.symbol)).toContainText('過期報價');
    expect(requests).toEqual([codes(0, 20), codes(0, 20)]);
    refreshing.resolve();
    await expect(coverage).toContainText('18 檔可比較');
    await page.getByRole('button', { name: '下一頁' }).click();
    await expect(coverage).toContainText('本頁已查詢 20／20 檔');
    expect(await visible()).toEqual(codes(20, 40));
    await page.getByLabel('認購／認售').selectOption('put');
    await page.clock.fastForward(4_100);
    await expect(coverage).toContainText('已查詢 3／3 檔');
    expect(await visible()).toEqual(codes(1_362, 1_365));
    // Small groups keep the official file's existing request order.
    expect(requests).toEqual([codes(0, 20), codes(0, 20), codes(20, 40), codes(1_362, 1_365).reverse()]);
  } finally { refreshing.resolve(); }
});

test('shows calendar days until expiry and updates at Taipei midnight', async ({ page }) => {
  const midnight = Date.parse('2027-01-08T00:00:00+08:00');
  // Let the lazy route mount before pausing its timers for the midnight transition.
  await page.clock.install({ time: midnight - 60_000 });
  await mockSite(page);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({
    json: file('2330.TW', [
      warrant('066186', 'call', '2027-01-08'),
      warrant('066187', 'put', '2027-01-10'),
      warrant('066188', 'call', '2027-01-06'),
    ]),
  }));
  await page.goto('./?page=warrants&symbol=2330.TW');

  await expect(row(page, '066186.TW').locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-08', { exact: true })).toBeVisible();
  await expect(row(page, '066187.TW').locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-10', { exact: true })).toBeVisible();
  await expect(row(page, '066188.TW')).toHaveCount(0);
  await page.clock.pauseAt(midnight - 1_000);
  await page.clock.runFor(2_000);
  await expect(row(page, '066186.TW').locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-08', { exact: true })).toBeVisible();
  await expect(row(page, '066187.TW').locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-10', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});

test('invalid expiry dates suspend quote scans; correction, clearing and valid zero remain distinct', async ({ page }) => {
  const viewport = page.viewportSize();
  await site(page, REGULAR);
  if (viewport) await page.setViewportSize(viewport);
  const master = deferred();
  await page.route('**/report/warrants/2330.TW.json', async route => {
    await master.promise;
    await route.fulfill({ json: file('2330.TW', [warrant('066186')]) });
  });
  const requests: string[] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
    if (query === null) return route.fallback();
    requests.push(query);
    const now = await page.evaluate(() => Math.floor(Date.now() / 1000));
    return route.fulfill({ json: reply(now, 'regular', {
      '066186.TW': book(0.5, 0.55, now),
    }) });
  });
  const from = page.getByLabel('到期日自', { exact: true });
  const to = page.getByLabel('到期日至', { exact: true });
  const alert = page.getByRole('alert').filter({ hasText: '開始日期不可晚於結束日期。' });
  const count = page.getByText(/^符合 \d+ 檔。/);
  const empty = page.getByText('沒有符合條件的權證。', { exact: true });
  const clear = page.getByRole('button', { name: '清除到期日', exact: true });
  async function expectInvalid() {
    await expect(alert).toBeVisible();
    await expect(from).toHaveAttribute('aria-invalid', 'true');
    await expect(to).toHaveAttribute('aria-invalid', 'true');
    await expect(clear).toBeEnabled();
    await expect(count).toHaveCount(0);
    await expect(empty).toHaveCount(0);
    await expect(page.getByLabel('權證清單', { exact: true })).toHaveCount(0);
    await expect(page.locator('.warrant-coverage, .warrant-paging')).toHaveCount(0);
    await expect(page.getByRole('button', { name: '重新整理報價' })).toHaveCount(0);
  }
  try {
    await page.goto('./?page=warrants&symbol=2330.TW');
    await expect(page.getByText('載入官方權證清單…')).toBeVisible();
    // Invalid input must block the first quote scan, even when the master arrives.
    await from.fill('2027-01-08');
    await to.fill('2027-01-07');
    await expectInvalid();
    const response = page.waitForResponse('**/report/warrants/2330.TW.json');
    master.resolve();
    await response;
    await page.clock.fastForward(65_000);
    await expectInvalid();
    expect(requests).toEqual([]);

    // Equal endpoints are a legitimate inclusive interval.
    await to.fill('2027-01-08');
    await expect(alert).toHaveCount(0);
    await expect(count).toContainText('符合 1 檔。');
    await expect(list(page)).toHaveCount(1);
    await expect(row(page, '066186.TW').locator('.warrant-book dd')).toHaveText(['0.50', '0.55', '9.52%']);
    expect(requests).toEqual(['066186.TW']);

    // An existing scan must not auto-refresh while the interval is inverted.
    await from.fill('2027-01-09');
    await expectInvalid();
    await page.clock.fastForward(65_000);
    expect(requests).toEqual(['066186.TW']);
    await clear.click();
    await expect(from).toHaveValue('');
    await expect(to).toHaveValue('');
    await expect(alert).toHaveCount(0);
    await expect(count).toContainText('符合 1 檔。');
    await expect(row(page, '066186.TW').locator('.warrant-book dd')).toHaveText(['0.50', '0.55', '9.52%']);
    expect(requests).toEqual(['066186.TW', '066186.TW']);

    // A valid but empty interval is still explicitly a genuine zero.
    await to.fill('2027-01-07');
    await from.fill('2027-01-07');
    await expect(alert).toHaveCount(0);
    await expect(from).not.toHaveAttribute('aria-invalid', 'true');
    await expect(to).not.toHaveAttribute('aria-invalid', 'true');
    await expect(count).toContainText('符合 0 檔。');
    await expect(empty).toBeVisible();
    await expect(list(page)).toHaveCount(0);
    await expect(page.locator('.warrant-coverage')).toHaveCount(0);
    await page.clock.fastForward(65_000);
    expect(requests).toEqual(['066186.TW', '066186.TW']);
  } finally {
    master.resolve();
  }
});

test('expires intraday prices, stops off-page and hidden requests, and starts afresh on return or symbol change', async ({ page }) => {
  await site(page, REGULAR);
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', [warrant('066186')]) }));
  await page.route('**/report/warrants/6488.TWO.json', route => route.fulfill({ json: file('6488.TWO', [warrant('714060', 'put', '2027-01-08', 'TPEx')]) }));
  const requests: string[] = [];
  const returning = deferred();
  const previousSymbol = deferred();
  const cancellations: string[] = [];
  page.on('requestfailed', request => {
    const query = new URL(request.url()).searchParams.get('warrantQuotes');
    if (query !== null) cancellations.push(query);
  });
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
    if (query === null) return route.fallback();
    requests.push(query);
    if (requests.length === 2) await returning.promise;
    if (requests.length === 3) {
      await previousSymbol.promise;
      return;
    }
    const now = await page.evaluate(() => Math.floor(Date.now() / 1000));
    return route.fulfill({ json: reply(now, 'regular', {
      [query]: requests.length === 1 ? book(0.68, 0.69, now - 58)
        : query === '714060.TWO' ? book(1.1, 1.2, now)
        : book(0.50, 0.51, now),
    }) });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(row(page, '066186.TW').locator('.warrant-book dd')).toHaveText(['0.68', '0.69', '1.46%']);
  await page.clock.fastForward(3_500);
  await expect(row(page, '066186.TW')).toContainText('過期報價');
  await expect(row(page, '066186.TW').locator('.warrant-book dd')).toHaveText(['—', '—', '—']);

  await section(page, '全球').click();
  await expect(page).toHaveURL(/page=world/);
  await page.clock.fastForward(90_000);
  expect(requests).toEqual(['066186.TW']);
  await section(page, '權證').click();
  try {
    await expect.poll(() => requests.length).toBe(2);
    await expect(row(page, '066186.TW').locator('.warrant-book dd')).toHaveText(['—', '—', '—']);
  } finally {
    returning.resolve();
  }
  await expect(row(page, '066186.TW').locator('.warrant-book dd')).toHaveText(['0.50', '0.51', '1.98%']);

  const setHidden = (hidden: boolean) => page.evaluate(value => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => value });
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);
  await setHidden(true);
  await page.clock.fastForward(90_000);
  expect(requests).toHaveLength(2);
  await setHidden(false);
  await expect.poll(() => requests.length).toBe(3);
  const search = page.getByRole('region', { name: '權證篩選' }).getByRole('combobox', { name: '權證標的搜尋' });
  try {
    await search.fill('6488.TWO');
    await search.press('Enter');
    await expect(page).toHaveURL(/page=warrants&symbol=6488.TWO/);
    await expect.poll(() => cancellations).toContain('066186.TW');
  } finally {
    previousSymbol.resolve();
  }
  await expect(list(page)).toHaveCount(1);
  await expect(list(page).first()).toHaveAttribute('aria-label', '714060.TWO');
  await expect(list(page).first().locator('.warrant-book dd')).toHaveText(['—', '—', '—']);
  await page.clock.fastForward(4_100);
  await expect(list(page).first().locator('.warrant-book dd')).toHaveText(['1.10', '1.20', '8.70%']);
  expect(requests.at(-1)).toBe('714060.TWO');
});

test('resumes the outstanding batch after Retry-After and discloses incomplete coverage', async ({ page }) => {
  await site(page, REGULAR);
  const rows = Array.from({ length: 21 }, (_, i) => warrant(String(66186 + i).padStart(6, '0')));
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', rows) }));
  const requests: string[][] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
    if (query === null) return route.fallback();
    const symbols = query.split(',');
    requests.push(symbols);
    const now = await page.evaluate(() => Math.floor(Date.now() / 1000));
    if (requests.length === 2)
      return route.fulfill({
        status: 429,
        headers: { 'Retry-After': '8' },
        json: { ok: false, code: 'USER_WINDOW', error: '已達查詢上限', retryAfterSeconds: 8 },
      });
    return route.fulfill({ json: reply(now, 'regular', Object.fromEntries(symbols.map(symbol => [
      symbol, requests.length === 3 ? book(null, null, null, 'source_unavailable') : book(0.5, 0.55, now),
    ]))) });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText(/已查詢 20／21 檔/)).toBeVisible();
  await page.clock.fastForward(4_100);
  await expect(page.getByText('已達查詢上限')).toBeVisible();
  await page.clock.fastForward(4_100);
  expect(requests).toHaveLength(2);
  await page.clock.fastForward(4_100);
  await expect(page.getByText('部分報價暫不可用，排序涵蓋已取得的結果')).toBeVisible();
  await expect(page.getByText(/已查詢 21／21 檔 · 20 檔有來源結果 · 20 檔可比較/)).toBeVisible();
  expect(requests.map(values => values.length)).toEqual([20, 1, 1]);
  expect(requests[2]).toEqual(requests[1]);
  await page.getByRole('button', { name: '下一頁' }).click();
  await expect(list(page).first()).toContainText('來源暫不可用');
  await expect(list(page).first()).not.toContainText('買賣報價需登入');
});

test('warrant list retry immediately replaces 503 with loading, coalesces clicks and accepts a valid empty file', async ({ page }) => {
  const viewport = page.viewportSize();
  await site(page, REGULAR);
  if (viewport) await page.setViewportSize(viewport);
  const delayed = deferred();
  let requests = 0;
  const quotes: string[] = [];
  await page.route('**/report/warrants/2330.TW.json', async route => {
    requests++;
    if (requests === 1) return route.fulfill({ status: 503, body: 'unavailable' });
    await delayed.promise;
    return route.fulfill({ json: file('2330.TW', []) });
  });
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
    if (query === null) return route.fallback();
    quotes.push(query);
    return route.fulfill({ status: 503, body: 'unexpected quote request' });
  });
  const error = page.getByRole('alert').filter({ hasText: '權證清單載入失敗（HTTP 503）' });
  const retry = page.getByRole('button', { name: '重試', exact: true });
  const loading = page.getByText('載入官方權證清單…', { exact: true });
  const count = page.getByText(/^符合 \d+ 檔。/);
  const empty = page.getByText('沒有符合條件的權證。', { exact: true });
  try {
    await page.goto('./?page=warrants&symbol=2330.TW');
    await expect(error).toBeVisible();
    await expect(retry).toBeEnabled();
    await expect(loading).toHaveCount(0);
    await expect(empty).toHaveCount(0);
    expect(requests).toBe(1);
    // Two events in one browser task exercise the guard even before React paints.
    await retry.evaluate(button => {
      (button as HTMLButtonElement).click();
      (button as HTMLButtonElement).click();
    });
    await expect(loading).toBeVisible();
    await expect(error).toHaveCount(0);
    await expect(retry).toHaveCount(0);
    await expect(count).toHaveCount(0);
    await expect(empty).toHaveCount(0);
    await expect.poll(() => requests).toBe(2);
    await page.clock.fastForward(1_000);
    await expect(loading).toBeVisible();
    expect(requests).toBe(2);
    expect(quotes).toEqual([]);
    delayed.resolve();
    await expect(count).toContainText('符合 0 檔。');
    await expect(empty).toBeVisible();
    await expect(loading).toHaveCount(0);
    await expect(error).toHaveCount(0);
    await expect(retry).toHaveCount(0);
    expect(requests).toBe(2);
    expect(quotes).toEqual([]);
  } finally {
    delayed.resolve();
  }
});

test('failed warrant retry can be retried again, and switching underlying cancels the old pending list', async ({ page }) => {
  const viewport = page.viewportSize();
  await site(page, REGULAR);
  if (viewport) await page.setViewportSize(viewport);
  const failure = deferred(), old = deferred(), oldSettled = deferred();
  const requests: string[] = [], cancellations: string[] = [], quotes: string[] = [];
  let attempts = 0;
  page.on('requestfailed', request => {
    if (request.url().includes('/report/warrants/2330.TW.json')) cancellations.push(request.url());
  });
  await page.route('**/report/warrants/2330.TW.json', async route => {
    requests.push('2330.TW');
    attempts++;
    if (attempts === 1) return route.fulfill({ status: 503, body: 'unavailable' });
    if (attempts === 2) {
      await failure.promise;
      return route.fulfill({ status: 503, body: 'still unavailable' });
    }
    await old.promise;
    try {
      // The old server response would contain a row if accepted.
      await route.fulfill({ json: file('2330.TW', [warrant('066186')]) });
    } catch (error) {
      if (!cancellations.length) throw error;
    } finally {
      oldSettled.resolve();
    }
  });
  await page.route('**/report/warrants/6488.TWO.json', route => {
    requests.push('6488.TWO');
    return route.fulfill({ json: file('6488.TWO', [warrant('714060', 'put', '2027-01-08', 'TPEx')]) });
  });
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
    if (query === null) return route.fallback();
    quotes.push(query);
    const now = await page.evaluate(() => Math.floor(Date.now() / 1000));
    return route.fulfill({ json: reply(now, 'regular', { '714060.TWO': book(1.1, 1.2, now) }) });
  });
  const error = page.getByRole('alert').filter({ hasText: '權證清單載入失敗（HTTP 503）' });
  const retry = page.getByRole('button', { name: '重試', exact: true });
  const loading = page.getByText('載入官方權證清單…', { exact: true });
  try {
    await page.goto('./?page=warrants&symbol=2330.TW');
    await expect(error).toBeVisible();
    await retry.click();
    await expect(loading).toBeVisible();
    await expect(retry).toHaveCount(0);
    await expect.poll(() => requests.length).toBe(2);
    failure.resolve();
    await expect(error).toBeVisible();
    await expect(retry).toBeEnabled();
    await retry.click();
    await expect(loading).toBeVisible();
    await expect(error).toHaveCount(0);
    await expect(retry).toHaveCount(0);
    await expect.poll(() => requests.length).toBe(3);
    expect(quotes).toEqual([]);

    const search = page.getByRole('region', { name: '權證篩選' }).getByRole('combobox', { name: '權證標的搜尋' });
    await search.fill('6488.TWO');
    await search.press('Enter');
    await expect(page).toHaveURL(/page=warrants&symbol=6488.TWO/);
    await expect.poll(() => cancellations.length).toBeGreaterThan(0);
    await expect(list(page)).toHaveCount(1);
    await expect(row(page, '714060.TWO')).toBeVisible();
    await expect(row(page, '714060.TWO').locator('.warrant-book dd')).toHaveText(['1.10', '1.20', '8.70%']);
    old.resolve();
    await oldSettled.promise;
    await page.clock.fastForward(1_000);
    await expect(page).toHaveURL(/[?&]symbol=6488\.TWO(?:&|$)/);
    await expect(page.getByRole('region', { name: '權證篩選' })).toContainText('標的：環球晶 6488');
    await expect(row(page, '714060.TWO')).toBeVisible();
    await expect(row(page, '066186.TW')).toHaveCount(0);
    await expect(loading).toHaveCount(0);
    await expect(error).toHaveCount(0);
    expect(requests).toEqual(['2330.TW', '2330.TW', '2330.TW', '6488.TWO']);
    expect(quotes).toEqual(['714060.TWO']);
  } finally {
    failure.resolve();
    old.resolve();
  }
});

test('a warrant source outage pauses the scan in place without treating absent prices as zero', async ({ page }) => {
  await site(page, REGULAR);
  const warrants = Array.from({ length: 61 }, (_, i) => warrant(String(66186 + i).padStart(6, '0')));
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', warrants) }));
  const requests: string[][] = [];
  await page.route('**/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
    if (!query) return route.fallback();
    const symbols = query.split(',');
    requests.push(symbols);
    if (requests.length === 1) return route.fulfill({ status: 502, body: 'unavailable' });
    const now = await page.evaluate(() => Math.floor(Date.now() / 1000));
    return route.fulfill({ json: reply(now, 'regular', Object.fromEntries(symbols.map(symbol => [
      symbol, requests.length === 2 ? book(null, null, null, 'source_unavailable')
        : requests.length === 3 ? book(null, null, now, 'no_book') : book(0.68, 0.69, now),
    ]))) });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText(/已查詢 20／61 檔/)).toBeVisible();
  await page.clock.fastForward(4_100);
  await expect(page.getByText(/連續兩批都未取得來源結果，已暫停/)).toBeVisible();
  await expect(page.getByText(/已查詢 40／61 檔 · 0 檔有來源結果 · 0 檔可比較/)).toBeVisible();
  await expect(page.getByRole('button', { name: '重新整理報價' })).toBeEnabled();
  await page.clock.fastForward(90_000);
  expect(requests.map(symbols => symbols.length)).toEqual([20, 20]);
  await page.getByRole('button', { name: '從下一批繼續查詢' }).click();
  await expect(page.getByText(/已查詢 60／61 檔 · 20 檔有來源結果 · 0 檔可比較/)).toBeVisible();
  await page.clock.fastForward(4_100);
  await expect(page.getByText(/已查詢 61／61 檔 · 21 檔有來源結果 · 1 檔可比較/)).toBeVisible();
  expect(requests.flat()).toEqual(warrants.map(w => w.symbol));
});

test('a committed expiry bound survives quote clock ticks, leaving the field and paging', async ({ page }) => {
  await site(page, REGULAR);
  const warrants = Array.from({ length: 43 }, (_, i) =>
    warrant(String(66186 + i).padStart(6, '0'), 'call', i < 21 ? '2026-12-07' : i === 21 ? '2027-01-31' : '2027-02-01'));
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', warrants) }));
  await page.route('**/functions/v1/market-chart**', route => {
    if (!new URL(route.request().url()).searchParams.has('warrantQuotes')) return route.fallback();
    return route.fulfill({ json: reply(REGULAR / 1000, 'regular', {}) });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  const to = page.getByLabel('到期日至', { exact: true });
  await expect(page.getByText(/符合 43 檔/)).toBeVisible();
  await to.fill('2026-12-07');
  await to.press('Tab');
  await expect(page.getByText(/符合 21 檔/)).toBeVisible();
  // A picker or assistive editor may publish only an input notification before
  // focus moves. Committing that value must not depend on a subsequent change.
  await to.focus();
  await to.evaluate(el => {
    const input = el as HTMLInputElement;
    input.value = '2027-01-31';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await page.clock.runFor(1_100);
  await to.press('Tab');
  await expect(to).toHaveValue('2027-01-31');
  await expect(page.getByText(/符合 22 檔/)).toBeVisible();
  await page.getByRole('button', { name: '下一頁' }).click();
  await expect(list(page)).toHaveCount(2);
  await expect(to).toHaveValue('2027-01-31');
});

test('batch 13 shows 18 two-sided but only 14 comparable books; separates master issue time and true trading days', async ({ page }, info) => {
  const close = Date.parse('2026-12-15T13:30:00+08:00') / 1000;
  await site(page, close * 1000 + 1800_000);
  const calendar = readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8');
  await page.route('**/report/market-calendar.json', route => route.fulfill({ contentType: 'application/json', body: calendar }));
  const rows = Array.from({ length: 20 }, (_, i) => ({
    ...warrant(String(30460 + i).padStart(6, '0'), 'call', '2026-12-21'),
    lastTradingDate: '2026-12-17', issuer: '統一綜合證券股份有限公司',
  }));
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({
    json: { ...file('2330.TW', rows), asOf: { TWSE: '2026-12-13', TPEx: '2026-12-13' } },
  }));
  await page.route('https://edge.test/functions/v1/market-chart**', route =>
    new URL(route.request().url()).searchParams.has('warrantQuotes')
      ? route.fulfill({ json: reply(close + 1800, 'closed', Object.fromEntries(rows.map((entry, i) => [
        entry.symbol, { ...book(i === 15 ? null : 0.45, i === 14 ? null : i >= 16 ? 1.20 : 0.47, close), bidSize: i === 15 ? null : 1234.9 },
      ]))) }) : route.fallback());
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.locator('h1')).toHaveCount(1);
  await expect(page.getByRole('heading', { level: 1, name: '權證查詢' })).toBeVisible();
  await expect(page.locator('.market-head-date, .site-topbar .report-date')).toBeHidden();
  await expect(page.getByPlaceholder('輸入台股代號或名稱')).toBeVisible();
  await expect(page.getByRole('region', { name: '權證篩選' })).toContainText('台積電 2330');
  await expect(page.getByText(/14 檔可比較 · 雙邊掛價 18 · 單邊 2 · 價差異常 4/)).toBeVisible();
  await expect(page.getByText(/主檔出表日 上市 2026-12-13 · 上櫃 2026-12-13.*最新掛牌可能尚未納入/)).toBeVisible();
  await expect(page.getByText(/收盤快照 · 報價時間（台北）.*13:30:00 · 更新時間（台北）.*14:00:00/)).toBeVisible();
  await expect(list(page).first()).toContainText('可交易 3 天（含今日交易日）');
  await expect(list(page).first()).toContainText('0.010');
  await expect(list(page).first()).toContainText('統一證券');
  await expect(list(page).first()).toContainText('1,234／10');
  await expect(list(page).last()).toContainText('價差異常');
  await expect(list(page).nth(15)).not.toContainText('價差異常');
  await expect(list(page).getByText('收盤快照')).toHaveCount(0);
  if (info.project.name === 'desktop-chromium') {
    for (const width of [600, 1440]) {
      await page.setViewportSize({ width, height: 958 });
      await list(page).first().scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath(`pwa-atlas-b13-c-086-${width}.png`), scale: 'css' });
    }
  }
});
