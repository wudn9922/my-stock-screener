import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';

const DAY = '2026-11-27';
const REGULAR = Date.parse(DAY + 'T11:20:00+08:00');
const CLOSE = Date.parse(DAY + 'T13:30:00+08:00') / 1000;
const file = (underlying: string, warrants: ReturnType<typeof warrant>[]) => ({
  version: 1, underlying, asOf: { TWSE: '2026-11-26', TPEx: '2026-11-26' }, warrants,
});
const warrant = (code: string, type = 'call', expiryDate = '2027-01-12', market = 'TWSE') => ({
  code, symbol: code + (market === 'TPEx' ? '.TWO' : '.TW'), name: '測試權證 ' + code, type,
  strikePrice: 1285.7, exerciseRatio: 0.01, expiryDate, lastTradingDate: expiryDate, issuer: '測試券商', market,
});
const book = (bid: number | null, ask: number | null, quoteTime: number | null, status = 'available') => ({
  status, bid, ask, bidSize: bid == null ? null : 10, askSize: ask == null ? null : 10, quoteTime,
});
const reply = (asOf: number, session: 'regular' | 'closed', results: Record<string, ReturnType<typeof book>>) => ({
  asOf, source: 'twse-mis', session, results,
});

const calendarFixture = readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8');
async function mockWarrantCalendar(page: Page) {
  await page.route('**/report/market-calendar.json', route => route.fulfill({ contentType: 'application/json', body: calendarFixture }));
}
const anyRemaining = (page: Page) => page.getByLabel('剩餘可交易天數').selectOption('0');
async function site(page: Page, instant: number) {
  await page.clock.install({ time: instant });
  await mockMarketLogin(page);
  await mockSite(page);
  await mockWarrantCalendar(page);
  await page.setViewportSize({ width: 390, height: 844 });
}

const list = (page: Page) => page.getByLabel('權證清單').getByRole('article');
const row = (page: Page, symbol: string) => list(page).and(page.getByRole('article', { name: symbol, exact: true }));
/** Wide table: the remaining-session note stays on one line and no cell spills into the next column. */
async function expectCompactTable(page: Page) {
  for (const width of [1280, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(page.locator('.warrant-columns')).toBeVisible();
    expect(await page.locator('.warrant-session-count').evaluateAll(notes => notes.map(note => {
      const range = document.createRange();
      range.selectNodeContents(note);
      return new Set([...range.getClientRects()].map(rect => Math.round(rect.top))).size;
    }).filter(lines => lines !== 1))).toEqual([]);
    expect(await list(page).locator('dd').evaluateAll(cells => cells.filter(cell => cell.scrollWidth > cell.clientWidth + 1).map(cell => cell.textContent))).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  }
}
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
  await expect(page.getByText(/已查 7／7 · 0 檔可比較 · 7 檔沒有回應/)).toBeVisible();
  await expect(page.getByText('報價來源忙碌，請稍後重試')).toBeVisible();
  await expect(list(page).locator('p.muted')).toHaveText([
    '證交所回應逾時', '報價請求排隊逾時', '證交所回傳錯誤', '無法解析證交所報價', '無法連線至證交所', '來源暫不可用', '來源暫不可用',
  ]);
});

test('the warrant underlying search resolves the official bare Taiwan ETF code', async ({ page, hasTouch }) => {
  await mockSite(page, { report: 'missing' });
  for (const underlying of ['2330.TW', '0050.TW']) {
    await page.route(`**/report/warrants/${underlying}.json`, route => route.fulfill({ json: file(underlying, []) }));
  }
  await page.goto('./?page=warrants&symbol=2330.TW');
  const controls = page.getByRole('region', { name: '權證篩選' });
  const search = controls.getByRole('combobox').and(controls.locator('input[type=search]'));
  // Complete the first focus before typing, as on the native iPhone keyboard.
  if (hasTouch) await search.tap();
  else await search.click();
  await expect(search).toHaveAttribute('aria-expanded', 'true');
  await search.pressSequentially('0050');
  await expect(search).toHaveValue('0050');
  await expect(controls.getByRole('option').filter({ hasText: '元大台灣50' })).toHaveAttribute('aria-selected', 'true');
  await search.press('Enter');
  await expect(page).toHaveURL(/page=warrants&symbol=0050\.TW(?:&|$)/);
  await expect(controls).toContainText('元大台灣50 0050');
});

test('guest lists public warrant terms in symbol order without querying or claiming missing quotes', async ({ page }, info) => {
  await page.clock.install({ time: REGULAR });
  await mockSite(page);
  await mockWarrantCalendar(page);
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({
    json: file('2330.TW', [warrant('066208'), warrant('066186')]),
  }));
  const requests: string[] = [];
  page.on('request', request => {
    if (new URL(request.url()).searchParams.has('warrantQuotes')) requests.push(request.url());
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText('符合 2 檔。')).toBeVisible();
  await expect(list(page)).toHaveCount(2);
  await expect(list(page).first()).toHaveAttribute('aria-label', '066186.TW');
  await expect(list(page).last()).toHaveAttribute('aria-label', '066208.TW');
  await expect(list(page).getByText('買賣報價需登入')).toHaveCount(2);
  await expect(list(page).getByText('尚未取得報價')).toHaveCount(0);
  await expect(list(page).getByText('最佳買價')).toHaveCount(0);
  await expect(list(page).getByText('最佳賣價')).toHaveCount(0);
  await expect(list(page).getByText('買量／賣量')).toHaveCount(0);
  await expect(list(page).getByText('可交易 31 天（含今日交易日）', { exact: true })).toHaveCount(2);
  await expect(list(page).locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-12', { exact: true })).toHaveCount(2);
  await expect(list(page).getByText('履約價')).toHaveCount(2);
  expect(requests).toEqual([]);
  if (info.project.name === 'desktop-chromium') await expectCompactTable(page);
});

for (const delayed of [false, true]) {
  test(`batch 26 warrant master ${delayed ? 'warns if one exchange is behind' : 'accepts both expected editions'}`, async ({ page }) => {
    await page.clock.install({ time: Date.parse('2026-12-23T01:20:00+08:00') });
    await mockSite(page); await mockWarrantCalendar(page);
    await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: {
      ...file('2330.TW', [warrant('066186', 'call', '2027-04-12')]), asOf: { TWSE: '2026-12-21', TPEx: delayed ? '2026-12-20' : '2026-12-21' } } }));
    await page.goto('./?page=warrants&symbol=2330.TW');
    const source = page.locator('.warrant-source');
    await expect(source).toContainText('交易所主檔出表日 上市 2026-12-21');
    // The common calendar is loaded asynchronously. Wait for a verified session count first.
    await expect(list(page).first()).toContainText(/可交易 \d+ 天/);
    if (delayed) await expect(source).toContainText('最新掛牌可能尚未納入');
    else await expect(source).not.toContainText('最新掛牌可能尚未納入');
  });
}

test('batch 44 distinguishes the earlier listed master from the OTC edition', async ({ page }) => {
  await page.clock.install({ time: Date.parse('2026-12-30T17:00:00+08:00') });
  await mockSite(page); await mockWarrantCalendar(page);
  await page.route('**/report/warrants/*.json', route => {
    const underlying = route.request().url().includes('2317.TW') ? '2317.TW' : '2330.TW';
    return route.fulfill({ json: {
      ...file(underlying, [warrant('066186', 'call', '2027-04-12')]),
      asOf: { TWSE: underlying === '2330.TW' ? '2026-12-28' : '2026-12-29', TPEx: '2026-12-29' },
    } });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  const source = page.locator('.warrant-source');
  await expect(source).toContainText('上市 2026-12-28 · 上櫃 2026-12-29');
  await expect(source).toContainText('上市主檔尚未更新');
  await page.goto('./?page=warrants&symbol=2317.TW');
  await expect(source).toContainText('上市 2026-12-29 · 上櫃 2026-12-29');
  await expect(source).not.toContainText('上市主檔尚未更新');
});

const BATCH24_DAY = '2026-12-22', BATCH24_CLOSE_DAY = '2026-12-21';
const BATCH24_TIME = Date.parse(BATCH24_DAY + 'T13:00:00+08:00');
const closeReport = (symbol = '2330.TW', asOf = BATCH24_CLOSE_DAY) => ({
  generatedAt: '2026-12-22T03:00:00Z', reportDate: BATCH24_DAY,
  groups: [{ key: 'tw_demo', market: 'TW', items: [{ symbol, asOf, close: 1100 }] }],
});
async function batch24Warrants(page: Page, report: ReturnType<typeof closeReport>, loggedIn = false) {
  await page.clock.install({ time: BATCH24_TIME });
  if (loggedIn) await mockMarketLogin(page);
  await mockSite(page, { report, failingSymbols: ['2330.TW'] });
  await mockWarrantCalendar(page);
  const w = (code: string, strikePrice: number, type: string) => ({ ...warrant(code, type, '2027-04-12'), strikePrice });
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: {
    ...file('2330.TW', [w('066186', 1000, 'call'), w('066187', 1150, 'put'), w('066188', 1400, 'call')]),
    asOf: { TWSE: '2026-12-20', TPEx: '2026-12-20' },
  } }));
}

test('batch 24 guest filters by the dated public close without requesting or revealing warrant books', async ({ page }, info) => {
  await batch24Warrants(page, closeReport());
  const privateBooks: string[] = [];
  page.on('request', request => {
    if (new URL(request.url()).searchParams.has('warrantQuotes')) privateBooks.push(request.url());
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText('標的價 1,100.00 · 依 12/21 收盤價（日報） · 資料日 2026-12-21')).toBeVisible();
  await expect(page.getByText(/交易所主檔出表日 上市 2026-12-20 · 上櫃 2026-12-20/)).toBeVisible();
  // The schedule, the query order and the formula wait behind one tap.
  await expect(page.getByText(/週一至週五 20:24/)).toBeHidden();
  await page.getByText('查詢與報價說明', { exact: true }).click();
  await expect(page.getByText(/週一至週五 20:24/)).toBeVisible();
  await expect(page.getByText(/^價差率 =/)).toBeVisible();
  await page.getByText('查詢與報價說明', { exact: true }).click();
  await expect(page.getByLabel('價內外程度')).toBeEnabled();
  await expect(page.getByLabel('買賣價差率上限')).toBeDisabled();
  await expect(list(page)).toHaveCount(2);
  await expect(row(page, '066186.TW')).toContainText('+10.0%');
  await expect(row(page, '066187.TW')).toContainText('+4.3%');
  await expect(list(page).getByText('最佳買價')).toHaveCount(0);
  if (process.env.ATLAS_BATCH24_SCREENSHOTS === '1' && ['desktop-chromium', 'iphone-webkit'].includes(info.project.name)) {
    await page.screenshot({ path: info.outputPath('warrants-' + info.project.name + '.png'), fullPage: true, scale: 'css' });
    if (info.project.name === 'iphone-webkit') {
      await row(page, '066186.TW').scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath('warrants-mobile-detail.png'), scale: 'css' });
    }
  }
  await page.getByLabel('價內外程度').selectOption('5');
  await expect(list(page)).toHaveCount(1);
  await expect(row(page, '066187.TW')).toBeVisible();
  expect(privateBooks).toEqual([]);
});

test('batch 24 an authenticated current-session underlying print wins over a different dated report close', async ({ page }) => {
  await batch24Warrants(page, closeReport(), true);
  const data = yahooChart('2330.TW', '1d');
  const feed = data.chart.result[0]!;
  Object.assign(feed.meta, { regularMarketPrice: 1200, regularMarketTime: BATCH24_TIME / 1000 - 30, chartPreviousClose: 1100 });
  const open = Date.parse(BATCH24_DAY + 'T09:00:00+08:00') / 1000;
  feed.timestamp = [open - 86_400, open];
  feed.indicators.quote = [{ open: [1100,1150], high: [1110,1200], low: [1090,1140], close: [1100,1200], volume: [1000,1000] }];
  await page.route('**/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.has('warrantQuotes')) {
      const symbols = params.get('warrantQuotes')!.split(',');
      return route.fulfill({ json: reply(BATCH24_TIME / 1000, 'regular', Object.fromEntries(
        symbols.map(symbol => [symbol, book(null, null, null, 'no_book')]),
      )) });
    }
    return params.get('symbol') === '2330.TW' ? route.fulfill({ json: data }) : route.fallback();
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText('標的價 1,200.00 · 盤中報價 · 資料日 2026-12-22')).toBeVisible();
  await expect(row(page, '066186.TW')).toContainText('+20.0%');
  await expect(page.getByText(/依 12\/21 收盤價/)).toHaveCount(0);
});

test('batch 24 when a symbol is absent from the report only its exact settled archive row is usable', async ({ page }) => {
  await batch24Warrants(page, closeReport('2317.TW'));
  // An independently slow daily report cannot block the verified public archive.
  const pendingReport = deferred();
  await page.route('**/report/latest.json', async route => {
    await pendingReport.promise; await route.fulfill({ json: closeReport('2317.TW') });
  });
  const path = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
  const csv = 'Date,Open,High,Low,Close,Volume\n2026-12-21,1080,1190,1020,1120,2000\n2026-12-22,1120,1360,1110,1300,2100\n';
  // A same-day row is deliberately present: at 13:00 it must not be used as today's close.
  const year = { sha256: createHash('sha256').update(csv).digest('hex'), firstDate: BATCH24_CLOSE_DAY,
    lastDate: BATCH24_DAY, rows: 2, csvBytes: Buffer.byteLength(csv) };
  const reads: string[] = [];
  await page.route(path + 'index/tw/2330.TW.json', route => {
    reads.push('index');
    return route.fulfill({ json: { version: 1, symbol: '2330.TW', market: 'tw', path: 'tw/2330.TW',
      firstDate: year.firstDate, lastDate: year.lastDate, years: { '2026': year } } });
  });
  await page.route(path + 'tw/2330.TW/2026.csv', route => {
    reads.push('2026'); return route.fulfill({ contentType: 'text/csv', body: csv });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText('標的價 1,120.00 · 依 12/21 收盤價（日 K 封存） · 資料日 2026-12-21')).toBeVisible();
  pendingReport.resolve();
  await expect(row(page, '066186.TW')).toContainText('+12.0%');
  await page.getByLabel('價內外程度').selectOption('5');
  await expect(list(page)).toHaveCount(1);
  expect(reads).toEqual(['index', '2026']);
});

test('batch 24 missing, mismatched or forming underlying data keeps moneyness unavailable', async ({ page }) => {
  const report = closeReport('2330.TWO');
  report.groups[0]!.items.push({ symbol: '2330.TW', asOf: BATCH24_DAY, close: 1200 });
  await batch24Warrants(page, report);
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByText('暫無可核實的標的最新價，已停用價內外程度篩選。')).toBeVisible();
  await expect(page.getByLabel('價內外程度')).toBeDisabled();
  await expect(row(page, '066186.TW').locator('dt').filter({ hasText: '價內外程度' }).locator('..').locator('dd')).toHaveText('—');
  await expect(list(page)).toHaveCount(3);
});

test('ranks every matching warrant across sequential quote batches before paging', async ({ page }, info) => {
  await site(page, CLOSE * 1_000 + 30 * 60_000);
  const rows = Array.from({ length: 44 }, (_, i) => warrant(
    String(66186 + i).padStart(6, '0'), i === 20 ? 'put' : 'call', i === 20 ? '2027-02-12' : '2027-01-12',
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
      symbol, symbol === '066229.TW' ? book(0.68, 0.69, CLOSE)
        : symbol === '066206.TW' ? book(1, null, CLOSE)
        : symbol === '066207.TW' ? book(0, 0.80, CLOSE)
        : symbol === '066208.TW' ? book(null, null, CLOSE - 300, 'stale')
        : book(0.60, 0.70, CLOSE),
    ]))) });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(section(page, '權證')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByText(/已查 40／44/)).toBeVisible();
  await expect(page.getByText('分批查詢中，排序涵蓋已取得的報價。')).toBeVisible();
  expect(requests.map(request => request.length)).toEqual([40]);

  await page.clock.fastForward(4_100);
  await expect(page.getByText('分批查詢中，排序涵蓋已取得的報價。')).toHaveCount(0);
  await expect(list(page).first()).toHaveAttribute('aria-label', '066229.TW');
  await expect(list(page).first()).toContainText('1.46%');
  await expect(list(page).first().getByText('1,285.70', { exact: true })).toBeVisible();
  await expect(list(page).first().getByText('可交易 30 天', { exact: true })).toBeVisible();
  await expect(list(page).first()).not.toContainText('含今日交易日');
  await expect(page.getByText(/已查 44／44 · 41 檔可比較$/)).toBeVisible();
  expect(requests.map(request => request.length)).toEqual([40, 4]);
  await expect(list(page).first().locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-12', { exact: true })).toBeVisible();
  expect(requests.flat()).not.toContain('066300.TW');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  if (info.project.name === 'iphone-webkit' && process.env.ATLAS_WARRANT_SCREENSHOT === '1') {
    await list(page).first().scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('warrants-390.png'), scale: 'css' });
  }

  await page.getByRole('button', { name: '下一頁' }).click();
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
  await expect(page.getByText(/· 1 檔可比較/)).toBeVisible();
  await expect(page.locator('.warrant-source')).toContainText('雙邊掛價 1 · 單邊 0');
  await expect(page.getByText(/收盤快照 · 報價時間（台北）.*13:30:00/)).toBeVisible();
  await expect(row(page, '066186.TW')).not.toContainText('收盤快照');
  await expect(row(page, '066186.TW').locator('.warrant-book dd')).toHaveText(['0.68', '0.69', '1.46%']);
  await expect(row(page, '066187.TW')).toContainText('過期報價');
  await expect(row(page, '066186.TW')).toContainText('可交易 30 天');
  await expect(row(page, '066186.TW')).not.toContainText('含今日交易日');
});

test('closed scan stays manual across market open; genuine no-book is not a source outage', async ({ page }) => {
  const beforeOpen = Date.parse(DAY + 'T08:58:30+08:00');
  await site(page, beforeOpen);
  const rows = Array.from({ length: 45 }, (_, i) => warrant(String(66000 + i).padStart(6, '0')));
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
  await expect(page.getByText(/已查 40／45/)).toBeVisible();
  await page.clock.fastForward(4_100);
  await expect(page.getByText(/已查 45／45 · 0 檔可比較$/)).toBeVisible();
  await expect(page.getByText(/非交易時段／收盤快照/)).toBeVisible();
  await page.clock.fastForward(100_000);
  await page.getByRole('button', { name: '下一頁' }).click();
  await expect(list(page).first()).toHaveAttribute('aria-label', '066020.TW');
  expect(requests.map(ids => ids.length)).toEqual([40, 5]);
  await page.getByRole('button', { name: '重新整理報價' }).click();
  await expect(page.getByText(/交易時段即時掛價/)).toBeVisible();
  await page.clock.fastForward(4_100);
  await expect(page.getByText(/已查 45／45/)).toBeVisible();
  expect(requests.map(ids => ids.length)).toEqual([40, 5, 40, 5]);
});

test('large warrant scan caps at 300 and retains global rank when paging or manually refreshing', async ({ page }, info) => {
  await site(page, REGULAR);
  const rows = Array.from({ length: 365 }, (_, i) => warrant(String(66000 + i).padStart(6, '0'), i < 362 ? 'call' : 'put'));
  const best = rows[79]!.symbol;
  const start = Date.parse(DAY + 'T09:00:00+08:00') / 1000;
  const underlying = yahooChart('2330.TW', '1d') as { chart: { result: { meta: Record<string, unknown>; timestamp: number[]; indicators: { quote: Record<string, number[]>[] } }[] } };
  const feed = underlying.chart.result[0]!;
  Object.assign(feed.meta, { regularMarketPrice: 1285.7, regularMarketTime: Math.floor(REGULAR / 1000), chartPreviousClose: 1280 });
  feed.timestamp = [start - 86_400, start];
  feed.indicators.quote = [{
    open: [1280, 1285.7], high: [1282, 1288], low: [1275, 1281], close: [1280, 1285.7], volume: [1_200_000, 1_200_000],
  }];
  const matching = [...rows, { ...warrant('068888'), strikePrice: 400 }, warrant('068889', 'call', '2026-12-04')];
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', [...matching].reverse()) }));
  const requests: { symbols: string[]; at: number }[] = [];
  await page.route('**/functions/v1/market-chart**', async route => {
    const params = new URL(route.request().url()).searchParams;
    const symbols = params.get('warrantQuotes')?.split(',');
    if (!symbols) return params.get('symbol') === '2330.TW' || params.get('quotes') === '2330.TW'
      ? route.fulfill({ json: underlying }) : route.fallback();
    const now = await page.evaluate(() => Date.now());
    requests.push({ symbols, at: now });
    return route.fulfill({ json: reply(Math.floor(now / 1_000), 'regular', Object.fromEntries(symbols.map(symbol => [
      symbol, symbol === best ? book(1, 1.01, Math.floor(now / 1_000)) : book(0.6, 0.66, Math.floor(now / 1_000)),
    ]))) });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(page.getByLabel('剩餘可交易天數')).toHaveValue('30');
  await expect(page.getByLabel('價內外程度')).toBeEnabled();
  await expect(page.getByLabel('價內外程度')).toHaveValue('20');
  await expect(page.getByText('符合 365 檔，最多查前 300 檔。')).toBeVisible();
  for (const done of [40, 80, 120, 160, 200, 240, 280]) {
    await expect(page.getByText(new RegExp(`已查 ${done}／300`))).toBeVisible();
    await page.clock.fastForward(4_100);
  }
  await expect(page.getByText('符合 365 檔，已查前 300 檔。')).toBeVisible();
  await expect(list(page).first()).toHaveAttribute('aria-label', best);
  await expect(list(page).first()).toContainText('1.00%');
  expect(requests.map(x => x.symbols.length)).toEqual([40,40,40,40,40,40,40,20]);
  expect(requests.flatMap(x => x.symbols)).toEqual(rows.slice(0,300).map(w => w.symbol));
  expect(requests.slice(1).every((batch,i) => batch.at - requests[i]!.at >= 1_000)).toBe(true);
  if (info.project.name === 'desktop-chromium') {
    await page.setViewportSize({ width: 600, height: 958 });
    await list(page).first().scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('pwa-atlas-b15-019-600.png'), scale: 'css' });
  }
  await page.getByRole('button', { name: '下一頁' }).click();
  await page.getByRole('button', { name: '上一頁' }).click();
  await expect(list(page).first()).toHaveAttribute('aria-label', best);
  expect(requests).toHaveLength(8);
  await page.clock.fastForward(85_000);
  expect(requests).toHaveLength(8);
  await expect(page.locator('.warrant-coverage')).toContainText('0 檔可比較');
  await page.getByLabel('認購／認售').selectOption('put');
  await expect(page.getByText(/已查 3／3/)).toBeVisible();
  expect(requests.at(-1)?.symbols).toEqual(rows.slice(-3).map(w => w.symbol));
});

test('remaining sessions use the official last trading date and update at Taipei midnight', async ({ page }) => {
  const midnight = Date.parse('2027-01-08T00:00:00+08:00');
  await page.clock.install({ time: midnight - 60_000 });
  await mockSite(page);
  await mockWarrantCalendar(page);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({
    json: file('2330.TW', [
      warrant('066186', 'call', '2027-01-08'),
      { ...warrant('066187', 'put', '2027-01-10'), lastTradingDate: '2027-01-08' },
      warrant('066188', 'call', '2027-01-06'),
    ]),
  }));
  await page.goto('./?page=warrants&symbol=2330.TW');
  await anyRemaining(page);
  await expect(row(page, '066186.TW').locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-08', { exact: true })).toBeVisible();
  await expect(row(page, '066187.TW').locator('.warrant-details > div:nth-child(3) dd').getByText('2027-01-10', { exact: true })).toBeVisible();
  await expect(row(page, '066186.TW')).toContainText('可交易 1 天');
  await expect(row(page, '066187.TW')).toContainText('可交易 1 天');
  await expect(row(page, '066188.TW')).toHaveCount(0);
  await page.clock.pauseAt(midnight - 1_000);
  await page.clock.runFor(2_000);
  await expect(row(page, '066186.TW')).toContainText('可交易 1 天');
  await expect(row(page, '066187.TW')).toContainText('可交易 1 天');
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
    await route.fulfill({ json: file('2330.TW', [warrant('066186', 'call', '2027-01-08')]) });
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
    await anyRemaining(page);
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

test('expires intraday prices, stops off-page and hidden requests, and refreshes explicitly on return and aborts the old symbol', async ({ page }) => {
  await site(page, REGULAR);
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', [warrant('066186')]) }));
  await page.route('**/report/warrants/6488.TWO.json', route => route.fulfill({ json: file('6488.TWO', [warrant('714060', 'put', '2027-01-12', 'TPEx')]) }));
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
    await page.getByRole('button', { name: '重新整理報價' }).click();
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
  expect(requests).toHaveLength(2);
  await page.getByRole('button', { name: '重新整理報價' }).click();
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

test('stops on 429 despite Retry-After and preserves partial results until manual refresh', async ({ page }) => {
  await site(page, REGULAR);
  const rows = Array.from({ length: 41 }, (_, i) => warrant(String(66186 + i).padStart(6, '0')));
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
  await expect(page.getByText(/已查 40／41/)).toBeVisible();
  await page.clock.fastForward(4_100);
  await expect(page.getByText('報價來源忙碌，請稍後重試')).toBeVisible();
  await expect(page.getByText(/已查 40／41 · 40 檔可比較$/)).toBeVisible();
  await expect(page.getByRole('button', { name: '重新整理報價' })).toBeDisabled();
  await page.clock.fastForward(8_100);
  await expect(page.getByRole('button', { name: '重新整理報價' })).toBeEnabled();
  expect(requests.map(values => values.length)).toEqual([40, 1]);
  await expect(list(page).first().locator('.warrant-book dd')).toHaveText(['0.50','0.55','9.52%']);
  await page.getByRole('button', { name: '重新整理報價' }).click();
  await expect(page.getByText('報價來源忙碌，請稍後重試')).toBeVisible();
  expect(requests.map(values => values.length)).toEqual([40,1,40]);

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
    return route.fulfill({ json: file('6488.TWO', [warrant('714060', 'put', '2027-01-12', 'TPEx')]) });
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
  await expect(page.getByText('報價來源忙碌，請稍後重試')).toBeVisible();
  await expect(page.getByText(/已查 0／61 · 0 檔可比較$/)).toBeVisible();
  await expect(list(page).first().locator('.warrant-book dd')).toHaveText(['—', '—', '—']);
  await page.clock.fastForward(90_000);
  expect(requests.map(symbols => symbols.length)).toEqual([40]);
  await page.getByRole('button', { name: '重新整理報價' }).click();
  await expect(page.getByText(/已查 40／61 · 0 檔可比較 · 40 檔沒有回應$/)).toBeVisible();
  await expect(page.getByText('報價來源忙碌，請稍後重試')).toBeVisible();
  await page.clock.fastForward(90_000);
  expect(requests.map(symbols => symbols.length)).toEqual([40, 40]);
  await page.getByRole('button', { name: '重新整理報價' }).click();
  await expect(page.getByText(/已查 40／61 · 0 檔可比較$/)).toBeVisible();
  await page.clock.fastForward(4_100);
  await expect(page.getByText(/已查 61／61 · 21 檔可比較$/)).toBeVisible();
  expect(requests.map(symbols => symbols.length)).toEqual([40, 40, 40, 21]);
});

test('a row-scoped MIS parse error leaves prices unknown and does not stop later batches', async ({ page }) => {
  await site(page, REGULAR);
  const warrants = Array.from({ length: 44 }, (_, i) => warrant(String(66186 + i).padStart(6, '0')));
  const requests: string[][] = [];
  const releaseSecond = deferred();
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', warrants) }));
  await page.route('**/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
    if (!query) return route.fallback();
    const symbols = query.split(',');
    requests.push(symbols);
    if (requests.length === 2) await releaseSecond.promise;
    const now = await page.evaluate(() => Math.floor(Date.now() / 1000));
    return route.fulfill({ json: reply(now, 'regular', Object.fromEntries(symbols.map(symbol => [
      symbol, symbol === warrants[0]!.symbol ? {
        ...book(null, null, null, 'source_unavailable'), reason: 'parse_error', errorScope: 'row',
      } : symbol === warrants[1]!.symbol ? book(null, null, now, 'no_book') : book(1, 1.01, now),
    ]))) });
  });
  try {
    await page.goto('./?page=warrants&symbol=2330.TW');
    await expect(page.getByText(/已查 40／44 · 38 檔可比較 · 1 檔沒有回應$/)).toBeVisible();
    await page.getByLabel('排序方式').selectOption('symbol');
    const unknown = row(page, warrants[0]!.symbol);
    await expect(unknown).toContainText('無法解析證交所報價');
    await expect(unknown.locator('.warrant-book dd')).toHaveText(['—', '—', '—']);
    await expect(row(page, warrants[1]!.symbol)).toContainText('無掛單');
    await page.clock.fastForward(1_200);
    await expect.poll(() => requests.map(batch => batch.length)).toEqual([40, 4]);
    releaseSecond.resolve();
    await expect(page.getByText(/已查 44／44 · 42 檔可比較 · 1 檔沒有回應$/)).toBeVisible();
    await expect(page.getByText('報價來源忙碌，請稍後重試')).toHaveCount(0);
    await page.getByRole('button', { name: '下一頁' }).click();
    await page.getByRole('button', { name: '下一頁' }).click();
    await expect(row(page, warrants[43]!.symbol).locator('.warrant-book dd')).toHaveText(['1.00', '1.01', '1.00%']);
    expect(requests.map(batch => batch.length)).toEqual([40, 4]);
  } finally {
    releaseSecond.resolve();
  }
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
  await anyRemaining(page);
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


test('explicit cancel and filter changes abort in-flight warrant batches and prevent late repopulation', async ({ page }) => {
  await site(page, REGULAR);
  const rows = Array.from({ length: 41 }, (_, i) => warrant(String(66_000+i).padStart(6, '0')));
  const release = deferred();
  const started = deferred();
  let count = 0;
  const aborted: string[] = [];
  page.on('requestfailed', req => {
    const value = new URL(req.url()).searchParams.get('warrantQuotes');
    if (value) aborted.push(value);
  });
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', rows) }));
  await page.route('**/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
    if (!query) return route.fallback();
    const ids = query.split(',');
    const now = Math.floor(await page.evaluate(() => Date.now()) / 1000);
    if (++count === 2 || count === 3) {
      started.resolve();
      await release.promise;
    }
    await route.fulfill({ json: reply(now, 'regular', Object.fromEntries(ids.map(id => [id, book(1, 1.01, now)]))) }).catch(() => undefined);
  });
  try {
    await page.goto('./?page=warrants&symbol=2330.TW');
    await expect(page.getByText(/已查 40／41/)).toBeVisible();
    await page.clock.fastForward(4_100);
    await started.promise;
    await page.getByRole('button', { name: '取消查詢' }).click();
    await expect(page.getByText('已取消查詢，保留本次已取得的報價。')).toBeVisible();
    await expect(list(page).first()).toContainText('1.00%');
    await expect.poll(() => aborted).toContain(rows.at(-1)!.symbol);
    await page.clock.fastForward(4_100);
    await page.getByRole('button', { name: '重新整理報價' }).click();
    await expect.poll(() => count).toBe(3);
    await page.getByLabel('認購／認售').selectOption('put');
    await expect(page.getByText('沒有符合條件的權證。')).toBeVisible();
    await expect.poll(() => aborted).toContain(rows.slice(0,40).map(w => w.symbol).join(','));
    release.resolve();
    await expect(list(page)).toHaveCount(0);
  } finally { release.resolve(); }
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
    json: { ...file('2330.TW', rows), asOf: { TWSE: '2026-12-12', TPEx: '2026-12-12' } },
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
  await anyRemaining(page); // Deliberately inspect near-expiry books below the new 30-session default.
  await expect(page.getByText(/14 檔可比較 .*價差異常 4/)).toBeVisible();
  await expect(page.locator('.warrant-source')).toContainText('雙邊掛價 18 · 單邊 2');
  await expect(page.getByText(/主檔出表日 上市 2026-12-12 · 上櫃 2026-12-12.*最新掛牌可能尚未納入/)).toBeVisible();
  await expect(page.getByText(/收盤快照 · 報價時間（台北）.*13:30:00$/)).toBeVisible();
  await expect(page.locator('.warrant-source')).toContainText(/更新時間（台北）.*14:00:00/);
  await expect(list(page).first()).toContainText('可交易 2 天');
  await expect(list(page).first()).not.toContainText('含今日交易日');
  await expect(list(page).first()).toContainText('0.010');
  await expect(list(page).first()).toContainText('統一證券');
  await expect(list(page).first()).toContainText('1,234／10');
  await expect(list(page).nth(13)).not.toContainText('價差異常');
  await expect(list(page).nth(14)).toContainText('價差異常');
  await expect(list(page).nth(17)).toContainText('價差異常');
  await expect(list(page).nth(18).locator('.warrant-book dd')).toHaveText(['0.45', '—', '—']);
  await expect(list(page).last().locator('.warrant-book dd')).toHaveText(['—', '0.47', '—']);
  await expect(list(page).getByText('收盤快照')).toHaveCount(0);
  if (info.project.name === 'desktop-chromium') {
    for (const width of [600, 1440]) {
      await page.setViewportSize({ width, height: 958 });
      await list(page).first().scrollIntoViewIfNeeded();
      await page.screenshot({ path: info.outputPath(`pwa-atlas-b13-c-086-${width}.png`), scale: 'css' });
    }
  }
});

test('sorts and filters by actual warrant spreads while keeping good books from a mixed batch', async ({ page }, info) => {
  await site(page, REGULAR);
  if (info.project.name === 'desktop-chromium') await page.setViewportSize({ width: 1440, height: 900 });
  const rows = [
    warrant('066186'), warrant('066187'), warrant('066188'), warrant('066189'),
    warrant('066190', 'call', '2028-04-12'),
  ];
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', rows) }));
  const requests: string[][] = [];
  await page.route('**/functions/v1/market-chart**', route => {
    const symbols = new URL(route.request().url()).searchParams.get('warrantQuotes')?.split(',');
    if (!symbols) return route.fallback();
    requests.push(symbols);
    // The wire fixture intentionally includes a value outside the trusted book type.
    return route.fulfill({ json: { ...reply(REGULAR / 1000, 'regular', {}), results: Object.fromEntries(symbols.map(symbol => [
      symbol, symbol === '066186.TW' ? book(20, 20.20, REGULAR / 1000)
        : symbol === '066187.TW' ? book(1.00, 1.04, REGULAR / 1000)
        : symbol === '066188.TW' ? { ...book(1, 1.03, REGULAR / 1000), bid: 'not-a-price' }
        : symbol === '066189.TW' ? book(0.20, 0.30, REGULAR / 1000)
        : book(0.90, null, REGULAR / 1000),
    ])) } });
  });
  await page.goto('./?page=warrants&symbol=2330.TW');
  const order = page.getByLabel('排序方式');
  const spreadLimit = page.getByLabel('買賣價差率上限');
  await expect(list(page).first()).toHaveAttribute('aria-label', '066186.TW');
  await expect(row(page, '066186.TW').locator('.warrant-book dd')).toHaveText(['20.00', '20.20', '1.00%']);
  await expect(row(page, '066188.TW')).toContainText('無法解析證交所報價');
  await expect(page.getByText(/已查 5／5 · 2 檔可比較 · 1 檔沒有回應/)).toBeVisible();
  await expect(page.getByText('報價來源忙碌，請稍後重試')).toHaveCount(0);

  await order.selectOption({ label: '買賣價差（小到大）' });
  await expect(list(page).first()).toHaveAttribute('aria-label', '066187.TW');
  await expect(row(page, '066187.TW').locator('.warrant-book dd')).toHaveText(['1.00', '1.04', '3.92%']);
  await expect(row(page, '066187.TW').getByText('0.04', { exact: true })).toBeVisible();

  await spreadLimit.selectOption('2');
  await expect(list(page)).toHaveCount(1);
  await expect(list(page).first()).toHaveAttribute('aria-label', '066186.TW');
  await spreadLimit.selectOption('');
  await order.selectOption('trading-end-desc');
  await expect(list(page).first()).toHaveAttribute('aria-label', '066190.TW');
  expect(requests).toHaveLength(1);

  const minimum = page.getByLabel('剩餘可交易天數');
  await expect(minimum.locator('option[value="120"]')).toHaveText('至少 120 個交易日');
  await expect(minimum.locator('option[value="150"]')).toHaveText('至少 150 個交易日');
  await minimum.selectOption('180');
  await expect(list(page)).toHaveCount(1);
  await expect(row(page, '066190.TW').locator('.warrant-session-count')).toHaveText(/可交易 \d+\+ 天（含今日交易日）/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await anyRemaining(page);
  await expect(list(page)).toHaveCount(5);
  if (info.project.name === 'desktop-chromium') await expectCompactTable(page);
});

test('warrants include a proved long-expiry lower bound and stop counting the Taipei session at close', async ({ page }) => {
  const close = Date.parse('2026-12-15T13:30:00+08:00');
  await page.clock.install({ time: close - 60_000 });
  await mockSite(page);
  await mockWarrantCalendar(page);
  await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: file('2330.TW', [
    warrant('066186','call','2028-04-12'),
    warrant('066187','call','2026-12-19'), // invalid Saturday last-trading date
  ]) }));
  await page.goto('./?page=warrants&symbol=2330.TW');
  await expect(row(page, '066186.TW')).toContainText(/可交易 \d+\+ 天（含今日交易日）/);
  await expect(row(page, '066187.TW')).toHaveCount(0);
  await expect(page.getByText('1 檔無法確認符合剩餘交易日門檻，已排除。')).toBeVisible();
  const count = row(page, '066186.TW').locator('.warrant-session-count');
  const before = Number((await count.innerText()).match(/\d+/)?.[0]);
  await page.clock.pauseAt(close - 1_000);
  await page.clock.runFor(61_000);
  await expect(count).toHaveText(`可交易 ${before - 1}+ 天`);
});
