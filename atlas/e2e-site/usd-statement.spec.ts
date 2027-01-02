import { expect, test } from '../e2e-support/test';
import type { Page } from '@playwright/test';
import { mockDeviceAccount } from './account-fixture';
import { mockSite } from './mocks';

const quarterEnds = ['2024-03-31', '2024-06-30', '2024-09-30', '2024-12-31', '2025-03-31', '2025-06-30', '2025-09-30', '2025-12-31'];
/** A Chinese issuer that files in yuan. */
const issuer = {
  version: 1, symbol: 'BABA', market: 'US', currency: 'CNY', foreignReporter: true, generatedAt: '2027-01-01T00:00:00Z',
  annual: { end: ['2023-12-31', '2024-12-31', '2025-12-31'], fy: [2023, 2024, 2025], src: ['sec', 'sec', 'sec'],
    values: { revenue: [800e9, 900e9, 1000e9], netIncome: [80e9, 90e9, 100e9], epsDiluted: [30, 35, 40], equity: [900e9, 950e9, 1000e9] },
    firstReported: [null, { revenue: 920e9 }, null] },
  quarterly: { end: quarterEnds, fy: [2024, 2024, 2024, 2024, 2025, 2025, 2025, 2025], fq: [1, 2, 3, 4, 1, 2, 3, 4], src: quarterEnds.map(() => 'sec'),
    values: { revenue: quarterEnds.map((_, i) => (i < 4 ? 230e9 : 250e9)), netIncome: quarterEnds.map(() => 25e9), equity: quarterEnds.map(() => 1000e9) } },
};
const keys = Array.from({ length: 48 }, (_, i) => `${2022 + Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, '0')}`);
const all = (value: number) => Object.fromEntries(keys.map((key) => [key, value]));
const rates = { version: 1, currencies: { CNY: { source: '歐洲央行', sourceUrl: 'https://www.ecb.europa.eu', method: 'monthly', average: all(0.14), end: all(0.15) } } };

async function open(page: Page, query: string, file: object | null = rates) {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.route('**/my-stock-screener/report/financials/*.json', (route) => route.request().url().includes('/BABA.json')
    ? route.fulfill({ json: issuer }) : route.fulfill({ status: 404, body: 'not found' }));
  await page.route('**/my-stock-screener/report/fx/usd-monthly.json', (route) => file ? route.fulfill({ json: file }) : route.fulfill({ status: 404, body: 'not found' }));
  await page.goto(`./?page=financials&symbol=BABA&${query}`);
}

test('a foreign statement switches between its own currency and dollars, and remembers the choice', async ({ page }) => {
  await open(page, 'p=a&part=reports&view=table');
  const toggle = page.getByTestId('fin-currency');
  const income = page.getByRole('region', { name: '損益表數字表，可左右捲動' });
  const revenue = income.getByRole('row', { name: /^營收/ });
  await expect(toggle.getByRole('button', { name: '人民幣' })).toHaveAttribute('aria-pressed', 'true');
  await expect(revenue.getByRole('cell').first()).toContainText('1.00');
  await toggle.getByRole('button', { name: '美元' }).click();
  await expect(revenue).toContainText('億美元');
  await expect(revenue.getByRole('cell').first()).toContainText('1,400');
  await expect(toggle).toContainText('損益與現金流用當期平均匯率、資產負債用期末匯率換算');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);

  await page.reload();
  await expect(revenue).toContainText('億美元');
  await page.getByRole('button', { name: '資產負債' }).click();
  await expect(page.getByRole('region', { name: '資產負債數字表，可左右捲動' }).getByRole('row', { name: /^權益/ }).getByRole('cell').first()).toContainText('1,500');
  // Only filed amounts add up, so the restated-year note stays in yuan.
  await page.getByText('四季加總和全年不同（1 年）').click();
  await expect(page.getByText('金額為原幣（CNY）')).toBeVisible();
  await expect(page.getByText('當年原本申報 9,200億，之後重編')).toBeVisible();
});

test('the overview follows the choice, and a chart bar names what a restated year was first filed as', async ({ page }) => {
  await open(page, 'p=q&part=overview');
  await page.getByTestId('fin-currency').getByRole('button', { name: '美元' }).click();
  await expect(page.getByRole('region', { name: '當季財報' })).toContainText('億美元');
  await page.goto('./?page=financials&symbol=BABA&p=a&part=reports&view=chart');
  const growth = page.locator('[data-group="growth"]');
  await growth.getByRole('button', { name: '營收', exact: true }).click();
  await growth.getByRole('button', { name: /^FY2024 營收/ }).click();
  await expect(growth.getByTestId('fin-first-reported')).toHaveText('當年原本申報 1,288 億美元，之後重編');
});

test('without official rates the statement stays in its own currency and offers no switch', async ({ page }) => {
  await open(page, 'p=a&part=reports&view=table', null);
  await expect(page.getByRole('region', { name: '損益表數字表，可左右捲動' })).toContainText('兆人民幣');
  await expect(page.getByTestId('fin-currency')).toHaveCount(0);
});
