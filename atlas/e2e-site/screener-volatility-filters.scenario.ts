import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { buildReport, mockSite } from './mocks';

test('ATR and range-width filter controls preserve deep links, inclusive caps and independent removal', async ({ page }) => {
  const report = buildReport(20);
  const group = (report.groups as { key: string; market: string; items: unknown[] }[]).find(row => row.market === 'TW')!;
  group.items = [
    { symbol: '5000.TW', atrPct: 0, range20: 0 },
    { symbol: '5001.TW', atrPct: 3, range20: 15 },
    { symbol: '5002.TW', atrPct: 2, range20: 15.01 },
    { symbol: '5003.TW', atrPct: null, range20: 8 },
    { symbol: '5004.TW', atrPct: 4, range20: 8 },
  ].map(({ symbol, atrPct, range20 }) => ({
    symbol, name: symbol, status: 'matched', close: 105, changePct: 1, maList: [20], maValues: { 20: 100 },
    asOf: report.reportDate, metrics: { atrPct, range20 },
  }));
  await mockSite(page, { report });
  await page.goto(`./?page=screener&group=${group.key}&f=atr%3A3%3Brng%3A15`);
  const rows = page.locator('.screener-row');
  await expect(rows).toHaveCount(2);
  await expect(rows.filter({ hasText: '5001' })).toHaveCount(1);
  await page.getByRole('button', { name: '移除條件：ATR% ≤3', exact: true }).click();
  await expect(rows).toHaveCount(4);
  expect(new URL(page.url()).searchParams.get('f')).toBe('rng:15');
  await page.getByRole('button', { name: '移除條件：20 日區間寬度 ≤15%', exact: true }).click();
  await expect(rows).toHaveCount(5);
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();

  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '篩選條件' });
  const atr = dialog.getByRole('group', { name: 'ATR% 上限', exact: true });
  const range = dialog.getByRole('textbox', { name: '20 日區間寬度 上限（%）', exact: true });
  await atr.getByRole('button', { name: '≤2%', exact: true }).click();
  await range.fill('0');
  await expect(range).toHaveAttribute('aria-invalid', 'true');
  await range.fill('1001');
  await expect(range).toHaveAttribute('aria-invalid', 'true');
  await range.fill('15');
  await expect(range).toHaveAttribute('aria-invalid', 'false');
  await dialog.getByRole('button', { name: '套用（1 檔）', exact: true }).click();
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('5000');
  expect(new URL(page.url()).searchParams.get('f')).toBe('atr:2;rng:15');
});
