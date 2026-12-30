import { createHash } from 'node:crypto';
import { expect, type Locator, type Page, type TestInfo } from '@playwright/test';
import { test } from '../e2e-support/test';
import { breadthFixture, breadthSignalsFixture, signalIndex } from '../tests/fixtures/breadth-signals';
import { settleLayout } from './layout';
import { buildReport, mockSite } from './mocks';

const stage = 'before';

async function fixedPhone(page: Page, info: TestInfo) {
  await page.clock.setFixedTime(new Date('2026-12-30T12:31:00Z'));
  if (info.project.name === 'mobile-chromium') await page.setViewportSize({ width: 390, height: 844 });
}

async function capture(locator: Locator, page: Page, info: TestInfo, item: string) {
  if (info.project.name !== 'mobile-chromium') return;
  await settleLayout(page);
  const bytes = await locator.screenshot({ animations: 'disabled', scale: 'css' });
  const hash = createHash('sha256').update(bytes).digest('hex');
  const chunks = bytes.toString('base64').match(/.{1,4000}/g)!;
  console.log(`B45G4PNG ${stage} ${item} META ${chunks.length} ${hash}`);
  chunks.forEach((chunk, index) => console.log(`B45G4PNG ${stage} ${item} ${index} ${chunk}`));
}

test('a finished breadth signal and a still-held signal show their plan on market overview', async ({ page }, info) => {
  await fixedPhone(page, info);
  const signal = breadthSignalsFixture('target');
  const exit = signal.markets.us.lowSignal.indices[0]!;
  signal.markets.us.lowSignal.indices[0] = { ...exit, trade: { ...exit.trade!, daysHeld: 24, expires: null } };
  signal.markets.us.lowSignal.indices.push(signalIndex('active', '^DJI', '道瓊工業指數'));
  await mockSite(page);
  await page.route('**/report/breadth.json', route => route.fulfill({ json: breadthFixture() }));
  await page.route('**/report/breadth-signals.json', route => route.fulfill({ json: signal }));
  await page.goto('./?page=markets&market=us');
  const finished = page.getByRole('article', { name: 'S&P 500抓低點訊號' });
  const active = page.getByRole('article', { name: '道瓊工業指數抓低點訊號' });
  await expect(finished.getByText('已停利', { exact: true })).toBeVisible();
  await expect(active.getByText('持有中', { exact: true })).toBeVisible();
  await capture(finished, page, info, 'breadth-exit');
});

test('a single-MA market card shows the reported position', async ({ page }, info) => {
  await fixedPhone(page, info);
  const report = buildReport(1);
  const market = (report.markets as { key: string; indices: { name: string }[] }[]).find(item => item.key === 'jp')!;
  const index = market.indices[0]!;
  Object.assign(index, { asOf: '2026-12-30', close: 61_060.46, maList: [24], maValues: { 24: 60_000 }, score: 1, scoreMax: 1, scoreLabel: '看多' });
  await mockSite(page, { report });
  await page.goto('./?page=markets&market=jp');
  const card = page.getByRole('article', { name: index.name, exact: true });
  await expect(card.locator('.index-score')).toContainText('均線 MA24：在上方');
  await capture(card, page, info, 'single-ma');
});

test('the margin temperature card distinguishes a cold balance from the heat percentile', async ({ page }, info) => {
  await fixedPhone(page, info);
  await mockSite(page);
  const latest = { date: '2026-12-29', close: 39_075.91, pct: 76.1, mdd: -32.5, hot: false, cold: true };
  await page.route('**/report/margin-temperature.json', route => route.fulfill({
    json: { version: 1, asOf: latest.date, provisional: false, scope: 'TWSE listed', latest, rows: [latest] },
  }));
  await page.goto('./?page=markets&market=tw');
  const card = page.getByTestId('margin-temperature-card');
  await expect(card.locator('.mt-status-tags')).toContainText('過冷提醒');
  await expect(card.locator('.mt-gauge-head b')).toHaveText(['76.1%', '-32.5%']);
  await capture(card, page, info, 'margin-cold');
});
