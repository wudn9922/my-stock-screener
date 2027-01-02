import { expect, test } from '../e2e-support/test';
import type { Page } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite } from './mocks';

const ends = ['2023-06-30', '2023-12-31', '2024-06-30', '2024-12-31', '2025-06-30', '2025-12-31'];
/** A company that files twice a year: the first halves in full, the second halves with their balance sheet only. */
const issuer = {
  version: 1, symbol: 'RIO', market: 'US', currency: 'USD', foreignReporter: true, generatedAt: '2027-01-01T00:00:00Z',
  annual: { end: ['2023-12-31', '2024-12-31', '2025-12-31'], fy: [2023, 2024, 2025], src: ['sec', 'sec', 'sec'],
    values: { revenue: [54e9, 53.6e9, 57.6e9], netIncome: [10e9, 11.5e9, 9.9e9], epsDiluted: [6.2, 7.07, 6.08], equity: [54e9, 55e9, 62e9] } },
  quarterly: { end: ['2026-06-30'], fy: [2026], fq: [2], src: ['yahoo'], values: { totalAssets: [130e9] } },
  reportingCadence: 'half-year',
  halfYear: { end: ends, fy: [2023, 2023, 2024, 2024, 2025, 2025], half: [1, 2, 1, 2, 1, 2], src: ends.map(() => 'sec'),
    values: {
      revenue: [26e9, null, 26.8e9, null, 26.9e9, null], netIncome: [5.1e9, null, 5.8e9, null, 4.5e9, null],
      epsDiluted: [3.14, null, 3.558, null, 2.765, null], operatingCashFlow: [7e9, null, 7.1e9, null, 6.9e9, null],
      equity: [52e9, 54e9, 55.2e9, 55.2e9, 58.2e9, 62.2e9],
    } },
};

async function open(page: Page, query: string, document: object = issuer) {
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/my-stock-screener/report/financials/*.json', (route) => route.request().url().includes('/RIO.json')
    ? route.fulfill({ json: document }) : route.fulfill({ status: 404, body: 'not found' }));
  await page.goto(`./?page=financials&symbol=RIO&${query}`);
}
const noSideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

test('a company that reports twice a year shows its halves in place of empty quarters', async ({ page }) => {
  await open(page, 'p=q&part=reports&view=chart');
  const report = page.getByTestId('fin-half-year');
  await expect(page.getByRole('group', { name: '期間' }).getByRole('button', { name: '半年' })).toHaveAttribute('aria-pressed', 'true');
  const chart = report.getByRole('group', { name: '半年營收直條圖', exact: true });
  await expect(chart.getByRole('button')).toHaveCount(6);
  await expect(chart.getByRole('button', { name: /FY2025 下半年 營收 307 億美元（推算），YoY \+14\.6%/ })).toHaveAttribute('aria-pressed', 'true');
  await chart.getByRole('button', { name: /FY2025 上半年 營收 269 億美元，YoY \+0\.4%/ }).click();
  await expect(report.locator('.fin-big').first()).toHaveText('269');
  await report.getByRole('button', { name: 'EPS', exact: false }).first().click();
  await expect(report.locator('.fin-big-unit').first()).toHaveText('美元／普通股');
  expect(await noSideways(page)).toBeLessThanOrEqual(0);

  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  const income = report.getByRole('region', { name: '半年損益表數字表，可左右捲動' });
  await expect(income.locator('thead b')).toHaveText(['FY2025 下半年', 'FY2025 上半年', 'FY2024 下半年', 'FY2024 上半年', 'FY2023 下半年', 'FY2023 上半年']);
  await page.reload();
  await expect(income).toBeVisible();
  await report.getByRole('button', { name: '資產負債' }).click();
  await expect(report.getByRole('region', { name: '半年資產負債數字表，可左右捲動' }).locator('thead b').first()).toHaveText('FY2025 下半年');
  expect(await noSideways(page)).toBeLessThanOrEqual(0);

  await page.getByRole('group', { name: '期間' }).getByRole('button', { name: '年度' }).click();
  await expect(report).toHaveCount(0);
  await expect(page.getByRole('region', { name: /資產負債數字表/ }).locator('thead b').first()).toHaveText('FY2025');
});

test('the overview names the latest half with results', async ({ page }) => {
  await open(page, 'p=q&part=overview');
  const strip = page.getByRole('region', { name: '最近半年報' });
  await expect(strip).toContainText('FY2025 下半年');
  await expect(strip).toContainText('沒有單季數字。下半年金額為推算');
  await expect(strip.getByRole('listitem')).toHaveCount(3);
  await expect(page.getByText('當季財報')).toHaveCount(0);
  await expect(page.getByText('FY2025：EPS 6.08美元、營收 576億美元')).toBeVisible();
});

test('an issuer with real quarters keeps them, and its halves follow below', async ({ page }) => {
  const quarters = { end: ['2025-09-30', '2025-12-31'], fy: [2025, 2025], fq: [3, 4], src: ['sec', 'sec'], values: { revenue: [14e9, 15e9], netIncome: [2e9, 3e9] } };
  await open(page, 'p=q&part=reports&view=table', { ...issuer, quarterly: quarters });
  await expect(page.getByRole('group', { name: '期間' }).getByRole('button', { name: '季度' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('region', { name: '損益表數字表，可左右捲動', exact: true }).locator('thead b').first()).toContainText('Q4');
  await expect(page.getByTestId('fin-half-year')).toBeVisible();
});
