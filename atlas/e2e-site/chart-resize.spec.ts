import { readFileSync } from 'node:fs';
import { expect, type Locator, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { indexCharts } from '../e2e-support/index-chart-fixture';
import { closePanel, openPanel } from '../e2e/site-helpers';
import { mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { settleLayout } from './layout';
import { mockSite } from './mocks';

const landscape = [1180, 820], portrait = [820, 1180], narrow = [500, 900];
const sample = (name: string) => JSON.parse(readFileSync(new URL('../tests/fixtures/' + name, import.meta.url), 'utf8'));
const resize = async (page: Page, [width, height]: number[]) => {
  await page.setViewportSize({ width: width!, height: height! });
  await settleLayout(page);
  await settleLayout(page);
};
const plotOf = (host: Locator) => host.locator('tr:first-child td:nth-child(2) canvas').last();

/** The day under the middle of the plot, as the chart's own readout prints it. */
async function middleDay(page: Page, host: Locator, readout: Locator) {
  await host.evaluate(node => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
  await settleLayout(page);
  const box = (await plotOf(host).boundingBox())!;
  await page.mouse.move(box.x + box.width / 2 + 2, box.y + box.height / 2);
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await expect(readout).toHaveText(/\d{2}[-/]\d{2}/);
  // Candle readouts leave out the current year.
  const [, year, month, day] = (await readout.textContent())!.match(/(?:(\d{4})[-/])?(\d{2})[-/](\d{2})/)!;
  await page.mouse.move(1, 1);
  return Date.UTC(year ? Number(year) : new Date().getFullYear(), Number(month) - 1, Number(day)) / 86_400_000;
}
const expectNear = (day: number, expected: number, days: number, at: number[]) =>
  expect(Math.abs(day - expected), `middle of the chart at ${at.join('×')} moved by ${day - expected} days`).toBeLessThanOrEqual(days);

test('the world comparison keeps its whole period when the window narrows or an iPad turns', async ({ page }) => {
  await mockSite(page);
  await mockMarketLogin(page);
  await resize(page, landscape);
  await page.goto('./?page=world&view=indices');
  const card = page.locator('.world-chart-card'), chart = card.locator('.overlay-chart');
  await expect(chart.locator('canvas').first()).toBeVisible();
  await expect(card.locator('.overlay-loading')).toHaveCount(0);
  const day = () => middleDay(page, chart, card.locator('h2 small'));
  const first = await day();
  for (const size of [portrait, narrow, [390, 844], landscape]) {
    await resize(page, size);
    expectNear(await day(), first, 8, size);
  }
});

test('a small index chart keeps its candles and its zoom at every width', async ({ page }) => {
  await indexCharts(page);
  await resize(page, landscape);
  await page.goto('./?page=markets&market=tw');
  const chart = page.getByRole('article', { name: '台灣加權指數', exact: true }).locator('.mini-chart');
  await expect(chart).toHaveAttribute('data-status', 'ready');
  const count = chart.getByLabel('顯示 K 線根數');
  await expect(count).toHaveText(/^\d+$/);
  await settleLayout(page);
  const day = () => middleDay(page, chart.locator('.mini-chart-canvas'), chart.getByTestId('mini-chart-readout').locator('span').first());
  for (const zoomed of [false, true]) {
    if (zoomed) await chart.getByRole('button', { name: '放大圖表' }).click();
    await settleLayout(page);
    const bars = await count.textContent(), first = await day();
    for (const size of [narrow, portrait, landscape]) {
      await resize(page, size);
      await expect(count, size.join('×')).toHaveText(bars!);
      expectNear(await day(), first, 3, size);
    }
  }
});

test('the warning charts keep every point, or the part the reader zoomed to', async ({ page }) => {
  await mockSite(page);
  await page.route('**/report/market-warnings.json', route => route.fulfill({ json: sample('market-warnings.sample.json') }));
  await resize(page, portrait);
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('region', { name: '多頭末期警示', exact: true });
  const chart = card.locator('.time-chart-interactive').first();
  await expect(card.locator('.mw-score, .mw-summary')).not.toHaveCount(0);
  const folded = card.locator('.mw-summary[aria-expanded=false]'); // tablets start with the card folded
  if (await folded.isVisible()) await folded.click();
  await expect(chart.locator('canvas').first()).toBeVisible();
  const count = chart.getByLabel('顯示資料點數'), host = chart.locator('.mw-plot');
  const day = () => middleDay(page, host, chart.getByLabel('十字線數值'));
  const all = await count.textContent(), whole = await day();
  for (const size of [landscape, portrait]) {
    await resize(page, size);
    await expect(count).toHaveText(all!);
    expectNear(await day(), whole, 15, size);
  }
  // Zoomed in and dragged to the oldest point: the library's own edge rule would push this one out of view.
  for (let i = 0; i < 2; i++) await chart.getByRole('button', { name: '放大圖表' }).click();
  await host.evaluate(node => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
  await settleLayout(page);
  const box = (await plotOf(host).boundingBox())!, y = box.y + box.height / 2;
  for (let i = 0; i < 2; i++) {
    await page.mouse.move(box.x + 10, y);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width - 10, y, { steps: 8 });
    await page.mouse.up();
  }
  await settleLayout(page);
  const zoomed = await day();
  expect(whole - zoomed).toBeGreaterThan(30);
  for (const size of [landscape, portrait]) {
    await resize(page, size);
    expectNear(await day(), zoomed, 15, size);
  }
});

test('the monthly success bars all stay on screen', async ({ page }) => {
  await mockSite(page);
  const payload = sample('breakouts/breakouts.sample.json'), market = payload.markets.tw;
  market.monthly = { intervalMonths: 1, referenceDate: market.asOf, points: Array.from({ length: 7 }, (_, index) => {
    const strategies = structuredClone(market.windows['1m'].strategies), date = `2026-${String(index + 4).padStart(2, '0')}-09`;
    strategies.swingHigh.comparison.rules.hold5 = { wins: 110, failures: 110, evaluatedN: 220, winRate: 50 };
    return { targetDate: date, asOf: date, evaluated: 900, universeCount: 1000, status: 'ok', strategies };
  }) };
  await page.route('**/report/breakouts.json', route => route.fulfill({ json: payload }));
  await page.route('**/report/breakouts-history.json', route => route.fulfill({ json: { version: 1, intervalDays: 20, snapshots: [] } }));
  await resize(page, landscape);
  await page.goto('./?page=markets&market=tw');
  const card = page.locator('section.breakout-card'), chart = card.locator('.bo-row[data-method="swingHigh"] .bo-history-chart');
  await card.getByRole('combobox', { name: '成功率顯示月數' }).selectOption('0');
  await chart.scrollIntoViewIfNeeded();
  await expect(chart.locator('canvas').first()).toBeVisible();
  /** Bars crossing a line just above the time axis, read from the painted canvas. */
  const bars = () => chart.locator('tr:first-child td:nth-child(2) canvas').first().evaluate(node => {
    const canvas = node as HTMLCanvasElement;
    const row = canvas.getContext('2d')!.getImageData(0, canvas.height - 4, canvas.width, 1).data;
    let count = 0, inside = false;
    for (let x = 0; x < canvas.width; x++) {
      const green = row[x * 4 + 1]! > 120 && row[x * 4 + 1]! > row[x * 4]! + 40;
      if (green && !inside) count++;
      inside = green;
    }
    return count;
  });
  for (const size of [landscape, portrait, narrow, [360, 740], landscape]) {
    await resize(page, size);
    await expect.poll(bars, { message: size.join('×') }).toBe(7);
  }
});

test('the backtest equity curve keeps the whole test', async ({ page }) => {
  await mockSite(page, { fundamentals: true });
  await mockDeviceAccount(page);
  await resize(page, [390, 844]);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'backtest');
  const panel = page.locator('.backtest-panel:visible');
  await panel.getByLabel('參考均線週期').fill('2');
  await panel.getByRole('button', { name: '執行回測' }).click();
  const chart = panel.getByRole('img', { name: /資金曲線/ });
  await expect(chart.locator('canvas').first()).toBeVisible();
  const day = () => middleDay(page, chart, panel.locator('output').last());
  const first = await day();
  for (const size of [[600, 900], [360, 740], [390, 844]]) {
    await resize(page, size);
    expectNear(await day(), first, 10, size);
  }
  await closePanel(page);
});
