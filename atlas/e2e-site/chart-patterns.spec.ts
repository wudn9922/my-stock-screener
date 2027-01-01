import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { buildReport, mockSite } from './mocks';

const day = '2026-12-24';
const patterns = { version: 1, markets: { TW: { asOf: day, rows: [
  { symbol: '2388.TW', pattern: 'w', status: 'forming', note: '兩底等高，前段跌 53%', low: 42, level: 53.8, distPct: 1.32, near: true },
  { symbol: '6470.TWO', pattern: 'flat', status: 'broken', note: '橫盤 20 週', low: 40, level: 48.2, distPct: -9.91, days: 2 },
  { symbol: '2330.TW', pattern: 'flatbox', status: 'forming', note: '橫盤 20 週', low: 30, level: 40, distPct: 8, near: false },
] } } };

test('filters rows by chart pattern, labels them and hides unfiltered rows when the source fails', async ({ page }) => {
  const report = buildReport(3);
  const group = (report.groups as { market: string; key: string; items: unknown[] }[]).find(entry => entry.market === 'TW')!;
  group.items = ['2388.TW', '6470.TWO', '2330.TW'].map(symbol => ({
    symbol, name: symbol, status: 'matched', close: 100, changePct: 1,
    maList: [20], maValues: { 20: 95 }, asOf: report.reportDate,
  }));
  await mockSite(page, { report });
  let available = true;
  await page.route('**/report/chart-patterns.json', route => available ? route.fulfill({ json: patterns }) : route.fulfill({ status: 503 }));
  await page.goto(`./?page=screener&group=${group.key}`);
  await expect(page.locator('.screener-row')).toHaveCount(3);
  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  const section = sheet.getByRole('region', { name: 'K 線型態', exact: true });
  await expect(section).toContainText(`${day} 收盤`);
  await section.getByRole('button', { name: '一字型', exact: true }).click();
  await section.getByRole('button', { name: 'W底／ABC' }).click();
  await expect(sheet.getByRole('button', { name: '套用（2 檔）' })).toBeVisible();
  await section.getByRole('button', { name: '只看快突破' }).click();
  await sheet.getByRole('button', { name: '套用（1 檔）' }).click();
  const rows = page.locator('.screener-row');
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText('W底／ABC 差1.3%');
  expect(new URL(page.url()).searchParams.get('f')).toBe('kp:w,flat:near');
  await page.goto(`./?page=screener&group=${group.key}&f=kp:all:broken`);
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText('一字型 突破第2天');
  await page.goto(`./?page=screener&group=${group.key}&f=kp:flatbox`);
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText('準一字型-大箱型 差8.0%');
  await page.goto(`./?page=screener&group=${group.key}&f=kp:all:broken`);
  available = false;
  await page.reload();
  const alert = page.getByRole('alert').filter({ hasText: 'K 線型態資料尚未產生或暫時無法取得' });
  await expect(alert).toBeVisible();
  await expect(rows).toHaveCount(0);
  available = true;
  await alert.getByRole('button', { name: '重新載入' }).click();
  await expect(rows).toHaveCount(1);
});
