import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';

/** Synthetic Taiwan statements file written by build_financials_tw_finmind.py (made-up numbers, symbol 9999.TW). */
const finmindFile = readFileSync(resolve(import.meta.dirname, '../tests/fixtures/financials/tw-finmind.json'), 'utf8');

async function openFinmindPage(page: Page, file = finmindFile) {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/financials/*.json', (route) => {
    const key = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!.replace(/\.json$/, ''));
    if (key !== '9999.TW') return route.fulfill({ status: 404, body: 'not found' });
    return route.fulfill({ status: 200, contentType: 'application/json', body: file });
  });
  await page.goto('./?page=financials&symbol=9999.TW&part=reports');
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

test('TW YTD CapEx decline shows a quarterly gap with its reason and a real annual total', async ({ page }) => {
  const sample = {
    version: 1, symbol: '9999.TW', market: 'TW', currency: 'TWD', fyEndMonth: 12,
    annual: {
      end: ['2025-12-31'], src: ['finmind'], values: { capex: [97e8], operatingCashFlow: [160e8], revenue: [300e8] },
    },
    quarterly: {
      end: ['2025-03-31', '2025-06-30', '2025-09-30', '2025-12-31'],
      src: ['finmind', 'finmind', 'finmind', 'finmind'],
      values: { capex: [15e8, 28e8, 58e8, -4e8], operatingCashFlow: [21e8, 29e8, 70e8, 40e8], revenue: [70e8, 75e8, 80e8, 75e8] },
    },
  };
  await openFinmindPage(page, JSON.stringify(sample));
  const period = page.getByRole('group', { name: '期間', exact: true });
  const mode = page.getByRole('group', { name: '顯示方式' });
  const latest = (label: string) => page.locator('.fin-table').getByRole('row', { name: new RegExp(`^${label}`) }).getByRole('cell').first();
  await period.getByRole('button', { name: '季度', exact: true }).click();
  await mode.getByRole('button', { name: '表格' }).click();
  await page.getByRole('group', { name: '報表' }).getByRole('button', { name: '現金流', exact: true }).click();
  for (const label of ['資本支出', '自由現金流']) {
    await expect(latest(label).locator('.fin-cell-value')).toHaveText('—');
    await expect(latest(label)).toHaveAttribute('title', '累計數下降，單季無法拆分');
  }
  await page.getByText(/^為什麼有空白/).click();
  await expect(page.locator('.fin-gap-note')).toContainText('資本支出（FY2025 Q4）：累計數下降，單季無法拆分。');

  await mode.getByRole('button', { name: '圖表' }).click();
  const cash = page.locator('.fin-card[data-group="cashFlow"]');
  await cash.locator('summary').first().click();
  await cash.getByRole('button', { name: 'FCF 利潤率', exact: true }).click();
  await cash.getByRole('button', { name: /^FY2025 Q4 FCF 利潤率 無資料/ }).click();
  await expect(cash.locator('.fin-detail-value b')).toHaveText('—');
  await cash.getByText('公式與計算說明', { exact: true }).click();
  await expect(cash.locator('.fin-reason')).toHaveText('未計算：累計數下降，單季無法拆分');

  await period.getByRole('button', { name: '年度', exact: true }).click();
  await mode.getByRole('button', { name: '表格' }).click();
  await page.getByRole('group', { name: '報表' }).getByRole('button', { name: '現金流', exact: true }).click();
  await expect(latest('資本支出').locator('.fin-cell-value')).toHaveText('97.0');
  await expect(latest('自由現金流').locator('.fin-cell-value')).toHaveText('63.0');
});
