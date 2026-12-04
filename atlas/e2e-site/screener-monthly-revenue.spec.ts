import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { buildReport, mockSite } from './mocks';

const url = './?page=screener&group=tw_g1&f=mrev:3:10;mrev3:10';
const row = (month: string, yoy: number | null) => ({
  month, revenue: 1000, priorMonthRevenue: 1000, priorYearRevenue: 1000, reported: true, mom: 0, yoy,
});
const revenue = {
  version: 1, unit: 'TWD', asOf: '2026-10', generatedAt: '2026-11-01T00:00:00Z',
  items: {
    '2330.TW': { rows: [row('2026-08', 10), row('2026-09', 20), row('2026-10', 15)], yoy3: 12 },
    '1101.TW': { rows: [row('2026-08', 5), row('2026-09', 5), row('2026-10', 5)], yoy3: 5 },
  },
};

async function setup(page: Page) {
  const report = buildReport(20);
  const group = (report.groups as { key: string; items: unknown[] }[]).find(group => group.key === 'tw_g1')!;
  group.items = ['2330.TW', '1101.TW'].map(symbol => ({
    symbol, name: symbol === '2330.TW' ? '台積電' : '台泥', status: 'matched',
    close: 100, changePct: 1, maList: [20], maValues: { 20: 95 },
    asOf: report.reportDate, metrics: { volumeAvg20: 100000 },
  }));
  await mockSite(page, { report });
}

async function expectBlocked(page: Page, status: 'loading' | 'error') {
  const chips = page.getByRole('group', { name: '已套用的篩選條件' });
  await expect(chips.getByRole('button', { name: /移除條件：近 3 月營收年增/ })).toBeVisible();
  await expect(chips.getByRole('button', { name: /移除條件：近 3 月累計營收年增/ })).toBeVisible();
  await expect(chips).toContainText('未套用');
  await expect(chips).not.toContainText('符合');
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await expect(page.locator('.screener-charts')).toHaveCount(0);
  await expect(page.locator('.screener-chart-toggle')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '存成自選清單', exact: true })).toBeDisabled();
  await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeDisabled();
  await expect(page.locator('.result-count')).toHaveText(status === 'loading' ? '月營收資料載入中…' : '月營收資料無法取得');
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await expect(sheet.getByRole('button', { name: '套用', exact: true })).toBeVisible();
  await expect(sheet.getByRole('button', { name: /^套用（/ })).toHaveCount(0);
  await sheet.getByRole('button', { name: '關閉篩選', exact: true }).click();
}

test('[MR-FAILSAFE] delayed monthly source shows no unverified matches, then only real passers', async ({ page }) => {
  await setup(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/report/tw-monthly-revenue.json', async route => {
    await pending;
    await route.fulfill({ json: revenue });
  });
  try {
    await page.goto(url);
    await expect(page.getByRole('status').filter({ hasText: '載入月營收資料…' })).toBeVisible();
    await expectBlocked(page, 'loading');
    expect(new URL(page.url()).searchParams.get('f')).toBe('mrev:3:10;mrev3:10');
  } finally {
    release();
  }
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
  await expect(page.locator('.result-count')).toHaveText('1 / 2 檔');
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toContainText('符合 1 / 2');
  await expect(page.getByRole('button', { name: '存成自選清單', exact: true })).toBeEnabled();
  await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeEnabled();
});

test('[MR-FAILSAFE] 404 blocks both conditions, and removing both restores ordinary results', async ({ page }) => {
  await setup(page);
  await page.route('**/report/tw-monthly-revenue.json', route => route.fulfill({ status: 404, body: 'not found' }));
  await page.goto(url);
  await expect(page.getByRole('alert').filter({ hasText: '月營收資料尚未產生或暫時無法取得' })).toBeVisible();
  await expectBlocked(page, 'error');
  await page.getByRole('button', { name: /移除條件：近 3 月營收年增/ }).click();
  expect(new URL(page.url()).searchParams.get('f')).toBe('mrev3:10');
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await expect(page.getByRole('alert').filter({ hasText: '月營收資料尚未產生或暫時無法取得' })).toBeVisible();
  await page.getByRole('button', { name: /移除條件：近 3 月累計營收年增/ }).click();
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await expect(page.locator('.result-count')).toHaveText('2 檔');
  await expect(page.getByRole('button', { name: '存成自選清單', exact: true })).toBeEnabled();
  // Either monthly condition on its own still blocks while the source is unavailable.
  await page.goto('./?page=screener&group=tw_g1&f=mrev:3:10');
  await expect(page.getByRole('alert').filter({ hasText: '月營收資料尚未產生或暫時無法取得' })).toBeVisible();
  await expect(page.locator('.screener-row')).toHaveCount(0);
});

test('[MR-FAILSAFE] invalid monthly file stays blocked until an explicit successful retry', async ({ page }) => {
  await setup(page);
  let valid = false;
  await page.route('**/report/tw-monthly-revenue.json', route => route.fulfill({
    json: valid ? revenue : { ...revenue, unit: 'USD' },
  }));
  await page.goto(url);
  await expect(page.getByRole('alert').filter({ hasText: '月營收資料尚未產生或暫時無法取得' })).toBeVisible();
  await expectBlocked(page, 'error');
  valid = true;
  await page.getByRole('button', { name: '重新載入' }).click();
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
  await expect(page.locator('.result-count')).toHaveText('1 / 2 檔');
});

test('valid monthly data keeps the existing per-stock keepMissing policy', async ({ page }) => {
  await setup(page);
  const withMissing = { ...revenue, items: {
    ...revenue.items,
    '1101.TW': { rows: [row('2026-10', null)], yoy3: null },
  } };
  await page.route('**/report/tw-monthly-revenue.json', route => route.fulfill({ json: withMissing }));
  await page.goto(url);
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
  await page.goto(`${url};nd:keep`);
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await expect(page.locator('.result-count')).toHaveText('2 檔');
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toContainText('符合 2 / 2');
  await expect(page.getByRole('status').filter({ hasText: '資料不足時保留' })).toContainText('並不代表其營收年增率達標');
});

const allMissingRevenue = {
  ...revenue,
  items: Object.fromEntries(['2330.TW', '1101.TW'].map(symbol => [symbol, {
    rows: [row('2026-08', null), row('2026-09', null), row('2026-10', null)], yoy3: null,
  }])),
};

for (const condition of ['mrev:3:10', 'mrev3:10'] as const) {
  test(`[MR-FAILSAFE] valid Taiwan file with no comparison values applies ${condition} and keeps only explicit nd:keep`, async ({ page }) => {
    await setup(page);
    await page.route('**/report/tw-monthly-revenue.json', route => route.fulfill({ json: allMissingRevenue }));
    const route = `./?page=screener&group=tw_g1&f=${condition}`;
    const chips = page.getByRole('group', { name: '已套用的篩選條件' });
    await page.goto(route);
    // A 200/schema-valid file is not a pending or failed source: the missing policy is evaluated.
    await expect(page.locator('.result-count')).toHaveText('0 / 2 檔');
    await expect(page.locator('.screener-row')).toHaveCount(0);
    await expect(chips).toContainText('符合 0 / 2');
    await expect(chips).not.toContainText('未套用');
    await expect(page.getByRole('status').filter({ hasText: '此群組沒有可用' })).toContainText('資料不足時排除');
    await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeDisabled();
    await expect(page.locator('.screener-chart-toggle')).toHaveCount(0);
    // Explicitly retaining missing fundamentals is not evidence of meeting the monthly thresholds.
    await page.goto(`${route};nd:keep`);
    await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
    await expect(page.locator('.result-count')).toHaveText('2 檔');
    await expect(chips).toContainText('依缺值設定保留 2 / 2（非營收達標）');
    await expect(chips).not.toContainText('未套用');
    await expect(page.getByRole('status').filter({ hasText: '此群組沒有可用' })).toContainText('並不代表其營收年增率達標');
  });
}
