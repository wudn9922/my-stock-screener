import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { archives } from './archive-fixture';
import { buildReport, mockSite } from './mocks';

test('[B46-PROFIT] 9933 淨利率提醒不等於高業外，選擇排除才改變選股結果', async ({ page }, info) => {
  const day = '2026-12-31';
  const report = buildReport(3);
  report.reportDate = day;
  const group = (report.groups as { key: string; items: Record<string, unknown>[] }[]).find(g => g.key === 'tw_all')!;
  const template = group.items[0]!;
  const rows = [['9933.TW', '中鼎'], ['2330.TW', '台積電'], ['5003.TW', '業外範例']];
  group.items = rows.map(([symbol, name]) => ({ ...template, symbol, name, close: 59.5, asOf: day, note: '' }));
  await page.clock.setFixedTime(new Date('2027-01-01T01:30:00Z'));
  await mockSite(page, { report });
  await page.route('**/atlas/valuation/tw.json', route => route.fulfill({ json: { version: 1, market: 'TW', twTtmBasis: 'published-v1',
    items: Object.fromEntries(rows.map(([symbol]) => [symbol, { epsTtm: 6.69, epsTtmCalculated: 6.9194, epsAnnual: 1.8742,
      exchangePeTtm: 8.89, asOf: day, source: 'TWSE', fiscalYear: 2025,
      ...(symbol === '9933.TW' ? { profitQuality: { margin: { period: '2026Q3', percent: 9.48, baseYear: 2025, basePercent: 1.84 } } }
        : symbol === '5003.TW' ? { profitQuality: { nonOp: { percent: 51, period: '2026Q2' } } } : {}) }])) } }));
  await archives(page, ['9933.TW'], () => ['2026-12-28','2026-12-29','2026-12-30',day].map(time => ({
    time: Date.parse(time + 'T01:00:00Z') / 1000, open: 58, low: 57, high: 60, close: 59.5, volume: 1000000,
  })));
  const reads: string[] = [];
  page.on('request', req => { if (/\/report\/financials\//.test(req.url())) reads.push(req.url()); });
  await page.goto('./?page=screener&group=tw_all');
  const detail = page.getByRole('button', { name: '詳細', exact: true });
  if (await detail.count()) await detail.click();
  const card = page.locator('.screener-row', { hasText: '中鼎' });
  await expect(card.locator('.pe-value')).toHaveText('8.6');
  const label = 'after';
  {
    await card.getByRole('button', { name: '淨利率異常偏高' }).click();
    const dialog = page.getByRole('dialog', { name: '淨利率異常偏高' });
    await expect(dialog).toContainText('2026Q3 淨利率 9.5%');
    await expect(dialog).toContainText('2025 全年 1.8%');
    await expect(dialog).toContainText('尚未證明是一次性收益');
    await dialog.getByRole('button', { name: '關閉' }).click();
  }
  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.getByRole('navigation', { name: '篩選分類' }).getByRole('button', { name: '基本面' }).click();
  const pe = sheet.getByRole('region', { name: '本益比', exact: true });
  await pe.getByRole('button', { name:'≤20 倍', exact:true }).click();
  await expect(sheet.getByRole('button', {name:'套用（3 檔）'})).toBeEnabled();
  await pe.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('b46-profit-filters-'+label+'.png'), animations:'disabled', scale:'css' });
  {
    const toggle = pe.getByRole('switch', { name: '排除業外占比高的' });
    await expect(toggle).not.toBeChecked();
    await pe.getByText('排除業外占比高的', { exact: true }).click();
    await expect(toggle).toBeChecked();
    await sheet.getByRole('button', { name: '套用（2 檔）' }).click();
    await expect(card).toBeVisible();
    await expect(page.locator('.screener-row', { hasText:'台積電' })).toBeVisible();
    await expect(page.locator('.screener-row', { hasText:'業外範例' })).toHaveCount(0);
    await page.reload();
    await expect(page.locator('.screener-row')).toHaveCount(2);
  }
  expect(reads).toHaveLength(0);
  await page.goto('./?page=chart&symbol=9933.TW');
  await expect(page.getByTestId('valuation')).toContainText('TTM8.6');
  await expect(page.getByTestId('valuation')).toContainText('31.8');
  await page.getByTestId('valuation-help-toggle').click();
  const help = page.getByRole('region', {name:'本益比說明'});
  await expect(help).toContainText('尚未證明是一次性收益');
  await expect(help).toBeVisible();
  const note = help.locator('p', { hasText: '尚未證明是一次性收益' });
  expect(await note.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  const warning = page.getByTestId('valuation-help-toggle');
  const noOverlap = await warning.evaluate(el => {
    const badge = el.querySelector('small')?.getBoundingClientRect();
    const ttm = el.closest('.ws-stock-statistics')?.querySelector('dl')?.getBoundingClientRect();
    return badge && ttm && badge.left >= ttm.right - 1;
  });
  expect(noOverlap).toBe(true);
  await page.screenshot({ path: info.outputPath('b46-profit-stock-'+label+'.png'), animations:'disabled', scale:'css' });
});
