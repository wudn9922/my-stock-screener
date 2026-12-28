import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { closePanel, openPanel } from '../e2e/site-helpers';
import { mockDeviceAccount } from './account-fixture';
import { expectForeignChartAboveDock, settleLayout } from './layout';
import { mockSite, yahooChart } from './mocks';
import { researchFixtureBody } from './research-fixtures';

// Taipei, Thursday 2026-12-24 after the close: that day's report is not out yet and Friday is a holiday.
const now = '2026-12-24T14:00:00+08:00';
const lastDay = '2026-12-24', lastReport = '2026-12-23';
const holidays = ['2025-12-25', '2026-01-01', '2026-02-12', '2026-02-13', '2026-02-16', '2026-02-17', '2026-02-18', '2026-02-19', '2026-02-20',
  '2026-02-27', '2026-04-03', '2026-04-06', '2026-05-01', '2026-06-19', '2026-07-10', '2026-09-25', '2026-09-28', '2026-10-09', '2026-10-23', '2026-10-26'];
const sessions: string[] = [];
for (let ms = Date.parse(lastDay); sessions.length < 1200; ms -= 86_400_000) {
  const date = new Date(ms), day = date.toISOString().slice(0, 10);
  if (date.getUTCDay() % 6 && !holidays.includes(day)) sessions.unshift(day);
}
const daily = sessions.map((day, i) => {
  const close = 180 + i * 0.12 + 22 * Math.sin(i / 45) + 5 * Math.sin(i / 7), open = close - 2 * Math.sin(i / 3);
  return { time: Date.parse(day + 'T01:00:00Z') / 1000, open, close, high: Math.max(open, close) + 2, low: Math.min(open, close) - 2,
    volume: 9_000_000 + 4_000_000 * Math.sin(i / 5) };
});
const missingDay = '2026-12-09';
const shares = (day: string) => {
  const i = sessions.indexOf(day);
  return Math.round(3_000 * Math.sin(i / 11) + 1_800 * Math.sin(i / 2.3)) * 1_000;
};
const held = (day: string) => 80_000_000 + sessions.indexOf(day) * 21_000;

/** Candles start on the period's Monday or 1st, whether or not it was a session. */
function grouped(start: (date: Date) => number) {
  const periods = new Map<number, (typeof daily)[number]>();
  for (const bar of daily) {
    const time = start(new Date(bar.time * 1000)), current = periods.get(time);
    periods.set(time, current ? { ...current, close: bar.close, high: Math.max(current.high, bar.high), low: Math.min(current.low, bar.low),
      volume: current.volume + bar.volume } : { ...bar, time });
  }
  return [...periods.values()];
}
const weekly = grouped(d => Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - (d.getUTCDay() + 6) % 7, 1) / 1000);
const monthly = grouped(d => Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1, 1) / 1000);

function chart(symbol: string, interval: string) {
  const raw = yahooChart(symbol, interval), row = raw.chart.result[0]!;
  const bars = interval === '1wk' ? weekly : interval === '1mo' ? monthly : daily;
  const round = (value: number) => Number(value.toFixed(2));
  row.timestamp = bars.map(bar => bar.time);
  row.indicators.quote = [{ open: bars.map(b => round(b.open)), high: bars.map(b => round(b.high)), low: bars.map(b => round(b.low)),
    close: bars.map(b => round(b.close)), volume: bars.map(b => Math.round(b.volume)) }];
  Object.assign(row.meta, { regularMarketTime: Date.parse(lastDay + 'T05:30:00Z') / 1000,
    regularMarketPrice: round(daily.at(-1)!.close), chartPreviousClose: round(daily.at(-2)!.close) });
  return raw;
}

async function fixtures(page: Page, symbol: string, reported: string[]) {
  const listedRequests: string[] = [];
  await page.clock.setFixedTime(new Date(now));
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.route('**/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams;
    if (query.has('quotes')) return route.fulfill({ json: { listedFlow: true, errors: {},
      results: Object.fromEntries(query.get('quotes')!.split(',').map(s => [s, chart(s, '1d')])) } });
    if (query.has('listedFlow')) {
      listedRequests.push(query.get('listedFlow')!);
      return route.fulfill({ json: { symbol, status: 'ok', flow: reported.map(date => ({ date, net: shares(date) })),
        holdings: reported.map(date => ({ date, count: symbol === '2382.TW' ? 844_915_000 - (held(lastReport) - held(date)) : held(date),
          pct: symbol === '2382.TW' ? 20.56 : 31.25 })) } });
    }
    return query.get('symbol') === symbol ? route.fulfill({ json: chart(symbol, query.get('interval') ?? '1d') }) : route.fallback();
  });
  await page.route('**/report/market-closures.json', route => route.fulfill({ json: { version: 1, threshold: .95, markets: { tw: {
    closedSessions: holidays.map(date => ({ date, reasons: ['exchange-calendar-closed'], observedSymbols: 0, flatZeroSymbols: 0,
      eligibleSymbols: 0, unknownVolumeSymbols: 0, calendar: 'XTAI', calendarSession: false, flatZeroShare: null, coverageReference: 0 })),
  } } } }));
  await page.route('**/report/market-calendar.json', route => {
    const day = (open: string, close: string) => ({ [lastDay]: { open: Date.parse(open) / 1000, close: Date.parse(close) / 1000, earlyClose: false } });
    return route.fulfill({ json: { version: 1, generatedAt: '2026-12-24T00:00:00Z', validFrom: '2026-12-24', validTo: '2026-12-25', markets: {
      TW: { timezone: 'Asia/Taipei', sessions: day('2026-12-24T09:00+08:00', '2026-12-24T13:30+08:00') },
      US: { timezone: 'America/New_York', sessions: day('2026-12-24T09:30-05:00', '2026-12-24T13:00-05:00') } } } });
  });
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const spec = index.storage.markets.TWO;
  const record = JSON.parse(researchFixtureBody('institutions/TWO.json').toString())[0];
  const field = (row: unknown[], name: string) => spec.shapes[String(row[0])].indexOf(name) + 1;
  const example = record[field(record, 'rows')][1];
  record[field(record, 'symbol')] = symbol;
  record[field(record, 'rows')] = [null, ...reported.map(date => {
    const row = structuredClone(example), flow = row[field(row, 'foreignExDealer')], net = shares(date);
    row[field(row, 'date')] = date;
    flow[field(flow, 'buy')] = 20_000_000 + net;
    flow[field(flow, 'sell')] = 20_000_000;
    flow[field(flow, 'net')] = net;
    return row;
  })];
  const body = JSON.stringify(record);
  spec.records[symbol] = [2, Buffer.byteLength(body), 0];
  await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({ status: 206, contentType: 'application/json', body }));
  await page.route('**/report/tw-chips.json', route => route.fulfill({ json: {
    version: 1, axes: { foreignShares: reported }, sources: { tpex: { status: 'ok' }, tpexShares: { status: 'ok' } },
    stocks: { [symbol]: { foreign: { pct: 31.25, asOf: lastReport },
      foreignShares: { count: held(lastReport), asOf: lastReport, series: reported.map(held) } } },
  } }));
  // Quarterly EPS 3; the 2025 Q3 loss makes the trailing year negative until 2026 Q3 is published on 11-14.
  const ends = [2021, 2022, 2023, 2024, 2025, 2026].flatMap(y => ['03-31', '06-30', '09-30', '12-31'].map((d, i) => ({ end: `${y}-${d}`, fy: y, fq: i + 1 })))
    .filter(q => q.end <= '2026-09-30');
  await page.route(`**/report/financials/${symbol}.json`, route => route.fulfill({ json: {
    version: 1, symbol, market: 'TW', currency: 'TWD', split: { adjusted: false, events: [] },
    annual: { end: [], fy: [], fq: [], values: {} },
    quarterly: { end: ends.map(q => q.end), fy: ends.map(q => q.fy), fq: ends.map(q => q.fq),
      values: { epsDiluted: ends.map(q => q.end === '2025-09-30' ? -30 : 3) } },
  } }));
  return listedRequests;
}

const lots = (net: number) => new Intl.NumberFormat('zh-TW', { signDisplay: 'exceptZero' }).format(net / 1000) + ' 張';
const plain = (count: number) => new Intl.NumberFormat('en-US').format(count / 1000) + ' 張';

for (const symbol of ['2330.TW', '1240.TWO']) {
  test(`${symbol}: weekly and monthly charts add up foreign flow and show the P/E, and daily is unchanged`, async ({ page }, info) => {
    // TWSE history starts a year back, TPEx in July; one published day is missing in December.
    const first = symbol === '2330.TW' ? '2025-12-24' : '2026-07-21';
    const reported = sessions.filter(day => day >= first && day <= lastReport && day !== missingDay);
    const sum = (from: string, to: string) => reported.filter(day => day >= from && day <= to).reduce((total, day) => total + shares(day), 0);
    const requests = await fixtures(page, symbol, reported);
    await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    const region = page.getByRole('region', { name: '外資買賣超' });
    const readout = region.locator('.foreign-pane-readout');
    const pe = page.getByTestId('pe-history-pane');
    const panes = page.getByTestId('chart').locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)');
    const phone = page.viewportSize()!.width <= 480;
    const pick = async (tf: string) => {
      const button = page.getByRole('button', { name: '週期 ' + tf, exact: true });
      await button.click();
      await expect(button).toHaveAttribute('aria-pressed', 'true');
      await expect(page.locator('.chart-loading')).toBeHidden();
    };
    const openDetails = async () => {
      const button = region.locator('.foreign-flow-disclosure');
      if (await button.isVisible() && await button.getAttribute('aria-expanded') === 'false') await button.click();
    };
    const closeDetails = async () => {
      const button = region.locator('.foreign-flow-disclosure');
      if (await button.isVisible() && await button.getAttribute('aria-expanded') === 'true') await button.click();
    };
    await openPanel(page, 'indicators');
    await page.getByRole('checkbox', { name: '歷史本益比（副圖）' }).check();
    await closePanel(page);
    await expect(pe).toContainText(/日收盤.*2026\/12\/24 · \d+\.\d 倍/);
    await expect(panes).toHaveCount(4); // price, foreign, P/E, volume
    const dailyText = `資料日 2026/12/23 外資 ${lots(shares(lastReport))} · 持股 ${plain(held(lastReport))}（31.25%）`;
    await expect(readout).toHaveText(dailyText);

    for (const { tf, label, unit, latest, back } of [
      { tf: '1W', label: '2026/12/21', unit: '週', latest: sum('2026-12-21', lastDay), back: [
        ['2026/12/14', sum('2026-12-14', '2026-12-18'), '', '2026-12-18'],
        ['2026/12/07', sum('2026-12-07', '2026-12-11'), '（1 日無紀錄）', '2026-12-11'],
      ] },
      { tf: '1M', label: '2026/12', unit: '月', latest: sum('2026-12-01', lastDay), back: [
        ['2026/11', sum('2026-11-01', '2026-11-30'), '', '2026-11-30'],
        ['2026/10', sum('2026-10-01', '2026-10-31'), '', '2026-10-30'],
      ] },
    ] as const) {
      await pick(tf);
      const note = tf === '1M' ? '（1 日無紀錄、至 12/23）' : '（至 12/23）';
      await expect(readout).toHaveText(`${label} 外資（${unit}）${lots(latest)}${note} · 持股 ${plain(held(lastReport))}（31.25%）`);
      await expect(pe).toContainText(new RegExp(`${unit}收盤.*${label} 當${unit} · \\d+\\.\\d 倍`));
      // Volume stays inside the price pane on these timeframes; nothing is mounted twice.
      await expect(panes).toHaveCount(3);
      if (phone) await expect(page.getByTestId('chart').locator('[data-atlas-pane="foreign"]')).toHaveCount(1);
      await settleLayout(page);
      const [price, foreign, valuation, whole] = await Promise.all([panes.nth(0).boundingBox(), panes.nth(1).boundingBox(),
        panes.nth(2).boundingBox(), page.getByTestId('chart').boundingBox()]);
      expect(price!.height).toBeGreaterThan(whole!.height * .5);
      expect(Math.min(foreign!.height, valuation!.height)).toBeGreaterThan(55);
      if (phone) await expectForeignChartAboveDock(page);
      const path = info.outputPath(`${symbol}-${tf}.png`);
      await page.screenshot({ path });
      await info.attach(`${symbol} ${tf}`, { path, contentType: 'image/png' });

      await openDetails();
      const total = region.getByLabel(/總持股（張）/);
      for (const [start, net, gap, asOf] of back) {
        await total.press('ArrowLeft');
        await expect(readout).toHaveText(`${start} 外資（${unit}）${lots(net)}${gap} · 持股 ${plain(held(asOf))}`);
        // October still closes on a trailing loss (Q3 is published on 11-14): no P/E, not the previous one.
        await expect(pe).toContainText(start === '2026/10' ? '該 K 棒沒有本益比' : `${start} 當${unit}`);
      }
      // The first period is only partly covered by the source and says from when.
      for (let i = 0; i < 60; i++) await total.press('ArrowLeft');
      await expect(readout).toContainText(`（僅 ${first.slice(5).replace('-', '/')} 起`);
      await expect(region).toContainText(`資料自 ${first}`);
      await closeDetails();
    }
    await openPanel(page, 'indicators');
    await expect(page.getByRole('checkbox', { name: '外資買賣超（月線副圖）' })).toBeChecked();
    await expect(page.getByRole('checkbox', { name: '歷史本益比（副圖）' })).toBeEnabled();
    await closePanel(page);

    await pick('5m');
    await expect(region).toHaveCount(0);
    await expect(pe).toHaveCount(0);
    await expect(panes).toHaveCount(1);
    await pick('1D');
    await expect(readout).toHaveText(dailyText);
    await expect(pe).toContainText(/日收盤.*2026\/12\/24/);
    await expect(panes).toHaveCount(4);
    // Daily, weekly and monthly share one private request; only leaving for 5m closes the panel.
    expect(requests).toEqual(symbol === '2330.TW' ? [symbol, symbol] : []);
  });
}


test('2382.TW: the foreign holding legend stays readable above the series', async ({ page }) => {
  const symbol = '2382.TW';
  await fixtures(page, symbol, sessions.filter(d => d >= '2025-12-24' && d <= lastReport));
  await page.goto('./?page=chart&symbol=2382.TW&tf=1D');
  const readout = page.getByRole('region', { name: '外資買賣超' }).locator('.foreign-pane-readout');
  await expect(readout).toContainText('持股 844,915 張（20.56%）');
  await settleLayout(page);
  if (page.viewportSize()!.width <= 480) {
    // Inspect the real composite canvas: neither a DOM-only label nor a translucent
    // overlay that lets the native line and histogram show through is sufficient.
    await expect.poll(() => page.locator('[data-atlas-pane="foreign"]').evaluate(pane => {
      const layers = [...pane.querySelectorAll<HTMLCanvasElement>('td:nth-child(2) canvas')];
      if (!layers.length) return null;
      const base = layers[0]!, dpr = base.width / base.getBoundingClientRect().width;
      const combined = document.createElement('canvas');
      combined.width = base.width; combined.height = base.height;
      const ctx = combined.getContext('2d')!;
      for (const c of layers) ctx.drawImage(c, 0, 0);
      const pixel = (x: number, y: number) => [...ctx.getImageData(Math.round(x * dpr), Math.round(y * dpr), 1, 1).data].join(',');
      // Sample the rest of the plot outside both captions: no series pixels through
      // either row, while the holding line AND the net bars still exist underneath.
      const series = (from: number, to: number) => {
        const y = Math.round(from * dpr);
        const bytes = ctx.getImageData(Math.round(200 * dpr), y, Math.round(70 * dpr), Math.round(to * dpr) - y).data;
        let line = false, bar = false;
        for (let i = 0; i < bytes.length; i += 4) {
          const rgb = (bytes[i]! << 16) | (bytes[i + 1]! << 8) | bytes[i + 2]!;
          if (rgb === 0x81bfff) line = true;
          if (rgb === 0xff959e || rgb === 0x5be5bf) bar = true;
        }
        return { line, bar };
      };
      // The swatch is two rows tall. A pane of fractional height scales the canvas slightly, which
      // blends one outer edge into the caption; the other row still has the exact line colour.
      const line = '129,191,255,255', swatch = [pixel(12, 28), pixel(12, 29)];
      return { caption: [pixel(5, 4), pixel(5, 21), swatch.find(color => color === line) ?? swatch.join(' / ')],
        above: series(3, 37), below: series(41, base.height / dpr) };
    })).toEqual({ caption: ['11,17,32,255', '11,17,32,255', '129,191,255,255'],
      above: { line: false, bar: false }, below: { line: true, bar: true } });
  } else await expect(readout).toBeVisible();
});
