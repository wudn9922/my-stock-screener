import { expectInspectionDate } from '../e2e-support/inspection-format';
import { expect, type Locator, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { closePanel, openPanel } from '../e2e/site-helpers';
import { mockDeviceAccount } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { researchFixtureBody } from './research-fixtures';
import { settleLayout } from './layout';

const symbols = ['1618.TW', '2745.TWO', '2364.TW'] as const;
const lastDay = '2026-12-11';
const time = (day: string, hour = '01:00') => Date.parse(day + 'T' + hour + ':00Z') / 1000;
const dates: string[] = [];
for (let day = time(lastDay); dates.length < 180; day -= 86400) {
  const date = new Date(day * 1000);
  if (date.getUTCDay() % 6 !== 0) dates.unshift(date.toISOString().slice(0, 10));
}
const tail = dates.slice(-100);
const attribution = 'FinMind · 臺灣證券交易所（TWSE）· 僅供本人研究';
const historicalPe = '歷史本益比（副圖）';
const foreign = '外資買賣超（日線副圖）';

function quote(symbol: string, interval: string) {
  const raw = yahooChart(symbol, interval);
  const row = raw.chart.result[0]!;
  const intra = interval === '5m';
  row.timestamp = intra ? Array.from({ length: 51 }, (_, i) => time(lastDay) + i * 300 + 900)
    : dates.map(day => time(day));
  const base = symbol === '^TWII' ? 36_000 : 35;
  const close = row.timestamp.map((_, i) => Math.round((base + i * .04 + Math.sin(i / 9) * 2) * 100) / 100);
  Object.assign(row.meta, { regularMarketTime: time(lastDay, '05:30'), regularMarketPrice: close.at(-1), chartPreviousClose: close.at(-2) });
  row.indicators.quote = [{ close, open: close.map(v => v - .10), high: close.map(v => v + .31),
    low: close.map(v => v - .21), volume: close.map((_, i) => 129000 + i * 1000) }];
  if (symbol === '2364.TW' && !intra) {
    Object.assign(row, { events: { dividends: Object.fromEntries(tail.slice(-2).map((day, i) => [time(day), { date: time(day), amount: i + .33, currency: 'TWD' }])) } });
  }
  return raw;
}

async function fixtures(page: Page, { delayedFlow = false, wideHoldings = false } = {}) {
  const flowDates = delayedFlow ? tail.slice(0, -1) : tail;
  const holdingShares = (i: number) => (1059 + i) * (wideHoldings ? 10_000 : 1_000);
  await page.clock.setFixedTime(new Date(lastDay + 'T06:00:00Z'));
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.addInitScript(() => {
    // Record real canvas text solely for the geometry tests; no product debug hook.
    const ctx = CanvasRenderingContext2D.prototype;
    for (const method of ['clearRect', 'fillRect'] as const) {
      const base = ctx[method];
      ctx[method] = function (x, y, w, h) {
        if (!x && !y && w >= this.canvas.width && h >= this.canvas.height && this.canvas.closest('.chart-host')) {
          delete this.canvas.dataset.chartText;
          delete this.canvas.dataset.chartPositions;
          delete this.canvas.dataset.chartGlyphs;
        }
        return base.call(this, x, y, w, h);
      };
    }
    const draw = ctx.fillText;
    ctx.fillText = function (...args: Parameters<typeof draw>) {
      if (this.canvas.closest('.chart-host')) {
        const text = this.canvas.dataset.chartText?.split('|') ?? [];
        const positions = this.canvas.dataset.chartPositions?.split('|') ?? [];
        text.push(args[0]);
        positions.push(String(args[2]));
        const metrics = this.measureText(args[0]);
        const transform = this.getTransform();
        const first = transform.transformPoint(new DOMPoint(args[1] - metrics.actualBoundingBoxLeft,
          args[2] - metrics.actualBoundingBoxAscent));
        const last = transform.transformPoint(new DOMPoint(args[1] + metrics.actualBoundingBoxRight,
          args[2] + metrics.actualBoundingBoxDescent));
        const glyphs = JSON.parse(this.canvas.dataset.chartGlyphs ?? '[]');
        glyphs.push({ text: args[0], left: first.x, top: first.y, right: last.x, bottom: last.y });
        this.canvas.dataset.chartGlyphs = JSON.stringify(glyphs.slice(-80));
        this.canvas.dataset.chartText = text.slice(-80).join('|');
        this.canvas.dataset.chartPositions = positions.slice(-80).join('|');
      }
      return draw.apply(this, args);
    };
    const original = window.fetch.bind(window);
    window.fetch = (input, init) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      return url.startsWith('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/')
        ? Promise.resolve(new Response(null, { status: 404 })) : original(input, init);
    };
  });
  await page.route('**/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams;
    const target = query.get('symbol');
    if (query.has('quotes')) return route.fulfill({ json: { listedFlow: true, errors: {},
      results: Object.fromEntries(query.get('quotes')!.split(',').map(s => [s, quote(s, '1d')])) } });
    const listed = query.get('listedFlow');
    if (listed && symbols.some(s => s === listed && s.endsWith('.TW'))) {
      return route.fulfill({ json: { symbol: listed, status: 'ok',
        flow: flowDates.map((date, i) => ({ date, net: (i % 9 - 5) * 1000 })),
        holdings: tail.map((date, i) => ({ date, count: holdingShares(i), pct: 15.11 })),
      } });
    }
    if (target && [...symbols, '^TWII', '2330.TW'].some(s => s === target)) {
      return route.fulfill({ json: quote(target, query.get('interval') ?? '1d') });
    }
    return route.fallback();
  });
  const manifest = JSON.parse(researchFixtureBody('institutions.json').toString());
  const shard = manifest.storage.markets.TWO;
  const record = JSON.parse(researchFixtureBody('institutions/TWO.json').toString())[0];
  const field = (row: unknown[], name: string) => shard.shapes[String(row[0])].indexOf(name) + 1;
  const rowsIndex = field(record, 'rows');
  const example = record[rowsIndex][1];
  record[field(record, 'symbol')] = '2745.TWO';
  record[rowsIndex] = [null, ...flowDates.map((day, i) => {
    const row = structuredClone(example);
    row[field(row, 'date')] = day;
    const flow = row[field(row, 'foreignExDealer')];
    const net = (i % 9 - 5) * 1000;
    flow[field(flow, 'buy')] = 100000 + net;
    flow[field(flow, 'sell')] = 100000;
    flow[field(flow, 'net')] = net;
    return row;
  })];
  const body = JSON.stringify(record);
  shard.records['2745.TWO'] = [2, Buffer.byteLength(body), 0];
  await page.route('**/research/institutions.json', route => route.fulfill({ json: manifest }));
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({
    status: 206, contentType: 'application/json', body,
  }));
  await page.route('**/report/tw-chips.json', route => route.fulfill({ json: {
    version: 1, axes: { foreignShares: tail }, sources: { tpexShares: { status: 'ok' } },
    stocks: { '2745.TWO': { foreign: { pct: 15.11, asOf: lastDay },
      foreignShares: { count: holdingShares(tail.length - 1), asOf: lastDay, series: tail.map((_, i) => holdingShares(i)) } } },
  } }));
  await page.route('**/report/financials/*.json', route => {
    const symbol = new URL(route.request().url()).pathname.split('/').at(-1)!.replace('.json', '');
    return route.fulfill({ json: {
      version: 1, symbol, market: 'TW', currency: 'TWD', split: { adjusted: false, events: [] },
      annual: { end: ['2022-12-31', '2023-12-31', '2024-12-31', '2025-12-31'], fy: [2022, 2023, 2024, 2025], fq: [null, null, null, null],
        values: { epsDiluted: [7, 8, 9, 10] } },
      quarterly: { end: [], fy: [], fq: [], values: {} },
    } });
  });
}

async function touch(canvas: Locator, x: number, y: number, ending = false) {
  await canvas.evaluate((node, point) => {
    // Desktop-hosted iPhone WebKit exposes its legacy factory rather than a
    // constructible Touch. The TouchEvent still runs v5's native long-press timer.
    const doc = document as Document & { createTouch?: (view: Window, target: Element, id: number,
      pageX: number, pageY: number, screenX: number, screenY: number) => Touch };
    const t = doc.createTouch?.(window, node, 1, point.x + scrollX, point.y + scrollY, point.x, point.y)
      ?? new Touch({ identifier: 1, target: node, clientX: point.x, clientY: point.y, screenX: point.x, screenY: point.y });
    const event = new TouchEvent(point.ending ? 'touchend' : 'touchstart', { bubbles: true, cancelable: true, composed: true });
    // The legacy WebKit TouchEvent constructor cannot accept an array in its
    // dictionary. Supply the series to the event, not to the chart's API.
    const active = point.ending ? [] : [t];
    Object.defineProperties(event, { touches: { value: active }, targetTouches: { value: active }, changedTouches: { value: [t] } });
    node.dispatchEvent(event);
  }, { x, y, ending });
}

const plotRows = (page: Page) => page.getByTestId('chart').locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)');

async function expectClearOverlay(page: Page, foreignOn: boolean) {
  const logo = page.getByTestId('chart').locator('#tv-attr-logo');
  await expect(logo).toBeVisible();
  await expect(logo).toHaveAttribute('href', /^https:\/\/www\.tradingview\.com\//);
  const bounds = await page.getByTestId('chart').evaluate((host, showInfo) => {
    type Bounds = { left: number; top: number; right: number; bottom: number };
    const rect = (el: Element) => el.getBoundingClientRect();
    const inside = (item: Bounds, limit: Bounds, x = true, y = true) =>
      (!x || (item.left >= limit.left - 1 && item.right <= limit.right + 1)) &&
      (!y || (item.top >= limit.top - 1 && item.bottom <= limit.bottom + 1));
    const clips = (element: Element) => {
      const b = rect(element);
      if (!b.width || !b.height || !inside(b, { left: 0, top: 0, right: innerWidth, bottom: innerHeight })) return true;
      const clipsOverflow = /^(auto|scroll|clip|hidden)$/;
      for (let parent = element.parentElement; parent; parent = parent.parentElement) {
        const css = getComputedStyle(parent);
        if (!inside(b, rect(parent), clipsOverflow.test(css.overflowX), clipsOverflow.test(css.overflowY))) return true;
      }
      return false;
    };
    const glyphs = (selector: string) => [...host.querySelectorAll<HTMLCanvasElement>(selector)].flatMap(canvas => {
      const b = rect(canvas);
      if (!canvas.width || !canvas.height) return [];
      return (JSON.parse(canvas.dataset.chartGlyphs ?? '[]') as (Bounds & {text: string})[]).map(g => ({
        text: g.text, left: b.x + g.left * b.width / canvas.width, right: b.x + g.right * b.width / canvas.width,
        top: b.y + g.top * b.height / canvas.height, bottom: b.y + g.bottom * b.height / canvas.height,
      }));
    });
    const rows = '.tv-lightweight-charts tr:not(:last-child)';
    const units = glyphs(`${rows} td:first-child canvas, ${rows} td:last-child canvas`)
      .filter(g => /^-?[\d,.]+[x萬億]?$/.test(g.text));
    const intersect = (a: Bounds, b: Bounds) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
    const credit = host.querySelector('#tv-attr-logo')!;
    const attributionOverlaps = units.filter(g => intersect(g, rect(credit))).map(g => g.text);
    const info = showInfo ? host.closest('.app-shell')!.querySelector('.foreign-flow-disclosure') : null;
    const legend = glyphs('[data-atlas-pane="foreign"] td:nth-child(2) canvas')
      .filter(g => /外資|持股|^ · $/.test(g.text));
    const infoOverlaps = info ? [...units, ...legend].filter(g => intersect(g, rect(info))).map(g => g.text) : [];
    return { ticks: units.length, legend: legend.length, attributionClipped: clips(credit), attributionOverlaps,
      infoClipped: showInfo && (!info || clips(info)), infoOverlaps };
  }, foreignOn);
  expect(bounds.ticks).toBeGreaterThan(0);
  if (foreignOn) expect(bounds.legend).toBeGreaterThan(0);
  expect(bounds).toMatchObject({attributionClipped:false, attributionOverlaps:[], infoClipped:false, infoOverlaps:[]});
}

for (const symbol of symbols) {
  test('iPhone native indicator panes, dock and synchronized date: ' + symbol, async ({ page }, info) => {
    // iPhone13 project keeps native touch and Retina DPR; use the requested content height.
    await page.setViewportSize({ width: 390, height: 844 });
    expect(page.viewportSize()).toEqual({ width: 390, height: 844 });
    await fixtures(page);
    await page.goto('./?page=chart&symbol=' + symbol + '&tf=1D');
    await expect.poll(() => page.evaluate(() => [innerWidth, devicePixelRatio])).toEqual([390, 3]);
    const latest = page.getByTestId('ohlc-header');
    await expectInspectionDate(page, latest, '2026/12/11');
    const canvas = plotRows(page).first().locator('td:nth-child(2) canvas').last();
    const board = page.getByTestId('chart');
    const pe = page.getByTestId('pe-history-pane');
    const flow = page.locator('.foreign-pane-readout');
    const toolbar = page.locator('.chart-toolbar');
    const paint = async (kind: 'foreign' | 'pe', area: 'plot' | 'right') => {
      // A chart can recycle its empty <tr> when a toggle removes/reorders a pane.
      // Locate the native row by the label it actually painted.
      const row = plotRows(page).filter({ has: page.locator(kind === 'pe'
        ? 'canvas[data-chart-text*="歷史本益比 ·"]' : 'canvas[data-chart-text*=" 外資"]') });
      return row.locator(`${area === 'plot' ? 'td:nth-child(2)' : 'td:last-child'} canvas`)
        .evaluateAll(canvases => canvases.map(el => (el as HTMLCanvasElement).dataset.chartText ?? '').join('|'));
    };
    const toggles = async (foreignOn: boolean, peOn: boolean) => {
      await openPanel(page, 'indicators');
      await page.getByRole('checkbox', { name: foreign }).setChecked(foreignOn);
      await page.getByRole('checkbox', { name: historicalPe }).setChecked(peOn);
      await closePanel(page);
    };
    for (const [foreignOn, peOn] of [[false, false], [true, false], [false, true], [true, true]] as const) {
      await toggles(foreignOn, peOn);
      await expect(plotRows(page)).toHaveCount(2 + Number(foreignOn) + Number(peOn));
      await expect(pe).toHaveCount(Number(peOn));
      await expect(board.locator('[data-atlas-pane="foreign"]')).toHaveCount(Number(foreignOn));
      await settleLayout(page);
      const bounds = await board.evaluate(node => {
        const host = node.getBoundingClientRect();
        const dock = document.querySelector('.chart-toolbar')!.getBoundingClientRect();
        const nav = document.querySelector('.site-tabbar')!.getBoundingClientRect();
        const table = node.querySelector('.tv-lightweight-charts table')!;
        const plot = [...table.querySelectorAll('tr:not(:last-child):has(td:nth-child(2) canvas)')].map(row => {
          const item = row.querySelector('td:nth-child(2)')!.getBoundingClientRect();
          return { left: item.left, right: item.right, top: item.top, bottom: item.bottom };
        });
        return { left: host.left, right: host.right, bottom: host.bottom, height: host.height, dock: dock.toJSON(), navTop: nav.top,
          plot, axis: table.querySelector('tr:last-child')!.getBoundingClientRect().toJSON() };
      });
      expect(Math.abs(bounds.plot[0].left - bounds.left)).toBeLessThanOrEqual(2);
      expect(bounds.plot[0].right - bounds.left).toBeGreaterThan(300);
      expect(bounds.plot[0].bottom - bounds.plot[0].top).toBeGreaterThan(200);
      expect(bounds.plot[0].bottom - bounds.plot[0].top).toBeGreaterThan(bounds.height * 0.55);
      for (const [i, pane] of bounds.plot.entries()) {
        expect(pane.left).toBe(bounds.plot[0].left);
        expect(pane.right).toBe(bounds.plot[0].right);
        expect(pane.bottom - pane.top).toBeGreaterThan(25);
        if (i) expect(pane.top).toBeGreaterThanOrEqual(bounds.plot[i - 1].bottom);
      }
      expect(bounds.axis.bottom).toBeLessThanOrEqual(bounds.dock.top + 1);
      expect(bounds.dock.bottom).toBeLessThanOrEqual(bounds.navTop + 1);
      for (const name of ['週期 1D', '管理指標', '繪圖工具']) await expect(toolbar.getByRole('button', { name, exact: true })).toBeInViewport({ ratio: .99 });
      if (foreignOn) {
        await expect(flow).toContainText('2026/12/11 外資');
        await expect.poll(() => paint('foreign', 'plot')).toContain('2026/12/11 外資');
        await expect.poll(() => paint('foreign', 'right')).toMatch(/(?:^|\|)\d{1,3}(?:,\d{3})*(?: 張|(?:\.\d{1,4})? 萬張)(?:\||$)/);
      }
      if (peOn) {
        await expect.poll(() => paint('pe', 'plot')).toMatch(/本益比 \d\.\d · 2026\/12\/11/);
        await expect.poll(() => paint('pe', 'right')).toMatch(/(?:^|\|)\d+(?:\.\d)?(?:\||$)/);
      }
      await expectClearOverlay(page, foreignOn);
      if ((symbol === '2364.TW' && !foreignOn && peOn) || (symbol !== '2364.TW' && foreignOn && !peOn)) {
        await page.screenshot({ path: info.outputPath('pwa-iphone-native-panes-' + symbol + '.png'), scale: 'device' });
      }
    }
    if (symbol === '1618.TW') {
      await expect(page.getByRole('button', { name: /外資明細/ })).toHaveAttribute('title', attribution);
      await page.getByRole('button', { name: /外資明細/ }).tap();
      await expect(page.getByRole('link', { name: attribution })).toBeVisible();
      await page.getByRole('button', { name: /外資明細/ }).tap();
      await expect(page.getByRole('link', { name: attribution })).toBeHidden();
    }
    const area = (await canvas.boundingBox())!;
    const home = await latest.textContent();
    const last = / C (\S+)/.exec(home!)![1]!;
    const right = plotRows(page).first().locator('td:last-child canvas');
    const ticks = () => right.first().evaluate(el => {
      const canvas = el as HTMLCanvasElement;
      const texts = canvas.dataset.chartText?.split('|') ?? [];
      const ys = canvas.dataset.chartPositions?.split('|') ?? [];
      return texts.map((label, i) => ({ label, y: Number(ys[i]) }));
    });
    await expect.poll(async () => (await ticks()).some(p => p.label === last)).toBe(true);
    const current = (await ticks()).find(p => p.label === last)!;
    expect((await ticks()).filter(p => p.label && p.label !== last).every(p => Math.abs(p.y - current.y) >= 12)).toBe(true);
    // Long-press a different date at the latest price's exact axis height.
    const x = Math.round(area.x + area.width * .61), y = Math.round(area.y + current.y);
    const flowHome = await flow.textContent(), peHome = await pe.textContent();
    await touch(canvas, x, y);
    await expect(latest).not.toHaveText(home!);
    await expect(flow).not.toHaveText(flowHome!);
    await expect(pe).not.toHaveText(peHome!);
    const chosen = /^2026\/(\d{2})\/(\d{2})/.exec((await latest.getAttribute('title'))!)!;
    expect(chosen).not.toBeNull();
    await expectInspectionDate(page, latest, chosen[0]);
    await expect(flow).toContainText(chosen[0] + ' 外資');
    await expect(pe).toContainText(chosen[0]);
    await expect.poll(() => paint('foreign', 'plot')).toContain(chosen[0] + ' 外資');
    await expect.poll(() => paint('pe', 'plot')).toContain(chosen[0]);
    await expect.poll(() => board.locator('tr:last-child td:nth-child(2) canvas').last().getAttribute('data-chart-text'))
      .toContain(chosen[0]);
    // At the latest price's height the cursor still prints its own price.
    await expect.poll(async () => (await right.last().getAttribute('data-chart-text')) ?? '').toMatch(/^\d+\.\d\d$/);
    await expect.poll(async () => (await ticks()).some(p => p.label === last)).toBe(true);
    const credit = (await board.locator('#tv-attr-logo').boundingBox())!;
    expect(credit.x).toBeGreaterThanOrEqual(area.x + area.width - 1);
    await page.screenshot({ path: info.outputPath('pwa-iphone-native-crosshair-' + symbol + '.png'), scale: 'device' });
    // Lifting the finger keeps the chosen day in every pane; a tap returns them all to the latest.
    await touch(canvas, x, y, true);
    await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
    await expect(board).toHaveAttribute('data-inspecting', '');
    await expectInspectionDate(page, latest, chosen[0]);
    await expect(flow).toContainText(chosen[0] + ' 外資');
    await page.touchscreen.tap(x, y);
    await expect(latest).toHaveText(home!);
    await expect(flow).toHaveText(flowHome!);
    await expect(pe).toHaveText(peHome!);
    // Only a long press inspects. A quick tap selects
    // nothing and leaves no cursor; every pane keeps the latest session.
    await page.touchscreen.tap(x, y);
    await page.evaluate(() => new Promise<void>(r => requestAnimationFrame(() => requestAnimationFrame(() => r()))));
    await expect(page.getByTestId('chart')).not.toHaveAttribute('data-inspecting', '');
    await expect(flow).toHaveText(flowHome!);
    await expect(latest).toHaveText(home!);
    await expect(flow).toHaveText(flowHome!);
    await expect(pe).toHaveText(peHome!);
    if (symbol === '2364.TW') {
      const events = page.getByRole('group', { name: '除息與分割事件時間軸' });
      const marker = events.getByRole('button', { name: /除息/ }).last();
      await expect(marker).toHaveAttribute('data-density', 'dot');
      await expect(marker).toHaveText('');
      await expect(events.getByRole('status')).toBeHidden();
      await marker.tap();
      await expect(events.getByRole('status')).toContainText('除息');
    }
  });
}

test('iPhone index-to-stock switch restores stock volume units; Taiwan 5m label uses Taipei time', async ({ page }) => {
  await fixtures(page);
  await page.goto('./?page=chart&symbol=%5ETWII&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.locator('[data-indicator-volume-label]')).toHaveText('成交量（參考）');
  // Keep the chart document mounted. A full navigation wouldn't expose the stale label.
  await page.getByRole('button', { name: /^切換股票（目前/ }).tap();
  const input = page.getByRole('dialog', { name: '搜尋股票' }).getByRole('combobox');
  await input.fill('2330.TW');
  await expect(page.locator('.search-results [role="option"]').first()).toBeVisible();
  await input.press('Enter');
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
  await expectInspectionDate(page, page.getByTestId('ohlc-header'), '2026/12/11');
  await expect(page.locator('[data-indicator-volume-label]')).toHaveText('成交量');
  await page.goto('./?page=chart&symbol=1618.TW&tf=5m');
  await expectInspectionDate(page, page.getByTestId('ohlc-header'), '2026/12/11 13:25');
});

test('iPhone foreign scale changes cleanly from a mounted wider chart', async ({ page }) => {
  await page.setViewportSize({ width: 580, height: 844 });
  await fixtures(page);
  await page.goto('./?page=chart&symbol=2745.TWO&tf=1D');
  const board = page.getByTestId('chart');
  const legend = page.locator('.foreign-pane-readout');
  const pane = plotRows(page).filter({ has: page.locator('canvas[data-chart-text*=" 外資"]') });
  const right = () => pane.locator('td:last-child canvas').first().evaluate(el => {
    const labels = (el as HTMLCanvasElement).dataset.chartText?.split('|') ?? [];
    // Keep the original numeric scale checks, interpreting the unit displayed on each real tick.
    return labels.filter(s => /^-?[\d,]+(?:\.\d+)?(?: (?:萬)?張)?$/.test(s)).map(s => {
      if (!/^-?\d{1,3}(?:,\d{3})*(?: 張|(?:\.\d{1,4})? 萬張)$/.test(s)) return NaN;
      return Number.parseFloat(s.replaceAll(',', '')) * (s.endsWith('萬張') ? 10_000 : 1);
    });
  });
  const holdingsScale = async () => {
    const ticks = await right();
    return ticks.length > 0 && ticks.every(n => n > 900 && n < 1_300);
  };
  const netScale = async () => {
    const ticks = await right();
    return ticks.length > 0 && ticks.every(n => Math.abs(n) < 30);
  };
  await expect(legend).toContainText('持股 1,158 張');
  await expect.poll(holdingsScale).toBe(true);
  const canvas = pane.locator('td:nth-child(2) canvas').first();
  await canvas.evaluate(el => (el as HTMLCanvasElement).dataset.resizeProbe = 'mounted');
  await page.setViewportSize({ width: 390, height: 844 });
  await settleLayout(page);
  await expect(canvas).toHaveAttribute('data-resize-probe', 'mounted');
  await expect(legend).toContainText('2026/12/11 外資 -5 張 · 持股 1,158 張');
  await expect.poll(holdingsScale).toBe(true);
  const logs = await right();
  await test.info().attach('right ticks after mounted 580 → 390', { body: JSON.stringify(logs), contentType: 'application/json' });
  const size = () => board.evaluate(host => {
    const plot = host.querySelector('.tv-lightweight-charts tr td:nth-child(2) canvas')!.getBoundingClientRect();
    const dock = document.querySelector('.chart-toolbar')!.getBoundingClientRect();
    const nav = document.querySelector('.site-tabbar')!.getBoundingClientRect();
    return { left: plot.left, right: plot.right, dock: dock.bottom, nav: nav.top };
  });
  // A holdings scale also exists in the wide layout. Wait for the mounted
  // canvas and dock to reach the narrow layout before snapshotting their bounds.
  await expect.poll(async () => {
    const { left, right, dock, nav } = await size();
    return { atPhoneEdge: left <= 2 && right <= 391, widePlot: right - left > 300, aboveNav: dock <= nav + 1 };
  }).toEqual({ atPhoneEdge: true, widePlot: true, aboveNav: true });
  const start = await size();
  const controls = page.getByRole('button', { name: /外資明細/ });
  const toggle = page.getByRole('button', { name: '總持股趨勢' });
  await controls.tap();
  await toggle.tap();
  await expect(legend).toHaveText('2026/12/11 外資 -5 張');
  await expect.poll(netScale).toBe(true);
  expect(await size()).toEqual(start);
  await toggle.tap();
  await expect(legend).toContainText('持股 1,158 張');
  await expect.poll(holdingsScale).toBe(true);
  expect(await size()).toEqual(start);
  expect(start.left).toBeLessThanOrEqual(2);
  expect(start.right - start.left).toBeGreaterThan(300);
  expect(start.dock).toBeLessThanOrEqual(start.nav + 1);
});

for (const symbol of symbols) {
  test('iPhone foreign data date and long scale labels do not collide: ' + symbol, async ({ page }, info) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await fixtures(page, {delayedFlow:true, wideHoldings:true});
    await page.goto('./?page=chart&symbol=' + symbol + '&tf=1D');
    await expectInspectionDate(page, page.getByTestId('ohlc-header'), '2026/12/11');
    await openPanel(page, 'indicators');
    await page.getByRole('checkbox', { name: foreign }).setChecked(true);
    await page.getByRole('checkbox', { name: historicalPe }).setChecked(true);
    await closePanel(page);
    await expect(plotRows(page)).toHaveCount(4);
    await expect(page.getByTestId('pe-history-pane')).toContainText('2026/12/11');
    await expect(page.locator('.foreign-pane-readout')).toContainText('資料日 2026/12/10 外資');
    await expect.poll(() => page.locator('[data-atlas-pane="foreign"] td:nth-child(2) canvas').evaluateAll(nodes =>
      nodes.map(el => (el as HTMLCanvasElement).dataset.chartText ?? '').join('|'))).toContain('資料日 2026/12/10 外資');
    await expect.poll(() => page.locator('[data-atlas-pane="foreign"] td:last-child canvas').evaluateAll(nodes =>
      nodes.map(el => (el as HTMLCanvasElement).dataset.chartText ?? '').join('|'))).toMatch(/(?:^|\|)\d\.\d{1,2} 萬張(?:\||$)/);
    await expect(page.getByRole('button', { name: /外資明細/ })).toHaveAttribute('title', symbol.endsWith('.TW') ? attribution : /櫃買中心/);
    await settleLayout(page);
    await expectClearOverlay(page, true);
    await page.screenshot({ path: info.outputPath('pwa-iphone-overlay-after-' + symbol + '.png'), scale: 'device' });
  });
}
