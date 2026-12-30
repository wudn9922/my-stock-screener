import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { buildReport, mockSite } from './mocks';

const seen = '2026-11-27';
const buyers = ['Alex Example', 'Bailey Example', 'Casey Example'].map(name => ({ name, title: 'Director', amount: 400.69, lastDate: seen }));
const report = { version: 1, source: 'SEC Form 4', asOf: seen, stocks: {
  AAPL: { insiderCount: 3, totalAmount: 1202.07, lastDate: seen, clusterBuy: true, insiders: buyers },
  NVDA: { insiderCount: 1, totalAmount: 400.69, lastDate: seen, clusterBuy: false, insiders: buyers.slice(0, 1) },
} };

test('renders SEC insider buys with role, amount and cluster status only on US stocks', async ({ page }) => {
  await mockSite(page);
  await page.route('**/report/insider-buys-us.json', route => route.fulfill({ json: report }));
  await page.goto('./?page=chart&symbol=AAPL&tf=1D&view=chips');
  const card = page.getByRole('article', { name: '美股內部人買進' });
  await expect(card).toContainText('SEC Form 4 · 2026-11-27');
  await expect(card.locator('.fin-big')).toHaveText('US$1,202');
  await expect(card).toContainText('3 人買進');
  const first = card.locator('.insider-list li').first();
  for (const text of ['Alex Example', 'Director', 'US$401']) await expect(first).toContainText(text);
  await expect(card).toContainText('近 30 天內部人集體買進');
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D&view=chips');
  await expect(page.getByRole('region', { name: '籌碼', exact: true })).toBeVisible();
  await expect(card).toHaveCount(0);
});

test('filters US rows by current cluster status and does not show unfiltered rows when the source fails', async ({ page }) => {
  const siteReport = buildReport(3);
  const group = (siteReport.groups as { market: string; key: string; items: unknown[] }[]).find(group => group.market === 'US')!;
  group.items = ['AAPL', 'NVDA', 'META'].map(symbol => ({
    symbol, name: symbol, status: 'matched', close: 100, changePct: 1,
    maList: [20], maValues: { 20: 95 }, asOf: siteReport.reportDate,
  }));
  await mockSite(page, { report: siteReport });
  let available = true;
  await page.route('**/report/insider-buys-us.json', route => available
    ? route.fulfill({ json: report })
    : route.fulfill({ status: 503, body: 'Unavailable' }));
  await page.goto(`./?page=screener&group=${group.key}`);
  await expect(page.locator('.screener-row')).toHaveCount(3);
  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.getByRole('button', { name: '籌碼', exact: true }).click();
  const cluster = sheet.getByRole('group', { name: '內部人買進' }).getByRole('button', { name: '近 30 天內部人集體買進' });
  await cluster.click();
  await expect(cluster).toHaveAttribute('aria-pressed', 'true');
  await sheet.getByRole('button', { name: '套用（1 檔）' }).click();
  await expect(page.locator('.screener-row')).toHaveCount(1);
  await expect(page.locator('.screener-row')).toContainText('AAPL');
  expect(new URL(page.url()).searchParams.get('f')).toBe('ib:1');
  available = false;
  await page.reload();
  const alert = page.getByRole('alert').filter({ hasText: 'SEC 內部人買進資料尚未產生或暫時無法取得' });
  await expect(alert).toBeVisible();
  await expect(page.locator('.screener-row')).toHaveCount(0);
  available = true;
  await alert.getByRole('button', { name: '重新載入' }).click();
  await expect(page.locator('.screener-row')).toHaveCount(1);
  await expect(page.locator('.screener-row')).toContainText('AAPL');
});

test('failed insider report says so on the stock, is diagnosed in data status, and recovers', async ({ page }) => {
  await mockSite(page);
  let ready = false;
  await page.route('**/report/insider-buys-us.json', route => ready
    ? route.fulfill({ json: report }) : route.fulfill({ status: 503 }));
  const source = {
    id: 'us-insider-buys', name: '美股內部人買進（SEC Form 4）', market: 'US', status: 'missing',
    dataDate: null, generatedAt: null, expectedDate: seen, lagTradingDays: null, reason: '資料尚未產生或暫時無法取得。',
  };
  await page.route('**/report/data-status.json', route => route.fulfill({ json: {
    version: 1, generatedAt: seen + 'T22:00:00Z', summary: { ok: 0, late: 0, stale: 0, missing: 1 },
    workflows: [], sources: [source],
  } }));
  const failure = page.waitForResponse(response => response.url().endsWith('/insider-buys-us.json'));
  await page.goto('./?page=chart&symbol=AAPL&tf=1D&view=chips');
  expect((await failure).status()).toBe(503);
  const card = page.getByRole('article', { name: '美股內部人買進' });
  await expect(card).toContainText('美股內部人買進資料暫時無法取得。');
  await expect(card).not.toContainText('沒有查到');
  ready = true;
  await card.getByRole('button', { name: '重試' }).click();
  await expect(card.locator('.fin-big')).toHaveText('US$1,202');
  ready = false;
  await page.goto('./?page=console&view=status');
  const diagnostic = page.locator('.data-status-source').filter({ hasText: source.name });
  await diagnostic.locator('summary').click();
  await expect(diagnostic).toContainText(source.reason);
  ready = true;
  await page.goto('./?page=chart&symbol=AAPL&tf=1D&view=chips');
  await expect(card.locator('.fin-big')).toHaveText('US$1,202');
});

test('partial first SEC report shows coverage warning instead of a negative finding', async ({ page }) => {
  await mockSite(page);
  await page.route('**/report/insider-buys-us.json', route => route.fulfill({
    json: { ...report, incomplete: true, coverage: {
      partialWindow: true, from: '2026-10-30', through: seen, targetDate: seen,
      coveredTradingDays: 20, expectedTradingDays: 21, coverageRatio: 20 / 21,
    }, stocks: { AAPL: report.stocks.AAPL } },
  }));
  const card = page.getByRole('article', { name: '美股內部人買進' });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D&view=chips');
  await expect(card.locator('.fin-period')).toHaveText('10/30–11/27');
  await expect(card).toContainText('20/21 個交易日');
  await expect(card).toContainText('部分申報還沒讀到，可能有漏。');
  await expect(card.locator('.fin-big')).toHaveText('US$1,202');
  await page.goto('./?page=chart&symbol=NVDA&tf=1D&view=chips');
  await expect(card.locator('.insider-none')).toHaveText('10/30–11/27沒有查到內部人用自己的錢買進。');
  await expect(card.locator('.chip-warn')).toContainText('可能有漏');
});


const limitedCoverage = {
  status: 'limited', reason: null, expectedIndexDays: 63, readIndexDays: 63, missingIndexDates: [],
  indexedFilings: 1000, unavailableFilings: 4, unattributedFilings: 3, unconfirmedSymbols: ['META'],
};
function coverageGroup(siteReport: ReturnType<typeof buildReport>) {
  const group = (siteReport.groups as { market: string; key: string; items: unknown[] }[]).find(group => group.market === 'US')!;
  group.items = ['AAPL', 'META', 'NVDA'].map(symbol => ({
    symbol, name: symbol, status: 'matched', close: 100, changePct: 1,
    maList: [20], maValues: { 20: 95 }, asOf: siteReport.reportDate,
  }));
  return group.key;
}

test('limited SEC coverage filters verified peers, not an issuer with its own unavailable filing', async ({ page }) => {
  const site = buildReport(3);
  const group = coverageGroup(site);
  await mockSite(page, { report: site });
  await page.route('**/report/insider-buys-us.json', route => route.fulfill({ json: {
    ...report, incomplete: true, filterCoverage: limitedCoverage, stocks: { ...report.stocks, META: report.stocks.AAPL },
  } }));
  await page.goto(`./?page=screener&group=${group}`);
  await expect(page.locator('.screener-row')).toHaveCount(3);
  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await expect(sheet.getByText('少數申報未確認，僅列已確認達標股票。', { exact: false })).toBeVisible();
  await sheet.getByRole('button', { name: '籌碼', exact: true }).click();
  const cluster = sheet.getByRole('group', { name: '內部人買進' }).getByRole('button', { name: '近 30 天內部人集體買進' });
  await cluster.click();
  await expect(cluster).toHaveAttribute('aria-pressed', 'true');
  await sheet.getByRole('button', { name: '套用（1 檔）' }).click();
  await expect(page.locator('.screener-row')).toHaveCount(1);
  await expect(page.locator('.screener-row')).toContainText('AAPL');
  await expect(page.locator('.screener-row').filter({ hasText: 'META' })).toHaveCount(0);

  await page.goto('./?page=chart&symbol=META&tf=1D&view=chips');
  const card = page.getByRole('article', { name: '美股內部人買進' });
  await expect(card).toContainText('這家公司有申報還沒確認，可能有漏。');
  await expect(card.getByText('近 30 天內部人集體買進', { exact: true })).toHaveCount(0);
});

for (const [description, coverage, reason] of [
  ['missing index date', { ...limitedCoverage, status: 'blocked', reason: 'index-gap',
    readIndexDays: 62, missingIndexDates: [seen] }, 'SEC 每日申報索引尚有缺日'],
  ['too many unattributed filings', { ...limitedCoverage, status: 'blocked', reason: 'filing-limit',
    unavailableFilings: 12, unattributedFilings: 12 }, 'SEC 未核實申報過多'],
] as const) {
  test(`pauses the applied insider filter with a ${description} and never shows unfiltered rows`, async ({ page }) => {
    const site = buildReport(3);
    const group = coverageGroup(site);
    await mockSite(page, { report: site });
    await page.route('**/report/insider-buys-us.json', route => route.fulfill({ json: {
      ...report, incomplete: true, filterCoverage: coverage,
    } }));
    await page.goto(`./?page=screener&group=${group}&f=ib%3A1`);
    const alert = page.getByRole('alert').filter({ hasText: reason });
    await expect(alert).toContainText('暫停內部人買進篩選');
    await expect(page.locator('.screener-row')).toHaveCount(0);
  });
}
