import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { holdChart } from '../e2e-support/candle-touch';

type Paint = { text: string; y: number; end: number; font: string; background: string; color: string; digitSpread: number };
declare global { interface Window { __priceAxisPaint?: Paint[]; __pricePaneStrokes?: string[]; __priceAxisCursor?: string[] } }

// Observe what the library actually painted on its right scale. No fake
// data-* labels, chart API calls or reliance on the (normally hidden) legend.
async function observeAxis(page: Page) {
  await page.addInitScript(() => {
    const p = CanvasRenderingContext2D.prototype, fillText = p.fillText, fillRect = p.fillRect, stroke = p.stroke, clearRect = p.clearRect;
    const axis = (ctx: CanvasRenderingContext2D) => ctx.canvas.matches('.chart-host tr:first-child td:last-child canvas:first-child');
    const pane = (ctx: CanvasRenderingContext2D) => ctx.canvas.matches('.chart-host tr:first-child td:nth-child(2) canvas:first-child');
    const cursor = (ctx: CanvasRenderingContext2D) => ctx.canvas.matches('.chart-host tr:first-child td:last-child canvas:nth-child(2)');
    p.clearRect = function(x, y, w, h) {
      if (x === 0 && y === 0 && w >= this.canvas.width && h >= this.canvas.height && cursor(this)) window.__priceAxisCursor = [];
      clearRect.call(this, x, y, w, h);
    };
    p.stroke = function(path?: Path2D) {
      if (pane(this)) (window.__pricePaneStrokes ??= []).push(String(this.strokeStyle).toLowerCase());
      Reflect.apply(stroke, this, path === undefined ? [] : [path]);
    };
    p.fillRect = function(x, y, w, h) {
      if (x === 0 && y === 0 && w >= this.canvas.width && h >= this.canvas.height) {
        if (axis(this)) window.__priceAxisPaint = [];
        if (pane(this)) window.__pricePaneStrokes = [];
      }
      fillRect.call(this, x, y, w, h);
    };
    p.fillText = function(text, x, y, maxWidth) {
      if (text && axis(this)) {
        const { a, d } = this.getTransform();
        const rgb = this.getImageData(Math.round(3 * a), Math.max(0, Math.round(y * d)), 1, 1).data;
        const background = '#' + Array.from(rgb.slice(0, 3), n => n.toString(16).padStart(2, '0')).join('');
        const digits = Array.from('0123456789', digit => this.measureText(digit).width);
        (window.__priceAxisPaint ??= []).push({ text, y, end: x + this.measureText(text).width,
          font: this.font, background, digitSpread: Math.max(...digits) - Math.min(...digits), color: String(this.fillStyle).toLowerCase() });
      }
      if (text && cursor(this)) (window.__priceAxisCursor ??= []).push(text);
      if (maxWidth === undefined) fillText.call(this, text, x, y);
      else fillText.call(this, text, x, y, maxWidth);
    };
  });
}

for (const [symbol, base, url] of [
  ['2330.TW', 2600, '?page=chart&symbol=2330.TW&tf=1D'],
  ['AMZN', 290, '?page=chart&symbol=AMZN&tf=1D'],
  ['BTC_USDT', 65000, '?page=mexc&market=futures&pair=BTC_USDT'],
] as const) {
  test(`B22 axis: ${symbol} paints complete latest and EMA20 badges even at nearly the same price`, async ({ page, isMobile, browserName }, info) => {
    await page.setViewportSize(isMobile ? { width: 390, height: 844 } : { width: 1440, height: 900 });
    await observeAxis(page);
    await page.route(/^https:\/\//, route => route.abort());
    await mockMarketLogin(page);
    await mockSite(page);
    await page.route(url => url.pathname.endsWith('/market-chart'), route => {
      const q = new URL(route.request().url()).searchParams;
      if (!(q.has('mexcMarket') || (q.get('symbol') === symbol && q.get('interval') === '1d'))) return route.fallback();
      const template = yahooChart(symbol, '1d'), r = template.chart.result[0]!;
      const time = q.has('mexcMarket') ? Array.from({ length: 100 }, (_, i) => 1772323200 + i * 86400) : r.timestamp;
      const open = time.map(() => base), close = time.map((_, i) => base + (i === time.length - 1 ? .5 : 0));
      const high = time.map(() => base + 30), low = time.map(() => base - 30), volume = time.map(() => 25000);
      if (q.has('mexcMarket')) return route.fulfill({ json: { success: true, code: 0, data: { time, open, high, low, close, vol: volume } } });
      Object.assign(r.indicators.quote[0]!, { open, high, low, close, volume });
      Object.assign(r.meta, { regularMarketPrice: base + .5, chartPreviousClose: base });
      return route.fulfill({ json: template });
    });
    await page.goto('./' + url);
    const host = page.locator('.chart-host');
    const row = host.locator('tr').first(), right = row.locator('td').last(), pane = row.locator('td').nth(1);
    await expect(right.locator('canvas').first()).toBeVisible();
    // Batch 23: the legend is always on the plot; only the cursor waits for a press.
    await expect(host).not.toHaveAttribute('data-inspecting', '');
    const full = (p: number) => p.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const close = full(base + .5), ema = full(base + .5 * 2 / 21);
    await expect.poll(() => page.evaluate(() => (window.__priceAxisPaint || []).map(p => p.text))).toContain(close);
    await expect.poll(() => page.evaluate(() => (window.__priceAxisPaint || []).map(p => p.text))).toContain(ema);
    const width = (await right.boundingBox())!.width;
    if (isMobile) {
      // On this identical 390px OHLC fixture, #951's right scales measured
      // 72/62/102px. Pin the regression to the actual drawn pane/scale width,
      // not a CSS box around a canvas that may still reserve the old width.
      const previous = { '2330.TW': 72, AMZN: 62, BTC_USDT: 102 }[symbol];
      expect(width, 'compact ticks leave more chart, not just smaller text').toBeLessThan(previous);
      expect((await pane.boundingBox())!.width).toBeGreaterThan(390 - previous);
    }
    const prints = await page.evaluate(() => window.__priceAxisPaint || []);
    const tag = [...prints].reverse().find(p => p.text === ema && p.background === '#f0b35b');
    const last = [...prints].reverse().find(p => p.text === close && p.background === '#8096b9');
    expect(tag, 'EMA uses the actual line colour').toBeTruthy();
    expect(last, 'latest close uses its own badge').toBeTruthy();
    expect(Math.abs(tag!.y - last!.y), 'both labels readable without moving latest or requiring inspection').toBeGreaterThanOrEqual(15);
    const ticks = prints.filter(p => p.color === '#b4c4de');
    expect(ticks.length).toBeGreaterThan(1);
    expect(ticks.map(p => p.text).some(t => /\.0+$/.test(t))).toBe(false);
    for (const p of [tag!, last!, ...ticks]) {
      expect(p.font).toContain('12px');
      expect(p.digitSpread, 'numerals are tabular').toBeLessThan(0.04);
      expect(p.end, 'the final numeral fits inside the painted scale').toBeLessThanOrEqual(width);
    }
    console.log('B22-price-width', info.project.name, symbol, 'axis', width, 'plot', (await pane.boundingBox())!.width,
      'EMA/last', tag!.text, last!.text, 'vertical separation', Math.abs(tag!.y - last!.y));
    if (isMobile && symbol === 'AMZN') {
      // Hold a real candle 9px below a visible background tick. The badge's
      // 21px fill would otherwise obscure only the lower half of that tick.
      const tick = ticks.find(p => p.text === '310');
      expect(tick).toBeTruthy();
      const box = (await pane.boundingBox())!;
      const held = await holdChart(page, browserName === 'chromium',
        { x: box.x + Math.round(0.67 * box.width), y: Math.round(box.y + tick!.y + 9) });
      await expect.poll(() => page.evaluate(() => window.__priceAxisCursor?.length ?? 0)).toBeGreaterThan(0);
      const paint = () => page.evaluate(() => (window.__priceAxisPaint || []).map(p => p.text));
      await expect.poll(paint).not.toContain('310');
      for (const kept of ['300', '320', close, ema]) await expect.poll(paint).toContain(kept);
      // At the latest price's own height the cursor still prints its price.
      const box2 = (await pane.boundingBox())!;
      await held.move({ x: box2.x + Math.round(0.67 * box2.width), y: Math.round(box2.y + last!.y) });
      await expect.poll(() => page.evaluate(() => (window.__priceAxisCursor || []).join(' '))).toMatch(/^290\.\d\d$/);
      await held.finish();
      await expect.poll(paint).toContain('310');
    }
    if (symbol === 'BTC_USDT') {
      await page.getByRole('button', { name: '管理指標' }).click();
      const dialog = page.getByRole('dialog', { name: '管理指標' });
      const toggle = dialog.getByRole('checkbox', { name: '顯示價格均線' });
      await expect(toggle).toBeChecked();
      const strokes = () => page.evaluate(() => window.__pricePaneStrokes || []);
      await expect.poll(strokes).toContain('#f0b35b');
      await toggle.uncheck();
      const painted = () => page.evaluate(() => (window.__priceAxisPaint || []).map(p => p.text));
      await expect.poll(painted).not.toContain(ema);
      await expect.poll(painted).toContain(close);
      await expect.poll(strokes).not.toContain('#f0b35b');
      await toggle.check();
      await expect.poll(painted).toContain(ema);
      await expect.poll(strokes).toContain('#f0b35b');
    }
  });
}
