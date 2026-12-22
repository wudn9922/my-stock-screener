import { touchSequence } from '../e2e-support/candle-touch';
import { expect, type Page } from '@playwright/test';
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
  const n = row.timestamp.length, scale = symbol === '^TWII' ? 1000 : symbol === '2330.TW' ? 70 : 1;
  let seed = 7;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const base = row.timestamp.map((_, i) => 30.5 + Math.max(0, (n - 22 - i) * .16) + Math.sin(i / 4) * .9);
  const cut = (v: number) => scale === 70 ? Math.round(v * scale / 5) * 5 : Math.round(v * scale * 100) / 100;
  const raw_ = base.map(v => v + (rand() - .5) * .7);
  const close = raw_.map(cut), start = raw_.map((v, i) => i ? raw_[i - 1]! + (rand() - .5) * .3 : v);
  Object.assign(row.meta, { regularMarketTime: time(lastDay, '05:30'), regularMarketPrice: close.at(-1), chartPreviousClose: close.at(-2) });
  row.indicators.quote = [{ close, open: start.map(cut),
    high: raw_.map((v, i) => cut(Math.max(v, start[i]!) + rand() * .4)), low: raw_.map((v, i) => cut(Math.min(v, start[i]!) - rand() * .4)),
    volume: raw_.map(() => Math.round((scale > 1 ? 24_000 : 150) + rand() * (scale > 1 ? 20_000 : 400)) * 1000) }];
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


const frames = (page: Page) => page.evaluate(() => new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));

async function open(page: Page, symbol: string, averages: number[]) {
  await page.addInitScript(() => Object.defineProperty(document, 'fullscreenEnabled', { get: () => false }));
  await page.setViewportSize({ width: 375, height: 812 });
  await fixtures(page);
  await page.goto('./?page=chart&symbol=' + encodeURIComponent(symbol) + '&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  if (averages.length) {
    await openPanel(page, 'indicators');
    const panel = page.locator('.indicator-panel:visible');
    for (const period of averages) {
      await panel.getByRole('spinbutton', { name: 'SMA 週期' }).fill(String(period));
      await panel.getByRole('button', { name: '新增 SMA', exact: true }).click();
    }
    const flow = page.getByRole('checkbox', { name: foreign });
    if (await flow.count()) await flow.setChecked(true);
    await closePanel(page);
  }
  await settleLayout(page);
  await page.waitForTimeout(800);
}

test('pictures: 1618 daily', async ({ page }, info) => {
  const shot = (name: string) => page.screenshot({ path: info.outputPath('r2-' + name + '.png') });
  await open(page, '1618.TW', [32, 70]);
  await shot('1-idle');
  // The height of the latest price's own axis label.
  const row = page.locator('.chart-host tr').first();
  const plot = (await row.locator('td').nth(1).boundingBox())!;
  const last = (quote('1618.TW', '1d').chart.result[0]!.meta.regularMarketPrice as number).toFixed(2);
  const y = await row.locator('td').nth(2).evaluate((cell, text) => {
    for (const canvas of cell.querySelectorAll('canvas')) {
      const glyph = (JSON.parse(canvas.dataset.chartGlyphs ?? '[]') as { text: string; top: number; bottom: number }[]).find(g => g.text === text);
      const box = canvas.getBoundingClientRect();
      if (glyph) return box.y + (glyph.top + glyph.bottom) / 2 * box.height / canvas.height;
    }
    return null;
  }, last);
  console.log('latest', last, 'at', y, 'plot', JSON.stringify(plot), 'axis', JSON.stringify(await row.locator('td').nth(2).boundingBox()),
    'legend', JSON.stringify(await page.locator('.chart-plot-frame > .chart-overlay').boundingBox()));
  const at = { x: plot.x + plot.width * .6, y: (y ?? plot.y + plot.height * .7) + 6 };
  const gesture = await touchSequence(page, false);
  await gesture.send('touchStart', [gesture.point(at, 1)]);
  await expect(page.locator('.chart-host').first()).toHaveAttribute('data-inspecting', '');
  await page.waitForTimeout(300);
  await shot('2-hold-at-latest-price');
  await gesture.send('touchEnd', [], [gesture.point(at, 1)]);
  await frames(page); await page.waitForTimeout(300);
  await shot('3-finger-lifted');
  const grip = { x: plot.x + plot.width * .4, y: plot.y + plot.height * .8 };
  await gesture.send('touchStart', [gesture.point(grip, 1)]);
  await gesture.send('touchEnd', [], [gesture.point(grip, 1)]);
  await frames(page); await page.waitForTimeout(300);
  await shot('4-tapped-away');
  await gesture.close();
  // Full screen: the toolbar where it is there, the ⋯ menu otherwise.
  const enter = page.locator('.chart-toolbar').getByRole('button', { name: '全螢幕圖表', exact: true });
  if (await enter.isVisible()) await enter.tap();
  else { await page.getByTestId('stock-more-toggle').tap(); await page.waitForTimeout(300); await shot('5-menu'); await page.getByRole('button', { name: '全螢幕圖表', exact: true }).tap(); }
  await settleLayout(page); await page.waitForTimeout(500);
  await shot('6-full-screen');
});

for (const [symbol, averages, name] of [['2330.TW', [20, 60], '2330'], ['^TWII', [20, 60], 'twii'], ['AAPL', [20, 60], 'aapl']] as const) {
  test('pictures: ' + name, async ({ page }, info) => {
    await open(page, symbol, [...averages]);
    await page.screenshot({ path: info.outputPath('r2-7-idle-' + name + '.png') });
    await page.getByRole('button', { name: '週期 1M', exact: true }).tap();
    await page.waitForTimeout(1500);
    await page.screenshot({ path: info.outputPath('r2-8-monthly-' + name + '.png') });
  });
}
