import { createHash } from 'node:crypto';
import { expect, type Page, type TestInfo } from '@playwright/test';
import { test } from '../e2e-support/test';
import { buildReport, mockSite } from './mocks';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';
import { researchFixtureBody } from './research-fixtures';

const phase = 'before';
async function capture(page: Page, info: TestInfo, screen: string) {
  if (info.project.name !== 'mobile-chromium') return;
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  const name = `g5-${screen}-${phase}-390.png`;
  const png = await page.screenshot({ path: info.outputPath(name), scale: 'css', animations: 'disabled' });
  await info.attach(name, { body: png, contentType: 'image/png' });
  const encoded = png.toString('base64');
  const chunks = encoded.match(/.{1,2400}/g)!;
  console.log(`B45G5-META ${name} ${chunks.length} ${createHash('sha256').update(png).digest('hex')}`);
  chunks.forEach((part, i) => console.log(`B45G5-PNG ${name} ${i} ${part}`));
}

async function fixture(page: Page) {
  const report = buildReport(1);
  report.reportDate = '2026-12-30';
  const indices = report.worldIndices as { symbol: string; asOf: string }[];
  for (const item of indices) item.asOf = '2026-12-30';
  await mockSite(page, { report });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-12-30T12:30:00Z'));
  const rawRoot = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
  const dates = ['2026-09-30', '2026-10-01', '2026-11-30', '2026-12-22', '2026-12-28', '2026-12-29'];
  await page.route(rawRoot + '**', async route => {
    const path = route.request().url().slice(rawRoot.length);
    const found = /^index\/(tw|us|global)\/([^/]+)\.json$/.exec(path) ?? /^(tw|us|global)\/([^/]+)\/2026\.csv$/.exec(path);
    if (!found) return route.fallback();
    const symbol = decodeURIComponent(decodeURIComponent(found[2]!));
    const pos = indices.findIndex(item => item.symbol === symbol);
    if (pos < 0) return route.fallback();
    const csv = 'Date,Open,High,Low,Close,Volume\n' + dates.map((day, i) => {
      const close = 100 + i * (pos % 4 - 1) + i * i / 5;
      return `${day},${close},${close + 1},${close - 1},${close},1000\n`;
    }).join('');
    return path.endsWith('.json')
      ? route.fulfill({ json: archiveIndexFixture(symbol, { 2026: csv }, found[1] === 'global' ? 'global' : undefined) })
      : route.fulfill({ contentType: 'text/csv', body: csv });
  });
  await page.route('**/report/research/**', route => route.fulfill({ contentType: 'application/json',
    body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!).toString() }));
  const history = { dates: ['2026-12-25'], series: { JGB10: [2.586], BOJ_TARGET: [.75] } };
  await page.route('**/report/jp-rates.json', route => route.fulfill({ json: {
    version: 1, generatedAt: '2026-12-30T09:34:00Z', asOf: '2026-12-25',
    tenYear: { value: 2.586, date: '2026-12-25', source: 'MOF' },
    policy: { value: .75, date: '2026-10-01', source: 'BOJ' },
    daily: history, weekly: history, missing: [],
  } }));
}

test('world comparison starts with the published indices and shows their return dates', async ({ page }, info) => {
  await fixture(page);
  await page.goto('./?page=world&view=indices');
  const legend = page.getByRole('list', { name: '圖例（點選顯示或隱藏）' });
  const taiwan = legend.getByRole('button', { name: '台灣加權指數', exact: true });
  await expect(taiwan).toHaveAttribute('data-status', 'ready');
  await expect(page.getByRole('table').locator('tbody')).toHaveAttribute('aria-busy', 'false');
  await expect(legend.locator('button[aria-pressed="true"]')).toHaveCount(6);
  await legend.evaluate(node => node.scrollIntoView({ block: 'start', behavior: 'instant' }));
  await capture(page, info, 'indices');
});

test('Japan observation and daily report are independently dated', async ({ page }, info) => {
  await fixture(page);
  await page.goto('./?page=world&view=jp-bonds');
  await expect(page.getByText(/日本 10 年期殖利率觀測日/)).toContainText('2026/12/25');
  await expect(page.locator('.world-page .page-head')).toContainText('2026/12/30');
  await capture(page, info, 'jp-bonds');
});

test('world commodities count matches the assets available in continuous viewing', async ({ page }, info) => {
  await fixture(page);
  await page.goto('./?page=world&view=commodities');
  const list = page.getByRole('region', { name: '原物料清單' });
  await expect(list.getByRole('button')).toHaveCount(6);
  await expect(list.getByRole('button').first()).toContainText('資料日');
  await expect(page.locator('.world-crypto .world-asset-row')).toContainText('BTC/USDT');
  await capture(page, info, 'commodities');
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  await expect(page.locator('.world-candle-card')).toHaveCount(7);
});
