import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { settleLayout } from './layout';
import { mockSite } from './mocks';
import { breadthFixture, breadthSignalsFixture } from '../tests/fixtures/breadth-signals';

const read = (path: string) => JSON.parse(readFileSync(resolve(import.meta.dirname, '../..', path), 'utf8')) as unknown;
const days = Array.from({ length: 300 }, (_, i) => new Date(Date.UTC(2025, 8, 1) + i * 86_400_000).toISOString().slice(0, 10));
const method = (label: string, wave: number) => {
  const rows = days.map((date, i) => ({ date, rate: .5, n: 400 + i, pct: 50 + 45 * Math.sin(i / wave), low: 50 + 45 * Math.sin(i / wave) <= 10 }));
  return { label, rows, latest: { ...rows.at(-1)!, lowDays: rows.at(-1)!.low ? 1 : 0 },
    stats: { episodes: 9, hits: 4, avgDrawdown: -.068, baseHitRate: .2016, baseAvgDrawdown: -.0432, pending: 0,
      list: [{ date: '2022-03-15', rate: .6667, pct: 4.8, drawdown: -.0783, hit: true }] } };
};
const warningMarket = (symbol: string, name: string, methods: object) => ({ asOf: days.at(-1), index: { symbol, name }, stocks: 1800, failedStocks: 0, note: null,
  methods, closes: days.map((date, i) => ({ date, close: 6000 + 4 * i + 200 * Math.sin(i / 15) })) });
const breakoutWarning = { version: 1, generatedAt: '2026-11-20T00:00:00Z',
  params: { windowDays: 21, observationDays: 5, minSignals: 15, rule: 'hold5', percentileWindow: 504, percentileMinValid: 252,
    lowPercentile: 10, horizonDays: 40, drawdown: .07, episodeGapDays: 20, jumpLimit: .3 },
  markets: { tw: warningMarket('^TWII', '加權指數', { ema20: method('突破20EMA', 20) }),
    us: warningMarket('^GSPC', 'S&P 500', { swing: method('突破波段前高', 31), ema20: method('突破20EMA', 20) }) } };

async function open(page: Page, market: 'tw' | 'us') {
  await mockSite(page);
  const reports: Record<string, unknown> = {
    'market-warnings': read('atlas/tests/fixtures/market-warnings.real.json'), 'breakout-warning': breakoutWarning,
    breakouts: read('docs/report/breakouts-backfill.json'), 'breakouts-history': { version: 1, intervalDays: 20, snapshots: [] },
    breadth: breadthFixture(), 'breadth-signals': breadthSignalsFixture(), 'margin-temperature': read('docs/report/margin-temperature.json'),
  };
  for (const [name, json] of Object.entries(reports)) await page.route(`**/report/${name}.json`, route => route.fulfill({ json }));
  await page.goto(`./?page=markets&market=${market}`);
  await expect(page.locator('.market-warning-card')).toHaveAttribute('data-ready', '');
  await expect(page.locator('.breakout-warning-card')).toHaveAttribute('data-ready', '');
  await expect(page.locator('.bo-history-chart canvas').first()).toBeVisible();
  await expect(page.locator('.breadth-chart-canvas canvas').first()).toBeVisible();
}
/** The page scrolls inside #main, so the window is made as tall as the page to picture all of it. */
async function picture(page: Page, path: string) {
  const { width, height } = page.viewportSize()!;
  const content = await page.locator('#main').evaluate(main => main.scrollHeight - main.clientHeight);
  await page.setViewportSize({ width, height: height + content });
  await settleLayout(page);
  await page.waitForTimeout(500); // Charts resize on the next observer frame.
  await page.screenshot({ path });
}

for (const market of ['tw', 'us'] as const) for (const [device, width, height] of [
  ['desktop', 1440, 900], ['ipad-landscape', 1194, 834], ['ipad-portrait', 834, 1194], ['phone', 390, 844],
] as const) test(`${market} market page on ${device}`, async ({ page }, info) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.setViewportSize({ width, height });
  await open(page, market);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await picture(page, info.outputPath(`markets-layout-${market}-${device}.png`));
  expect(errors).toEqual([]);
});
