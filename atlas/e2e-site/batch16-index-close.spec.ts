import { mockIndexDataDays } from './batch24-index-fixture';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { buildReport, mockSite } from './mocks';
import { mockMarketLogin } from './account-fixture';
import { overlayMis, parseMisRow } from '../../supabase/functions/market-chart/twse-mis';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';
import { misRows, misYahoo } from '../tests/fixtures/twse-mis';

test('world chooses the newer OTC report and the confirmed TAIEX end for the table and chart', async ({ page }) => {
  const now = Date.parse('2026-12-15T14:00:00+08:00');
  await page.clock.setFixedTime(new Date(now));
  await mockMarketLogin(page);
  const report = buildReport(2);
  type Index = { name: string; symbol: string; asOf: string; close: number; changePct: number };
  const taiwan = (report.markets as { key: string; indices: Index[] }[]).find(row => row.key === 'tw')!;
  const twii = taiwan.indices.find(row => row.symbol === '^TWII')!;
  const otc = taiwan.indices.find(row => row.symbol === '^TWOII')!;
  Object.assign(twii, { asOf: '2026-12-14', close: 37028.17, changePct: -1.35 });
  Object.assign(otc, { asOf: '2026-12-15', close: 280.77, changePct: -2.16 });
  report.worldIndices = [twii, otc];
  await mockSite(page, { report });
  const make = (symbol: string) => {
    const payload = misYahoo(symbol);
    const raw = payload.chart.result[0]!;
    raw.timestamp = ['2025-12-31', '2026-11-13', '2026-12-08', '2026-12-14']
      .map(day => Date.parse(day + 'T01:00:00Z') / 1000);
    const values = symbol === '^TWII' ? [34000, 40000, 39000, 37028.17] : [270, 281, 284, 286.98];
    raw.indicators.quote = [{ open: values, close: values, high: values.map(value => value + 1),
      low: values.map(value => value - 1), volume: values.map(() => 1000) }];
    raw.meta.regularMarketPrice = values.at(-1)!;
    raw.meta.regularMarketTime = Date.parse('2026-12-14T13:30:00+08:00') / 1000;
    return payload;
  };
  const print = parseMisRow({ ...misRows()[0]!, d: '20261215', t: '13:30:00', z: '36102.06',
    y: '37028.17', o: '36500', h: '37100', l: '36000' }, '^TWII', now);
  if (!print) throw new Error('Expected a valid fixture for the 13:30 TWSE MIS close');
  await page.route('**/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams;
    if (query.has('quotes')) return route.fulfill({ json: { asOf: now / 1000, errors: {},
      results: query.get('quotes')?.split(',').includes('^TWII')
        ? { '^TWII': overlayMis(make('^TWII'), print) } : {} } });
    const symbol = query.get('symbol') ?? '';
    if (!['^TWII', '^TWOII'].includes(symbol) || query.get('interval') !== '1d') return route.fallback();
    return route.fulfill({ json: make(symbol) });
  });
  await page.goto('./?page=world&view=indices');
  const otcRow = page.getByRole('row', { name: /櫃買/ });
  await expect(otcRow.locator('td').nth(0)).toContainText(/280\.77\s*日報 2026\/12\/15/);
  await expect(otcRow.locator('td').nth(1)).toHaveText('-2.16%');
  // #804 keeps the shared source next to the close; both values use the same dated report.
  await expect(otcRow.getByText('日報 2026-12-15', { exact: true })).toHaveCount(1);
  await expect(otcRow.locator('td').nth(3)).toContainText('至 12/14');
  const taiex = page.getByRole('row', { name: /加權/ });
  await expect(taiex.locator('td').nth(0)).toContainText(/36,102\.06\s*收盤 2026\/12\/15/);
  await expect(taiex.locator('td').nth(3)).toHaveText('-9.74%');
  await page.getByRole('button', { name: '1個月', exact: true }).click();
  const taiexToggle = page.getByRole('list', { name: '圖例（點選顯示或隱藏）' })
    .getByRole('button', { name: twii.name, exact: true });
  await expect(taiexToggle).toHaveAccessibleDescription('-9.7%');
  const range = taiexToggle.locator('..').locator('.world-legend-range');
  await expect(range).toHaveAttribute('data-start', '2026-11-13');
  await expect(range).toHaveAttribute('data-through', '2026-12-15');
});

test('C3: market card and stock chart use the same newer verified index close when the quote feed is stale', async ({ page }) => {
  const symbol = '^TWII';
  const now = new Date('2026-12-17T14:00:00+08:00');
  await page.clock.setFixedTime(now);
  await mockMarketLogin(page);
  const report = buildReport(2);
  type Index = { symbol: string; asOf: string; close: number; changePct: number };
  const card = (report.markets as { key: string; indices: Index[] }[]).find(row => row.key === 'tw')!.indices.find(index => index.symbol === symbol)!;
  Object.assign(card, { asOf: '2026-12-15', close: 36102.06, changePct: -2.5 });
  await mockSite(page, { report });
  const csv = 'Date,Open,High,Low,Close,Volume\n2026-12-15,37000,37200,36000,36102.06,5000000000\n2026-12-16,36300,37000,36200,36866.52,4723000000\n';
  await page.route('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/**', route => {
    const path = decodeURIComponent(decodeURIComponent(new URL(route.request().url()).pathname));
    if (path.endsWith('/index/tw/^TWII.json')) return route.fulfill({ json: archiveIndexFixture(symbol, { 2026: csv }) });
    if (path.endsWith('/tw/^TWII/2026.csv')) return route.fulfill({ contentType: 'text/csv', body: csv });
    return route.fallback();
  });
  await page.route('**/functions/v1/market-chart?**', route => route.fulfill({ status: 503 }));
  await page.goto('./?page=markets');
  const price = page.locator('.index-card').filter({ hasText: symbol });
  await expect(price.locator('.index-card-quote b')).toHaveText('36,866.52');
  await expect(price.locator('.index-card-change')).toContainText('2.12%');
  await expect(price.getByTestId('index-observation')).toHaveText('收盤 12/16（來源：日 K 封存）');
  await price.getByRole('link', { name: /開啟完整圖表/ }).click();
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('36,866.52');
  await page.mouse.move(0, 0);
  await expect(page.getByTestId('source-label')).toContainText('顯示至 2026-12-16 收盤');
  await expect(page.getByTestId('ohlc-header')).toContainText('C 36,866.52');
});

for (const [signedIn, hasPrint, name] of [
  [false, false, 'guest sees dated Friday archives, never a fabricated Monday close'],
  [true, true, 'all five latest verified Monday prints'],
  [true, false, 'all five completed Monday daily rows without an invented print time'],
] as const) {
  test(`B24 US market: ${name}`, async ({ page }) => {
    const { closes, batchRequests } = await mockIndexDataDays(page, signedIn, hasPrint);
    await page.goto('./?page=markets&market=us');
    const cards = page.locator('.index-card');
    await expect(cards).toHaveCount(5);
    for (const [symbol, friday] of closes) {
      const card = cards.filter({ hasText: symbol });
      await card.scrollIntoViewIfNeeded();
      const marker = card.getByTestId('index-observation');
      const expected = !signedIn ? '收盤 12/18（來源：日 K 封存）' :
        hasPrint ? '收盤 12/21 16:00（當地）' : '收盤 12/21（來源：延遲日 K）';
      await expect(marker).toHaveText(expected);
      await expect(marker).toHaveAttribute('title', signedIn ? '資料日 2026-12-21' : '資料日 2026-12-18');
      await expect(card.locator('.index-card-quote b')).toHaveText((signedIn ? friday * 1.02 : friday)
        .toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
      if (signedIn) await expect(card.locator('.index-card-change')).toContainText('2.00%');
    }
    const date = page.locator('.line-card').getByText('2026/12/18 報告', { exact: true });
    await expect(date).toBeVisible();
    await expect(date).toHaveAttribute('title', /未登入時，指數卡片顯示已發布的日 K 封存或日報收盤/);
    expect(signedIn ? batchRequests() > 0 : batchRequests() === 0).toBe(true);
  });
}
