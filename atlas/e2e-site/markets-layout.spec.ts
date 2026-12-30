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
    'retail-leverage': read('docs/report/retail-leverage.json'),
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
  const boxes = (selector: string) => page.locator(selector).evaluateAll(nodes => nodes.map(node => {
    const { left, top, width, height } = node.getBoundingClientRect(); return { left, top, width, height }; }));
  const overview = page.getByRole('navigation', { name: '訊號總覽' });
  if (width >= 1100) {
    await expect(overview.getByRole('button')).toHaveCount(market === 'tw' ? 5 : 4);
    const weeklyDay = (read('docs/report/breakouts-backfill.json') as { markets: Record<string, { asOf: string }> }).markets[market]!.asOf;
    await expect(overview.getByRole('button', { name: /突破後五日守住/ })).toContainText(weeklyDay.slice(5).replace('-', '/') + ' 週資料');
    const [grid] = await boxes('.markets-layout');
    // The LINE summary shares the last index row, so no blank area is left under the index cards.
    const [line] = await boxes('.line-card'), last = (await boxes('.index-card')).at(-1)!;
    expect(Math.abs(line!.top - last.top)).toBeLessThanOrEqual(1);
    expect(Math.abs(line!.top + line!.height - last.top - last.height)).toBeLessThanOrEqual(1);
    expect(Math.abs(line!.left + line!.width - grid!.left - grid!.width)).toBeLessThanOrEqual(1);
    for (const card of ['.market-warning-card', '.breakout-warning-card', '.breakout-card', '.breadth-card'])
      expect((await boxes(card))[0]!.width).toBeGreaterThanOrEqual(grid!.width - 1);
    for (const chart of [...await boxes('.mw-plot'), ...await boxes('.bw-combined'), ...await boxes('.breadth-chart-canvas')]) {
      expect(chart.width).toBeGreaterThanOrEqual(480);
      expect(chart.height).toBeGreaterThanOrEqual(260);
    }
    await overview.getByRole('button', { name: /站上 MA20/ }).click();
    await expect(page.locator('.breadth-card')).toBeInViewport();
    await expect(page.locator('.breadth-card')).toBeFocused();
    await page.locator('#main').evaluate(main => { main.scrollTop = 0; });
  } else {
    await expect(overview).toHaveCount(0);
    const tops = (await boxes('.index-card, .market-warning-card, .breakout-card, .breadth-card, .line-card')).map(box => box.top);
    expect(tops).toEqual([...tops].sort((a, b) => a - b));
  }
  await picture(page, info.outputPath(`markets-layout-${market}-${device}.png`));
  expect(errors).toEqual([]);
});
