import { readFileSync } from 'node:fs';
import { test, expect } from '../e2e-support/test';
import { isCompactConsole } from './console-nav';
import { mockSite } from './mocks';

const aapl = JSON.parse(readFileSync(new URL('../tests/fixtures/financials/us-full.json', import.meta.url), 'utf8'));

test('financials rejects a different issuer and cannot reuse it after a failed retry', async ({ page }) => {
  await mockSite(page);
  let requests = 0;
  await page.route('**/report/financials/AAPL.json', route => {
    if (++requests === 1) return route.fulfill({ json: { ...aapl, symbol: 'NVDA' } });
    if (requests === 2) return route.fulfill({ status: 503 });
    return route.fulfill({ json: aapl });
  });

  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
  await page.getByTestId('stock-tab-financials').click();
  await expect(page).toHaveURL(/page=financials&symbol=AAPL/);
  const alert = page.locator('.financials-page [role="alert"]');
  const figures = page.locator('.fin-quarter, .fin-card, .fin-quality, .fin-peers');
  await expect(alert).toContainText('財報代號與查詢代號不符');
  // The error replaces the figures on every sub-page, without another request.
  for (const part of ['reports', 'valuation', 'overview']) {
    await page.getByTestId(`financials-part-${part}`).click();
    await expect(alert).toContainText('財報代號與查詢代號不符');
    await expect(figures).toHaveCount(0);
  }
  if (!isCompactConsole(page)) {
    await page.locator('.data-health summary').click();
    const entry = page.locator('.health-entries li').filter({ hasText: 'AAPL 財報' });
    await expect(entry).toContainText('格式異常');
    await expect(entry).not.toContainText('財報檔可讀');
  }

  await alert.getByRole('button', { name: '重新載入' }).click();
  await expect(alert).toContainText('財報資料載入失敗');
  await expect(alert).toContainText('HTTP 503');
  await expect(figures).toHaveCount(0);
  await alert.getByRole('button', { name: '重新載入' }).click();
  await expect(page.locator('.fin-quarter')).toBeVisible();
  await expect(alert).toHaveCount(0);
  expect(requests).toBe(3);
});

test('expired AAPL financials show the original time across HTTP and transport failures until retry succeeds', async ({ page }) => {
  await mockSite(page);
  await page.clock.setFixedTime(new Date('2026-12-01T00:00:00Z'));
  let requests = 0;
  await page.route('**/report/financials/AAPL.json', route => {
    if (++requests === 1) return route.fulfill({ json: aapl });
    if (requests === 2) return route.fulfill({ status: 503 });
    if (requests === 3) return route.abort('failed');
    return route.fulfill({ json: { ...aapl, generatedAt: '2026-12-01T00:30:00Z' } });
  });
  await page.route('**/report/financials/NVDA.json', route => route.fulfill({ status: 503 }));
  const pick = async (symbol: string) => {
    await page.getByRole('button', { name: '切換股票' }).click();
    await page.locator('.fin-search input').fill(symbol);
    await page.locator('.fin-search .search-results li').filter({ hasText: symbol }).first().click();
    await expect(page.locator('.fin-title')).toContainText(symbol);
  };

  await page.goto('./?page=financials&symbol=AAPL');
  const quarter = page.getByRole('region', { name: '當季財報' });
  await expect(quarter).toBeVisible();
  const values = await quarter.locator('.fin-quarter-value').allTextContents();
  await pick('NVDA');
  await expect(page.getByText('財報資料載入失敗')).toBeVisible();
  await expect(quarter).toHaveCount(0);
  await page.clock.setFixedTime(new Date('2026-12-01T00:31:00Z'));
  await pick('AAPL');

  const warning = page.locator('.financials-page [role="alert"]');
  const health = page.locator('.health-entries li').filter({ hasText: 'AAPL 財報' });
  await expect(warning).toContainText('沿用舊資料（AAPL）');
  await expect(warning).toContainText('HTTP 503');
  await expect(warning).toContainText('檔案產生時間：2026/10/10 17:00');
  await expect(warning).toContainText('上次成功讀取：2026/12/01 08:00');
  await expect(quarter.locator('.fin-quarter-value')).toHaveText(values);
  if (!isCompactConsole(page)) {
    await page.locator('.data-health summary').click();
    await expect(health).toContainText('讀取失敗');
    await expect(health).toContainText('沿用');
    await expect(health).not.toContainText('財報檔可讀');
  }
  const retry = warning.getByRole('button', { name: '重試載入財報' });
  await retry.click();
  await expect(warning).toContainText('無法連線');
  await expect(warning).toContainText('上次成功讀取：2026/12/01 08:00');
  await expect(quarter.locator('.fin-quarter-value')).toHaveText(values);
  await retry.click();
  await expect(quarter).toBeVisible();
  await expect(warning).toHaveCount(0);
  if (!isCompactConsole(page)) {
    await expect(health).toContainText('財報檔可讀');
    await expect(health).toContainText('2026/12/01 08:30');
    await expect(health).not.toContainText('沿用');
  }
  expect(requests).toBe(4);
});
