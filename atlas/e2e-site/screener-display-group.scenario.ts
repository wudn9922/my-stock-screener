import { openScreenerMore, resultScroller } from './layout';
import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { buildReport, mockSite, screenerFixtures } from './mocks';

test('switching result columns keeps screening, sort order and CSV while loading growth data once', async ({ page }) => {
  const report = buildReport(20);
  const group = (report.groups as { key: string; market: string; items: unknown[] }[]).find(row => row.market === 'US')!;
  group.items = [
    { symbol: 'AAPL', name: 'Synthetic Alpha', changePct: 1, r21: 4.6, volVsPrev: 1.5, volumeAvg20: 250000 },
    { symbol: 'RIVN', name: 'Synthetic Beta', changePct: 5, r21: null, volVsPrev: 2, volumeAvg20: 300000 },
    { symbol: 'EXCL', name: 'Synthetic Excluded', changePct: 9, r21: 8, volVsPrev: 3, volumeAvg20: 50000 },
  ].map(({ symbol, name, changePct, r21, volVsPrev, volumeAvg20 }) => ({
    symbol, name, changePct, status: 'matched', close: 105, maList: [20], maValues: { 20: 100 }, asOf: report.reportDate,
    metrics: { r21, volVsPrev, volumeAvg20 },
  }));
  await mockSite(page, { report, fundamentals: true });
  const growth = screenerFixtures.growth() as { fields: string[]; rows: unknown[][] };
  const rivian = growth.rows.find(row => row[0] === 'RIVN')!;
  rivian[growth.fields.indexOf('epsQ')] = [45, 25, 20];
  rivian[growth.fields.indexOf('revQ')] = [8, 4, 2];
  let growthRequests = 0;
  await page.route('**/report/growth.json', async route => {
    growthRequests++;
    await route.fulfill({ json: growth });
  });
  await page.route('**/atlas/valuation/us-growth.json', async route => {
    growthRequests++;
    await route.fallback();
  });

  // Read the actual export without depending on the OS's file picker or filesystem.
  await page.addInitScript(() => {
    const original = URL.createObjectURL.bind(URL);
    URL.createObjectURL = (blob) => {
      if (blob instanceof Blob && blob.type.includes('csv')) void blob.text().then(csv => {
        document.body.dataset.screenerCsv = csv;
      });
      return original(blob);
    };
  });

  await page.goto(`./?page=screener&group=${group.key}&f=vol%3A100000`);
  const selector = page.getByRole('combobox', { name: '選股結果欄位' });
  const sort = page.getByRole('combobox', { name: '排序' });
  const rows = page.locator('.screener-row');
  const alpha = rows.filter({ hasText: 'AAPL' });
  const beta = rows.filter({ hasText: 'RIVN' });
  const exportButton = page.getByRole('button', { name: '匯出 CSV', exact: true });
  await expect(selector).toHaveValue('default');
  await expect(alpha.locator('.row-mas')).toContainText('MA20');
  await expect(rows).toHaveCount(2);
  const url = page.url();
  await sort.selectOption('gain');
  await expect(rows.nth(0)).toContainText('RIVN');
  await exportButton.click();
  await expect(page.locator('body')).toHaveAttribute('data-screener-csv', /RIVN/);
  const expectedCsv = await page.locator('body').getAttribute('data-screener-csv');
  expect(expectedCsv).not.toContain('EXCL');

  await selector.selectOption('technical');
  await expect(alpha.locator('.screener-display-metrics')).toHaveText('近 1 月報酬 +4.6%量比 1.5');
  await expect(beta.locator('.screener-display-metrics')).toHaveText('近 1 月報酬 —量比 2.0');
  expect(growthRequests).toBe(0);
  await selector.selectOption('fundamental');
  await expect(beta.locator('.screener-display-metrics')).toHaveText('EPS年增 +45.0%營收年增 +8.0%');
  await expect(page.getByText('— 表示缺少可比較資料。')).toBeVisible();
  expect(growthRequests).toBe(2);
  await expect(sort).toHaveValue('gain');
  await expect(rows.nth(0)).toContainText('RIVN');
  await expect(rows).toHaveCount(2);
  await expect(page).toHaveURL(url);
  await page.locator('body').evaluate(body => { delete body.dataset.screenerCsv; });
  await exportButton.click();
  await expect(page.locator('body')).toHaveAttribute('data-screener-csv', expectedCsv!);

  await sort.selectOption('eps');
  await expect(beta.locator('.screener-display-metrics')).toHaveText('EPS年增 +45.0%營收年增 +8.0%');
  await selector.selectOption('default');
  await expect(alpha.locator('.row-mas')).toContainText('MA20');
  await expect(page).toHaveURL(url);
  expect(growthRequests).toBe(2);
});

test('US full-market ambush loads visible fundamentals in report order and distinguishes missing values', async ({ page }) => {
  const report = buildReport(5);
  const group = (report.groups as { key: string; items: unknown[] }[]).find(row => row.key === 'us_all')!;
  const symbols = ['NVDA', 'AAPL', ...Array.from({ length: 20 }, (_, i) => `FIX${i}`)];
  group.items = symbols.map(symbol => ({ symbol, close: 100, changePct: 1, maList: [20] }));
  await mockSite(page, { report, fundamentals: true });
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const requests: string[] = [];
  for (const path of ['**/report/growth.json', '**/atlas/valuation/us-growth.json']) {
    await page.route(path, async route => {
      requests.push(path);
      await pending;
      await route.fallback();
    });
  }

  await page.goto('./?page=screener&group=us_all');
  await expect(page.getByRole('button', { name: /^標普 500 成分股潛伏/, pressed: true })).toBeVisible();
  const rows = page.locator('.screener-row');
  const firstSymbols = rows.locator('.row-id b');
  await expect(firstSymbols.nth(0)).toHaveText('NVDA');
  await expect(firstSymbols.nth(1)).toHaveText('AAPL');
  expect(requests).toHaveLength(0);

  const selector = page.getByRole('combobox', { name: '選股結果欄位' });
  const sort = page.getByRole('combobox', { name: '排序' });
  const firstMetrics = rows.first().locator('.screener-display-metrics');
  await selector.selectOption('fundamental');
  try {
    await expect(firstMetrics).toHaveText('EPS年增 載入中營收年增 載入中');
    await expect.poll(() => requests.length).toBe(2);
  } finally {
    release();
  }
  await expect(firstMetrics).toHaveText(/EPS年增 [+-]?\d+\.\d%營收年增 [+-]?\d+\.\d%/);
  await expect(rows.nth(2).locator('.screener-display-metrics')).toHaveText('EPS年增 —營收年增 —');
  await expect(sort).toHaveValue('default');
  await expect(firstSymbols.nth(0)).toHaveText('NVDA');
  await expect(firstSymbols.nth(1)).toHaveText('AAPL');

  await resultScroller(page).evaluate(list => list.scrollTo(0, list.scrollHeight));
  await expect(firstSymbols.last()).toHaveText('FIX19');
  await expect(rows.last().locator('.screener-display-metrics')).toHaveText('EPS年增 —營收年增 —');
  expect(requests).toHaveLength(2);
});

test('a failed growth load keeps report rows visible and labels the failed cells', async ({ page }) => {
  await mockSite(page, { fundamentals: { growth: 'missing' } });
  await page.route('**/atlas/valuation/us-growth.json', route => route.fulfill({ status: 503 }));
  await page.goto('./?page=screener&group=us_all');
  const rows = page.locator('.screener-row');
  await expect(rows).toHaveCount(9);
  await page.getByRole('combobox', { name: '選股結果欄位' }).selectOption('fundamental');
  await expect(rows.first().locator('.screener-display-metrics')).toHaveText('EPS年增 讀取失敗營收年增 讀取失敗');
  await expect(rows).toHaveCount(9);
  await expect(page.getByRole('combobox', { name: '排序' })).toHaveValue('default');
});

for (const viewport of [{ width: 1440, height: 900 }, { width: 1194, height: 834 },
  { width: 834, height: 1194 }, { width: 390, height: 844 }]) {
  test(`SC6 result metrics have space at ${viewport.width}×${viewport.height}`, async ({ page }, info) => {
    await page.setViewportSize(viewport);
    const report = buildReport(5);
    const group = (report.groups as { key: string; items: unknown[] }[]).find(entry => entry.key === 'us_all')!;
    group.items = [{ symbol: 'AAPL', name: 'Apple', close: 100, changePct: 1, maList: [20],
      asOf: report.reportDate, metrics: { r21: -0.4, volVsPrev: 1.4, ma: { 20: -0.6 }, ema20: 1.5 } }];
    await mockSite(page, { report, fundamentals: true });
    await page.goto('./?page=screener&group=us_all');
    await openScreenerMore(page);
    const selector = page.getByRole('combobox', { name: '選股結果欄位' });
    const row = page.locator('.screener-row').filter({ hasText: 'AAPL' }).first();
    for (const [mode, values] of [['technical', ['近 1 月報酬', '量比']], ['fundamental', ['EPS年增', '營收年增']]] as const) {
      await selector.selectOption(mode);
      for (const label of values) await expect(row.locator('.screener-display-metrics').getByText(label, { exact: true })).toBeVisible();
      await expect.poll(() => row.evaluate(element => {
        const within = element.getBoundingClientRect();
        return [...element.querySelectorAll('.screener-display-metrics > span')].filter(metric => {
          const box = metric.getBoundingClientRect();
          const inside = (actual: DOMRect, container: DOMRect) => actual.width > 0 && actual.height > 0
            && actual.x >= container.x - 1 && actual.right <= container.right + 1
            && actual.y >= container.y - 1 && actual.bottom <= container.bottom + 1;
          // A short label such as 量比 may legitimately be narrower than 32px.
          // Measure all rendered label/value text within its cell AND the row,
          // not an arbitrary min-width on the wrapper.
          const children = Array.from(metric.querySelectorAll(':scope > span, :scope > b'));
          const allTextFits = children.length === 2 && children.every(child => {
            const words = document.createRange();
            words.selectNodeContents(child);
            const lines = [...words.getClientRects()];
            return lines.length > 0 && lines.every(line => inside(line, box) && inside(line, within));
          });
          return inside(box, within) && allTextFits && metric.scrollWidth <= metric.clientWidth + 1;
        }).length;
      })).toBe(2);
      if (viewport.width === 390 && mode === 'fundamental' && info.project.name.toLowerCase().includes('webkit'))
        await row.screenshot({ path: info.outputPath('sc6-screener-metrics-390.png') });
    }
  });
}
