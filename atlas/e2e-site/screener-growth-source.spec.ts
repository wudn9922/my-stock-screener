import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { buildReport, mockSite } from './mocks';
import { openScreenerMore } from './layout';

const groupUrl = './?page=screener&group=tw_g1';
const filteredUrl = `${groupUrl}&f=eps:4:10;rev:4:10`;
const fields = ['symbol', 'lv', 'src', 'qEnd', 'yEnd', 'epsQ', 'revQ', 'epsY', 'revY', 'tQ', 'tY', 'srcY', 'dQ', 'gQ'];
type GrowthFixtureRow = [
  symbol: string, quality: 'good' | 'partial' | 'limited' | null, source: string,
  quarterEnd: string, yearEnd: string,
  epsQ: (number | null)[], revQ: (number | null)[], epsY: (number | null)[], revY: (number | null)[],
  turnQ: number, turnY: number, yearSource: string, derivedQ: number, excludedEpsQ: number,
];
const growthRows: GrowthFixtureRow[] = [
    ['2330.TW', 'good', 'mops', '2026-09-30', '2025-12-31',
      [25, 20, 15, 10], [20, 18, 16, 12], [30, 20, 10], [22, 18, 11], 0, 0, 'mops', 0, 0],
    ['1101.TW', 'limited', 'mops', '2026-09-30', '2025-12-31',
      [-15, -10, -5, 0], [-5, -4, -3, -2], [-15, -10, -5], [-5, -4, -3], 0, 0, 'mops', 0, 1],
];
const growth = {
  version: 1, generatedAt: '2026-11-01T00:00:00Z', source: 'MOPS test fixture', fields, rows: growthRows,
};

async function setup(page: Page) {
  const report = buildReport(20);
  const group = (report.groups as { key: string; items: unknown[] }[]).find(group => group.key === 'tw_g1')!;
  group.items = ['2330.TW', '1101.TW'].map(symbol => ({
    symbol, name: symbol === '2330.TW' ? '台積電' : '台泥', status: 'matched',
    close: 100, changePct: 1, maList: [20], maValues: { 20: 95 },
    asOf: report.reportDate, metrics: { volumeAvg20: 100000 },
  }));
  await mockSite(page, { report, fundamentals: true });
}

async function expectSourceBlocked(page: Page, status: 'loading' | 'error') {
  const chips = page.getByRole('group', { name: '已套用的篩選條件' });
  await expect(chips.getByRole('button', { name: /移除條件：EPS YoY/ })).toBeVisible();
  await expect(chips.getByRole('button', { name: /移除條件：營收 YoY/ })).toBeVisible();
  await expect(chips).toContainText('未套用');
  await expect(chips).toContainText('財報成長條件尚未驗證');
  await expect(chips).not.toContainText('符合 2 / 2');
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await expect(page.locator('.screener-charts')).toHaveCount(0);
  await expect(page.locator('.screener-chart-toggle')).toHaveCount(0);
  await expect(page.locator('.result-count')).toHaveText(status === 'loading' ? '財報成長資料載入中…' : '財報成長資料無法取得');
  await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeDisabled();
  await expect(page.getByRole('button', { name: '存成自選清單', exact: true })).toBeDisabled();
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await expect(sheet.getByRole('button', { name: '套用', exact: true })).toBeVisible();
  await expect(sheet.getByRole('button', { name: /^套用（/ })).toHaveCount(0);
  await sheet.getByRole('button', { name: '關閉篩選', exact: true }).click();
}

test('[GROWTH-FAILSAFE] pending quarterly growth shows no results or preview, then only passes valid data', async ({ page }) => {
  await setup(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/report/growth.json', async route => {
    await pending;
    await route.fulfill({ json: growth });
  });
  try {
    await page.goto(filteredUrl);
    await expect(page.getByRole('status').filter({ hasText: '載入基本面資料（財報成長）…' })).toBeVisible();
    await expectSourceBlocked(page, 'loading');
  } finally {
    release();
  }
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
  await expect(page.locator('.result-count')).toHaveText('1 / 2 檔');
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toContainText('符合 1 / 2');
  await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeEnabled();
  await expect(page.getByRole('button', { name: '存成自選清單', exact: true })).toBeEnabled();
});

test('[GROWTH-FAILSAFE] 404 blocks both quarterly gates; removing them restores a normal list', async ({ page }) => {
  await setup(page);
  await page.route('**/report/growth.json', route => route.fulfill({ status: 404, body: '' }));
  await page.goto(filteredUrl);
  await expect(page.getByRole('alert').filter({ hasText: '基本面資料（財報成長）尚未產生或暫時無法取得' })).toBeVisible();
  await expectSourceBlocked(page, 'error');
  await page.getByRole('button', { name: /移除條件：EPS YoY/ }).click();
  expect(new URL(page.url()).searchParams.get('f')).toBe('rev:4:10');
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await expect(page.getByRole('alert').filter({ hasText: '基本面資料（財報成長）尚未產生或暫時無法取得' })).toBeVisible();
  await page.getByRole('button', { name: /移除條件：營收 YoY/ }).click();
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await expect(page.locator('.result-count')).toHaveText('2 檔');
  await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeEnabled();
});

test('[GROWTH-FAILSAFE] malformed growth file retries without reusing a failed cached response', async ({ page }) => {
  await setup(page);
  let valid = false, requests = 0;
  await page.route('**/report/growth.json', route => {
    requests += 1;
    return route.fulfill({ json: valid ? growth : { ...growth, version: 2 } });
  });
  await page.goto(filteredUrl);
  await expect(page.getByRole('alert').filter({ hasText: '基本面資料（財報成長）尚未產生或暫時無法取得' })).toBeVisible();
  await expectSourceBlocked(page, 'error');
  valid = true;
  await page.getByRole('button', { name: '重新載入' }).click();
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
  expect(requests).toBe(2);
  await page.getByRole('button', { name: /移除條件：EPS YoY/ }).click();
  await page.getByRole('button', { name: /移除條件：營收 YoY/ }).click();
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await openScreenerMore(page);
  await page.getByRole('combobox', { name: '選股結果欄位' }).selectOption('fundamental');
  await expect(page.locator('.screener-display-metrics').first()).toContainText(/EPS年增 [+-]?\d/);
  expect(requests).toBe(2);
});

test('[GROWTH-FAILSAFE] all growth-dependent gate families block on an unavailable source', async ({ page }) => {
  await setup(page);
  await page.route('**/report/growth.json', route => route.fulfill({ status: 404, body: '' }));
  for (const condition of [
    'eps:4:10', 'rev:4:10', 'epsy:2:10', 'revy:2:10',
    'epss:2', 'acc:1', 'accy:1', 'fq:good', 'fqeps:1', 'eps:4:10;eps:1:15',
  ]) {
    await page.goto(`${groupUrl}&f=${condition}`);
    await expect(page.getByRole('alert').filter({ hasText: '基本面資料（財報成長）尚未產生或暫時無法取得' })).toBeVisible();
    await expect(page.locator('.screener-row')).toHaveCount(0);
    await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toContainText('財報成長條件尚未驗證');
    await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeDisabled();
  }
});

test('[GROWTH-FAILSAFE] valid quarterly, annual, streak, acceleration and quality filters distinguish pass and fail', async ({ page }) => {
  await setup(page);
  await page.route('**/report/growth.json', route => route.fulfill({ json: growth }));
  for (const condition of [
    'eps:4:10;rev:4:10', 'epsy:2:10;revy:2:10', 'epss:2',
    'acc:1;accy:1', 'fq:good', 'fqeps:1', 'eps:4:10;eps:1:15',
  ]) {
    await page.goto(`${groupUrl}&f=${condition}`);
    await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
    await expect(page.locator('.result-count')).toHaveText('1 / 2 檔');
    await expect(page.getByRole('group', { name: '已套用的篩選條件' })).not.toContainText('未套用');
  }
});

test('[GROWTH-FAILSAFE] valid source still honors per-stock missing policy without claiming proof', async ({ page }) => {
  await setup(page);
  const withMissing = { ...growth, rows: growth.rows.map((row, index) => index === 0 ? row : [
    ...row.slice(0, 5), [null, null, null, null], [null, null, null, null], ...row.slice(7),
  ]) };
  await page.route('**/report/growth.json', route => route.fulfill({ json: withMissing }));
  await page.goto(filteredUrl);
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
  await page.goto(`${filteredUrl};nd:keep`);
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await expect(page.locator('.result-count')).toHaveText('2 檔');
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toContainText('依缺值設定保留 2 / 2');
  await expect(page.getByRole('status').filter({ hasText: '資料不足時保留' })).toContainText('不代表該股票已達成門檻');
});

test('[GROWTH-FAILSAFE] EPS sorting and opening the sheet do not apply a growth condition', async ({ page }) => {
  await setup(page);
  await page.route('**/report/growth.json', route => route.fulfill({ status: 404, body: '' }));
  await page.goto(groupUrl);
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await page.getByRole('combobox', { name: '排序' }).selectOption('eps');
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await expect(page.locator('.result-count')).toHaveText('2 檔');
  await expect(page.getByRole('button', { name: '存成自選清單', exact: true })).toBeEnabled();
  await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: /篩選條件/ }).click();
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await expect(page.getByRole('dialog', { name: '篩選條件' }).getByRole('region', { name: '基本面（EPS／營收成長）' })).toBeVisible();
});

test('[GROWTH-FAILSAFE] US Yahoo growth can still satisfy a quarterly filter if growth.json is absent', async ({ page }) => {
  await setup(page);
  await page.route('**/report/growth.json', route => route.fulfill({ status: 404, body: '' }));
  await page.goto('./?page=screener&group=universe-us&f=eps:1:0');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await expect(page.getByRole('alert').filter({ hasText: '基本面資料（財報成長）尚未產生或暫時無法取得' })).toHaveCount(0);
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).not.toContainText('未套用');
});

test('[GROWTH-FAILSAFE] US Yahoo-only quarters must not validate absent annual EPS, revenue or stacked year gates', async ({ page }) => {
  await setup(page);
  await page.route('**/report/growth.json', route => route.fulfill({ status: 404, body: '' }));
  const root = './?page=screener&group=universe-us&f=';
  // The Yahoo fallback really is usable for quarterly EPS; this control must not be blocked.
  await page.goto(`${root}eps:1:0`);
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await expect(page.getByRole('alert').filter({ hasText: '所選財報成長條件缺少比較資料' })).toHaveCount(0);
  for (const token of [
    'epsy:2:10', 'revy:2:10',
    'epsy:2:10;epsy:1:10', 'revy:2:10;revy:1:10',
    'eps:1:0;epsy:2:10', 'epsy:2:10;nd:keep',
  ]) {
    await page.goto(`${root}${token}`);
    await expect(page.getByRole('alert').filter({ hasText: '所選財報成長條件缺少比較資料' })).toBeVisible();
    await expect(page.locator('.result-count')).toHaveText('所選財報成長條件缺少比較資料');
    await expect(page.locator('.screener-row')).toHaveCount(0);
    const chips = page.getByRole('group', { name: '已套用的篩選條件' });
    await expect(chips).toContainText('財報成長條件尚未驗證');
    await expect(chips).not.toContainText('符合');
    await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeDisabled();
    await expect(page.getByRole('button', { name: '存成自選清單', exact: true })).toBeDisabled();
    await expect(page.locator('.screener-chart-toggle')).toHaveCount(0);
  }
});

test('[GROWTH-FAILSAFE] TW valid year data with all-null quarterly comparisons respects exclude/keep and stacked gates', async ({ page }) => {
  await setup(page);
  const noQuarterly = { ...growth, rows: growth.rows.map(row => {
    const next: GrowthFixtureRow = [...row];
    next[5] = [null, null, null, null]; // epsQ field is present, but no stock has a comparable quarter
    next[6] = [null, null, null, null]; // revQ likewise; annual EPS/revenue remain valid
    next[9] = 0; // No turnaround proxy for an unknown EPS YoY
    return next;
  }) };
  await page.route('**/report/growth.json', route => route.fulfill({ json: noQuarterly }));
  for (const condition of [
    'eps:4:10', 'rev:4:10',
    'eps:4:10;eps:1:10', 'rev:4:10;rev:1:10',
  ]) {
    const target = `${groupUrl}&f=${condition}`;
    await page.goto(target);
    const chips = page.getByRole('group', { name: '已套用的篩選條件' });
    await expect(page.locator('.screener-row')).toHaveCount(0);
    await expect(page.locator('.result-count')).toHaveText('0 / 2 檔');
    await expect(chips).toContainText('符合 0 / 2');
    await expect(chips).not.toContainText('未套用');
    await expect(page.getByRole('button', { name: '匯出 CSV', exact: true })).toBeDisabled();
    await expect(page.locator('.screener-chart-toggle')).toHaveCount(0);
    await page.goto(`${target};nd:keep`);
    await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
    await expect(page.locator('.result-count')).toHaveText('2 檔');
    await expect(chips).toContainText('依缺值設定保留 2 / 2（非全數有數值達標）');
    await expect(chips).not.toContainText('未套用');
    await expect(page.getByRole('status').filter({ hasText: '資料不足時保留' }))
      .toContainText('不代表該股票已達成門檻');
  }
  // Annual controls still evaluate the genuine pass/fail values in this same valid file.
  for (const condition of [
    'epsy:2:10;revy:2:10', 'epsy:2:10;epsy:1:10', 'revy:2:10;revy:1:10',
  ]) {
    await page.goto(`${groupUrl}&f=${condition}`);
    await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
    await expect(page.locator('.result-count')).toHaveText('1 / 2 檔');
    await expect(page.getByRole('group', { name: '已套用的篩選條件' })).not.toContainText('未套用');
  }
});

test('[GROWTH-FAILSAFE] same-market quality coverage keeps individually unknown quality in the list and preview', async ({ page }) => {
  await setup(page);
  const known: GrowthFixtureRow = [...growth.rows[0]!];
  known[0] = '2317.TW'; // known quality exists in the source, but outside tw_g1
  const unknown = growth.rows.map((row): GrowthFixtureRow => {
    const next: GrowthFixtureRow = [...row];
    next[1] = null;
    next[13] = 0;
    return next;
  });
  await page.route('**/report/growth.json', route => route.fulfill({ json: { ...growth, rows: [...unknown, known] } }));
  await page.goto(`${groupUrl}&f=fq:good;fqeps:1`);
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await expect(page.locator('.result-count')).toHaveText('2 檔');
  const chips = page.getByRole('group', { name: '已套用的篩選條件' });
  await expect(chips).not.toContainText('未套用');
  await expect(page.getByRole('status').filter({ hasText: '財報品質未知的股票' })).toContainText('不代表其品質已確認良好');
  await page.getByRole('button', { name: /篩選條件/ }).click();
  await expect(page.getByRole('dialog', { name: '篩選條件' }).getByRole('button', { name: '套用（2 檔）', exact: true })).toBeVisible();
});
