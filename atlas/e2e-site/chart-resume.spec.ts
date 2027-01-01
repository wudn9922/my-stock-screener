import { expectInspectionDate } from '../e2e-support/inspection-format';
import { inspectCandle } from '../e2e-support/inspect-candle';
import { restoreViewRange } from '../src/chart/ChartPreferences';
import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { chooseDrawingTool, clickDrawingUtility } from '../e2e/drawing-picker-helper';
import { closePanel, openPanel, openStockMenu, searchSymbol } from '../e2e/site-helpers';
import { accountDatabase, mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { archives } from './archive-fixture';
import { readFileSync } from 'node:fs';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';
import { buildReport, mockSite, yahooChart } from './mocks';

test.use({ screenshot: 'off' });
const tradingCalendar = JSON.parse(readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8'));

test('[chart-resume] guests have one main landmark even after leaving the mounted chart', async ({ page }) => {
  await mockSite(page);
  const expectSingleMain = async () => {
    await expect(page.locator('main')).toHaveCount(1);
    await expect(page.getByRole('main')).toHaveAttribute('id', 'main');
  };

  await page.goto('./?page=world&view=indices');
  await expect(page.getByRole('group', { name: '世界頁面' })).toBeVisible();
  await expectSingleMain();

  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
  const workspace = page.locator('.main-workspace');
  await expect(workspace).toBeVisible();
  await expectSingleMain();

  await page.getByRole('navigation', { name: '主要頁面' }).getByRole('button', { name: '市場', exact: true }).click();
  const sections = page.getByRole('navigation', { name: '市場分頁' });
  await sections.getByRole('link', { name: '全球', exact: true }).click();
  await page.getByRole('group', { name: '世界頁面' }).getByRole('button', { name: '指數', exact: true }).click();
  await expect(page).toHaveURL(/page=world&view=indices/);
  await expect(workspace).toHaveCount(1);
  await expect(workspace).toBeHidden();
  await expectSingleMain();

  await sections.getByRole('link', { name: '權證', exact: true }).click();
  await expect(page).toHaveURL(/[?&]page=warrants(?:&|$)/);
  await expect(page.getByRole('heading', { level: 1, name: '權證查詢', exact: true })).toBeVisible();
  await expect(page.getByRole('main').getByRole('heading', { level: 2, name: '權證清單與報價', exact: true })).toBeVisible();
  await expect(page.locator('h1')).toHaveCount(1);
  await expectSingleMain();
});

async function returnToPage(page: Page) {
  await page.evaluate(() => {
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('online'));
  });
}

test('[chart-resume] interrupted archive read recovers the same open weekly chart', async ({ page }) => {
  await mockSite(page);
  await archives(page, ['NVDA']);
  const index = '**/kline-archive/index/us/NVDA.json';
  let requests = 0;
  await page.route(index, async route => {
    if (++requests > 1) return route.fallback();
    // The application cancels its real archive fetch on pagehide.
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true })));
    await route.abort();
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1W');
  const retry = page.locator('.chart-loading').getByRole('button', { name: '重試', exact: true });
  await expect(retry).toBeVisible();
  const documentBefore = await page.evaluateHandle(() => document);
  await returnToPage(page);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(retry).toHaveCount(0);
  await expect(page).toHaveURL(/symbol=NVDA&tf=1W$/);
  expect(await documentBefore.evaluate(original => original === document)).toBe(true);
  expect(requests).toBe(2);
});

test('[chart-resume] persistent history failure remains manually retryable', async ({ page, context }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  let requests = 0;
  let fail = true;
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === 'NVDA' &&
    url.searchParams.get('interval') === '15m', route => {
    requests++;
    return fail ? route.fulfill({ status: 503, body: 'temporarily unavailable' }) : route.fallback();
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await chooseDrawingTool(page, '水平線');
  const chart = page.getByTestId('chart');
  await chart.scrollIntoViewIfNeeded();
  const box = (await chart.boundingBox())!;
  await page.mouse.move(box.x + box.width * .45, box.y + box.height * .4);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * .5, box.y + box.height * .42, { steps: 5 });
  await page.mouse.up();
  await expect(page.getByRole('toolbar', { name: '所選畫線操作' })).toBeVisible();
  await page.getByRole('button', { name: '取消選取', exact: true }).click();
  await page.getByRole('button', { name: '週期 15m', exact: true }).click();
  const retry = page.locator('.chart-loading').getByRole('button', { name: '重試', exact: true });
  await expect(retry).toBeVisible();
  const initial = requests;
  await context.setOffline(true);
  await context.setOffline(false);
  await expect.poll(() => requests).toBe(initial + 1);
  await expect(retry).toBeVisible();
  await returnToPage(page);
  fail = false;
  await retry.click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  expect(requests).toBe(initial + 2);
  await expect(page).toHaveURL(/symbol=NVDA&tf=15m$/);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openStockMenu(page);
  await expect(page.locator('.chart-status').filter({ visible: true })).toContainText('畫線 1 條');
});

test('[chart-resume] returning recovers a failed market card and keeps the healthy chart zoom', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page, { report: buildReport(3) });
  let endOutage!: () => void;
  const outage = new Promise<void>(resolve => { endOutage = resolve; });
  let requests = 0;
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === '^TWOII',
    async route => {
      if (++requests > 1) return route.fallback();
      await outage;
      await route.fulfill({ status: 503 });
    });
  await page.goto('./?page=markets&market=tw');
  const healthy = page.getByRole('article', { name: '台灣加權指數', exact: true });
  const failed = page.getByRole('article', { name: '台灣櫃買指數(OTC)', exact: true }).locator('.mini-chart');
  await healthy.getByRole('button', { name: '放大圖表' }).click();
  await expect(healthy.getByLabel('顯示 K 線根數')).toHaveText('87');
  const canvas = await healthy.locator('canvas').first().elementHandle();
  await failed.scrollIntoViewIfNeeded();
  await expect.poll(() => requests).toBe(1);
  // Some browsers deliver the old fetch rejection after the foreground event.
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  endOutage();
  await expect(failed).toHaveAttribute('data-status', 'ready');
  expect(await canvas!.evaluate(original => original.isConnected)).toBe(true);
  await expect(healthy.getByLabel('顯示 K 線根數')).toHaveText('87');
  expect(requests).toBe(2);
});

test('[chart-resume] a long market page recovers only visible cards with bounded parallel reads', async ({ page }) => {
  await mockMarketLogin(page);
  const report = buildReport(3);
  const market = (report.markets as { key: string; indices: { name: string; symbol: string }[] }[]).find(m => m.key === 'us')!;
  market.indices = Array.from({ length: 12 }, (_, i) => ({ ...market.indices[0]!, symbol: `TEST${i}`, name: `Index ${i}` }));
  await mockSite(page, { report });
  let recovering = false;
  let inFlight = 0;
  let peak = 0;
  const recovered: string[] = [];
  await page.route(url => url.pathname.endsWith('/market-chart') && !!url.searchParams.get('symbol')?.startsWith('TEST'),
    async route => {
      if (!recovering) return route.fulfill({ status: 503 });
      recovered.push(new URL(route.request().url()).searchParams.get('symbol')!);
      peak = Math.max(peak, ++inFlight);
      try {
        // Keep the reads overlapping so bursts of simultaneous retries are observable.
        await new Promise(resolve => setTimeout(resolve, 100));
        await route.fallback();
      } finally { inFlight--; }
    });
  await page.goto('./?page=markets&market=us');
  const cards = page.locator('.index-card .mini-chart');
  await expect(cards).toHaveCount(12);
  for (let i = 0; i < 12; i++) {
    await cards.nth(i).scrollIntoViewIfNeeded();
    await expect(cards.nth(i)).toHaveAttribute('data-status', 'error');
  }
  await expect(cards.first()).not.toBeInViewport();
  recovering = true;
  await returnToPage(page);
  await expect(cards.last()).toHaveAttribute('data-status', 'ready');
  expect(recovered).not.toContain('TEST0');
  await cards.first().scrollIntoViewIfNeeded();
  await expect(cards.first()).toHaveAttribute('data-status', 'ready');
  expect(recovered.filter(symbol => symbol === 'TEST0')).toHaveLength(1);
  expect(peak).toBeLessThanOrEqual(2);
});

test('[chart-resume] MA return overlay is off by default, inspectable and scoped to stock and interval', async ({ page, isMobile }) => {
  await mockSite(page);
  await archives(page, ['AAPL', 'NVDA']);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  const ohlc = page.getByTestId('ohlc-header');
  await expect(ohlc).toContainText('O ');
  const toggle = page.getByTestId('ma-return-excursion-toggle');
  const wick = page.getByTestId('ma-return-wick-toggle');
  const off = async () => {
    await expect(toggle).toHaveAttribute('aria-pressed', 'false');
    await expect(wick).toHaveAttribute('aria-pressed', 'false');
  };
  const readout = page.getByTestId('ma-return-readout');
  await expect(readout).toBeHidden();
  await settleLayout(page);
  await expect.poll(() => readout.evaluate(el => el.getBoundingClientRect().height)).toBe(0);
  // Observe actual paint sizes, never modify chart state. MA percentages are signed and carry two decimals.
  await page.evaluate(() => {
    const ctx = CanvasRenderingContext2D.prototype, arc = ctx.arc, text = ctx.fillText;
    const lastRadius = new WeakMap<CanvasRenderingContext2D, number>();
    const probe = window as Window & { maPaint?: { font: number; radius: number; opacity: number } };
    ctx.arc = function (...args) { lastRadius.set(this, args[2]); return arc.apply(this, args); };
    ctx.fillText = function (...args) {
      if (/^[+-]\d+\.\d{2}%$/.test(args[0]) && this.textAlign === 'center' && lastRadius.has(this)) {
        probe.maPaint = { font: parseFloat(this.font), radius: lastRadius.get(this)!, opacity: this.globalAlpha };
      }
      return text.apply(this, args);
    };
  });
  await openPanel(page, 'indicators');
  await off();
  await expect(toggle).toHaveAccessibleName('突破／跌破後的區段極值');
  await expect(wick).toHaveAccessibleName('當根影線假突破／假跌破');
  await expect(toggle).toHaveAccessibleDescription(/不影響提醒/);
  await expect(wick).toHaveAccessibleDescription(/不影響提醒/);
  const add = page.getByRole('button', { name: '新增 SMA', exact: true });
  for (const period of ['2', '3']) {
    await page.getByLabel('SMA 週期', { exact: true }).fill(period);
    await add.click();
  }
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 2', 'SMA 3']);
  const activate = async (control = toggle) => {
    await control.scrollIntoViewIfNeeded();
    await expect(control).toBeInViewport({ ratio: 1 });
    if (isMobile) await control.tap(); else await control.click();
  };
  await activate(wick);
  await expect(wick).toHaveAttribute('aria-pressed', 'true');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  const currentCount = async () => Number((await readout.textContent())?.match(/已完成 (\d+) 筆標記/)?.[1]);
  await expect.poll(currentCount).toBeGreaterThan(0);
  const wickCount = await currentCount();
  await activate();
  await expect(wick).toHaveAttribute('aria-pressed', 'true');
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await expect.poll(currentCount).toBeGreaterThan(wickCount);
  const threshold = page.getByRole('spinbutton', { name: '最小穿插幅度（%）' });
  await expect(threshold).toHaveValue('1');
  await expect(readout).toContainText('幅度 ≥ 1%');
  await threshold.fill('999');
  await expect(readout).toHaveText(/已完成 [1-9]\d* 筆標記.*顯示 0 筆.*均低於顯示門檻/);
  await threshold.fill('');
  await threshold.blur();
  await expect(threshold).toHaveValue('1');
  await expect(readout).toContainText('幅度 ≥ 1%');
  await threshold.fill('0');
  await expect(threshold).toHaveValue('0');
  await expect(readout).not.toContainText('幅度 ≥');
  await closePanel(page);
  await expect(readout).toContainText(/已完成 [1-9]\d* 筆標記/);

  // Inspect real price-pane bars, not an injected readout or a simulated application callback.
  const plot = await page.getByTestId('chart').evaluate(el => {
    const canvas = Array.from(el.querySelectorAll('canvas')).find(c => c.clientWidth > 150 && c.clientHeight > 100);
    if (!canvas) throw new Error('Price plot missing');
    const { x, y, width, height } = canvas.getBoundingClientRect();
    return { x, y, width, height };
  });
  const detail = /SMA [23] CLOSE.*[+-]\d+\.\d{2}%/;
  for (let x = plot.x + 15; x < plot.x + plot.width * 0.68; x += Math.max(4, plot.width / 70)) {
    const y = plot.y + plot.height * 0.5;
    if (isMobile) await page.touchscreen.tap(x, y); else await page.mouse.move(x, y);
    await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    if (detail.test(await readout.textContent() ?? '')) break;
  }
  await expect(readout).toContainText(detail);
  await expect(readout).toContainText(/\d{4}\/\d{2}\/\d{2}/);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);

  const painted = () => page.evaluate(() => (window as Window & { maPaint?: { font: number; radius: number; opacity: number } }).maPaint);
  // Zoom until labels are comfortably readable, then compare the actual
  // painted dot radius, font and opacity, not just the number of clicks.
  for (let j = 0; j < (isMobile ? 10 : 6); j++) await clickDrawingUtility(page, '放大圖表');
  await expect.poll(async () => (await painted())?.font ?? 0).toBeGreaterThanOrEqual(10);
  const wide = (await painted())!;
  // With five future bars, four steps back from touch zoom can still leave
  // tablets at the 18px/bar style cap. Exercise at least four steps and
  // continue to the first smaller font, while keeping labelled bars in view.
  for (let j = 0; j < 8; j++) {
    await clickDrawingUtility(page, '縮小圖表');
    await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    if (j >= 3 && ((await painted())?.font ?? wide.font) < wide.font) break;
  }
  await expect.poll(async () => {
    const small = await painted();
    return !!small && small.radius < wide.radius && small.font < wide.font && small.opacity < wide.opacity;
  }).toBe(true);

  await page.getByRole('button', { name: '週期 1W', exact: true }).click();
  await expect(readout).toBeHidden();
  await expect(ohlc).toContainText('O ');
  await openPanel(page, 'indicators');
  await off();
  await activate();
  await closePanel(page);
  await inspectCandle(page);
  await expect(page.getByTestId('default-ma-chip')).toBeVisible();
  await expect(readout).toContainText('已完成 0 筆標記');
  await expect(readout).toContainText('預設 EMA20 僅供顯示');
  await searchSymbol(page, 'NVDA');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(readout).toBeHidden();
  await expect(ohlc).toContainText('O ');
  await openPanel(page, 'indicators');
  await off();
  await activate();
  await closePanel(page);
  await expect(readout).toContainText('已完成 0 筆標記');
  await openPanel(page, 'indicators');
  await activate();
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await closePanel(page);
  await expect(readout).toBeHidden();
  await settleLayout(page);
  await expect.poll(() => readout.evaluate(el => el.getBoundingClientRect().height)).toBe(0);

  // This exact symbol/timeframe/provider has an explicit zero; a reload restores the default.
  await openPanel(page, 'indicators');
  await activate();
  await threshold.fill('0');
  await expect(threshold).toHaveValue('0');
  await page.reload();
  await expect(ohlc).toContainText('O ');
  await openPanel(page, 'indicators');
  await off();
  await activate();
  await expect(threshold).toHaveValue('1');
  await expect(readout).toContainText('幅度 ≥ 1%');
});

test('[chart-resume] MA return overlay keeps same-candle colors and values separate at maximum zoom', async ({ page, isMobile }) => {
  await mockSite(page);
  // Positive completed excursions and negative failed-downward wicks for two different
  // MAs all land on the same completed K. Place it in the centre of the initial view.
  const packet = yahooChart('AAPL', '1d');
  const row = packet.chart.result[0];
  const candles = row.indicators.quote[0];
  // Zoom anchors the viewport midpoint; the old n - 55 assumed 40 future bars.
  const { from, to } = restoreViewRange(undefined, row.timestamp.length);
  const target = Math.round((from + to) / 2);
  for (const key of ['open', 'high', 'low', 'close'] as const) candles[key].fill(100);
  for (const [offset, price] of [[-2, 98], [-1, 104], [0, 106], [1, 104]] as const) {
    for (const key of ['open', 'high', 'low', 'close'] as const) candles[key][target + offset] = price;
  }
  candles.high[target] = 109;
  candles.low[target] = 97;
  // A neutral candle has no marker and leaves room near both pane edges at maximum zoom.
  candles.high[target - 3] = 117;
  candles.low[target - 3] = 89;
  row.meta.regularMarketPrice = row.meta.chartPreviousClose = 100;
  await page.route(url => url.hostname === 'edge.test' && url.pathname.endsWith('/market-chart') &&
    url.searchParams.get('symbol') === 'AAPL' && url.searchParams.get('interval') === '1d',
    route => route.fulfill({ json: packet }));
  // Serve the same data from the archive to follow the regular guest daily-chart route.
  const archive = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
  const files: Record<number, string> = {};
  row.timestamp.forEach((time, i) => {
    const date = new Date(time * 1000).toISOString().slice(0, 10);
    const year = Number(date.slice(0, 4));
    files[year] ??= 'Date,Open,High,Low,Close,Volume\n';
    files[year] += [date, candles.open[i], candles.high[i], candles.low[i], candles.close[i], candles.volume[i]].join(',') + '\n';
  });
  await page.route(archive + '**', route => {
    const path = route.request().url().slice(archive.length);
    if (path === 'index/us/AAPL.json') return route.fulfill({ json: archiveIndexFixture('AAPL', files) });
    const year = Number(path.match(/^us\/AAPL\/(\d{4})\.csv$/)?.[1]);
    if (files[year]) return route.fulfill({ contentType: 'text/csv', body: files[year] });
    return route.fallback();
  });

  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  // Passively record percentage labels and the actual circle/diamond preceding each
  // one. Keep the latest drawing per canvas, including coordinates and text dimensions.
  type Paint = { text: string; x: number; y: number; font: number; width: number; opacity: number;
    color: string; shape: string; glyphX: number; left: number; top: number; height: number };
  await page.evaluate(() => {
    const proto = CanvasRenderingContext2D.prototype;
    const { arc, beginPath, fillText, moveTo, lineTo, save, restore } = proto;
    type Path = { shape: string; x: number };
    const shapes = new WeakMap<CanvasRenderingContext2D, Path>();
    const frames = new Map<HTMLCanvasElement, Paint[]>();
    (window as Window & { maOverlapFrame?: () => Paint[] }).maOverlapFrame = () =>
      [...frames.values()].flat();
    const paintStack = new WeakMap<CanvasRenderingContext2D, Paint[][]>();
    proto.save = function () {
      const stack = paintStack.get(this) ?? [];
      stack.push([]);
      paintStack.set(this, stack);
      return save.call(this);
    };
    proto.restore = function () {
      // LWC can clear with a pixel-space context before the media pass begins.
      // Match save/restore to observe only the latest primitive drawing.
      const labels = paintStack.get(this)?.pop();
      if (labels?.length) frames.set(this.canvas, labels);
      return restore.call(this);
    };
    proto.beginPath = function () { shapes.delete(this); return beginPath.call(this); };
    proto.arc = function (...args) { shapes.set(this, { shape: 'circle', x: args[0] }); return arc.apply(this, args); };
    proto.moveTo = function (...args) { shapes.set(this, { shape: 'path', x: args[0] }); return moveTo.apply(this, args); };
    proto.lineTo = function (...args) {
      const path = shapes.get(this);
      if (path?.shape === 'path') path.shape = 'diamond';
      return lineTo.apply(this, args);
    };
    proto.fillText = function (...args) {
      const glyph = shapes.get(this);
      if (glyph && /^[+-]\d+\.\d{2}%$/.test(args[0]) && this.textAlign === 'center') {
        const { left, top, height } = this.canvas.getBoundingClientRect();
        const labels = paintStack.get(this)?.at(-1);
        labels?.push({ text: args[0], x: args[1], y: args[2], font: parseFloat(this.font),
          width: this.measureText(args[0]).width, opacity: this.globalAlpha, color: String(this.fillStyle),
          shape: glyph.shape, glyphX: glyph.x, left, top, height });
      }
      return fillText.apply(this, args);
    };
  });

  await openPanel(page, 'indicators');
  for (const period of ['2', '3']) {
    await page.getByLabel('SMA 週期', { exact: true }).fill(period);
    await page.getByRole('button', { name: '新增 SMA', exact: true }).click();
  }
  const closeRun = page.getByTestId('ma-return-excursion-toggle');
  const wick = page.getByTestId('ma-return-wick-toggle');
  const readout = page.getByTestId('ma-return-readout');
  const click = async (control: typeof closeRun) => {
    await control.scrollIntoViewIfNeeded();
    if (isMobile) await control.tap(); else await control.click();
  };
  await click(closeRun);
  await expect(readout).toContainText('已完成 2 筆標記');
  await click(wick);
  await expect(readout).toContainText('已完成 4 筆標記');
  await click(closeRun);
  await expect(readout).toContainText('已完成 2 筆標記');
  await expect(wick).toHaveAttribute('aria-pressed', 'true');
  await click(closeRun);
  await expect(readout).toContainText('已完成 4 筆標記');
  await closePanel(page);

  // Repeatedly use the public zoom control until the primitive reaches its widest
  // label style; both colors must be actually painted, not merely in the data model.
  for (let i = 0; i < 15; i++) await clickDrawingUtility(page, '放大圖表');
  const expected = ['+3.81%', '+6.17%', '-5.52%', '-7.62%'];
  const frame = () => page.evaluate(() => (window as Window & { maOverlapFrame?: () => Paint[] }).maOverlapFrame?.() ?? []);
  const painted = async () => (await frame()).filter(p => expected.includes(p.text));
  await expect.poll(async () => [...new Set((await painted()).filter(p => p.font === 12).map(p => p.text))].sort()).toEqual(expected);
  const labels = (await painted()).filter((p, i, all) => i === all.findIndex(other => p.text === other.text));
  for (const label of labels) {
    expect(label.font).toBe(12);
    expect(label.shape).toBe(label.text.startsWith('+') ? 'diamond' : 'circle');
    expect(label.glyphX).toBeCloseTo(labels[0].glyphX);
    for (const other of labels.filter(other => other !== label)) {
      const overlap = Math.abs(label.x - other.x) < (label.width + other.width) / 2 &&
        Math.abs(label.y - other.y) < (label.font + other.font) / 2;
      expect(overlap, label.text + ' vs ' + other.text).toBe(false);
    }
  }
  expect(new Set(labels.map(p => p.color)).size).toBe(2);
  expect(labels.find(p => p.text === '+3.81%')?.color).toBe(labels.find(p => p.text === '-7.62%')?.color);
  expect(labels.find(p => p.text === '+6.17%')?.color).toBe(labels.find(p => p.text === '-5.52%')?.color);
  const inspect = async (p: Paint) => {
    const x = p.left + p.glyphX, y = p.top + p.height / 2;
    if (isMobile) await page.touchscreen.tap(x, y); else await page.mouse.click(x, y);
    for (const value of expected) await expect(readout).toContainText(value);
    await expect(readout).toContainText('突破後最高點');
    await expect(readout).toContainText('影線假跌破');
  };
  await inspect(labels[0]);
  const compactLabel = async () => (await painted()).find(p => p.font < 12 && p.opacity < 1);
  for (let i = 0; i < 15 && !await compactLabel(); i++) {
    await clickDrawingUtility(page, '縮小圖表');
    await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  }
  await expect.poll(async () => !!await compactLabel()).toBe(true);
  await inspect((await compactLabel())!);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test('[chart-resume] browser Back leaves fullscreen and Forward restores the inline chart', async ({ page }) => {
  await page.route(url => url.hostname !== '127.0.0.1' && url.hostname !== 'localhost', route => route.abort());
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await page.goto('./?page=watchlist');
  await searchSymbol(page, '2330');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  const chartUrl = page.url();
  const toolbar = page.locator('.chart-toolbar');
  const enter = toolbar.getByRole('button', { name: '全螢幕圖表', exact: true });
  if (await enter.isVisible()) await enter.click();
  else {
    await openStockMenu(page);
    await page.getByRole('button', { name: '全螢幕圖表', exact: true }).click();
  }
  await expect(toolbar.getByRole('button', { name: '離開全螢幕', exact: true })).toBeVisible();

  await page.goBack();
  await expect(page).toHaveURL(/page=watchlist/);
  await expect.poll(() => page.evaluate(() => document.fullscreenElement == null)).toBe(true);
  await expect(page.getByRole('region', { name: '自選行情' })).toBeVisible();
  await page.goForward();
  await expect(page).toHaveURL(chartUrl);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.locator('.app-shell')).not.toHaveClass(/chart-focus/);
});

test('[chart-resume] inspecting history keeps the latest price line and can return without resetting zoom', async ({ page }, info) => {
  if (info.project.name === 'mobile-chromium') await page.setViewportSize({ width: 375, height: 812 });
  await mockDeviceAccount(page);
  await mockSite(page);
  // Observe the real chart canvas rather than a second DOM copy of the line price.
  await page.addInitScript(() => {
    const original = CanvasRenderingContext2D.prototype.fillText;
    const labels = new Set<string>(), axis = new Map<string, number>();
    Object.defineProperty(window, 'readChartLabels', { value: () => Array.from(labels) });
    Object.defineProperty(window, 'readAxisLabels', { value: () => Object.fromEntries(axis) });
    CanvasRenderingContext2D.prototype.fillText = function(text, ...args: [number, number, number?]) {
      const host = this.canvas.closest('.chart-host');
      if (host) {
        labels.add(text.trim());
        const canvas = this.canvas.getBoundingClientRect(), plot = host.getBoundingClientRect();
        if (canvas.width > 0 && canvas.width < plot.width / 2 && Math.abs(canvas.right - plot.right) < 2) {
          axis.set(text.trim(), args[1]);
        }
      }
      return original.call(this, text, ...args);
    };
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  const readAxis = () => page.evaluate(() =>
    (window as Window & { readAxisLabels?: () => Record<string, number> }).readAxisLabels?.() ?? {});
  const close = /C ([\d.]+)/.exec((await page.getByTestId('ohlc-header').textContent())!)![1];
  await expect.poll(async () => Object.keys(await readAxis())).toContain(close);
  const ma = page.getByTestId('default-ma-chip').locator('[data-indicator-value]');
  await expect(ma).toHaveText(/^\d+\.\d+$/);
  const maText = (await ma.textContent())!;
  await expect.poll(async () => Object.keys(await readAxis())).toContain(maText);
  expect(maText).not.toBe(close);
  expect(Math.abs((await readAxis())[maText]! - (await readAxis())[close]!)).toBeGreaterThan(6);
  const latest = page.getByRole('button', { name: '回到最新 K 棒' });
  await expect(latest).toBeHidden();
  // Read only this mock account's saved view. Deliberately choose a non-default zoom so resetView cannot pass.
  const savedView = () => page.evaluate(async database => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const open = indexedDB.open(database);
      open.onsuccess = () => resolve(open.result); open.onerror = () => reject(open.error);
    });
    try {
      return await new Promise<{ from: number; to: number; anchor?: unknown } | null>((resolve, reject) => {
        const read = db.transaction('symbols').objectStore('symbols').get('AAPL');
        read.onsuccess = () => resolve(read.result?.preferences.views['1D'] ?? null);
        read.onerror = () => reject(read.error);
      });
    } finally { db.close(); }
  }, accountDatabase());
  await clickDrawingUtility(page, '放大圖表');
  const chart = page.getByTestId('chart');
  await chart.scrollIntoViewIfNeeded();
  await settleLayout(page);
  const box = (await chart.boundingBox())!;
  const y = box.y + box.height * .45;
  await page.mouse.move(box.x + box.width * .12, y);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * .75, y, { steps: 10 });
  await page.mouse.up();
  await expect(latest).toBeVisible();
  await expect.poll(async () => !!(await savedView())?.anchor).toBe(true);
  const before = (await savedView())!;
  const buttonBox = (await latest.boundingBox())!, historicalPlot = (await chart.boundingBox())!;
  expect(buttonBox.y + buttonBox.height <= historicalPlot.y + 1 ||
    buttonBox.y >= historicalPlot.y + historicalPlot.height - 1).toBe(true);
  expect(buttonBox.x).toBeGreaterThanOrEqual(0);
  expect(buttonBox.x + buttonBox.width).toBeLessThanOrEqual(page.viewportSize()!.width);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  if (info.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    await info.attach('historical-view-390', { body: await page.screenshot(), contentType: 'image/png' });
  }
  await latest.click();
  await expect(latest).toBeHidden();
  await expect(chart).toBeFocused();
  await expect.poll(async () => (await savedView())?.to ?? 0).toBeGreaterThan(before.to);
  const after = (await savedView())!;
  expect(after.to - after.from).toBeCloseTo(before.to - before.from, 3);
  await expect.poll(() => page.evaluate(() =>
    (window as Window & { readChartLabels?: () => string[] }).readChartLabels?.().some(s => s.includes('最新 K 棒')))).toBe(false);
});

test('[chart-resume] four-digit Taiwan 5m legend shows the entire price change beside the indicators', async ({ page }, info) => {
  if (info.project.name === 'desktop-chromium') await page.setViewportSize({ width: 1363, height: 933 });
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === '2454.TW' &&
    url.searchParams.get('interval') === '5m', route => {
    const packet = yahooChart('2454.TW', '5m');
    const data = packet.chart.result[0]!;
    const start = Date.parse('2026-12-07T09:00:00+08:00') / 1000;
    data.timestamp = [start, start + 300];
    data.meta.regularMarketTime = start + 300;
    data.meta.regularMarketPrice = 1245;
    data.indicators.quote = [{ open: [1200, 1230], high: [1230, 1250], low: [1190, 1220], close: [1230, 1245], volume: [40000, 50000] }];
    return route.fulfill({ json: packet });
  });
  await page.goto('./?page=chart&symbol=2454.TW&tf=5m');
  await inspectCandle(page, '+15 (+1.22%)');
  const legend = page.getByRole('group', { name: '2454.TW 圖例' });
  const readout = legend.getByTestId('ohlc-header');
  await expect(readout).toContainText('+15 (+1.22%)');
  await expectInspectionDate(page, readout, '2026/12/07 09:05');
  await expect(legend.locator('.indicator-chips')).toBeVisible();
  const coverage = page.getByTestId('tw-candle-coverage');
  await expect(coverage).toContainText('最後 K 棒');
  await settleLayout(page);
  expect(await coverage.evaluate(el => el.getBoundingClientRect().right <= innerWidth + 1
    && el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  // DOM text alone passes even when the signed change is behind an ellipsis.
  const geometry = await readout.evaluate(el => {
    const range = document.createRange();
    range.selectNodeContents(el);
    const bounds = el.getBoundingClientRect();
    const overlay = el.parentElement!.getBoundingClientRect();
    const lines = [...range.getClientRects()];
    return {
      readoutWidth: bounds.width, overlayWidth: overlay.width, overlayHeight: overlay.height,
      lineCount: lines.length,
      clipped: lines.some(r => r.left < bounds.left - 1 || r.right > bounds.right + 1 ||
        r.top < overlay.top - 1 || r.bottom > overlay.bottom + 1),
    };
  });
  expect(geometry.clipped, JSON.stringify(geometry)).toBe(false);
  if ((page.viewportSize()?.width ?? Infinity) <= 390) {
    // The legend must not grow a separate indicator row at the expense of the plot.
    expect((await legend.boundingBox())!.height).toBeLessThanOrEqual(24);
    expect((await legend.locator('.indicator-chips').boundingBox())!.width).toBeGreaterThan(0);
  }
  if (info.project.name === 'iphone-webkit') await page.screenshot({ path: info.outputPath('stock-five-minute-legend-390.png') });
});

const setPageHidden = (page: Page, hidden: boolean) => page.evaluate(value => {
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => value });
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => value ? 'hidden' : 'visible' });
  document.dispatchEvent(new Event('visibilitychange'));
}, hidden);

for (const closeReturned of [true, false]) test(
  `[chart-resume] Yageo delayed 5m close is ${closeReturned ? 'observed' : 'still unavailable'} after one final read`, async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const at = (time: string) => Date.parse('2026-12-07T' + time + '+08:00');
  await page.clock.install({ time: at('13:30:40') });
  let finalAvailable = false, requests = 0;
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === '2327.TW'
    && url.searchParams.get('interval') === '5m', route => {
    requests++;
    const slots = ['13:00:00','13:05:00', ...(finalAvailable ? ['13:25:00','13:30:00'] : ['13:06:48'])];
    return route.fulfill({ json: { chart:{result:[{
      meta:{symbol:'2327.TW',currency:'TWD',exchangeTimezoneName:'Asia/Taipei',regularMarketTime:at(finalAvailable ? '13:30:00' : '13:10:00')/1000,regularMarketPrice:360.5},
      timestamp:slots.map(t => at(t)/1000), indicators:{quote:[{
        open: slots.map(() => 360.5), high: slots.map(() => 360.5), low: slots.map(() => 360.5), close: slots.map(() => 360.5), volume: slots.map((_,i) => i === slots.length - 1 ? 0 : 418782),
      }]},
    }]}}});
  });
  await page.goto('./?page=chart&symbol=2327.TW&tf=5m');
  const coverage = page.getByTestId('tw-candle-coverage');
  await expect(coverage).toBeVisible();
  await expect(coverage).toHaveText('Yahoo 延遲約 20 分（即時來源未啟用） · 最後 K 棒 12/07 13:05–13:10 台北 · 距收盤 20 分鐘');
  const waitForFiveMinuteResponse = () => page.waitForResponse(response => {
    const params = new URL(response.url()).searchParams;
    return params.get('symbol') === '2327.TW' && params.get('interval') === '5m';
  });
  const waitForAccessRefresh = () => page.waitForResponse(response =>
    new URL(response.url()).pathname.endsWith('/user-settings')
    && response.request().method() === 'POST'
    && response.request().postDataJSON()?.action === 'access.get');
  // Virtual-time jumps can start access checks as well as market polling. Let
  // the account response finish before advancing again past its 15s deadline.
  // Otherwise the fake timeout remounts the chart and adds a fresh initial read.
  const readyAt = await page.evaluate(() => new Promise<number>(resolve => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve(Date.now())));
  }));
  const beforeGrace = requests;
  const graceFetch = waitForFiveMinuteResponse();
  const graceAccess = waitForAccessRefresh();
  await page.clock.pauseAt(readyAt + 60_001);
  await Promise.all([graceFetch, graceAccess].map(async pending => (await pending).finished()));
  expect(requests).toBe(beforeGrace + 1);
  await expect(coverage.locator('..')).toHaveClass(/chart-series-status/);
  await expect(coverage).toBeVisible();
  const beforeWindowAccess = waitForAccessRefresh();
  await page.clock.fastForward(at('13:46:00') - await page.evaluate(() => Date.now()));
  await (await beforeWindowAccess).finished();
  // Outside the ordinary grace period; the 13:51 final-read window has not opened.
  expect(requests).toBe(beforeGrace + 1);
  await expect(coverage).toContainText('13:05–13:10');
  const initial = requests;
  finalAvailable = closeReturned;
  const finalFetch = waitForFiveMinuteResponse();
  // If the final window opens in the background, do not consume its one permitted read.
  if (closeReturned) await setPageHidden(page, true);
  const finalAccess = waitForAccessRefresh();
  await page.clock.fastForward(6 * 60_000);
  if (closeReturned) {
    expect(requests).toBe(initial);
    await setPageHidden(page, false);
  }
  await Promise.all([finalFetch, finalAccess].map(async pending => (await pending).finished()));
  await expect(coverage).toHaveText(closeReturned
    ? 'Yahoo 延遲約 20 分（即時來源未啟用） · 收盤觀測點 12/07 13:30 台北'
    : 'Yahoo 延遲約 20 分（即時來源未啟用） · 最後 K 棒 12/07 13:05–13:10 台北 · 距收盤 20 分鐘');
  await page.clock.fastForward(5 * 60_000);
  expect(requests).toBe(initial + 1);
});

test('[chart-resume] intraday bars do not refresh the timestamp of an unchanged header quote', async ({ page }) => {
  const start = new Date('2026-11-04T16:00:00Z'), t = start.getTime() / 1000;
  await page.clock.install({ time: start });
  await mockMarketLogin(page);
  await mockSite(page);
  let generation = 0;
  const refreshes: number[] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    const interval = params.get('interval') ?? '1d';
    if (params.get('symbol') !== 'AAPL' && !(params.get('quotes') || '').split(',').includes('AAPL')) return route.fallback();
    const raw = yahooChart('AAPL', interval), row = raw.chart.result[0]!;
    const intraday = interval === '5m', price = intraday && generation >= 1 ? 106 : 102;
    row.timestamp = intraday ? [t - 1200, t - 900, t - 600] : [t - 86400 - 5400, t - 5400];
    row.indicators.quote = [{
      open: intraday ? [100, 101, 102] : [100, 101],
      high: intraday ? [103, 103, Math.max(103, price)] : [103, 104],
      low: intraday ? [99, 100, 99] : [99, 100],
      close: intraday ? [101, 101, price] : [101, 102],
      volume: intraday ? [1000, 1200, 1400] : [100, 200],
    }];
    if (intraday && generation >= 2) {
      row.timestamp.push(t - 300);
      const candle = row.indicators.quote[0]!;
      candle.open.push(106); candle.high.push(109); candle.low.push(105);
      candle.close.push(108); candle.volume.push(2000);
    }
    row.meta.regularMarketTime = intraday ? t - 600 : t - 900;
    row.meta.regularMarketPrice = price;
    if (intraday && params.has('_refresh')) refreshes.push(generation);
    return route.fulfill({ json: params.has('quotes') ? { results: { AAPL: raw }, errors: {} } : raw });
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=5m');
  const header = page.getByTestId('header-quote'), stamp = page.getByTestId('live-time');
  const candles = page.getByTestId('ohlc-header');
  await expect(header).toContainText('102.00');
  await expect(candles).toContainText('C 102.00');
  await expect(stamp).toHaveText(/^延遲報價 · 更新於 00:00:\d{2} 台北$/);
  const originalTimestamp = (await stamp.innerText()).trim();
  // Let the lazy workspace finish booting before freezing the refresh clock.
  await page.clock.pauseAt(new Date(start.getTime() + 20_000));

  generation = 1;
  await page.clock.fastForward(61_000);
  await expect.poll(() => refreshes).toContain(1);
  await expect(candles).toContainText('C 106.00');
  await expect(header).toContainText('102.00');
  await expect(stamp).toHaveText(originalTimestamp);

  await page.clock.resume();
  await chooseDrawingTool(page, '水平線');
  // Park the pointer off the plot: Chromium can replay hover after a layout change, and a cursor
  // left over the empty future area reads 「此處無 K 棒」 instead of the latest candle.
  await page.mouse.move(0, 0);
  generation = 2;
  await page.clock.fastForward(61_000);
  await expect.poll(() => refreshes).toContain(2);
  await expect(candles).toContainText('C 106.00');
  await expect(stamp).toHaveText(originalTimestamp);

  await page.keyboard.press('Escape');
  generation = 3;
  await page.clock.fastForward(61_000);
  await expect.poll(() => refreshes).toContain(3);
  await expect(candles).toContainText('C 108.00');
  await expect(header).toContainText('102.00');
  await expect(stamp).toHaveText(originalTimestamp);
});

for (const interruption of ['background tab', 'Markets page'] as const) {
  test(`[chart-resume] a stale intraday chart refreshes once on return from the ${interruption}`, async ({ page }) => {
    // Friday, 11:00 New York. No real market data or device credentials.
    const start = Date.parse('2026-12-04T16:00:00Z');
    await page.clock.install({ time: new Date(start - 5000) });
    await page.clock.pauseAt(new Date(start));
    await mockMarketLogin(page);
    await mockSite(page);
    let requests = 0, price = 201;
    await page.route(url => url.pathname.endsWith('/market-chart')
      && url.searchParams.get('symbol') === 'NVDA' && url.searchParams.get('interval') === '15m', route => {
      requests++;
      const payload = yahooChart('NVDA', '15m'), row = payload.chart.result[0]!;
      const t = start / 1000 + (price === 201 ? 0 : 900);
      row.timestamp = [t - 1800, t - 900, t];
      row.indicators.quote = [{ open: [199, 200, 200], high: [202, 202, 204], low: [198, 198, 198],
        close: [199, 200, price], volume: [1000, 1000, 1000] }];
      row.meta.regularMarketPrice = price;
      row.meta.regularMarketTime = t;
      return route.fulfill({ json: payload });
    });
    await page.goto('./?page=chart&symbol=NVDA&tf=15m');
    const header = page.getByTestId('ohlc-header');
    await expect.poll(async () => {
      await page.clock.runFor(200);
      return (await header.allTextContents()).join('');
    }).toContain('201.00');
    const initial = requests;
    if (interruption === 'background tab') await setPageHidden(page, true);
    else {
      await page.getByRole('navigation', { name: '主要頁面' }).getByRole('button', { name: '市場', exact: true }).dispatchEvent('click');
      await expect(header).toBeHidden();
    }
    price = 203;
    await page.clock.fastForward(900_000);
    await page.clock.runFor(1000);
    expect(requests).toBe(initial);

    if (interruption === 'background tab') await setPageHidden(page, false);
    else await page.goBack();
    await expect(header).toContainText('203.00'); // clock still paused, before another minute tick
    await setPageHidden(page, false);
    await page.clock.runFor(1000);
    expect(requests).toBe(initial + 1);
  });
}

for (const verified of [true, false]) {
  test(`[chart-resume] signed-in OTC intraday chart shows ${verified ? 'verified' : 'uncorroborated'} realtime forming slot, not the later quote timestamp`, async ({ page }) => {
    await mockMarketLogin(page);
    await mockSite(page);
    const stamp = Date.parse('2026-12-08T09:10:00+08:00') / 1000;
    await page.clock.install({ time: new Date((stamp + 10) * 1000) });
    let privateReads = 0;
    await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === '6488.TWO'
      && url.searchParams.get('interval') === '5m', route => {
        const params = new URL(route.request().url()).searchParams;
        expect(params.get('twRealtime')).toBe('fugle-v1');
        expect(params.get('twVolume')).toBe('v1');
        privateReads++;
        return route.fulfill({ json: {chart:{result:[{meta:{
          symbol:'6488.TWO',currency:'TWD',exchangeTimezoneName:'Asia/Taipei',regularMarketTime:stamp-590,
          regularMarketPrice:106,atlasRealtime:'fugle',atlasRealtimeFormingAt:stamp,atlasRealtimeVolumeUnit:'shares',
          atlasRealtimeVolumeComparable:false,atlasRealtimeVerified:verified,atlasRealtimeCheck:{verified,overlapBars:verified?2:0},
        }, timestamp:[stamp-600,stamp-300,stamp], indicators:{quote:[{open:[105,105,106],high:[107,108,107],
          low:[105,104,104],close:[106,107,105],volume:[4000,15000,2000]}]}}]}} });
      });
    await page.goto('./?page=chart&symbol=6488.TWO&tf=5m');
    const chip = page.getByTestId('tw-candle-coverage');
    await expect(chip).toContainText((verified ? '富果即時' : '富果即時（未交叉驗證）') + ' · 最後 K 棒 09:10–09:15 台北');
    await expect(chip).toContainText('尚未定稿');
    expect(privateReads).toBeGreaterThanOrEqual(1);
  });
}

test('[chart-resume] Taiwan intraday price and latest candle close follow the provably newer print', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: tradingCalendar }));
  const symbol = '2330.TW', slot = Date.parse('2026-12-08T09:10:00+08:00') / 1000, open = slot - 600;
  await page.clock.install({ time: new Date((slot + 55) * 1000) });
  let newer = false;
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams;
    const batch = query.has('quotes');
    if (batch ? !query.get('quotes')?.split(',').includes(symbol) : query.get('symbol') !== symbol) return route.fallback();
    const intraday = query.get('interval') === '5m';
    const raw = yahooChart(symbol, intraday ? '5m' : '1d');
    const row = raw.chart.result[0]!;
    if (intraday) {
      Object.assign(row.meta, { regularMarketTime: slot - 600, atlasRealtime: 'fugle',
        atlasRealtimeFormingAt: slot, atlasRealtimeObservedAt: slot + 40, atlasRealtimeVolumeUnit: 'shares' });
      row.timestamp = [open, open + 300, slot];
      row.indicators.quote = [{ open: [1995, 1995, 2000], high: [2000, 2000, 2000],
        low: [1995, 1995, 1995], close: [2000, 2000, 2000], volume: [2000, 3000, 4000] }];
    } else {
      const latest = batch && newer, price = latest ? 2005 : 2010;
      Object.assign(row.meta, { regularMarketTime: slot + (latest ? 50 : 10), regularMarketPrice: price, chartPreviousClose: 1990,
        ...(latest ? { atlasLiveSource: 'twse-mis' } : {}) });
      row.timestamp = [open - 86400, open];
      row.indicators.quote = [{ open: [1990, 2000], high: [1990, price],
        low: [1990, 1995], close: [1990, price], volume: [2000, 3000] }];
    }
    return route.fulfill({ json: batch ? { results: { [symbol]: raw }, errors: {} } : raw });
  });
  await page.goto(`./?page=chart&symbol=${symbol}&tf=5m`);
  const header = page.getByTestId('header-quote'), candle = page.getByTestId('ohlc-header');
  await expect(header.locator('b')).toHaveText('2,000');
  await expect(candle.locator('.inspection-token').last()).toHaveText('C 2,000');
  await expect(page.getByTestId('live-time')).toContainText('讀取於 09:10:40 台北');
  newer = true;
  await page.clock.fastForward(61_000);
  await expect(header.locator('b')).toHaveText('2,005');
  await expect(header).toContainText('+0.75%');
  await expect(candle.locator('.inspection-token').last()).toHaveText('C 2,005');
  await expect(page.getByTestId('live-time')).toContainText('成交於 09:10:50 台北');
});

test('[chart-resume] Taiwan top price change suppresses unnecessary zeros', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: tradingCalendar }));
  const symbol = '1101.TW', open = Date.parse('2026-12-08T09:00:00+08:00') / 1000;
  await page.clock.install({ time: new Date((open + 1200) * 1000) });
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams, batch = query.has('quotes');
    if (batch ? !query.get('quotes')?.split(',').includes(symbol) : query.get('symbol') !== symbol) return route.fallback();
    const raw = yahooChart(symbol, '1d'), row = raw.chart.result[0]!;
    Object.assign(row.meta, { regularMarketTime: open + 1100, regularMarketPrice: 23.25, chartPreviousClose: 23.5, atlasLiveSource: 'twse-mis' });
    row.timestamp = [open - 86400, open];
    row.indicators.quote = [{ open: [23.5, 23.5], high: [23.5, 23.5], low: [23.5, 23.25], close: [23.5, 23.25], volume: [2000, 3000] }];
    return route.fulfill({ json: batch ? { results: { [symbol]: raw }, errors: {} } : raw });
  });
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  await expect(page.getByTestId('ohlc-header')).toContainText('C 23.25');
  const header = page.getByTestId('header-quote');
  await expect(header).toContainText('23.25');
  await expect(header).toContainText(/(?:▼ |-)(?:0\.25) \(-1\.06%\)/);
  await expect(header).not.toContainText('0.2500');
});
