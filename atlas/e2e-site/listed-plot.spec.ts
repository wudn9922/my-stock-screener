import { expectInspectionDate } from '../e2e-support/inspection-format';
import { test, expect } from '../e2e-support/test';
import { palette } from '../src/app/palette';
import { searchSymbol } from '../e2e/site-helpers';
import { accountDatabase, mockDeviceAccount } from './account-fixture';
import { dailyBars, mockSite, yahooChart } from './mocks';
import { expectForeignChartAboveDock, settleLayout } from './layout';

test('2308: an outlying SMA, a late foreign report and a large restored forecast gap keep candles readable', async ({ page }, info) => {
  const symbol = '2308.TW';
  const width = page.viewportSize()!.width;
  if (width === 390) await page.setViewportSize({ width, height: 844 });
  await mockDeviceAccount(page);
  await mockSite(page);
  // A reproducible phone viewport previously saved with 15 real bars and 20 future slots.
  await page.goto('./icon.svg');
  await page.evaluate(({ name, symbol }) => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open(name, 4);
    request.onupgradeneeded = () => {
      request.result.createObjectStore('symbols', { keyPath: 'symbol' });
      request.result.createObjectStore('app');
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction('symbols', 'readwrite');
      tx.objectStore('symbols').put({
        symbol, drawings: [],
        indicators: [20, 32, 89].map((period, i) => ({
          symbol, id: 'test-' + period, type: 'SMA', period, source: 'close', visible: true,
          locked: false, lineWidth: 2, color: ['#f0b35b', '#8e99f3', '#49cbbb'][i], scope: { timeframe: '1D' },
        })),
        preferences: { timeframe: '1D', views: { '1D': { from: 585, to: 619, barCount: 600 } }, magnet: false },
      });
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onabort = () => reject(tx.error);
    };
  }), { name: accountDatabase(), symbol });

  const fixture = yahooChart(symbol, '1d');
  const result = fixture.chart.result[0]!;
  const bars = result.indicators.quote[0]!;
  result.timestamp = result.timestamp.map(time => time + 70 * 86400);
  result.meta.regularMarketTime += 70 * 86400;
  for (let i = 0; i < bars.close.length; i++) {
    const center = i < bars.close.length - 40 ? 2081 : 835 + Math.round(Math.sin(i * 0.4) * 22);
    bars.open[i] = center + (i % 2 ? -6 : 6);
    bars.close[i] = center;
    bars.high[i] = center + 10;
    bars.low[i] = center - 9;
  }
  result.meta.regularMarketPrice = bars.close.at(-1)!;
  result.meta.chartPreviousClose = bars.close.at(-2)!;
  const dates = result.timestamp.slice(-42, -2).map(t => new Date(t * 1000).toISOString().slice(0, 10));
  await page.route('**/market-chart?**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('listedFlow') === symbol) return route.fulfill({ json: {
      symbol, status: 'ok',
      flow: dates.map((date, i) => ({ date, net: (i === 39 ? 1329 : Math.round(Math.sin(i * 0.9) * 10000)) * 1000 })),
      holdings: dates.map((date, i) => ({ date, count: (1_508_000 + i * 100) * 1000, pct: 58.09 })),
    } });
    if (params.get('quotes') === symbol) return route.fulfill({ json: { listedFlow: true, errors: {}, results: { [symbol]: fixture } } });
    if (params.get('symbol') === symbol && params.get('interval') === '1d') return route.fulfill({ json: fixture });
    return route.fallback();
  });
  await page.goto('./?page=chart&symbol=2308.TW&tf=1D');
  const region = page.getByRole('region', { name: '外資買賣超' });
  await expect(region.locator('.foreign-pane-readout')).toContainText('外資 +1,329 張');
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 20', 'SMA 32', 'SMA 89']);
  await page.getByRole('button', { name: '以圖表為準', exact: true }).click();
  await page.mouse.move(0, 0); // clear a hover left behind when the MA prompt collapses
  await settleLayout(page);
  const panes = page.getByTestId('chart').locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)');

  const screenshot = await page.screenshot({ scale: 'css', path: info.outputPath('layout-' + width + '.png') });
  await info.attach('2308 ' + width + 'px', { body: screenshot, contentType: 'image/png' });
  await expect(panes).toHaveCount(3);
  if (width <= 480) {
    await expect(region.locator('.foreign-pane-readout')).toHaveAttribute('data-native-pane', 'true');
    await expect(region.locator('.foreign-pane-readout')).toContainText('資料日 2026/12/15 外資 +1,329 張');
    await expectInspectionDate(page, page.getByTestId('ohlc-header'), '2026/12/17');
    await expect(region.locator('.listed-report-date')).toHaveCount(0);
  } else {
    await expect(region.locator('.listed-report-date')).toHaveText('外資資料日 12/15，最新日 K 12/17');
  }
  const [price, flow, volume] = await panes.evaluateAll(rows => rows.map(row => {
    const { top, bottom, height, left } = row.getBoundingClientRect();
    return { top, bottom, height, left };
  }));
  if (!price || !flow || !volume) throw new Error('Expected three painted chart panes');
  expect(price.height).toBeGreaterThan(1.5 * (flow.height + volume.height));
  expect(price.bottom).toBeLessThanOrEqual(flow.top + 1);
  expect(flow.bottom).toBeLessThanOrEqual(volume.top + 1);
  expect(Math.min(flow.height, volume.height)).toBeGreaterThan(20);
  const canvas = panes.first().locator('td:nth-child(2) canvas').first();
  if (width <= 600) {
    await expectForeignChartAboveDock(page);
    expect((await canvas.boundingBox())!.x).toBeLessThanOrEqual(price.left + 2);
  }
  // Measure the rendered candle bodies, not just the width of the canvas.
  // A far-off SMA used to flatten them along the bottom, an excessive forecast
  // margin left the right half empty. Detect both with the configured up/down palette.
  const coverage = await canvas.evaluate((element, colors) => {
    const plot = element as HTMLCanvasElement;
    const { width, height } = plot;
    const { data } = plot.getContext('2d')!.getImageData(0, 0, width, height);
    const rgb = colors.map(c => parseInt(c.slice(1), 16));
    let right = 0, top = height, bottom = 0;
    for (let offset = 0; offset < data.length; offset += 4) {
      if (!rgb.includes((data[offset]! << 16) | (data[offset + 1]! << 8) | data[offset + 2]!)) continue;
      right = Math.max(right, (offset / 4) % width);
      const y = Math.floor(offset / (4 * width));
      top = Math.min(top, y);
      bottom = Math.max(bottom, y);
    }
    return { horizontal: right / width, vertical: (bottom - top) / height };
  }, [palette.red, palette.green]);
  expect(coverage.horizontal).toBeGreaterThan(0.75);
  expect(coverage.vertical).toBeGreaterThan(0.6);
  await page.getByRole('button', { name: '週期 1W', exact: true }).click({ trial: true });
  await searchSymbol(page, 'NVDA');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(region).toHaveCount(0);
  await expect(panes).toHaveCount(1);
});

test('a stock that foreign investors kept buying shows its holding line apart from readable net bars', async ({ page }, info) => {
  const symbol = '2308.TW', width = page.viewportSize()!.width;
  if (width === 390) await page.setViewportSize({ width, height: 844 });
  await mockDeviceAccount(page);
  await mockSite(page);
  // Invented figures: ordinary days of a few hundred lots, then a handful of block trades ten times as large.
  let held = 72_000;
  const days = dailyBars(symbol).slice(-240).map((bar, i) => {
    const block = i > 188 && i % 9 === 0 ? 9_000 + (i % 5) * 3_500 : 0;
    const net = block || Math.round(Math.sin(i * 1.7) * 900 + Math.cos(i * 0.31) * 500 + 420);
    held += net;
    return { date: new Date(bar.time * 1000).toISOString().slice(0, 10), net: net * 1000, count: held * 1000 };
  });
  await page.route('**/market-chart?listedFlow=' + symbol, route => route.fulfill({ json: { symbol, status: 'ok',
    flow: days.map(({ date, net }) => ({ date, net })), holdings: days.map(({ date, count }) => ({ date, count, pct: 38.5 })) } }));
  await page.goto('./?page=chart&symbol=' + symbol + '&tf=1D');
  await expect(page.getByRole('region', { name: '外資買賣超' }).locator('.foreign-pane-readout')).toContainText('持股');
  await page.mouse.move(0, 0);
  await settleLayout(page);
  const picture = await page.screenshot({ scale: 'css', path: info.outputPath('foreign-pane-' + width + '.png') });
  await info.attach('外資副圖 ' + width + 'px', { body: picture, contentType: 'image/png' });
  // Only a phone's pane carries the marker; on wider screens it is the one right below the price.
  const pane = width <= 480 ? page.locator('[data-atlas-pane="foreign"]')
    : page.getByTestId('chart').locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)').nth(1);
  const plot = await pane.evaluate((row, { line, bars, legend }) => {
    const layers = [...row.querySelectorAll<HTMLCanvasElement>('td:nth-child(2) canvas')], base = layers[0]!;
    const all = Object.assign(document.createElement('canvas'), { width: base.width, height: base.height });
    const ctx = all.getContext('2d')!, ratio = base.height / base.getBoundingClientRect().height;
    for (const layer of layers) ctx.drawImage(layer, 0, 0);
    const { data } = ctx.getImageData(0, 0, all.width, all.height), lengths: number[] = [];
    let lineBottom = 0, barTop = Infinity;
    for (let x = 0; x < all.width; x++) {
      let length = 0;
      for (let y = Math.ceil(legend * ratio); y < all.height; y++) {
        const at = (y * all.width + x) * 4, color = '#' + [data[at]!, data[at + 1]!, data[at + 2]!].map(v => v.toString(16).padStart(2, '0')).join('');
        if (color === line) lineBottom = Math.max(lineBottom, y / ratio);
        if (bars.includes(color)) { length++; barTop = Math.min(barTop, y / ratio); }
      }
      if (length) lengths.push(length / ratio);
    }
    return { lineBottom, barTop, usualBar: lengths.sort((a, b) => a - b)[Math.floor(lengths.length / 2)] ?? 0 };
  }, { line: palette.accent.toLowerCase(), bars: [palette.red, palette.green].map(color => color.toLowerCase()), legend: width <= 480 ? 41 : 0 });
  expect(plot.lineBottom).toBeGreaterThan(0);
  expect(plot.barTop).toBeGreaterThan(plot.lineBottom);
  // On one scale with the block trades, half of the days were less than two pixels tall.
  expect(plot.usualBar).toBeGreaterThan(3.5);
});
