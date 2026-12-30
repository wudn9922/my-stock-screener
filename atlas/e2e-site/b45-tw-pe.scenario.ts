import { createHash } from 'node:crypto';
import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { buildReport, mockSite } from './mocks';

const rows = [
  { symbol: '9933.TW', name: '中鼎', close: 58, value: '8.7' },
  { symbol: '6152.TW', name: '百一', close: 17.25, value: '8.2' },
  { symbol: '3234.TWO', name: '光環', close: 70, value: '虧損' },
];
const items = {
  '9933.TW': { epsTtm: 6.69, epsAnnual: 1.91, epsAnnualRestated: 1.8742, exchangePeTtm: 8.67 },
  '6152.TW': { epsTtm: 2.11, epsAnnual: -1.47, exchangePeTtm: 8.18 },
  '3234.TWO': { epsTtm: null, epsAnnual: -1.4, epsTtmCalculated: -0.62, epsTtmCalculation: 'restated', exchangePeTtm: null },
};

test('390px 詳細選股卡：近四季獲利、年度虧損與近四季虧損', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-12-30T12:30:00Z'));
  const report = buildReport(3);
  report.reportDate = '2026-12-30';
  const group = (report.groups as { key: string; items: Record<string, unknown>[] }[]).find(g => g.key === 'tw_all')!;
  const template = group.items[0]!;
  group.items = rows.map(({ symbol, name, close }) => ({ ...template, symbol, name, close, asOf: '2026-12-30',
    maValues: { 20: close }, changePct: 0, note: '', metrics: { ma: { 20: 0 } } }));
  await mockSite(page, { report });
  await page.route('**/atlas/valuation/tw.json', route => route.fulfill({ json: { version: 1, market: 'TW',
    items: Object.fromEntries(Object.entries(items).map(([symbol, row]) => [symbol, {
      ...row, fiscalYear: 2025, asOf: '2026-12-30', source: symbol.endsWith('.TWO') ? 'TPEx' : 'TWSE',
    }])) } }));
  await page.goto('./?page=screener&group=tw_all');
  const detail = page.getByRole('button', { name: '詳細', exact: true });
  if (await detail.count()) await detail.click();
  for (const { symbol, name, value } of rows) {
    const row = page.locator('.screener-row').filter({ hasText: name });
    await expect(row.locator('.pe-value, .pe-loss')).toHaveText(value);
    await expect(row.locator('.pe-basis')).toHaveText('近四季');
    const title = row.locator('.card-pe-label');
    if (symbol === '6152.TW') {
      await expect(row.locator('.pe-other-basis')).toHaveText('年度虧損');
      await expect(title).toBeHidden();
    } else await expect(title).toBeVisible();
    if (info.project.name === 'mobile-chromium') {
      const png = await row.screenshot({ path: info.outputPath('screener-health-b45-' + symbol + '-390.png'), animations: 'disabled', scale: 'css' });
      if (process.env.GITHUB_HEAD_REF === 'fix/atlas-b45-consistent-taiwan-pe') {
        const digest = createHash('sha256').update(png).digest('hex');
        const chunks = png.toString('base64').match(/.{1,1500}/g)!;
        chunks.forEach((chunk, i) => console.log('B45PE|before|' + symbol + '|' + digest + '|' + i + '/' + chunks.length + '|' + chunk));
      }
    }
  }
});
