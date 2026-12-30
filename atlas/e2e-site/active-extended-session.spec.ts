import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockDeviceAccount } from './account-fixture';
import { archives, openListActions } from './archive-fixture';
import { directory, mockSite, yahooChart } from './mocks';
import calendar from '../tests/fixtures/market-calendar.json' with { type: 'json' };

const sec = (iso: string) => Date.parse(iso) / 1000;
const pre = '2026-12-16T12:35:30Z'; // 20:35 Taipei, 07:35 New York
const post = '2026-12-17T00:30:30Z';
type Ticker = 'NVDA' | 'ANT';

async function setup(page: Page, symbol: Ticker, when = pre) {
  await page.clock.install({ time: new Date(when) });
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
  await page.route('**/atlas/symbols/directory.json', route => route.fulfill({
    json: { ...directory, items: [...directory.items, ['ANT', 'Anthropic, PBC', 'NASDAQ']] },
  }));
  await page.route('**/report/trending-stocks.json', route => route.fulfill({
    json: { version: 1, source: 'line', fetchedAt: when, sentAt: when, symbols: [symbol] },
  }));
  await page.route('**/report/extended-quotes/*.json', route => symbol === 'ANT'
    ? route.fulfill({ status: 404 })
    : route.fulfill({ json: { version: 1, symbol, source: 'Nasdaq', checkedAt: '2026-12-16T01:00:00Z',
      pre: { status: 'unavailable' }, post: { status: 'ok', price: 117.76, asOf: '2026-12-16T00:59:00Z' } } }));
  const polls: string[] = [];
  const regular = symbol === 'NVDA' ? 119.22 : when === pre ? 129.22 : 131.4;
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    const value = yahooChart(symbol, '1d'), row = value.chart.result[0]!;
    if (params.get('interval') === '1m' && params.get('prepost') === '1') {
      polls.push(params.get('symbol')!);
      // Replay of Yahoo's timestamped 12/16 minute values. No volume means no verified trade.
      const prices = when === post ? [132.7507] : symbol === 'ANT' ? [134.74, 134.8] : [121.15, 121.2];
      const close = prices.slice(0, polls.length);
      row.timestamp = close.map((_, i) => sec(when) - 30 + 60 * i);
      Object.assign(row.meta, { dataGranularity: '1m', hasPrePostMarketData: true, exchangeTimezoneName: 'America/New_York' });
      row.indicators.quote = [{ open: close, high: close.map(p => p + 0.1), low: close.map(p => p - 0.1), close, volume: close.map(() => 0) }];
      return route.fulfill({ json: value });
    }
    if (params.get('symbol') !== symbol && !params.has('quotes')) return route.fallback();
    const days = when === pre ? ['2026-12-14', '2026-12-15'] : ['2026-12-15', '2026-12-16'];
    row.timestamp = days.map(d => sec(d + 'T14:30:00Z'));
    Object.assign(row.meta, { regularMarketPrice: regular, regularMarketTime: sec(days[1] + 'T21:00:00Z') });
    row.indicators.quote = [{ open: [119, regular], high: [120, regular + 1], low: [115, regular - 1], close: [119, regular], volume: [100, 200] }];
    return route.fulfill({ json: params.has('quotes') ? { results: { [symbol]: value }, errors: {} } : value });
  });
  return { polls, regular };
}

for (const path of ['LINE 熱門', '我的清單', '搜尋'] as const) {
  test(`active US session: ${path} opens the same live premarket path, retaining the regular close`, async ({ page }) => {
    const symbol = path === 'LINE 熱門' ? 'NVDA' : 'ANT';
    const { polls, regular } = await setup(page, symbol);
    await page.goto('./?page=watchlist');
    const board = page.getByRole('region', { name: '自選行情' });
    await expect(board).toBeVisible();
    if (path === '搜尋') {
      if (await page.locator('.site-tabbar').isVisible()) await page.getByRole('button', { name: '搜尋股票', exact: true }).click();
      const input = page.getByRole('combobox', { name: '搜尋股票', exact: true });
      await input.fill('ANT');
      await page.getByRole('option', { name: /ANT.*Anthropic/ }).first().click();
    } else {
      if (path === '我的清單') {
        await openListActions(page);
        await page.getByRole('button', { name: '建立手動清單', exact: true }).click();
        await page.getByRole('textbox', { name: '手動清單名稱' }).fill('延長盤測試');
        await page.getByRole('combobox', { name: '手動清單市場' }).selectOption('US');
        await page.getByRole('textbox', { name: '手動清單股票' }).fill(symbol);
        await page.getByRole('button', { name: '儲存手動清單', exact: true }).click();
      }
      await expect(board.getByRole('button', { name: path, exact: true })).toHaveAttribute('aria-pressed', 'true');
      const row = board.locator('.wb-row').first();
      await expect(row).not.toContainText('117.76');
      await row.click();
    }
    const label = page.getByTestId('extended-quotes-toggle');
    await expect(label).toContainText(symbol === 'NVDA' ? '盤前參考 121.15' : '盤前參考 134.74');
    await expect(label).toContainText('07:35 紐約');
    await expect(page.getByTestId('header-quote').locator('b')).toHaveText(regular.toFixed(2));
    expect(polls).toEqual([symbol]);
    await page.clock.fastForward(61_000);
    await expect(label).toContainText(symbol === 'NVDA' ? '121.20' : '134.80');
    await expect(label).toContainText('07:36 紐約');
    expect(polls).toEqual([symbol, symbol]);
    await label.click();
    await expect(page.getByRole('region', { name: '盤前盤後報價' })).toContainText('非確認成交');
  });
}

test('active US session: ANT post reference is never a regular close or a confirmed price badge', async ({ page }) => {
  await setup(page, 'ANT', post);
  await page.goto('./?page=chart&symbol=ANT');
  const label = page.getByTestId('extended-quotes-toggle');
  await expect(label).toContainText('盤後參考 132.75');
  await expect(label).toContainText('19:30 紐約');
  await expect(label).not.toHaveClass(/with-post-axis/);
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('131.40');
});

test('an outage in the current premarket can only expose yesterday’s post as history', async ({ page }) => {
  await setup(page, 'NVDA');
  await page.route('**/market-chart**', route => new URL(route.request().url()).searchParams.get('interval') === '1m'
    ? route.fulfill({ status: 503 }) : route.fallback());
  await page.goto('./?page=chart&symbol=NVDA');
  const label = page.getByTestId('extended-quotes-toggle');
  await expect(label).toHaveText('盤前待更新 · 查看歷史');
  await expect(label).not.toHaveClass(/with-post-axis/);
  await label.click();
  const details = page.getByRole('region', { name: '盤前盤後報價' });
  await expect(details).toContainText('117.76 USD');
  await expect(details).toContainText('12/15 19:59');
  await expect(details).toContainText('非目前時段');
});

for (const signedOut of [true, false]) {
  test(`NVDA labels the Dec 28 post trade while the Dec 24 daily close is shown (signedOut=${signedOut})`, async ({ page }) => {
    // The owner's Taipei midday example. Both timestamps are still Dec 28 in New York.
    const when = '2026-12-29T04:28:00Z';
    await page.clock.install({ time: new Date(when) });
    if (!signedOut) await mockDeviceAccount(page);
    await mockSite(page);
    await archives(page, ['NVDA'], () => [
      { time: sec('2026-12-23T14:30:00Z'), open: 140, high: 143, low: 138, close: 140.86, volume: 100 },
      { time: sec('2026-12-24T14:30:00Z'), open: 141, high: 142, low: 139, close: 141.83, volume: 200 },
    ]);
    await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
    await page.route('**/report/extended-quotes/NVDA.json', route => route.fulfill({ json: {
      version: 1, symbol: 'NVDA', checkedAt: when, source: 'Yahoo 延長時段報價快照（非即時）',
      pre: { status: 'unavailable' },
      post: { status: 'ok', price: 141.81, asOf: '2026-12-29T00:59:58Z' },
    } }));
    let protectedRequests = 0;
    await page.route('**/market-chart**', route => {
      protectedRequests++;
      return route.fulfill({ status: signedOut ? 401 : 503 });
    });
    await page.goto('./?page=chart&symbol=NVDA');
    const regular = page.getByTestId('header-quote');
    await expect(regular).toHaveAttribute('title', '紐約交易日 2026-12-24 收盤');
    await expect(regular.locator('b')).toHaveText('141.83');
    const line = page.getByTestId('extended-quotes-toggle');
    await expect(line).toHaveText(`盤後${signedOut ? '快照' : ''} 141.81（12/28 19:59 紐約） · 12/28 收盤尚未載入`);
    await expect(page.getByText('盤後價需登入才會即時更新')).toHaveCount(signedOut ? 1 : 0);
    const box = (await line.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width);
    if (signedOut) expect(protectedRequests).toBe(0);
  });
}

test('an early premarket public snapshot reaches a guest NVDA chart without protected requests', async ({ page }) => {
  const when = '2026-12-24T10:57:00Z';
  await page.clock.install({ time: new Date(when) });
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
  let protectedRequests = 0;
  await page.route('**/market-chart**', route => { protectedRequests++; return route.fulfill({ status: 401 }); });
  await page.route('**/report/extended-quotes/NVDA.json', route => route.fulfill({ json: {
    version: 1, symbol: 'NVDA', checkedAt: '2026-12-24T09:37:10Z', source: 'Yahoo 延長時段報價快照（非即時）',
    pre: { status: 'ok', price: 142.13, asOf: '2026-12-24T09:36:00Z' },
    post: { status: 'ok', price: 139.545, asOf: '2026-12-24T00:59:58Z' },
  } }));
  await page.goto('./?page=chart&symbol=NVDA');
  const label = page.getByTestId('extended-quotes-toggle');
  await expect(label).toContainText('盤前快照 142.13（04:36 紐約）');
  await label.click();
  const details = page.getByRole('region', { name: '盤前盤後報價', exact: true });
  await expect(details).toContainText('12/23 19:59');
  await expect(details).toContainText('歷史最近可用報價，非目前時段');
  expect(protectedRequests).toBe(0);
});

test('signed-in chart shows the timestamped current premarket while minute bars are still on yesterday', async ({ page }) => {
  await setup(page, 'NVDA');
  await page.route('**/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('interval') !== '1m' || params.get('prepost') !== '1') return route.fallback();
    const raw = yahooChart('NVDA', '1m'), row = raw.chart.result[0]!;
    row.timestamp = [sec('2026-12-15T12:22:00Z'), sec('2026-12-16T00:59:00Z')];
    row.indicators.quote = [{ open: [118, 117], high: [118, 117], low: [118, 117], close: [118, 117], volume: [50, 20] }];
    Object.assign(row.meta, { preMarketPrice: 126.32, preMarketTime: sec('2026-12-16T12:34:00Z') });
    return route.fulfill({ json: raw });
  });
  await page.goto('./?page=chart&symbol=NVDA');
  const label = page.getByTestId('extended-quotes-toggle');
  await expect(label).toContainText('盤前 126.32');
  await expect(label).toContainText('07:34 紐約');
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('119.22');
});

test('a direct guest ANT chart accepts a retained post trade when the delayed calendar arrives', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-17T08:01:00Z') });
  await mockSite(page);
  let releaseCalendar!: () => void;
  const calendarReady = new Promise<void>(resolve => { releaseCalendar = resolve; });
  await page.route('**/report/market-calendar.json', async route => {
    await calendarReady;
    return route.fulfill({ json: calendar });
  });
  await page.route('**/report/extended-quotes/ANT.json', route => route.fulfill({
    json: {
      version: 1, symbol: 'ANT', source: 'Nasdaq', checkedAt: '2026-12-17T08:00:00Z',
      pre: { status: 'unavailable' },
      post: { status: 'ok', price: 133.38, asOf: '2026-12-17T00:59:53Z' },
    },
  }));
  const request = page.waitForRequest('**/report/market-calendar.json');
  try {
    await page.goto('./?page=chart&symbol=ANT', { waitUntil: 'domcontentloaded' });
    const label = page.getByTestId('extended-quotes-toggle');
    await expect(label).toHaveText('查看歷史延長時段報價');
    await request;
    releaseCalendar();
    await expect(label).toContainText('盤後快照 133.38');
    await expect(label).toContainText('19:59 紐約');
  } finally { releaseCalendar(); }
});

test('the visible watchlist receives distinct post trades across UTC midnight without waking the regular feed', async ({ page }) => {
  const beforeMidnight = '2026-12-16T23:59:30Z';
  await setup(page, 'ANT', beforeMidnight);
  const polls: string[] = [];
  let regularBatch = 0;
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('interval') !== '1m' || params.get('prepost') !== '1') {
      if (params.has('quotes')) regularBatch++;
      return route.fallback();
    }
    const symbol = params.get('symbol')!;
    polls.push(symbol);
    const chart = yahooChart('ANT', '1m');
    const row = chart.chart.result[0]!;
    row.timestamp = [sec('2026-12-16T23:59:00Z'), sec('2026-12-17T00:00:00Z')].slice(0, polls.length);
    const price = [132.75, 133.38].slice(0, polls.length);
    row.indicators.quote = [{ open: price, high: price, low: price, close: price, volume: price.map(() => 10) }];
    return route.fulfill({ json: chart });
  });
  await page.goto('./?page=watchlist');
  const row = page.locator('.wb-row').first();
  const extended = row.getByTestId('board-extended-quote');
  await expect(extended).toContainText('盤後 132.75');
  await expect.poll(() => regularBatch).toBeGreaterThan(0);
  const initial = regularBatch;
  await page.clock.fastForward(61_000);
  await expect(extended).toContainText('盤後 132.75');
  expect(polls).toEqual(['ANT']);
  await page.clock.fastForward(240_000);
  await expect(extended).toContainText('盤後 133.38');
  await expect(extended).toHaveAttribute('title', /19:00紐約/);
  expect(polls).toEqual(['ANT', 'ANT']);
  expect(regularBatch).toBe(initial);
});

test('a guest watchlist shows a public post snapshot without starting protected polling', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-16T23:59:30Z') });
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
  await page.route('**/report/trending-stocks.json', route => route.fulfill({
    json: { version: 1, source: 'line', fetchedAt: '2026-12-16T23:50:00Z', sentAt: '2026-12-16T23:50:00Z', symbols: ['ANT'] },
  }));
  let protectedRequests = 0;
  await page.route('**/market-chart**', route => {
    protectedRequests++;
    return route.fulfill({ status: 401 });
  });
  await page.route('**/report/extended-quotes/ANT.json', route => route.fulfill({
    json: { version: 1, symbol: 'ANT', source: 'Nasdaq', checkedAt: '2026-12-16T23:59:00Z',
      pre: { status: 'unavailable' }, post: { status: 'ok', price: 132.75, asOf: '2026-12-16T23:58:00Z' } },
  }));
  await page.goto('./?page=watchlist');
  const row = page.getByRole('link', { name: /ANT.*行情，開啟個股/ });
  const price = row.getByTestId('board-extended-quote');
  await expect(price).toContainText('盤後快照 132.75');
  await expect(price).toHaveAttribute('title', /18:58紐約/);
  await expect(page.locator('.wb-list-notes')).toContainText('盤後價需登入才會即時更新');
  await expect(row.getByText('盤後價需登入才會即時更新')).toHaveCount(0);
  await expect(row).toHaveAccessibleName(/盤後價需登入才會即時更新/);
  await page.clock.fastForward(61_000);
  await expect(price).toContainText('盤後快照 132.75');
  expect(protectedRequests).toBe(0);
});

test('a guest chart refreshes only the public snapshot on the visible five-minute cycle', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-16T23:59:30Z') });
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
  let snapshots = 0;
  let protectedRequests = 0;
  await page.route('**/market-chart**', route => {
    protectedRequests++;
    return route.fulfill({ status: 401 });
  });
  await page.route('**/report/extended-quotes/ANT.json', route => {
    snapshots++;
    return route.fulfill({ json: {
      version: 1, symbol: 'ANT', source: 'Nasdaq', checkedAt: '2026-12-16T23:59:00Z',
      pre: { status: 'unavailable' },
      post: { status: 'ok', price: snapshots === 1 ? 132.75 : 133.38,
        asOf: snapshots === 1 ? '2026-12-16T23:58:00Z' : '2026-12-17T00:04:00Z' },
    } });
  });
  await page.goto('./?page=chart&symbol=ANT');
  const label = page.getByTestId('extended-quotes-toggle');
  await expect(label).toContainText('盤後快照 132.75');
  await expect(page.getByText('盤後價需登入才會即時更新')).toBeVisible();
  await expect(label).not.toHaveClass(/with-post-axis/);
  await page.clock.fastForward(301_000);
  await expect(label).toContainText('盤後快照 133.38');
  await expect(label).toContainText('19:04 紐約');
  expect(snapshots).toBe(2);
  expect(protectedRequests).toBe(0);
});

test('watchlist quotes and their Taiwan timestamp are contained inside the row', async ({ page }, info) => {
  if (info.project.name !== 'desktop-chromium') await page.setViewportSize({ width: 390, height: 844 });
  await setup(page, 'ANT', post);
  await page.goto('./?page=watchlist');
  const row = page.locator('.wb-row').first();
  const extended = row.getByTestId('board-extended-quote');
  await expect(extended).toContainText('132.75');
  const quote = row.locator('.wb-quote');
  const date = quote.locator('.wb-quote-date');
  const change = quote.locator('.wb-change');
  const time = extended.locator('time');
  await expect(date).toHaveText('日線 12/16');
  await expect(change).toContainText('%');
  await expect(time).toHaveText('12/17 08:30 台北');
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  const rects = await row.evaluate(el => {
    const selectors = [
      '.wb-quote', '.wb-quote > b', '.wb-quote-date', '.wb-change',
      '.wb-extended-value', '.wb-extended-time',
    ];
    const shell = el.getBoundingClientRect();
    return selectors.map(selector => {
      const child = el.querySelector(selector)!.getBoundingClientRect();
      return {
        selector, top: child.top - shell.top, bottom: shell.bottom - child.bottom,
        left: child.left - shell.left, right: shell.right - child.right,
      };
    });
  });
  for (const { selector, top, bottom, left, right } of rects) {
    expect(top, selector + ' top inset').toBeGreaterThanOrEqual(3);
    expect(bottom, selector + ' bottom inset').toBeGreaterThanOrEqual(3);
    expect(left, selector + ' left inset').toBeGreaterThanOrEqual(0);
    expect(right, selector + ' right inset').toBeGreaterThanOrEqual(0);
  }
  const regularPrice = rects.find(item => item.selector === '.wb-quote > b')!;
  expect(regularPrice.top).toBeGreaterThanOrEqual(4);
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBe(0);
});


test('visible LINE watchlist rows pace one shared protected extended request at a time', async ({ page }) => {
  const at = '2026-12-17T00:15:30Z';
  const tickers = ['ANT', 'NVDA', 'AAPL', 'MSFT', 'META'];
  await setup(page, 'ANT', at);
  await page.route('**/report/trending-stocks.json', route => route.fulfill({
    json: { version: 1, source: 'line', fetchedAt: at, sentAt: at, symbols: tickers },
  }));
  const polls: string[] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('interval') !== '1m' || params.get('prepost') !== '1') return route.fallback();
    const symbol = params.get('symbol')!;
    polls.push(symbol);
    const value = yahooChart(symbol, '1m'), row = value.chart.result[0]!;
    row.timestamp = [Math.floor(Date.parse(at) / 1000) - 30];
    row.indicators.quote = [{ open: [132.75], high: [132.75], low: [132.75], close: [132.75], volume: [20] }];
    return route.fulfill({ json: value });
  });
  // The account is reverified every virtual minute. Waiting for a momentarily empty
  // request set races a fetch whose promise has not reached the network yet: the
  // next jump can abort that grant (15s timeout), then cancel the rotating quote.
  const advanceToRefresh = async (ms: number) => {
    const grant = page.waitForResponse(response => response.url().endsWith('/functions/v1/user-settings')
      && response.request().method() === 'POST' && response.request().postDataJSON()?.action === 'access.get');
    await page.clock.fastForward(ms);
    const response = await grant;
    expect(response.status()).toBe(200);
    expect(await response.finished()).toBeNull();
  };
  await page.goto('./?page=watchlist');
  const rows = page.getByRole('list', { name: '自選行情列表' }).locator('.wb-row');
  await expect(rows).toHaveCount(5);
  await expect.poll(() => polls).toEqual(['ANT']);
  await expect(rows.first().getByTestId('board-extended-quote')).toContainText('132.75');
  // One shared list request roughly every three minutes in the postmarket, whatever the row count.
  await advanceToRefresh(60_000);
  expect(polls).toEqual(['ANT']);
  await advanceToRefresh(60_000);
  await page.clock.fastForward(31_000);
  expect(polls).toEqual(['ANT']);
  await advanceToRefresh(29_000);
  await expect.poll(() => polls.length).toBe(2);
  expect(polls[1]).not.toBe('ANT');
  const updatedRows = rows.filter({ has: page.getByTestId('board-extended-quote').filter({ hasText: '132.75' }) });
  await expect(updatedRows).toHaveCount(2);
  await advanceToRefresh(60_000);
  await advanceToRefresh(60_000);
  expect(polls).toHaveLength(2);
  await advanceToRefresh(60_000);
  await expect.poll(() => polls.length).toBe(3);
  await expect(updatedRows).toHaveCount(3);
  expect(new Set(polls).size).toBe(3);
});

test('visible public snapshots do not poll after the New York extended session ends', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-17T00:56:00Z') });
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
  let snapshots = 0, protectedRequests = 0;
  await page.route('**/market-chart**', route => { protectedRequests++; return route.fulfill({ status: 401 }); });
  await page.route('**/report/extended-quotes/ANT.json', route => {
    snapshots++;
    return route.fulfill({ json: { version: 1, symbol: 'ANT', source: 'Nasdaq', checkedAt: '2026-12-17T00:55:00Z',
      pre: { status: 'unavailable' }, post: { status: 'ok', price: 133.38, asOf: '2026-12-17T00:54:00Z' } } });
  });
  await page.goto('./?page=chart&symbol=ANT');
  await expect(page.getByTestId('extended-quotes-toggle')).toContainText('盤後快照 133.38');
  expect(snapshots).toBe(1);
  await page.clock.fastForward(16 * 60_000);
  expect(snapshots).toBe(1);
  expect(protectedRequests).toBe(0);
});

test('a visible guest starts early-close public snapshots after the calendar recovers without a focus event', async ({ page }) => {
  const day = '2026-12-16';
  const early = { ...calendar, markets: { ...calendar.markets, US: { ...calendar.markets.US, sessions: {
    ...calendar.markets.US.sessions, [day]: { open: sec(day + 'T14:30:00Z'), close: sec(day + 'T18:00:00Z'), earlyClose: true },
  } } } };
  await page.clock.install({ time: new Date(day + 'T17:50:00Z') }); // 12:50 New York
  await mockSite(page);
  let calendars = 0, snapshots = 0, protectedRequests = 0;
  await page.route('**/report/market-calendar.json', route => ++calendars === 1
    ? route.fulfill({ status: 503 }) : route.fulfill({ json: early }));
  await page.route('**/market-chart**', route => { protectedRequests++; return route.fulfill({ status: 401 }); });
  await page.route('**/report/extended-quotes/ANT.json', route => {
    const observations = [
      { price: 132.75, asOf: '2026-12-15T21:50:00Z' },
      { price: 133.38, asOf: day + 'T18:00:00Z' },
      { price: 134.12, asOf: day + 'T18:04:30Z' },
    ];
    const observation = observations[Math.min(snapshots++, observations.length - 1)]!;
    return route.fulfill({ json: { version: 1, symbol: 'ANT', source: 'Nasdaq', checkedAt: observation.asOf,
      pre: { status: 'unavailable' }, post: { status: 'ok', ...observation } } });
  });
  await page.goto('./?page=chart&symbol=ANT');
  const label = page.getByTestId('extended-quotes-toggle');
  await expect(label).toContainText('查看歷史延長時段報價');
  expect(calendars).toBe(1);
  expect(snapshots).toBe(1);
  await page.clock.fastForward(2 * 60_000);
  await expect.poll(() => calendars).toBe(2);
  expect(snapshots).toBe(1);
  await page.clock.fastForward(7 * 60_000);
  await expect(label).toContainText('查看歷史延長時段報價');
  expect(snapshots).toBe(1);
  await page.clock.fastForward(61_000); // 13:00 ET: no visibility/focus or other interaction
  await expect(label).toContainText('盤後快照 133.38');
  expect(snapshots).toBe(2);
  await page.clock.fastForward(301_000);
  await expect(label).toContainText('盤後快照 134.12');
  await expect(label).not.toHaveClass(/with-post-axis/);
  expect(snapshots).toBe(3);
  expect(protectedRequests).toBe(0);
});

test('a verified New York holiday does not refresh public quotes at weekday fallback times', async ({ page }) => {
  const day = '2026-12-16';
  const sessions = Object.fromEntries(Object.entries(calendar.markets.US.sessions).filter(([date]) => date !== day));
  const holiday = { ...calendar, markets: { ...calendar.markets, US: { ...calendar.markets.US, sessions } } };
  await page.clock.install({ time: new Date(day + 'T17:50:00Z') });
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: holiday }));
  let snapshots = 0, protectedRequests = 0;
  await page.route('**/market-chart**', route => { protectedRequests++; return route.fulfill({ status: 401 }); });
  await page.route('**/report/extended-quotes/ANT.json', route => {
    snapshots++;
    return route.fulfill({ json: { version: 1, symbol: 'ANT', source: 'Nasdaq', checkedAt: '2026-12-15T21:50:00Z',
      pre: { status: 'unavailable' }, post: { status: 'ok', price: 132.75, asOf: '2026-12-15T21:50:00Z' } } });
  });
  await page.goto('./?page=chart&symbol=ANT');
  const label = page.getByTestId('extended-quotes-toggle');
  // The last real trade remains readable as a dated snapshot through the holiday.
  await expect(label).toContainText('盤後快照 132.75（12/15 16:50 紐約）');
  expect(snapshots).toBe(1); // retained history on entry only
  await page.clock.fastForward(4 * 60 * 60_000); // crosses the ordinary 16:00 ET fallback
  await expect(label).toContainText('盤後快照 132.75（12/15 16:50 紐約）');
  expect(snapshots).toBe(1);
  expect(protectedRequests).toBe(0);
});

test('batch45: the signed-in five-stock board distinguishes pending rows from an empty premarket response', async ({ page }, info) => {
  const at = '2026-12-30T12:31:00Z'; // 07:31 in New York
  const symbols = ['OKTA', 'PANW', 'CSCO', 'CRWD', 'S'];
  await page.setViewportSize({ width: 390, height: 844 });
  await setup(page, 'ANT', at);
  await page.route('**/report/trending-stocks.json', route => route.fulfill({
    json: { version: 1, source: 'line', fetchedAt: at, sentAt: at, symbols },
  }));
  const attempts: string[] = [];
  function daily(symbol: string) {
    const data = yahooChart(symbol, '1d'), row = data.chart.result[0]!;
    row.timestamp = ['2026-12-28', '2026-12-29'].map(day => sec(day + 'T14:30:00Z'));
    row.indicators.quote = [{ open: [240, 242], high: [244, 245], low: [238, 240], close: [240, 242.5], volume: [100, 200] }];
    Object.assign(row.meta, { regularMarketPrice: 242.5, regularMarketTime: sec('2026-12-29T21:00:00Z') });
    return data;
  }
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.has('quotes')) return route.fulfill({ json: { results: Object.fromEntries(symbols.map(s => [s, daily(s)])), errors: {} } });
    const symbol = params.get('symbol')!;
    if (!symbols.includes(symbol)) return route.fallback();
    if (params.get('interval') !== '1m' || params.get('prepost') !== '1') return route.fulfill({ json: daily(symbol) });
    attempts.push(symbol);
    const data = yahooChart(symbol, '1m'), row = data.chart.result[0]!;
    row.timestamp = symbol === 'OKTA' ? [sec(at) - 60] : [];
    row.indicators.quote = symbol === 'OKTA' ? [{ open: [251], high: [251.5], low: [250.9], close: [251.24], volume: [0] }] : [];
    Object.assign(row.meta, { dataGranularity: '1m', hasPrePostMarketData: true, exchangeTimezoneName: 'America/New_York' });
    return route.fulfill({ json: data });
  });
  await page.goto('./?page=watchlist');
  const rows = page.getByRole('list', { name: '自選行情列表' }).locator('.wb-row');
  await expect(rows).toHaveCount(5);
  await expect(rows.first().getByTestId('board-extended-quote')).toContainText('盤前參考 251.24');
  await expect(page.getByTestId('board-live-time')).toHaveText('盤前 · 12/29 收盤（紐約）');
  await expect(rows.getByText('盤前 等待更新', { exact: true })).toHaveCount(4);
  await expect(rows.getByText('盤前 暫無成交', { exact: true })).toHaveCount(0);
  expect(attempts).toEqual(['OKTA']);
  if (info.project.name === 'desktop-chromium') {
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    const png = await page.screenshot({ animations: 'disabled' });
    const encoded = png.toString('base64');
    console.log('B45G1_after_390_BYTES=' + png.length);
    for (let i = 0; i < encoded.length; i += 3000) console.log('B45G1_after_390_' + i + '=' + encoded.slice(i, i + 3000));
  }
  for (let i = 0; i < 3; i++) {
    const grant = page.waitForResponse(response => response.url().endsWith('/functions/v1/user-settings')
      && response.request().method() === 'POST' && response.request().postDataJSON()?.action === 'access.get');
    await page.clock.fastForward(60_000);
    expect(await (await grant).finished()).toBeNull();
  }
  await expect.poll(() => attempts.length).toBe(2);
  const checked = rows.filter({ has: page.getByText(attempts[1]!, { exact: true }) });
  await expect(checked.getByText('盤前 暫無成交', { exact: true })).toBeVisible();
  await expect(rows.getByText('盤前 等待更新', { exact: true })).toHaveCount(3);
});
