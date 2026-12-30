import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockDeviceAccount } from './account-fixture';
import { mockSite } from './mocks';

const statements = readFileSync(resolve(import.meta.dirname, '../../docs/report/financials/AAPL.json'), 'utf8');
const taiwan = readFileSync(resolve(import.meta.dirname, '../tests/fixtures/financials/tsmc-twd.json'), 'utf8');
const quarters = [['2025-12-31', 2.85, 2.67], ['2026-03-31', 2.01, 1.95], ['2026-06-30', 1.92, 2.02], ['2026-09-30', 2.1, 2.1]]
  .map(([end, actual, estimate]) => ({ end, actual, estimate }));
const answer = { symbol: 'AAPL', quarters, next: [
  { period: '0q', end: '2026-12-31', estimate: 3.02, analysts: 31 }, { period: '+1q', end: '2027-03-31', estimate: 2.14, analysts: 28 },
  { period: '0y', end: '2027-09-30', estimate: 9.31, analysts: 40 }, { period: '+1y', end: '2028-09-30', estimate: 10.12, analysts: 37 }] };

test('US statements show the owner the adjusted EPS next to the estimate, and nothing for Taiwan', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page, true);
  await page.route('**/report/financials/AAPL.json', route => route.fulfill({ contentType: 'application/json', body: statements }));
  await page.route('**/report/financials/2330.TW.json', route => route.fulfill({ contentType: 'application/json', body: taiwan }));
  await page.route('**/market-chart?analystEps=AAPL', route => route.fulfill({ json: answer }));
  await page.goto('./?page=financials&symbol=AAPL&part=valuation');
  const card = page.getByRole('article', { name: '調整後 EPS 與法人預估' });
  await expect(card.getByRole('row')).toHaveCount(5);
  await expect(card.getByRole('row').nth(2)).toContainText('−5.0%');
  await expect(card).toContainText('31 位分析師');
  const fits = await card.evaluate(node => [...node.querySelectorAll('table, dl')].every(part => part.scrollWidth <= part.clientWidth + 1 &&
    part.getBoundingClientRect().right <= node.getBoundingClientRect().right + 1));
  expect(fits).toBe(true);
  for (const view of ['chart', 'table']) {
    if (view === 'table') {
      await page.getByTestId('financials-part-reports').click();
      await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
      await page.getByTestId('financials-part-valuation').click();
    }
    await expect.poll(() => card.evaluate(node => node.getBoundingClientRect().top - node.previousElementSibling!.getBoundingClientRect().bottom)).toBeGreaterThan(8);
  }
  await page.goto('./?page=financials&symbol=2330.TW&part=valuation');
  await expect(page.locator('.pe-river')).toBeVisible();
  await expect(card).toHaveCount(0);
});

test('anyone else is refused once and sees the statements without the card; a visitor is not even asked about', async ({ page }) => {
  let asked = 0;
  await mockSite(page);
  await page.route('**/report/financials/AAPL.json', route => route.fulfill({ contentType: 'application/json', body: statements }));
  await page.route('**/market-chart?analystEps=AAPL', route => { asked++; return route.fulfill({ status: 403, json: { status: 'denied' } }); });
  await page.goto('./?page=financials&symbol=AAPL&part=valuation');
  await expect(page.locator('.pe-river')).toBeVisible();
  expect(asked).toBe(0);
  await mockDeviceAccount(page);
  await page.reload();
  await expect(page.locator('.pe-river')).toBeVisible();
  await expect.poll(() => asked).toBe(1);
  await expect(page.getByRole('article', { name: '調整後 EPS 與法人預估' })).toHaveCount(0);
  await page.getByTestId('financials-part-reports').click();
  await expect(page.locator('.fin-cards').first()).toBeVisible();
});

test('a visitor sees the company\'s own adjusted EPS next to the filed one, without estimates', async ({ page }) => {
  await mockSite(page);
  await page.route('**/report/financials/AAPL.json', route => route.fulfill({ contentType: 'application/json', body: statements }));
  await page.route('**/report/adjusted-eps/us-view.json', route => route.fulfill({ json: { version: 1, stocks: { AAPL: [['2026-03-31', 2.01], ['2026-06-30', -1.92]] } } }));
  await page.goto('./?page=financials&symbol=AAPL&part=valuation');
  const card = page.getByRole('article', { name: '調整後 EPS', exact: true });
  await expect(card.getByRole('row')).toHaveCount(3);
  await expect(card.getByRole('columnheader')).toHaveText(['季度', '調整後', 'GAAP']);
  await expect(card.getByRole('row').nth(1)).toContainText('−1.92');
  await expect(card).toContainText('公司財報公告');
  await expect(card).not.toContainText('Yahoo');
});
