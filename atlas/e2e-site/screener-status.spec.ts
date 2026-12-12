import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite } from './mocks';

/** Unmatched / failed stocks in fixed and custom groups (fixture: tw_g1 = 3 matched + 2 unmatched + 1 failed). */

test('Taiwan fixed group displays separate MA outcomes and data failures', async ({ page }) => {
  await mockSite(page);
  await page.goto('./?page=screener&group=tw_g1');
  const rows = page.locator('.screener-row');
  await expect(rows).toHaveCount(6);
  await expect(page.locator('.screener-row.is-unmatched')).toHaveCount(2);
  await expect(page.locator('.screener-row.is-failed')).toHaveCount(1);
  await expect(page.locator('.screener-row.is-unmatched .status-badge').first()).toHaveText('未符合');
  await expect(page.locator('.screener-row.is-failed .status-badge')).toHaveText('無法判定');
  await expect(page.locator('.screener-row.is-failed')).toContainText('下載失敗');
  await expect(page.locator('.screener-row.is-failed .row-quote b')).toHaveText('—');

  const chip = page.locator('.chip-row').filter({ hasText: '台股' }).getByRole('button', { name: /權值精選/ });
  await expect(chip.locator('.chip-count')).toHaveText('3');
  await expect(chip.locator('.chip-unmatched')).toHaveText('未符合 2');
  await expect(chip.locator('.chip-unavailable')).toHaveText('資料無法判定 1');
  await expect(page.locator('.result-count')).toHaveText('符合 3 檔 · 未符合 2 檔 · 資料無法判定 1 檔');

  const control = page.getByRole('group', { name: '依分組判定篩選' });
  await expect(control.getByRole('button', { name: /^全部/ })).toHaveAttribute('aria-pressed', 'true');
  const reportOrder = await rows.locator('.row-id b').allTextContents();
  await control.getByRole('button', { name: /^符合\s*3$/ }).click();
  await expect(rows).toHaveCount(3);
  await expect(rows.locator('.row-id b')).toHaveText(reportOrder.slice(0, 3));
  await expect(page.locator('.status-badge')).toHaveCount(0);
  await control.getByRole('button', { name: /^未符合\s*2$/ }).click();
  await expect(rows.locator('.row-id b')).toHaveText(reportOrder.slice(3, 5));
  await expect(rows.locator('.status-badge')).toHaveText(['未符合', '未符合']);
  await control.getByRole('button', { name: /^資料無法判定\s*1$/ }).click();
  await expect(rows.locator('.row-id b')).toHaveText(['6505']);
  await expect(rows.locator('.status-badge')).toHaveText('無法判定');
  await control.getByRole('button', { name: /^全部/ }).click();
  await expect(rows.locator('.row-id b')).toHaveText(reportOrder);

  // No horizontal page overflow with the control on a phone.
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test('sorting keeps failed rows last; the search box finds a row by its reason', async ({ page }) => {
  await mockSite(page);
  await page.goto('./?page=screener&group=tw_g1');
  await page.getByRole('combobox', { name: '排序' }).selectOption('symbol');
  const symbols = await page.locator('.screener-row .row-id b').allTextContents();
  expect(symbols.at(-1)).toBe('6505');
  await page.getByRole('searchbox', { name: '在群組內篩選' }).fill('下載失敗');
  await expect(page.locator('.screener-row')).toHaveCount(1);
});

test('a failed row still opens its chart', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  const requested = await mockSite(page);
  await page.goto('./?page=screener&group=tw_g1');
  await page.getByRole('searchbox', { name: '在群組內篩選' }).fill('6505');
  await page.locator('.screener-row.is-failed').click();
  await expect(page).toHaveURL(/page=chart&symbol=6505\.TW/);
  await expect.poll(() => requested.includes('6505.TW')).toBe(true);
});

test('full-market lists have no unmatched control', async ({ page }) => {
  await mockSite(page);
  await page.goto('./?page=screener&group=tw_all');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await expect(page.getByRole('group', { name: '依分組判定篩選' })).toHaveCount(0);
  await expect(page.locator('.status-badge')).toHaveCount(0);
});

test('a group without unmatched stocks looks as before', async ({ page }) => {
  await mockSite(page);
  await page.goto('./?page=screener&group=us_g1');
  await expect(page.locator('.screener-row')).toHaveCount(3);
  await expect(page.getByRole('group', { name: '依分組判定篩選' })).toHaveCount(0);
  await expect(page.locator('.chip-row').filter({ hasText: '美股' }).getByRole('button', { name: /權值精選/ }).locator('.chip-unmatched')).toHaveCount(0);
});
