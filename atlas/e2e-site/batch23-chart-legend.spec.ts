import { expect, type Locator, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { chartExamples, settleTaiwanInspectionHeader } from '../e2e-support/chart-inspection-fixture';
import { candlePaint } from '../e2e-support/candle-paint';
import { touchSequence } from '../e2e-support/candle-touch';
import { yahooChart } from './mocks';

/** Batch 23 (TradingView feel):
 * A. the legend is always on the price pane, latest candle when idle;
 * B. a long press shows the crosshair, lifting leaves it, dragging moves it and a
 *    tap puts it away (desktop: it follows the mouse);
 * C. the legend never covers the candle it describes;
 * plus complete, separated, never-ellipsized values at 390px. */
const scenarios = [
  ['us', 'AMZN', '?page=chart&symbol=AMZN&tf=1D'],
  ['tw', '2330.TW', '?page=chart&symbol=2330.TW&tf=1D'],
  ['index', 'TWII', '?page=chart&symbol=%5ETWII&tf=1D'],
  ['index', 'GSPC', '?page=chart&symbol=%5EGSPC&tf=1D'],
  ['mexc', 'BTC_USDT', '?page=mexc&market=futures&pair=BTC_USDT'],
] as const;
const frames = (p: Page) => p.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
const centre = (bar: { x: number; top: number; bottom: number }) => ({ x: bar.x, y: Math.round((bar.top + bar.bottom) / 2) });

/** Every legend glyph is inside the legend, at least 11px, never an ellipsis,
 * and no element scrolls or clips a value out of view. */
async function legendText(legend: Locator) {
  return legend.evaluate(el => {
    const box = el.getBoundingClientRect(), bad: string[] = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.textContent?.trim(), owner = node.parentElement;
      if (!owner || !text || getComputedStyle(owner).visibility !== 'visible') continue;
      const range = document.createRange(); range.selectNodeContents(node);
      for (const ink of range.getClientRects()) {
        if (ink.width <= 0 || ink.height <= 0) continue;
        if (parseFloat(getComputedStyle(owner).fontSize) < 11) bad.push('small: ' + text);
        if (text.includes('…')) bad.push('ellipsis: ' + text);
        if (ink.left < box.left - 1 || ink.right > box.right + 1 || ink.top < box.top - 1 || ink.bottom > box.bottom + 1) bad.push('outside: ' + text);
      }
    }
    for (const node of [el as HTMLElement, ...el.querySelectorAll<HTMLElement>('*')]) {
      const style = getComputedStyle(node);
      if (style.display === 'none' || style.display === 'contents' || style.visibility !== 'visible') continue;
      if (node.clientWidth > 0 && node.scrollWidth > node.clientWidth + 1) bad.push('scrolls: ' + (node.className || node.tagName));
      if (style.textOverflow === 'ellipsis' && style.overflowX !== 'visible') bad.push('ellipsis style: ' + node.className);
    }
    // A label and its number are separate words ("MA20 4,551萬股", not "MA204,551萬股").
    const words = (el as HTMLElement).innerText.replace(/\s+/g, ' ');
    if (/MA20\d/.test(words)) bad.push('label glued to value: ' + words);
    if (/(?:EMA|SMA) ?\d+\d{3}/.test(words.replace(/(?:EMA|SMA) \d+ /g, ''))) bad.push('study glued: ' + words);
    return { bad, words, box: { x: box.x, y: box.y, width: box.width, height: box.height } };
  });
}

for (const [market, name, url] of scenarios) {
  test('B23 ' + market + ' ' + name + ': legend always shown, a held crosshair stays until a tap puts it away', async ({ page, isMobile, browserName }, info) => {
    await page.setViewportSize(isMobile ? { width: 390, height: 844 } : { width: 1440, height: 900 });
    await chartExamples(page);
    await page.goto('./' + url);
    const legend = page.locator('.chart-stage .chart-plot-frame > .chart-overlay');
    const header = legend.locator('.ohlc-header').first();
    const host = page.locator('.chart-host').first();
    await expect(header).toContainText('C ');
    await expect.poll(async () => (await candlePaint(page)).bars.length).toBeGreaterThan(8);
    const shot = async (state: string) => {
      await frames(page);
      const file = info.outputPath('pwa-batch23-' + name + '-' + state + '.png');
      await page.screenshot({ path: file });
      await info.attach(state, { path: file, contentType: 'image/png' });
    };
    // The resting legend has one fixed place: panning, zooming and releasing never move it.
    let rest: { x: number; y: number } | null = null, plotHeight = 0;
    const idle = async () => {
      await expect(host).not.toHaveAttribute('data-inspecting', '');
      await expect(legend).toBeVisible();
      await expect.poll(async () => (await candlePaint(page)).crossX).toBeNull();
      if (rest) await expect.poll(async () => { const b = (await legend.boundingBox())!; return Math.abs(b.x - rest!.x) + Math.abs(b.y - rest!.y); }).toBeLessThan(1);
    };
    const holding = async (x: number) => {
      await expect(host).toHaveAttribute('data-inspecting', '');
      await expect(legend).toBeVisible();
      await expect.poll(async () => { const c = (await candlePaint(page)).crossX; return c === null ? 1e4 : Math.abs(c - x); }).toBeLessThan(5);
      expect((await candlePaint(page)).plot.height).toBe(plotHeight);
    };
    // A. Idle: the latest candle's complete values are on the plot.
    await idle();
    const latest = (await header.textContent())!;
    expect(latest).toMatch(/O \S+ +H \S+ +L \S+ +C \S+/);
    await expect(legend).toContainText(market === 'mexc' ? /成交量 \S+ · MA20 量 \S+/ : /成交量|來源量/);
    if (market !== 'mexc') await expect(legend.locator('[data-volume-average]')).toHaveText(/\d/);
    await expect(legend).toContainText(market === 'index' ? /[ES]MA ?\d+/ : /EMA ?20/);
    if (market === 'tw') await settleTaiwanInspectionHeader(page);
    const base = await candlePaint(page);
    const quiet = await legendText(legend);
    expect(quiet.bad).toEqual([]);
    // The legend overlays the plot; it never takes layout height or covers the price axis.
    expect(await legend.evaluate(e => getComputedStyle(e).position)).toBe('absolute');
    expect(quiet.box.x + quiet.box.width).toBeLessThanOrEqual(base.plot.x + base.plot.width + 1);
    expect(Math.abs(quiet.box.x - base.plot.x) + Math.abs(quiet.box.y - base.plot.y)).toBeLessThan(12);
    expect(quiet.box.height / base.plot.height, 'the legend leaves the candles most of the plot').toBeLessThan(1 / 3);
    rest = quiet.box; plotHeight = base.plot.height;
    await shot('idle');
    await info.attach('idle-legend', { body: JSON.stringify(quiet), contentType: 'application/json' });

    const bar = base.bars[Math.floor(base.bars.length * .46)]!, p = centre(bar);
    if (!isMobile) {
      // Desktop: hover inspects, leaving restores; a click keeps the hovered candle in sync.
      await page.mouse.move(p.x, p.y); await holding(p.x);
      await expect(header).not.toHaveText(latest);
      const hovered = await header.textContent();
      await page.mouse.click(p.x, p.y); await holding(p.x);
      await expect(header).toHaveText(hovered!);
      const high = (await candlePaint(page)).bars.reduce((a, b) => b.top < a.top ? b : a), h = centre(high);
      await page.mouse.move(h.x, h.y); await holding(h.x);
      const box = (await legend.boundingBox())!;
      expect(box.x + box.width < h.x - 1 || box.x > h.x + 1 || box.y + box.height < high.top || box.y > high.bottom,
        'the legend moves off the inspected highest candle, including both wicks').toBe(true);
      await shot('holding-highest');
      await page.mouse.move(1, 1); await idle();
      await expect(header).toHaveText(latest);
      return;
    }

    const gesture = await touchSequence(page, browserName === 'chromium'), { point, send } = gesture;
    // Count every data-inspecting flip, even within one frame.
    await host.evaluate(node => {
      (node as HTMLElement).dataset.cursorFlashes = '0';
      new MutationObserver(items => {
        if (items.some(i => i.oldValue === null)) (node as HTMLElement).dataset.cursorFlashes = String(+((node as HTMLElement).dataset.cursorFlashes || '0') + 1);
      }).observe(node, { attributes: true, attributeFilter: ['data-inspecting'], attributeOldValue: true });
    });

    // B. A quick tap leaves no crosshair and keeps the latest values.
    await page.touchscreen.tap(p.x, p.y);
    await frames(page); await page.waitForTimeout(400);
    await idle();
    await expect(header).toHaveText(latest);
    await expect(host).toHaveAttribute('data-cursor-flashes', '0');
    await shot('tap-released');

    // B. A swipe pans without any crosshair flash.
    const plot = base.plot, mid = plot.y + plot.height * .43, start = { x: plot.x + plot.width * .45, y: mid };
    await gesture.beginSwipe(point(start, 1), point({ ...start, x: start.x + 32 }, 1));
    for (const dx of [43, 60]) await send('touchMove', [point({ ...start, x: start.x + dx }, 1)]);
    // Rest before lifting: a fling keeps scrolling by however fast the runner sent these moves, and with
    // only 100 MEXC candles it could leave the one pressed below too near the right edge to drag.
    await page.waitForTimeout(150);
    await send('touchEnd', [], [point({ ...start, x: start.x + 60 }, 1)]);
    await idle();
    await expect(host).toHaveAttribute('data-cursor-flashes', '0');
    await expect(header).toHaveText(latest);
    expect((await candlePaint(page)).bars.map(b => Math.round(b.top))).not.toEqual(base.bars.map(b => Math.round(b.top)));

    // B. Pinch zooms without a crosshair.
    const left = point({ ...start, x: start.x - 20 }, 1), right = point({ ...start, x: start.x + 20 }, 2);
    await send('touchStart', [left]); await send('touchStart', [left, right], [right]);
    for (const d of [10, 16, 20]) await send('touchMove', [{ ...left, x: left.x - d }, { ...right, x: right.x + d }]);
    await send('touchEnd', [], [left, right]);
    await idle();
    await expect(host).toHaveAttribute('data-cursor-flashes', '0');

    // B. Press and hold: the crosshair appears at the finger, the legend reads that candle.
    const bars = (await candlePaint(page)).bars, press = centre(bars[Math.floor(bars.length * .4)]!);
    await send('touchStart', [point(press, 1)]);
    await holding(press.x);
    const held = await header.textContent();
    expect(held).not.toBe(latest);
    expect((await legendText(legend)).bad).toEqual([]);
    await shot('holding');
    // Dragging while held moves the crosshair and the values.
    await send('touchMove', [point({ ...press, x: press.x + 28 }, 1)]); await frames(page);
    await holding(press.x + 28);
    await expect(header).not.toHaveText(held!);
    if (market === 'mexc') {
      // WebKit replays a mouse move at the last tap after a redraw; a resting finger keeps the crosshair.
      await page.waitForTimeout(600);
      await page.mouse.move(p.x, p.y); await frames(page);
      await holding(press.x + 28);
    }
    // Lifting the finger leaves the crosshair and its candle's values in place.
    const read = await header.textContent();
    await send('touchEnd', [], [point({ ...press, x: press.x + 28 }, 1)]);
    await frames(page);
    await holding(press.x + 28);
    await expect(header).toHaveText(read!);
    await shot('released');
    // One finger anywhere on the plot drags it by the distance the finger moves, without panning.
    // Compare columns, not wick tops: the chart draws whichever series is under the crosshair on top.
    const still = (await candlePaint(page)).bars.map(b => b.x);
    const grip = { x: plot.x + plot.width * .75, y: plot.y + plot.height * .6 };
    await send('touchStart', [point(grip, 1)]);
    for (const dx of [-12, -28]) await send('touchMove', [point({ ...grip, x: grip.x + dx }, 1)]);
    await frames(page);
    await holding(press.x);
    await expect(header).toHaveText(held!);
    await send('touchEnd', [], [point({ ...grip, x: grip.x - 28 }, 1)]);
    await frames(page);
    await holding(press.x);
    // The series drawn on top can hide or reveal a single column; the smallest pan moves dozens.
    const after = (await candlePaint(page)).bars.map(b => b.x);
    const moved = [...still.filter(x => !after.includes(x)), ...after.filter(x => !still.includes(x))];
    expect(moved.length, 'columns moved: ' + moved.join(', ')).toBeLessThanOrEqual(2);
    // A tap elsewhere puts it away; the legend returns to the latest candle.
    const tapAway = async () => {
      await send('touchStart', [point(grip, 1)]);
      await send('touchEnd', [], [point(grip, 1)]);
      await idle();
      await expect(header).toHaveText(latest);
    };
    await tapAway();
    await shot('dismissed');

    // C. Holding the highest visible candle moves the legend off its wicks.
    const now = await candlePaint(page), high = now.bars.reduce((a, b) => b.top < a.top ? b : a), h = centre(high);
    await send('touchStart', [point(h, 1)]);
    await holding(h.x);
    await frames(page);
    const box = (await legend.boundingBox())!;
    expect(box.x + box.width < h.x - 1 || box.x > h.x + 1 || box.y + box.height < high.top || box.y > high.bottom,
      'the legend moves off the inspected highest candle, including both wicks').toBe(true);
    expect((await legendText(legend)).bad).toEqual([]);
    await shot('holding-highest');
    await send('touchEnd', [], [point(h, 1)]);
    await tapAway();

    // The very next swipe still pans: the cursor did not leave the chart in tracking mode.
    const atRest = (await candlePaint(page)).bars.map(b => [b.x, Math.round(b.top)]);
    await gesture.beginSwipe(point(start, 1), point({ ...start, x: start.x - 34 }, 1));
    for (const dx of [-49, -67, -85]) await send('touchMove', [point({ ...start, x: start.x + dx }, 1)]);
    await send('touchEnd', [], [point({ ...start, x: start.x - 85 }, 1)]);
    await idle();
    await expect.poll(async () => (await candlePaint(page)).bars.map(b => [b.x, Math.round(b.top)])).not.toEqual(atRest);
    await gesture.close();

    // The narrowest supported phones still show every value whole.
    rest = null;
    for (const width of [375, 320]) {
      await page.setViewportSize({ width, height: 700 });
      await idle();
      await expect.poll(async () => (await legendText(legend)).bad).toEqual([]);
      await expect(header).toHaveText(latest);
      await shot('idle-' + width);
    }
  });
}

// Taiwan intraday phones flow the values after the dated price row; long index volumes must still fit.
for (const symbol of ['2330.TW', '^TWII']) {
  test(`B23 ${symbol} 5m: every value stays whole on narrow phones`, async ({ page }) => {
    test.skip(page.viewportSize()!.width > 480, 'phone layout only');
    await chartExamples(page);
    await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === symbol &&
      url.searchParams.get('interval') === '5m', route => {
      const packet = yahooChart(symbol, '5m'), data = packet.chart.result[0]!;
      const start = Date.parse('2026-12-07T09:00:00+08:00') / 1000, base = symbol === '^TWII' ? 51000 : 1200;
      const at = Array.from({ length: 40 }, (_, i) => i);
      data.timestamp = at.map(i => start + i * 300);
      data.meta.regularMarketTime = start + 39 * 300;
      data.meta.regularMarketPrice = base + 40;
      data.indicators.quote = [{ open: at.map(i => base + i), high: at.map(i => base + i + 5), low: at.map(i => base + i - 5),
        close: at.map(i => base + i + 1), volume: at.map(i => 754654200 + i) }];
      return route.fulfill({ json: packet });
    });
    await page.goto('./?page=chart&symbol=' + encodeURIComponent(symbol) + '&tf=5m');
    const legend = page.locator('.chart-overlay');
    await expect(legend.locator('.ohlc-header')).toContainText('O ');
    for (const width of [390, 375, 320]) {
      await page.setViewportSize({ width, height: 700 });
      await frames(page);
      await expect.poll(async () => (await legendText(legend)).bad).toEqual([]);
    }
  });
}
