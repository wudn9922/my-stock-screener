import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockDeviceAccount } from './account-fixture';
import { openListActions } from './archive-fixture';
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
    await expect(label).toContainText('盤後 133.38');
    await expect(label).toContainText('19:59 紐約');
  } finally { releaseCalendar(); }
});
