import { createHash } from 'node:crypto';
import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { archives } from './archive-fixture';
import { buildReport, mockSite } from './mocks';

const rows = [
  { symbol: '9933.TW', name: '中鼎', close: 58, changePct: -.34, ma20: 58.09, distance: -.15, rs: 97, value: '8.4' },
  { symbol: '6152.TW', name: '百一', close: 17.25, changePct: -.29, ma20: 17.43, distance: -1.05, rs: 95, value: '8.2' },
  { symbol: '3234.TWO', name: '光環', close: 120, changePct: 1.69, ma20: 121.62, distance: -1.34, rs: 89, value: '虧損' },
];
const items = {
  '9933.TW': { epsTtm: 6.69, epsTtmCalculated: 6.9194, epsTtmCalculation: 'restated', epsAnnual: 1.91, epsAnnualRestated: 1.8742, exchangePeTtm: 8.67 },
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
  group.items = rows.map(({ symbol, name, close, changePct, ma20, distance, rs }) => ({ ...template, symbol, name, close, asOf: '2026-12-30',
    maValues: { 20: ma20 }, changePct, note: '', metrics: { ma: { 20: distance }, rsRank: rs } }));
  await mockSite(page, { report });
  await page.route('**/atlas/valuation/tw.json', route => route.fulfill({ json: { version: 1, market: 'TW', twTtmBasis: 'published-v1',
    items: Object.fromEntries(Object.entries(items).map(([symbol, row]) => [symbol, {
      ...row, fiscalYear: 2025, asOf: '2026-12-30', source: symbol.endsWith('.TWO') ? 'TPEx' : 'TWSE',
    }])) } }));
  const reads: string[] = [];
  page.on('request', req => { if (/\/report\/financials\/(?:9933\.TW|6152\.TW|3234\.TWO)\.json/.test(new URL(req.url()).pathname)) reads.push(req.url()); });
  await page.goto('./?page=screener&group=tw_all');
  const detail = page.getByRole('button', { name: '詳細', exact: true });
  if (await detail.count()) await detail.click();
  for (const { symbol, name, value } of rows) {
    const row = page.locator('.screener-row').filter({ hasText: name });
    await expect(row.locator('.pe-value, .pe-loss')).toHaveText(value);
    await expect(row.locator('.pe-basis')).toHaveText('近四季');
    const title = row.locator('.card-pe-label');
    if (symbol === '6152.TW') {
      const annual = row.locator('.pe-other-basis');
      await expect(annual).toHaveText('年度虧損');
      const cardBox = (await row.boundingBox())!, lastLine = (await annual.boundingBox())!;
      // The fourth line must be inside the unchanged detailed card, not on its border.
      expect(cardBox.height).toBe(96);
      const tracks = await annual.locator('..').evaluate(node => ({
        grid: getComputedStyle(node).gridTemplateRows,
        boxes: [...node.children].filter(el => !el.classList.contains('sr-only')).map(el => ({
          text: el.textContent, height: el.getBoundingClientRect().height, bottom: el.getBoundingClientRect().bottom,
        })),
      }));
      expect(lastLine.y + lastLine.height, JSON.stringify(tracks)).toBeLessThanOrEqual(cardBox.y + cardBox.height - 2);
    }
    await expect(title).toBeVisible();
    if (info.project.name === 'mobile-chromium') {
      await row.scrollIntoViewIfNeeded();
      const box = (await row.boundingBox())!;
      const png = await page.screenshot({ clip: { x: 0, y: Math.max(0, box.y - 3), width: 390, height: box.height + 6 }, path: info.outputPath('screener-health-b45-' + symbol + '-390.png'), animations: 'disabled', scale: 'css' });
      if (symbol === '6152.TW' && process.env.GITHUB_HEAD_REF === 'fix/atlas-b45-consistent-taiwan-pe') {
        const digest = createHash('sha256').update(png).digest('hex');
        const chunks = png.toString('base64').match(/.{1,1500}/g)!;
        chunks.forEach((chunk, i) => console.log('B45PE|grid|' + symbol + '|' + digest + '|' + i + '/' + chunks.length + '|' + chunk));
      }
    }
  }
  expect(reads).toHaveLength(0);
  const days = ['2026-12-23','2026-12-24','2026-12-28','2026-12-29','2026-12-30'];
  await archives(page, ['9933.TW'], () => days.map((day,i) => ({
    time: Date.parse(day + 'T01:00:00Z') / 1000, open: 58, low: 57, high: 59, close: i === 4 ? 58 : 58.2, volume: 1000000,
  })));
  // A stock detail file may update between the producer and the page load. The list
  // still gets a single market file, and the stock header cannot silently switch EPS.
  await page.route('**/report/financials/9933.TW.json', route => route.fulfill({ json: {
    version: 1, symbol: '9933.TW', market: 'TW', currency: 'TWD', stockDividends: {events: []},
    quarterly: { end: ['2025-12-31','2026-03-31','2026-06-30','2026-09-30'], fy: [2025,2026,2026,2026], fq: [4,1,2,3],
      src: ['finmind','finmind','finmind','finmind'], values: {epsBasic:[2.14,1,1.70,2.17]} },
  } }));
  await page.locator('a[href*="symbol=9933"]').first().click();
  await expect(page).toHaveURL(/page=chart/);
  await page.reload(); // Discard the screener sparkline's earlier (missing) archive fixture.
  await expect(page.getByTestId('active-symbol')).toContainText('9933');
  await expect(page.getByTestId('header-quote')).toContainText('58.00');
  await expect(page.getByTestId('valuation')).toContainText('TTM8.4');
  await expect(page.getByTestId('valuation')).toContainText('31.0');
});
