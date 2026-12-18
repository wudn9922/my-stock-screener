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

async function fixtures(page: Page) {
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
        flow: tail.map((date, i) => ({ date, net: (i % 9 - 5) * 1000 })),
        holdings: tail.map((date, i) => ({ date, count: (1059 + i) * 1000, pct: 15.11 })),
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
  record[rowsIndex] = [null, ...tail.map((day, i) => {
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
      foreignShares: { count: 1158000, asOf: lastDay, series: tail.map((_, i) => (1059 + i) * 1000) } } },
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

for (const symbol of symbols) {
  test('iPhone native indicator panes, dock and synchronized date: ' + symbol, async ({ page }, info) => {
    // iPhone13 project keeps native touch and Retina DPR; use the requested content height.
    await page.setViewportSize({ width: 390, height: 844 });
    expect(page.viewportSize()).toEqual({ width: 390, height: 844 });
    await fixtures(page);
    await page.goto('./?page=chart&symbol=' + symbol + '&tf=1D');
    await expect.poll(() => page.evaluate(() => [innerWidth, devicePixelRatio])).toEqual([390, 3]);
    const latest = page.getByTestId('ohlc-header');
    await expect(latest).toContainText('2026/12/11 · O ');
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
      for (const name of ['週期 1D', '指標', '繪圖工具']) await expect(toolbar.getByRole('button', { name, exact: true })).toBeInViewport({ ratio: .99 });
      if (foreignOn) {
        await expect(flow).toContainText('12/11 外資');
        await expect.poll(() => paint('foreign', 'plot')).toContain('12/11 外資');
        await expect.poll(() => paint('foreign', 'right')).toMatch(/(?:^|\|)[\d,]+(?:\||$)/);
      }
      if (peOn) {
        await expect.poll(() => paint('pe', 'plot')).toMatch(/本益比 \d\.\d · 2026-12-11/);
        await expect.poll(() => paint('pe', 'right')).toMatch(/(?:^|\|)\d+(?:\.\d)?(?:\||$)/);
      }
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
    const chosen = /^2026\/(\d{2})\/(\d{2})/.exec((await latest.textContent())!)!;
    expect(chosen).not.toBeNull();
    await expect(flow).toContainText(chosen[1] + '/' + chosen[2] + ' 外資');
    await expect(pe).toContainText('2026-' + chosen[1] + '-' + chosen[2]);
    await expect.poll(() => paint('foreign', 'plot')).toContain(chosen[1] + '/' + chosen[2] + ' 外資');
    await expect.poll(() => paint('pe', 'plot')).toContain('2026-' + chosen[1] + '-' + chosen[2]);
    await expect.poll(() => board.locator('tr:last-child td:nth-child(2) canvas').last().getAttribute('data-chart-text'))
      .toContain(chosen[0]);
    // The cursor layer cannot obscure the current-price badge.
    await expect.poll(async () => (await right.last().getAttribute('data-chart-text')) ?? '').toBe('');
    await expect.poll(async () => (await ticks()).some(p => p.label === last)).toBe(true);
    const credit = (await board.locator('#tv-attr-logo').boundingBox())!;
    expect(credit.x).toBeGreaterThanOrEqual(area.x + area.width - 1);
    await page.screenshot({ path: info.outputPath('pwa-iphone-native-crosshair-' + symbol + '.png'), scale: 'device' });
    await touch(canvas, x, y, true);
    await expect(latest).toHaveText(home!);
    await expect(flow).toHaveText(flowHome!);
    await expect(pe).toHaveText(peHome!);
    // A short tap remains an intentional selection; a tap in future whitespace clears it.
    await page.touchscreen.tap(x, y);
    await expect(flow).not.toHaveText(flowHome!);
    await page.touchscreen.tap(Math.round(area.x + area.width - 3), y);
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
  await expect(page.locator('[data-indicator-volume-label]')).toHaveText('來源量（口徑待確認）');
  // Keep the chart document mounted. A full navigation wouldn't expose the stale label.
  await page.getByRole('button', { name: /^切換股票（目前/ }).tap();
  const input = page.getByRole('dialog', { name: '搜尋股票' }).getByRole('combobox');
  await input.fill('2330.TW');
  await expect(page.locator('.search-results [role="option"]').first()).toBeVisible();
  await input.press('Enter');
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
  await expect(page.getByTestId('ohlc-header')).toContainText('2026/12/11 · O ');
  await expect(page.locator('[data-indicator-volume-label]')).toHaveText('成交量');
  await page.goto('./?page=chart&symbol=1618.TW&tf=5m');
  await expect(page.getByTestId('ohlc-header')).toContainText('2026/12/11 13:25 · O ');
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
    return labels.filter(s => /^-?\d[\d,]*$/.test(s)).map(s => Number(s.replaceAll(',', '')));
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
  await expect(legend).toContainText('12/11 外資 -5 張 · 持股 1,158 張');
  await expect.poll(holdingsScale).toBe(true);
  const logs = await right();
  await test.info().attach('right ticks after mounted 580 → 390', { body: JSON.stringify(logs), contentType: 'application/json' });
  const size = () => board.evaluate(host => {
    const plot = host.querySelector('.tv-lightweight-charts tr td:nth-child(2) canvas')!.getBoundingClientRect();
    const dock = document.querySelector('.chart-toolbar')!.getBoundingClientRect();
    const nav = document.querySelector('.site-tabbar')!.getBoundingClientRect();
    return { left: plot.left, right: plot.right, dock: dock.bottom, nav: nav.top };
  });
  const start = await size();
  const controls = page.getByRole('button', { name: /外資明細/ });
  const toggle = page.getByRole('button', { name: '總持股趨勢' });
  await controls.tap();
  await toggle.tap();
  await expect(legend).toHaveText('12/11 外資 -5 張');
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
