import { readFileSync } from 'node:fs';
import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { buildReport, mockSite, yahooChart } from './mocks';

const reportDay = '2026-12-14';
const now = new Date('2026-12-15T15:00:00Z');

test('Atlas XVII: US market cards distinguish pending, measured lag, report indicators, and no volume', async ({ page }) => {
  await page.clock.setFixedTime(now);
  await mockMarketLogin(page);
  const report = buildReport(3);
  const us = (report.markets as { key: string; indices: { symbol: string; asOf: string; close: number }[] }[]).find(m => m.key === 'us')!;
  us.indices.forEach(index => { index.asOf = reportDay; index.close = 101; });
  await mockSite(page, { report });
  let release: () => void = () => undefined;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const params = new URL(route.request().url()).searchParams;
    const symbols = params.get('quotes');
    if (symbols) {
      await gate;
      const fixtures = Object.fromEntries(symbols.split(',').map(symbol => {
        const raw = yahooChart(symbol, '1d');
        const row = raw.chart.result[0]!;
        row.meta.regularMarketTime = now.valueOf() / 1000 - (symbol === '^RUT' ? 900 : 30);
        row.meta.regularMarketPrice = 100;
        row.meta.chartPreviousClose = 101;
        if (symbol === '^SOX') row.indicators.quote[0]!.volume = row.timestamp.map(() => 0);
        return [symbol, raw];
      }));
      return route.fulfill({ json: { results: fixtures, errors: {} } });
    }
    if (params.get('symbol') === '^SOX') {
      const raw = yahooChart('^SOX', '1d');
      const row = raw.chart.result[0]!;
      row.indicators.quote[0]!.volume = row.timestamp.map(() => 0);
      return route.fulfill({ json: raw });
    }
    return route.fallback();
  });
  await page.route('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/**', route => route.fulfill({ status: 404 }));
  await page.goto('./?page=markets&market=us');
  const spx = page.getByRole('article', { name: '美國標普500', exact: true });
  const rut = page.getByRole('article', { name: '美國羅素2000', exact: true });
  const sox = page.getByRole('article', { name: '美國費城半導體', exact: true });
  try {
    await expect(spx.getByTestId('index-observation')).toHaveText('更新中 · 上次收盤 12/14（來源：日報）');
  } finally { release(); }
  await expect(spx.getByTestId('index-observation')).toHaveText(/更新於 12\/15 22:59 台北$/);
  await expect(rut.getByTestId('index-observation')).toContainText('報價落後約 15 分鐘');
  await expect(spx.locator('.index-card-quote')).toHaveClass(/\bdown\b/);
  await expect(spx.getByText('指標依 12/14 報告')).toBeVisible();
  await expect(spx.getByRole('group', { name: '美國標普500 日 K 圖' })).toHaveAttribute('data-market-axis-price', '100');
  await expect(spx.getByRole('group', { name: '美國標普500 日 K 圖' })).toHaveAttribute('data-market-axis-color', '#5BE5BF');
  await sox.scrollIntoViewIfNeeded();
  await expect(sox.getByText('日 K · 量能未提供')).toBeVisible();
});

test('Atlas XVII: direct US rates route shows a dated report badge', async ({ page }) => {
  await mockSite(page);
  await page.goto('./?page=world');
  await expect(page.locator('.site-topbar .report-date, .market-head-date').filter({ visible: true })).toHaveText('報告日 2026/10/05');
});

test('Atlas XVII: world table marks only proved duplicate sessions and exposes tiny moves', async ({ page }) => {
  await page.clock.setFixedTime(now);
  const report = buildReport(3);
  const indices = report.worldIndices as { symbol: string; asOf: string; changePct: number | null; changeIssue?: string }[];
  const sensex = indices.find(index => index.symbol === '^BSESN')!;
  const stoxx = indices.find(index => index.symbol === '^STOXX50E')!;
  Object.assign(sensex, { asOf: reportDay, changePct: null, changeIssue: 'repeated-candle' });
  Object.assign(stoxx, { asOf: reportDay, changePct: -0.004610 });
  report.worldIndices = [sensex, stoxx];
  await mockSite(page, { report, failingSymbols: [sensex.symbol, stoxx.symbol] });
  await page.route('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/**', route => route.fulfill({ status: 404 }));
  await page.goto('./?page=world&view=indices');
  await expect(page.getByRole('row', { name: /印度孟買SENSEX/ })).toContainText('資料缺漏');
  await expect(page.getByRole('row', { name: /歐洲斯托克50/ })).toContainText('小跌 <0.01%');
});

test('Atlas XVII: warning charts fit full year ticks at audited widths', async ({ page }, info) => {
  await mockSite(page);
  const fixture = JSON.parse(readFileSync(new URL('../tests/fixtures/market-warnings.sample.json', import.meta.url), 'utf8'));
  await page.route('**/report/market-warnings.json', route => route.fulfill({ json: fixture }));
  await page.addInitScript(() => {
    const overwrite = CanvasRenderingContext2D.prototype.fillRect;
    CanvasRenderingContext2D.prototype.fillRect = function (x, y, width, height) {
      // The base time axis is repainted with a full bitmap overwrite. Discard
      // the prior frame's ink before measuring the labels now on screen.
      if (this.globalCompositeOperation === 'copy' && x === 0 && y === 0 &&
          width === this.canvas.width && height === this.canvas.height)
        delete this.canvas.dataset.yearBounds;
      overwrite.call(this, x, y, width, height);
    };
    const original = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function (text, x, y, width) {
      if (/^20\d{2}$/.test(text.trim()) && this.canvas.closest('.mw-plot')) {
        // Canvas metrics already account for textAlign; map actual ink to bitmap pixels
        // (the chart draws axis text in media coordinates even at mobile device scale).
        const ink = this.measureText(text);
        const transform = this.getTransform();
        const left = (x - ink.actualBoundingBoxLeft) * transform.a + transform.e;
        const right = (x + ink.actualBoundingBoxRight) * transform.a + transform.e;
        const match = this.canvas.dataset.yearBounds?.split(':').map(Number);
        if (!match || match[2] !== this.canvas.width || match[3] !== this.canvas.height || left < match[0]!)
          this.canvas.dataset.yearBounds = `${left}:${right}:${this.canvas.width}:${this.canvas.height}`;
      }
      original.call(this, text, x, y, width);
    };
  });
  const layouts = info.project.name === 'desktop-chromium'
    ? [[1440, 900], [1194, 834], [834, 1194], [390, 844]] : [[390, 844]];
  for (const [width, height] of layouts) {
    await page.setViewportSize({ width: width!, height: height! });
    await page.goto('./?page=markets&market=tw');
    const card = page.getByRole('region', { name: '多頭末期警示', exact: true });
    await expect(card.locator('.mw-score, .mw-summary')).not.toHaveCount(0);
    const expand = card.locator('.mw-summary[aria-expanded=false]');
    if (await expand.isVisible()) await expand.click();
    await expect(card.locator('.mw-plot')).toHaveCount(3);
    for (const plot of await card.locator('.mw-plot').all()) {
      await plot.scrollIntoViewIfNeeded();
      await expect.poll(() => plot.locator('canvas[data-year-bounds]').evaluateAll(canvases => canvases.some(canvas => {
        const bitmap = canvas as HTMLCanvasElement;
        const [left, right, paintedWidth, paintedHeight] = bitmap.dataset.yearBounds?.split(':').map(Number) ?? [];
        return left !== undefined && right !== undefined && paintedWidth === bitmap.width && paintedHeight === bitmap.height &&
          left >= 0 && right > left && right <= bitmap.width;
      }))).toBe(true);
    }
    if (info.project.name === 'desktop-chromium' && width === 390)
      await card.screenshot({ path: info.outputPath('pwa-b17-warning-year-390.png') });
  }
});
