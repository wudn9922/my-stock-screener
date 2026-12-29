import { readFileSync } from 'node:fs';
import { settleLayout } from './layout';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';
import { mockMarketLogin } from './account-fixture';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { dailyBars, mockSite } from './mocks';
import { archives } from './archive-fixture';
import { openStockMenu } from '../e2e/site-helpers';

const marketCalendarFixture = JSON.parse(readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8'));
const archiveRoot = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
async function archived(page: Page, symbol = 'AAPL', staleYear?: number) {
  await mockMarketLogin(page); // market-chart (live quotes, Yahoo fallback) needs a LINE login
  await mockSite(page);
  const bars = dailyBars(symbol, 150);
  const byYear = new Map<number, string[]>();
  for (const bar of bars) {
    const iso = new Date(bar.time*1000).toISOString().slice(0,10), year = Number(iso.slice(0,4));
    if (!byYear.has(year)) byYear.set(year, []);
    byYear.get(year)!.push([iso,bar.open,bar.high,bar.low,bar.close,bar.volume].join(','));
  }
  const requested: string[] = [];
  await page.route(archiveRoot + '**', route => {
    const path = route.request().url().slice(archiveRoot.length); requested.push(path);
    const [pathname, reload] = path.split('?');
    if (path.startsWith('index/') && !pathname!.endsWith('/'+encodeURIComponent(encodeURIComponent(symbol))+'.json')) return route.fulfill({status:404});
    if (path.startsWith('index/')) return route.fulfill({json:archiveIndexFixture(symbol,
      Object.fromEntries([...byYear].map(([year,rows])=>[year,'Date,Open,High,Low,Close,Volume\n'+rows.join('\n')+'\n'])))});
    const year = Number(path.match(/(\d{4})\.csv/)?.[1]);
    const stored = byYear.get(year);
    const rows = year === staleYear && !reload ? stored?.slice(0, -1) : stored;
    return route.fulfill(rows ? { contentType:'text/csv',body:'Date,Open,High,Low,Close,Volume\n'+rows.join('\n')+'\n' } : {status:404});
  });
  return requested;
}

test('a guest viewing 2851.TW during a TW session sees the 12/22 close, not a delayed quote fetched at 12:25', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-23T12:25:06+08:00'));
  await mockSite(page); // deliberately no mockMarketLogin
  await archives(page, ['2851.TW'], () => [42.30, 42.45].map((close, i) => ({
    time: Date.parse(`2026-12-${21 + i}T01:00:00Z`) / 1000, open: close, high: close + 0.1,
    low: close - 0.1, close, volume: 100_000,
  })));
  await page.route('**/functions/v1/market-chart?**', route => route.fulfill({ status: 401 }));
  await page.goto('./?page=chart&symbol=2851.TW');
  const quote = page.getByTestId('header-quote').filter({ visible: true });
  await expect(quote.locator('b')).toHaveText('42.45');
  await expect(quote).toContainText(/0\.15.*0\.35%/);
  const header = page.locator('.ws-header').filter({ visible: true });
  await expect(header.getByTestId('live-time')).toHaveText('昨收 12/22');
  await expect(header).not.toContainText(/延遲報價|即時報價|更新於 12:25/);
  await openStockMenu(page);
  await page.getByTestId('source-info-toggle').click();
  const source = page.getByTestId('source-label');
  await expect(source).toBeVisible();
  await expect(source).toContainText('昨收 12/22');
  await expect(source).toContainText('GitHub 永久封存');
  await expect(source).toContainText('最後 K 棒 2026/12/22');
  await expect(source).not.toContainText(/最新|更新於 12:25/);
});

test('ZTS daily reloads a stale annual CSV without switching away from the archive', async ({ page }) => {
  const requests = await archived(page, 'ZTS', 2026);
  await page.route('**/functions/v1/market-chart?**', route => route.fulfill({ status: 502 }));
  await page.goto('./?page=chart&symbol=ZTS&tf=1D');
  const source = page.getByTestId('source-label');
  await expect(source).toContainText('GitHub 永久封存');
  await expect(source).toContainText('顯示至 2026-10-08 收盤');
  await expect(source).not.toContainText('部分年度暫時無法讀取');
  expect(requests.filter(path => path.startsWith('index/us/ZTS.json?archive-reload='))).toHaveLength(1);
  expect(requests.filter(path => path.startsWith('us/ZTS/2026.csv?archive-reload='))).toHaveLength(1);
});

for (const failure of ['502','timeout','invalid'] as const) test(`C1/C2 archive daily, weekly and monthly survive Yahoo ${failure}`, async ({page}, info) => {
  const archiveRequests = await archived(page);
  const market: string[] = [];
  await page.route('**/functions/v1/market-chart?**', route => {
    market.push(route.request().url());
    if (failure === 'timeout') return route.abort('timedout');
    return route.fulfill(failure === '502' ? {status:502,body:'unavailable'} : {json:{results:{AAPL:{chart:{result:[]}}}}});
  });
  for (const tf of ['1D','1W','1M']) {
    await page.goto(`./?page=chart&symbol=AAPL&tf=${tf}`);
    await expect(page.getByTestId('chart')).toBeVisible();
    await expect(page.locator('.chart-loading.error')).toHaveCount(0);
    const source = page.locator('[data-testid="source-label"]');
    await expect(source).toContainText('GitHub 永久封存');
    await expect(source).toContainText('即時報價暫時無法取得，顯示至 2026-10-08 收盤');
    await expect(page.getByTestId('archive-availability')).toBeVisible();
    await settleLayout(page);
    const notice=(await page.getByTestId('archive-availability').boundingBox())!, chart=(await page.getByTestId('chart').boundingBox())!;
    expect(notice.width).toBeGreaterThanOrEqual(chart.width*0.9);
    expect(notice.y+notice.height).toBeLessThanOrEqual(chart.y+1);
    expect(chart.height).toBeGreaterThan(200);
    expect(await page.locator('#main').evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(0);
    if (tf==='1D' && failure==='502') await page.screenshot({path:info.outputPath('archive-offline-chart.png')});
  }
  expect(market.some(url=>new URL(url).searchParams.get('symbol')==='AAPL'
    && new URL(url).searchParams.get('interval')==='1d' && new URL(url).searchParams.get('range')==='5y')).toBe(false);
  expect(archiveRequests).not.toContain('manifest.json');
  expect(archiveRequests.filter(path=>path==='index/us/AAPL.json')).toHaveLength(3); // one per independent navigation of this symbol
});

test('C2 intraday failure explains the cause and offers daily archive recovery', async ({page}) => {
  await archived(page);
  await page.route('**/functions/v1/market-chart?**', route=>route.fulfill({status:502}));
  await page.goto('./?page=chart&symbol=AAPL&tf=5m');
  await expect(page.locator('.chart-loading.error')).toContainText('502');
  await page.getByRole('button',{name:'改看日 K',exact:true}).click();
  await expect(page.locator('.chart-loading.error')).toHaveCount(0);
  await expect(page.locator('[data-testid="source-label"]')).toContainText('GitHub 永久封存');
});

test('S&P 500 daily headline distinguishes the archive session from a newer NY quote, independent of fetch time', async ({ page }) => {
  const symbol = '^GSPC';
  await page.clock.setFixedTime(new Date('2026-12-11T18:13:49Z'));
  await mockMarketLogin(page);
  await mockSite(page);
  const csv = 'Date,Open,High,Low,Close,Volume\n2026-12-09,7220,7260,7210,7258.07,75000\n2026-12-10,7050,7100,7040,7046.57,65000\n';
  await page.route(archiveRoot + '**', route => {
    const path = decodeURIComponent(decodeURIComponent(new URL(route.request().url()).pathname));
    if (path.endsWith('/index/us/^GSPC.json')) return route.fulfill({ json: archiveIndexFixture(symbol, { 2026: csv }) });
    if (path.endsWith('/us/^GSPC/2026.csv')) return route.fulfill({ contentType: 'text/csv', body: csv });
    return route.fallback();
  });
  let release!: () => void;
  const gate = new Promise<void>(ok => { release = ok; });
  await page.route('**/functions/v1/market-chart?**', async route => {
    const symbols = new URL(route.request().url()).searchParams.get('quotes')?.split(',');
    if (!symbols?.includes(symbol)) return route.fallback();
    await gate;
    const us = (at: string) => Date.parse(at) / 1000;
    const payload = { chart: { result: [{ meta: { symbol, exchangeTimezoneName: 'America/New_York', currency: 'USD',
      regularMarketPrice: 7110.71, regularMarketTime: us('2026-12-11T18:13:42Z') },
      timestamp: ['2026-12-09','2026-12-10','2026-12-11'].map(d => us(d+'T14:30:00Z')),
      indicators: { quote: [{ open: [7220,7050,7035.73], high: [7260,7100,7124.74], low: [7210,7040,7029.13],
        close: [7258.07,7046.57,7110.71], volume: [75000,65000,80000] }] } }] } };
    return route.fulfill({ json: { results: { [symbol]: payload }, errors: {} } });
  });
  await page.goto('./?page=chart&symbol=%5EGSPC&tf=1D');
  const header = page.getByTestId('header-quote'), status = page.getByTestId('live-time');
  try {
    await expect(header.locator('b')).toHaveText(/7,?046\.57/);
    await expect(status).toContainText('封存收盤 2026/12/10 紐約');
  } finally { release(); }
  await expect(header.locator('b')).toHaveText(/7,?110\.71/);
  await expect(header).toContainText('0.91%');
  await expect(status).toContainText('2026/12/11 13:13:42 紐約');
  await expect(page.getByTestId('source-label')).toContainText('Yahoo');
});


test('C8: the Taiwan index legend distinguishes source units from TPEx shares', async ({ page }, info) => {
  await page.clock.setFixedTime(new Date('2026-12-17T14:00:00+08:00'));
  await mockMarketLogin(page);
  await mockSite(page);
  await archives(page, ['^TWII', '^TWOII'], symbol => ['2026-12-15', '2026-12-16'].map((day, index) => {
    const close = symbol === '^TWII' ? [36102.06, 36866.52][index]! : [280.77, 290.92][index]!;
    return { time: Date.parse(day + 'T01:00:00Z') / 1000, open: close - 0.5, high: close + 1, low: close - 1,
      close, volume: symbol === '^TWII' ? 4723000 : 991841000 };
  }));
  await page.route('**/functions/v1/market-chart?**', route => route.fulfill({ status: 503 }));
  for (const [symbol, label, text] of [
    ['^TWII', '成交量（參考）', '4,723,000 單位'],
    ['^TWOII', '成交量', '991,841 張'],
  ] as const) {
    await page.goto('./?page=chart&symbol=' + encodeURIComponent(symbol) + '&tf=1D');
    await page.mouse.move(0, 0);
    await expect(page.getByTestId('source-label')).toContainText('顯示至 2026-12-16 收盤');
    const legend = page.locator('[data-legacy-volume]');
    await expect(legend.locator('.indicator-name')).toHaveText(label);
    if (symbol === '^TWII') await expect(legend.locator('.indicator-name')).toHaveAttribute('title', /未轉成股或張/);
    await expect(legend.locator('[data-volume-value]')).toHaveText(text);
    if (symbol === '^TWOII') {
      await expect(legend.locator('[data-volume-average]')).toHaveText('—');
      await expect(legend.locator('[data-volume-average]')).toHaveAttribute('title', /20 個交易日.*同口徑/);
    }
    await info.attach(symbol + '-volume-scope.png', { body: await page.screenshot(), contentType: 'image/png' });
  }
});

test('C13: a TPEx stock with explicit no-trade history keeps its last traded reference', async ({ page }, info) => {
  const symbol = '4804.TWO';
  await page.clock.setFixedTime(new Date('2026-12-17T14:00:00+08:00'));
  await mockMarketLogin(page);
  await mockSite(page);
  await archives(page, [symbol], () => ['2026-04-13', '2026-12-14', '2026-12-15', '2026-12-16'].map((day, index) => {
    const close = index ? 3.27 : 3.6;
    return { time: Date.parse(day + 'T01:00:00Z') / 1000, open: close, high: close, low: close,
      close, volume: index ? 0 : 9000 };
  }));
  await page.route('**/functions/v1/market-chart?**', route => route.fulfill({ status: 503 }));
  await page.goto('./?page=chart&symbol=' + symbol + '&tf=1D');
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('3.60');
  await expect(page.getByRole('link', { name: '櫃買中心停止買賣公告' })).toHaveAttribute('href', /11502024351/);
  await expect(page.getByText('曾公告停止買賣', { exact: false }).first()).toContainText('2026/04/13');
  await info.attach('suspension-chart.png', { body: await page.screenshot(), contentType: 'image/png' });
});

test('a visitor\'s financials header shows the dated archived close, and says so when there is none', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-09T02:00:00Z'));
  await mockSite(page);
  await archives(page, ['2330.TW']);
  const market: string[] = [];
  page.on('request', request => { if (request.url().includes('/functions/v1/market-chart')) market.push(request.url()); });
  await page.goto('./?page=financials&symbol=2330.TW');
  const quote = page.getByTestId('financials-header-quote');
  const [previous, last] = dailyBars('2330.TW').slice(-2);
  await expect(quote.locator('strong')).toHaveText(last!.close.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  await expect(quote).toContainText(`${Math.abs((last!.close / previous!.close - 1) * 100).toFixed(2)}%`);
  await expect(quote.locator('small')).toHaveText('收盤 10/08');
  await expect(quote.locator('small')).toHaveAttribute('title', '日 K 封存收盤 2026-10-08，非即時報價');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  await page.goto('./?page=financials&symbol=2317.TW');
  await expect(quote).toHaveText('報價暫未取得');
  expect(market).toEqual([]);
});

for (const [symbol, day] of [['4304.TWO', '2026-12-04'], ['INTZ', '2026-11-04']] as const) {
  test(`guest daily stock header distinguishes a long-held ${symbol} from a fresh close`, async ({ page }) => {
    await page.clock.setFixedTime(new Date('2026-12-23T10:00:00Z'));
    await mockSite(page);
    await page.route('**/report/market-calendar.json', route => route.fulfill({ json: marketCalendarFixture }));
    await archives(page, [symbol], () => [2, 1, 0].map((prior, i) => ({
      time: Date.parse(day + 'T01:00:00Z') / 1000 - prior * 86400,
      open: 11 + i, high: 12 + i, low: 10 + i, close: 11 + i, volume: i === 2 ? 0 : 10000,
    })));
    await page.route('**/functions/v1/market-chart?**', route => route.fulfill({ status: 401 }));
    await page.goto('./?page=chart&symbol=' + symbol + '&tf=1D');
    const status = page.locator('.ws-header').filter({ visible: true }).getByTestId('live-time');
    await expect(status).toContainText('資料停在 ' + day.slice(5).replace('-', '/'));
    await expect(status).not.toContainText(/已收盤|已下市/);
  });
}
