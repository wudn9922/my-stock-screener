import { readFileSync } from 'node:fs';
import { expect, type Locator, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { settleLayout } from './layout';
import { mockSite } from './mocks';
import { researchFixtureBody } from './research-fixtures';
import { mockForecastCalendar, mockTwForecast } from './volume-forecast-fixture';

const sizes = [['desktop', 1440, 900], ['ipad-landscape', 1194, 834], ['ipad-portrait', 834, 1194], ['phone', 390, 844]] as const;
const box = async (target: Locator) => {
  const { x, y, width, height } = (await target.boundingBox())!;
  return { left: x, right: x + width, top: y, bottom: y + height, width };
};

/** The page scrolls inside #main, so the window is made as tall as the page to picture all of it. */
async function picture(page: Page, path: string) {
  const { width, height } = page.viewportSize()!;
  const content = await page.locator('#main').evaluate(main => main.scrollHeight - main.clientHeight);
  await page.setViewportSize({ width, height: height + content });
  await settleLayout(page);
  await page.screenshot({ path, scale: 'css' });
}
async function expectNoSideScroll(page: Page) {
  await settleLayout(page);
  expect(await page.locator('#main').evaluate(main => main.scrollWidth - main.clientWidth)).toBeLessThanOrEqual(0);
}

/** Desktop: the data health card at the bottom has the same edges as the content above it. */
async function expectHealthAligned(page: Page, content: Locator) {
  const [health, body] = [await box(page.locator('.data-health')), await box(content)];
  expect(Math.abs(health.left - body.left)).toBeLessThanOrEqual(1);
  expect(Math.abs(health.right - body.right)).toBeLessThanOrEqual(1);
}

for (const [device, width, height] of sizes) test(`volume tab on ${device}`, async ({ page }, info) => {
  const now = new Date('2026-10-08T02:32:00Z');
  await page.setViewportSize({ width, height });
  await page.clock.install({ time: now });
  await mockMarketLogin(page);
  await mockSite(page);
  await mockForecastCalendar(page);
  await mockTwForecast(page, '2330.TW', '2026-10-08', now.getTime() / 1000, 18, 27_000);
  await page.route('**/my-stock-screener/report/research/**', route => {
    try {
      const body = researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!);
      const range = /^bytes=(\d+)-(\d+)$/.exec(route.request().headers().range ?? '');
      return route.fulfill({ status: range ? 206 : 200, contentType: 'application/json',
        body: range ? body.subarray(Number(range[1]), Number(range[2]) + 1) : body });
    } catch { return route.fulfill({ status: 404 }); }
  });
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await page.getByTestId('stock-tab-analysis').click();
  const panel = page.getByRole('region', { name: '價量', exact: true });
  const today = panel.getByRole('region', { name: '盤中收盤成交量', exact: true });
  const anomaly = panel.getByRole('region', { name: '異常量', exact: true });
  const ratios = panel.getByRole('region', { name: '上漲／下跌放量與縮量比例', exact: true });
  await expect(today).toContainText('累計至 10:30（台北）');
  await expect(ratios.locator('.research-stats dt')).toHaveCount(4);
  await expectNoSideScroll(page);
  const [left, right, below] = [await box(today), await box(anomaly), await box(ratios)];
  if (width >= 768) {
    // Side by side: today's volume, then the day anomaly with the ratios under it, starting on the same line.
    expect(left.right).toBeLessThanOrEqual(right.left);
    expect(Math.abs(left.top - right.top)).toBeLessThanOrEqual(16);
    const heading = await box(ratios.getByRole('heading').first()), picker = await box(ratios.locator('.research-controls').first());
    expect(picker.left).toBeGreaterThanOrEqual(heading.right);
    expect(picker.top).toBeLessThan(heading.bottom);
  } else expect(right.top).toBeGreaterThanOrEqual(left.bottom);
  expect(below.top).toBeGreaterThanOrEqual(right.bottom);
  if (width >= 1100) await expectHealthAligned(page, panel.locator('.stock-view-card').first());
  await picture(page, info.outputPath(`stock-volume-layout-${device}.png`));
});

for (const width of [360, 375, 390]) test(`a thin stock's late estimate stays on two lines at ${width}px`, async ({ page }, info) => {
  const now = new Date('2026-10-08T04:47:00Z');
  await page.setViewportSize({ width, height: 812 });
  await page.clock.install({ time: now });
  await mockMarketLogin(page);
  await mockSite(page);
  await mockForecastCalendar(page);
  await mockTwForecast(page, '2330.TW', '2026-10-08', now.getTime() / 1000, 44, 14_000, 5_000);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const chip = page.locator('.ws-stock-view-row').getByTestId('stock-volume-forecast');
  await expect(chip).toContainText('量少，至 12:40');
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath(`thin-estimate-${width}.png`), scale: 'css' });
  const label = await box(chip.locator('.stock-volume-chip-label'));
  expect(label.bottom - label.top).toBeLessThanOrEqual(26);
  await chip.click();
  await expect(page.getByRole('tooltip')).toContainText('平日成交量少或時段稀疏，估量僅供參考。');
});

for (const [device, width, height] of sizes) test(`financials tab on ${device}`, async ({ page }, info) => {
  await page.setViewportSize({ width, height });
  await mockSite(page);
  const report = readFileSync(new URL('../tests/fixtures/financials/us-full.json', import.meta.url), 'utf8');
  await page.route('**/my-stock-screener/report/financials/*.json', route => route.request().url().endsWith('/AAPL.json')
    ? route.fulfill({ contentType: 'application/json', body: report }) : route.fulfill({ status: 404, body: 'not found' }));
  await page.route('**/my-stock-screener/report/universe.json', route => route.fulfill({ json: {
    fields: ['symbol', 'name', 'close', 'sector', 'industry'],
    markets: { TW: { rows: [] }, US: { rows: [['AAPL', 'Apple', 250, 'Technology', 'Computer Manufacturing']] } } } }));
  await page.route('**/report/stock-digest.json', route => {
    const date = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Taipei' }).format(Date.now());
    return route.fulfill({ json: { version: 1, generatedAt: new Date().toISOString(), stocks: {
      AAPL: [{ kind: 'gross-margin', date, period: '2026Q3', before: 42.1, after: 38.6 }] } } });
  });
  await page.goto('./?page=financials&symbol=AAPL');
  const overview = page.getByRole('region', { name: '公司概況' }), changes = page.getByRole('region', { name: '近期異動摘要' });
  await expect(overview).toContainText('產業：');
  await expect(changes).toContainText('毛利率 42.1% → 38.6%');
  const cards = page.locator('.fin-cards').first();
  await expectNoSideScroll(page);
  const [profile, digest] = [await box(overview), await box(changes)];
  if (width >= 1100) {
    expect(profile.right).toBeLessThanOrEqual(digest.left);
    expect(Math.abs(profile.top - digest.top)).toBeLessThanOrEqual(1);
  } else expect(digest.top).toBeGreaterThanOrEqual(profile.bottom);
  await picture(page, info.outputPath(`stock-financials-overview-${device}.png`));
  await page.setViewportSize({ width, height });
  await page.getByTestId('financials-part-reports').click();
  await expect(cards.locator(':scope > *').nth(1)).toBeVisible();
  await expectNoSideScroll(page);
  if (width >= 1100) {
    // The charts of the first row reach the right edge: no blank column is left beside them.
    const row = await box(cards);
    const edges = await cards.locator(':scope > *').evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().right));
    expect(Math.abs(Math.max(...edges) - row.right)).toBeLessThanOrEqual(1);
    await expectHealthAligned(page, cards);
  }
  await picture(page, info.outputPath(`stock-financials-layout-${device}.png`));
});
