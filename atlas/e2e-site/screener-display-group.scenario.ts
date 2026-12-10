import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { buildReport, mockSite, screenerFixtures } from './mocks';

test('switching result columns only changes visible values, not screening, order, downloads or requests', async ({ page }) => {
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
  await expect(alpha.locator('.screener-display-metrics')).toHaveText('近月報酬 +4.6%量比 1.5');
  await expect(beta.locator('.screener-display-metrics')).toHaveText('近月報酬 —量比 2.0');
  await selector.selectOption('fundamental');
  await expect(beta.locator('.screener-display-metrics')).toHaveText('EPS年增 —營收年增 —');
  await expect(page.getByText('只顯示已載入資料；— 為未載入或缺值。')).toBeVisible();
  expect(growthRequests).toBe(0);
  await expect(sort).toHaveValue('gain');
  await expect(rows.nth(0)).toContainText('RIVN');
  await expect(rows).toHaveCount(2);
  await expect(page).toHaveURL(url);
  await page.locator('body').evaluate(body => { delete body.dataset.screenerCsv; });
  await exportButton.click();
  await expect(page.locator('body')).toHaveAttribute('data-screener-csv', expectedCsv!);

  // An existing sort, not the display mode, triggers growth data.
  await sort.selectOption('eps');
  await expect(beta.locator('.screener-display-metrics')).toHaveText('EPS年增 +45.0%營收年增 +8.0%');
  const fetched = growthRequests;
  expect(fetched).toBeGreaterThan(0);
  await selector.selectOption('default');
  await expect(alpha.locator('.row-mas')).toContainText('MA20');
  await expect(page).toHaveURL(url);
  expect(growthRequests).toBe(fetched);
});
