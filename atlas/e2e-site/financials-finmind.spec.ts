import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';

/** Synthetic Taiwan statements file written by build_financials_tw_finmind.py (made-up numbers, symbol 9999.TW). */
const finmindFile = readFileSync(resolve(import.meta.dirname, '../tests/fixtures/financials/tw-finmind.json'), 'utf8');

async function openFinmindPage(page: Page) {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/financials/*.json', (route) => {
    const key = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!.replace(/\.json$/, ''));
    if (key !== '9999.TW') return route.fulfill({ status: 404, body: 'not found' });
    return route.fulfill({ status: 200, contentType: 'application/json', body: finmindFile });
  });
  await page.goto('./?page=financials&symbol=9999.TW');
}

const noHorizontalScroll = (page: Page) =>
  page.evaluate(() => {
    const main = document.getElementById('main')!;
    return Math.max(document.scrollingElement!.scrollWidth - innerWidth, main.scrollWidth - main.clientWidth);
  });

test('FinMind statements page: cards, provenance, statement source row; desktop and 390px phone', async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await page.setViewportSize({ width: 1280, height: 900 });
  await openFinmindPage(page);

  await expect(page.locator('.fin-title')).toContainText('9999');
  const sourceSummary = page.locator('.fin-notes > summary');
  await sourceSummary.click();
  await expect(page.getByTestId('financials-currency')).toBeVisible();
  await expect(page.getByTestId('financials-currency')).toHaveText('財報幣別：TWD');
  await sourceSummary.click();
  await expect(page.locator('.fin-title')).toContainText('上市');
  await expect(page.locator('.fin-card')).toHaveCount(6);
  await expect(page.locator('.fin-depth')).toContainText('FinMind（公開資訊觀測站）申報歷史');
  await expect(page.locator('.fin-notes')).toContainText('公開資訊觀測站（FinMind）');

  const growth = page.locator('.fin-card[data-group="growth"]');
  await growth.getByRole('button', { name: '營收', exact: true }).click();
  await growth.getByRole('button', { name: /^FY2016 營收/ }).click();
  await expect(growth.locator('.fin-detail')).toContainText('FinMind');

  const profit = page.locator('.fin-card[data-group="profitability"]');
  await expect(profit).toContainText('毛利');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  await expect(page.locator('.fin-source-row td').first()).toContainText('FinMind');
  await expect(page.locator('.fin-table-note')).toContainText('數字表顯示所有已取得期別');
  await page.screenshot({ path: testInfo.outputPath('finmind-desktop.png'), fullPage: true });
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);

  await page.setViewportSize({ width: 390, height: 844 });
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: testInfo.outputPath('finmind-phone-table.png'), fullPage: true });
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '圖表' }).click();
  await expect(page.locator('.fin-card')).toHaveCount(6);
  await expect(page.locator('.fin-card[data-group="profitability"]')).toContainText('毛利');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: testInfo.outputPath('finmind-phone.png'), fullPage: true });
  await page.locator('.fin-card[data-group="growth"]').screenshot({ path: testInfo.outputPath('finmind-phone-growth.png') });
  await profit.screenshot({ path: testInfo.outputPath('finmind-phone-profit.png') });
  expect(errors).toEqual([]);
});

test('older TW filings open separately from all current-period financial metrics', async ({ page }) => {
  let requests = 0;
  await openFinmindPage(page);
  await page.route('**/report/tw-legacy-income/9999.TW.json', route => {
    requests++;
    return route.fulfill({ json: { version: 1, symbol: '9999.TW', basis: 'ROC_GAAP', currency: 'TWD',
      filedYtd: { '2012Q4': { scope: 'individual', revenueLabel: '營業收入', incomeLabel: '本期淨利(淨損)',
        revenue: 50000000, netIncome: 3000000, epsBasic: 99.77 } },
      providerQuarter: { '2012Q4': { revenue: 7000000, netIncome: 450000, epsBasic: 2.21 } },
    } });
  });
  const summary = page.getByText('較早財報：2011–2012（ROC GAAP）', { exact: true });
  await expect(summary).toBeVisible();
  expect(requests).toBe(0);
  const growth = page.locator('.fin-card[data-group="growth"]');
  const before = await growth.innerText();
  await summary.click();
  const table = page.getByRole('region', { name: /舊制財報數字表/ });
  await expect(table.getByRole('row', { name: /2012 全年・MOPS/ })).toContainText('99.77');
  await expect(table.getByRole('row', { name: /2012Q4 單季・FinMind/ })).toContainText('2.21');
  await expect(page.getByText(/不與 IFRS 混算成長率、平均或本益比/)).toBeVisible();
  expect(await growth.innerText()).toBe(before);
  expect(requests).toBe(1);
});
