import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { touchSequence } from '../e2e-support/candle-touch';
import { indexCharts } from '../e2e-support/index-chart-fixture';
import { settleLayout } from './layout';
import { mockForecastCalendar, mockIndexTurnover } from './volume-forecast-fixture';
import { archives } from './archive-fixture';
import { buildReport, dailyBars, mockSite, yahooChart } from './mocks';

const frames = (page: Page) => page.evaluate(() => new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));

for (const symbol of ['^TWII', '^TWOII', '^GSPC']) {
  test(`${symbol} on a phone: a two-row legend and a narrow axis in short points; exact values stay in the text`, async ({ page, isMobile }, info) => {
    test.skip(!isMobile, 'The compact index layout is for phones.');
    await page.setViewportSize({ width: 390, height: 844 });
    await indexCharts(page);
    await page.goto('./?page=chart&symbol=' + encodeURIComponent(symbol) + '&tf=1D');
    const header = page.getByTestId('ohlc-header'), legend = page.locator('.chart-stage .chart-plot-frame > .chart-overlay');
    await expect(header).toContainText('O ');
    await expect(legend.locator('.indicator-chip')).toHaveCount(3);
    await settleLayout(page);
    await page.screenshot({ path: info.outputPath('index-phone.png') });
    await expect(page.getByTestId('chart')).toHaveAttribute('data-compact-volume-pane', '');
    const axis = page.locator('.chart-host tr').first().locator('td').last();
    await expect.poll(async () => (await axis.boundingBox())!.width).toBeLessThanOrEqual(58); // was 76, 68 for ^GSPC
    const measured = await legend.evaluate(el => ({ height: el.getBoundingClientRect().height,
      fields: [...el.querySelectorAll('.inspection-prices,.inspection-change,.indicator-chip,.legacy-volume-chip,.inspection-more')]
        .map(node => ({ label:node.textContent, width:Math.round(node.getBoundingClientRect().width),
          row:Math.round(node.getBoundingClientRect().top - el.getBoundingClientRect().top) })) }));
    expect(measured.height, JSON.stringify(measured.fields)).toBeLessThan(34); // two 14px rows
    if (symbol === '^TWII') {
      const label = legend.locator('[data-indicator-volume-label]');
      await expect(label).toHaveText('成交量（參考）');
      await expect(label).toHaveAttribute('data-short', '成交量（參考）');
      const amount = legend.locator('[data-volume-value]');
      await expect(amount).toBeVisible();
      // If a long set of values cannot fit, each additional average must still be accessible.
      for (const study of await legend.locator('[data-inspection-folded] .indicator-name').all())
        await expect(legend.locator('.inspection-more')).toHaveAttribute('aria-label', new RegExp((await study.textContent())!.trim()));
    }
    // The phone wording is only a wording: text and title keep every decimal.
    await expect(header.locator('.inspection-prices')).toHaveText(/O [\d,]+\.\d\d .*C [\d,]+\.\d\d/);
    await expect(header).toHaveAttribute('title', /O [\d,]+\.\d\d/);
    await expect(header.locator('.inspection-token').last()).toHaveAttribute('data-short', symbol === '^TWOII' ? /^C \d+\.\d$/ : /^C [\d,]+$/);
    expect(await legend.locator('.indicator-name').evaluateAll(names => names.map(name => name.getAttribute('data-short'))))
      .toEqual(expect.arrayContaining(symbol === '^GSPC' ? ['MA20', 'MA60', 'MA120'] : ['MA23', 'MA29', 'MA62']));
  });
}

// Hold the HTTP response instead of adding sleeps. The chart must handle both
// completion orders without a resize, symbol change, or a history reload.
for (const scenario of ['candles-first-404', 'official-first-404', 'candles-first-money', 'candles-first-no-volume'] as const) {
  test(`TWII compact volume pane follows the available data: ${scenario}`, async ({ page }) => {
    // The Yahoo fixture ends on 10/08; use the same Taipei session, after publication.
    await page.clock.setFixedTime(new Date('2026-10-08T15:45:00Z'));
    await page.setViewportSize({ width: 390, height: 844 });
    await indexCharts(page);
    let releaseTurnover!: () => void, releaseCandles!: () => void;
    const turnoverGate = new Promise<void>(resolve => { releaseTurnover = resolve; });
    const candlesGate = new Promise<void>(resolve => { releaseCandles = resolve; });
    const officialFirst = scenario === 'official-first-404';
    const officialMoney = scenario === 'candles-first-money';
    const noVolume = scenario === 'candles-first-no-volume';
    await page.route('**/report/index-turnover/twse.json', async route => {
      if (!officialFirst) await turnoverGate;
      if (!officialMoney) return route.fulfill({ status: 404, body: 'not found' });
      return route.fulfill({ json: {
        version: 1, symbol: '^TWII', unit: 'TWD', shareUnit: 'shares', firstCheckedSession: '2026-10-08',
        asOf: '2026-10-08', generatedAt: '2026-10-08T15:41:00Z',
        source: { provider: '臺灣證券交易所', publisher: '金融監督管理委員會證券期貨局', dataset: '每日市場成交資訊',
          datasetUrl: 'https://data.gov.tw/dataset/11672', license: '政府資料開放授權條款第1版',
          licenseUrl: 'https://data.gov.tw/license', notice: '依政府資料開放授權條款第1版釋出。' },
        rows: [{ date: '2026-10-08', turnoverTwd: 480e9, shares: 7e9, officialClose: '38667.49',
          source: 'twse', fetchedAt: '2026-10-08T15:41:00Z' }], pending: {},
      } });
    });
    await page.route('**/functions/v1/market-chart**', async route => {
      const query = new URL(route.request().url()).searchParams, interval = query.get('interval');
      if (query.has('quotes') || query.get('symbol') !== '^TWII' || !interval) return route.fallback();
      if (officialFirst && interval === '1d') await candlesGate;
      if (!noVolume) return route.fallback();
      const raw = yahooChart('^TWII', interval);
      for (const quote of raw.chart.result[0]!.indicators.quote) quote.volume = quote.volume.map(() => 0);
      return route.fulfill({ json: raw });
    });
    const chart = page.getByTestId('chart'), header = page.getByTestId('ohlc-header');
    const legend = page.locator('.chart-stage .chart-plot-frame > .chart-overlay');
    const label = legend.locator('[data-indicator-volume-label]'), amount = legend.locator('[data-volume-value]');
    try {
      await page.goto('./?page=chart&symbol=%5ETWII&tf=1D');
      if (officialFirst) {
        // Ensure the source choice has actually rendered before returning prices.
        await expect(label).toHaveText('成交量（參考）');
        releaseCandles();
      } else {
        await expect(header).toContainText('O ');
        await expect(chart).toHaveAttribute('data-has-bars', '');
        await expect(label).toHaveText('成交金額');
        await expect(amount).toHaveText('—');
        await expect(chart).not.toHaveAttribute('data-compact-volume-pane', '');
        releaseTurnover();
      }
      await expect(header).toContainText('O ');
      await expect(chart).toHaveAttribute('data-has-bars', '');
      await expect(label).toHaveText(officialMoney ? '成交金額' : '成交量（參考）');
      await expect(amount).toHaveText(noVolume ? '—' : officialMoney ? '4,800億元' : '4,070,000 單位');
      if (noVolume) {
        await settleLayout(page);
        await expect(chart).not.toHaveAttribute('data-compact-volume-pane', '');
      } else {
        await expect(chart).toHaveAttribute('data-compact-volume-pane', '');
      }
    } finally {
      releaseCandles();
      releaseTurnover();
    }
  });
}

test('a small index chart reads the held candle: the cursor stays, drags and goes away with a tap', async ({ page, isMobile, browserName }, info) => {
  await indexCharts(page);
  await page.goto('./?page=markets&market=tw');
  const chart = page.getByRole('article', { name: '台灣加權指數', exact: true }).locator('.mini-chart');
  await expect(chart).toHaveAttribute('data-status', 'ready');
  await chart.scrollIntoViewIfNeeded();
  await settleLayout(page);
  const readout = chart.getByTestId('mini-chart-readout'), date = readout.locator('span').first();
  await expect(readout).toBeEmpty();
  const canvas = chart.locator('.mini-chart-canvas tr:first-child td:nth-child(2) canvas').last();
  const plot = (await canvas.boundingBox())!;
  const at = (x: number, y: number) => ({ x: Math.round(plot.x + plot.width * x), y: Math.round(plot.y + plot.height * y) });
  const complete = /^\S+ O [\d,]+ H [\d,]+ L [\d,]+ C [\d,]+ [+-]?[\d,.]+ \([+-]?[\d.]+%\) MA23 [\d,]+ MA29 [\d,]+ MA62 [\d,]+ 成交量（參考） [\d.]+萬/;
  if (!isMobile) {
    const spot = at(.6, .5);
    await page.mouse.move(spot.x, spot.y);
    await expect(readout).toHaveText(complete);
    await page.mouse.move(1, 1);
    await expect(readout).toBeEmpty();
    return;
  }
  const { point, send, close } = await touchSequence(page, browserName === 'chromium', canvas);
  const press = point(at(.6, .5), 1);
  await send('touchStart', [press]);
  await expect(readout).toHaveText(complete);
  const held = await date.textContent();
  await send('touchEnd', [], [press]);
  await frames(page);
  await expect(date, 'lifting the finger keeps the cursor').toHaveText(held!);
  await page.screenshot({ path: info.outputPath('small-chart-held.png') });
  const box = (await readout.boundingBox())!, frame = (await chart.boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(frame.x + frame.width);
  expect(box.height, 'the readout leaves the small plot most of its height').toBeLessThan(plot.height / 2);
  let finger = point(at(.7, .7), 1);
  await send('touchStart', [finger]);
  for (const x of [.6, .5, .4]) { finger = point(at(x, .7), 1); await send('touchMove', [finger]); }
  await expect(date, 'dragging anywhere moves it').not.toHaveText(held!);
  const moved = await date.textContent();
  await send('touchEnd', [], [finger]);
  await frames(page);
  await expect(date).toHaveText(moved!);
  finger = point(at(.3, .6), 1);
  await send('touchStart', [finger]);
  await send('touchEnd', [], [finger]);
  await expect(readout, 'a tap puts it away').toBeEmpty();
  await close();
});

type PaintedTick = { label: string; left: number; right: number };
declare global { interface Window { __axisTicks43?: (canvas: HTMLCanvasElement) => PaintedTick[] } }

async function recordTimeAxis(page: Page) {
  await page.addInitScript(() => {
    const frames = new WeakMap<HTMLCanvasElement, PaintedTick[]>();
    const timeAxis = (ctx: CanvasRenderingContext2D) => ctx.canvas.matches(
      '.chart-host tr:last-child td:nth-child(2) canvas:first-child, .mini-chart-canvas tr:last-child td:nth-child(2) canvas:first-child');
    const proto = CanvasRenderingContext2D.prototype, fill = proto.fillRect, text = proto.fillText;
    proto.fillRect = function(x, y, w, h) {
      if (timeAxis(this) && x === 0 && y === 0 && w >= this.canvas.clientWidth && h >= this.canvas.clientHeight)
        frames.set(this.canvas, []);
      fill.call(this, x, y, w, h);
    };
    proto.fillText = function(label, x, y, maxWidth) {
      if (timeAxis(this) && this.textAlign === 'center' && label) {
        const half = this.measureText(label).width / 2;
        if (!frames.has(this.canvas)) frames.set(this.canvas, []);
        frames.get(this.canvas)!.push({ label, left: x - half, right: x + half });
      }
      if (maxWidth === undefined) text.call(this, label, x, y); else text.call(this, label, x, y, maxWidth);
    };
    window.__axisTicks43 = canvas => frames.get(canvas) ?? [];
  });
}

test('Taiwan index time axes name the first trading session of November and the new year', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2027-01-15T08:04:00Z'));
  await mockSite(page);
  // Shift by 14 weeks to keep weekdays. Model a closure on Mon 11/02 after
  // the weekend, plus the 01/01 holiday, without inserting fake candles. Use
  // a three-month fixture so November and the year both fit the 390px axis;
  // on the full six-month range the native library intentionally skips some months.
  await archives(page, ['^TWII', '^TWOII'], symbol => dailyBars(symbol, 64)
    .map(bar => ({ ...bar, time: bar.time + 98 * 86400 }))
    .filter(bar => !['2026-11-02', '2027-01-01'].includes(new Date(bar.time * 1000).toISOString().slice(0, 10))));
  await recordTimeAxis(page);
  await page.goto('./?page=markets&market=tw');
  for (const name of ['台灣加權指數', '台灣櫃買指數(OTC)']) {
    const chart = page.getByRole('article', { name, exact: true }).locator('.mini-chart');
    await chart.scrollIntoViewIfNeeded();
    await expect(chart).toHaveAttribute('data-status', 'ready');
    await settleLayout(page);
    const axis = chart.locator('.mini-chart-canvas tr:last-child td:nth-child(2) canvas').first();
    const labels = () => axis.evaluate(el => window.__axisTicks43?.(el as HTMLCanvasElement).map(tick => tick.label) ?? []);
    await expect.poll(labels).toEqual(expect.arrayContaining(['11月', '2027']));
    expect(await labels()).not.toContain('11/3');
  }
});

test('NVDA daily right-edge tick never prints a clipped year at phone and desktop widths', async ({ page, isMobile }) => {
  await page.setViewportSize(isMobile ? { width: 390, height: 844 } : { width: 1440, height: 900 });
  await page.clock.setFixedTime(new Date('2026-12-29T23:04:00Z'));
  await mockSite(page);
  await archives(page, ['NVDA'], symbol => {
    const rows = dailyBars(symbol).map(bar => ({ ...bar, time: bar.time + 77 * 86400 }));
    const last = rows.at(-1)!; // Thursday before Christmas in the fixed fixture.
    return [...rows, ...[4, 5].map(days => ({ ...last, time: last.time + days * 86400 }))];
  });
  await recordTimeAxis(page);
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await settleLayout(page);
  const axis = page.locator('.chart-host tr:last-child td:nth-child(2) canvas').first();
  const measured = () => axis.evaluate(el => ({
    ticks: window.__axisTicks43?.(el as HTMLCanvasElement) ?? [], width: el.clientWidth,
  }));
  await expect.poll(async () => (await measured()).ticks.length).toBeGreaterThan(0);
  await expect.poll(async () => {
    const { ticks, width } = await measured();
    return ticks.filter(tick => tick.left < width && tick.right > width + 0.1).map(tick => tick.label);
  }).toEqual([]);
});

test('index MA chips are neutral only when their displayed percent rounds to zero', async ({ page }) => {
  const report = buildReport(3);
  const tw = (report.markets as { key: string; indices: { close: number; maList: number[]; maValues: Record<number, number> }[] }[])
    .find(market => market.key === 'tw')!;
  const index = tw.indices[0]!;
  index.maList = [23, 29, 61];
  index.maValues = {
    23: index.close / (1 - 0.0004),
    29: index.close / (1 + 0.0004),
    61: index.close / (1 + 0.001),
  };
  await mockSite(page, { report });
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('article', { name: '台灣加權指數', exact: true });
  const chip = (period: number) => card.locator('.ma-chip').filter({ has: page.locator('.ma-chip-label').filter({ hasText: new RegExp('MA' + period + '$') }) }).locator('em');
  await expect(chip(23)).toHaveText('0.0%');
  await expect(chip(23)).toHaveClass('flat');
  await expect(chip(29)).toHaveText('0.0%');
  await expect(chip(29)).toHaveClass('flat');
  await expect(chip(61)).toHaveText('+0.1%');
  await expect(chip(61)).toHaveClass('up');
});

test('TPEx intraday controls require a grant and a historical chart disappears on revocation', async ({page}, info) => {
  await page.clock.install({ time:new Date('2026-10-08T00:30:00Z') });
  await indexCharts(page);
  let close = 0, granted = true, offline = false, failedChecks = 0, chartReads = 0;
  const start = Date.parse('2026-10-07T01:00:00Z')/1000;
  const timestamp = Array.from({length:54},(_,i)=>start+300*i);
  const values = timestamp.map((_,i)=>290+i/100);
  await page.route('**/functions/v1/market-chart**',route=>{
    const params=new URL(route.request().url()).searchParams;
    if (params.get('symbol')!=='^TWOII') return route.fallback();
    if (params.get('accessOnly')==='1' && offline) { failedChecks++; return route.abort('internetdisconnected'); }
    if (params.get('accessOnly')==='1') return route.fulfill(granted
      ? {json:{symbol:'^TWOII',version:1,authorized:true}} : {status:403,json:{status:'unavailable'}});
    if (params.has('volumeProfile')) return route.fulfill({status:503,json:{status:'unavailable',reason:'outside-session'}});
    if (!params.has('twRealtime')) {
      // The public daily source stops at the same day as the historical candles.
      const daily = yahooChart('^TWOII', '1d'), row = daily.chart.result[0]!, quote = row.indicators.quote[0]!;
      const days = row.timestamp.filter(time => time < Date.parse('2026-10-07T16:00:00Z') / 1000).length;
      row.timestamp.length = days;
      for (const field of ['open', 'high', 'low', 'close', 'volume'] as const) quote[field].length = days;
      row.meta.regularMarketTime = Date.parse('2026-10-07T05:30:00Z') / 1000;
      row.meta.regularMarketPrice = quote.close[days - 1]!;
      row.meta.chartPreviousClose = quote.close[days - 2]!;
      close = quote.close[days - 1]!;
      return route.fulfill({ json: daily });
    }
    chartReads++;
    return route.fulfill({json:{chart:{result:[{meta:{symbol:'^TWOII',instrumentType:'INDEX',currency:'TWD',
      exchangeTimezoneName:'Asia/Taipei',dataGranularity:'5m',atlasRealtime:'fugle-history',atlasLastTradingDate:'2026-10-07'},
      timestamp,indicators:{quote:[{open:values,high:values,low:values,close:values,volume:values.map(()=>null)}]}}]}}});
  });
  const button = (tf:string) => page.getByRole('button',{name:'週期 '+tf,exact:true});
  await page.goto('./?page=chart&symbol=%5ETWOII&tf=1D');
  await button('5m').click();
  await expect(page.getByTestId('tw-candle-coverage')).toContainText('最後交易日 2026-10-07');
  await expect(page.getByTestId('tw-candle-coverage')).not.toContainText('即時');
  await expect(page.getByTestId('stock-volume-forecast')).toHaveCount(0);
  // The candles bring no quote: the public close of the same day stays in the header.
  expect(close).toBeGreaterThan(0);
  await expect(page.getByTestId('header-quote')).toContainText(close.toFixed(2));
  await expect(page.getByTestId('chart-data-state')).toHaveText(/收盤價|最近報價/);
  await page.screenshot({ path: info.outputPath('otc-history.png') });
  // Coming back with no connection is not a refusal: the chart and its saved timeframe stay.
  offline=true;
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await expect.poll(()=>failedChecks).toBeGreaterThan(0);
  await frames(page);
  await expect(button('5m')).toHaveAttribute('aria-pressed','true');
  await expect(page.getByTestId('tw-candle-coverage')).toContainText('最後交易日 2026-10-07');
  offline=false; granted=false;
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await expect(button('5m')).toHaveCount(0);
  await expect(button('1D')).toHaveAttribute('aria-pressed','true');
  await expect(page.getByTestId('tw-candle-coverage')).toHaveCount(0);
  await expect(page.getByText(/行情代理拒絕此網站來源/)).toHaveCount(0);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  expect(chartReads).toBe(1);
});

for (const [at, buckets, text] of [['2026-10-08T02:32:00Z', 18, '估全日 4,994億 · 較昨 +15.6%'], ['2026-10-08T05:40:00Z', 54, '成交 5,400億 · 較昨 +25.0%']] as const) {
  test(`an authorized index says its market-wide money in one line: ${text.slice(0, 3)}`, async ({ page, isMobile }, info) => {
    if (isMobile) await page.setViewportSize({ width: 360, height: 780 });
    await page.clock.install({ time: new Date(at) });
    await indexCharts(page);
    await mockForecastCalendar(page);
    await mockIndexTurnover(page, '^TWII', '2026-10-08', Date.parse(at) / 1000, buckets, 10e9, 8e9);
    await page.goto('./?page=chart&symbol=%5ETWII&tf=1D');
    const chip = page.getByTestId('stock-volume-forecast');
    await expect(chip).toContainText(text);
    // It replaces the note about the daily source, rather than standing beside it.
    await expect(page.getByTestId('index-volume-missing')).toHaveCount(0);
    await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
    await settleLayout(page);
    const label = chip.locator('.stock-volume-chip-label');
    expect((await label.boundingBox())!.height).toBeLessThanOrEqual(26);
    await page.screenshot({ path: info.outputPath('turnover.png') });
    await chip.click();
    const tip = page.getByRole('tooltip');
    await expect(tip).toContainText('基準日全日成交金額');
    await expect(tip).toContainText('4,320億元');
    await expect(tip).toContainText('（台北）');
    await expect(tip).not.toContainText(/張|股|紐約|總量/);
    await page.screenshot({ path: info.outputPath('turnover-open.png') });
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: '週期 5m', exact: true }).click();
    await expect(chip).toContainText(text);
  });
}

test('after midnight an index keeps the last official full-day amount, in one line', async ({ page, isMobile }, info) => {
  if (isMobile) await page.setViewportSize({ width: 360, height: 780 });
  // Friday 00:30 in Taipei: the live source answers only for Friday's own session.
  await page.clock.install({ time: new Date('2026-10-08T16:30:00Z') });
  await indexCharts(page);
  await mockForecastCalendar(page);
  const row = (date: string, turnoverTwd: number) => ({ date, turnoverTwd, shares: 7e9, officialClose: '39075.91', source: 'twse', fetchedAt: '2026-10-08T15:41:00Z' });
  await page.route('**/report/index-turnover/twse.json', route => route.fulfill({ json: {
    version: 1, symbol: '^TWII', unit: 'TWD', shareUnit: 'shares', firstCheckedSession: '2026-10-08', generatedAt: '2026-10-08T15:41:00Z', asOf: '2026-10-08',
    source: { provider: '臺灣證券交易所', publisher: '金融監督管理委員會證券期貨局', dataset: '每日市場成交資訊', datasetUrl: 'https://data.gov.tw/dataset/11672',
      license: '政府資料開放授權條款第1版', licenseUrl: 'https://data.gov.tw/license',
      notice: '金融監督管理委員會證券期貨局／臺灣證券交易所：每日市場成交資訊（資料年份見各筆日期）。依政府資料開放授權條款第1版釋出。' },
    rows: [row('2026-10-07', 475e9), row('2026-10-08', 550e9)], pending: {},
  } }));
  await page.goto('./?page=chart&symbol=%5ETWII&tf=1D');
  const chip = page.getByTestId('stock-volume-forecast');
  await expect(chip).toContainText('10/08 成交 5,500億 · 較前日 +15.8%');
  await expect(page.getByTestId('index-volume-missing')).toHaveCount(0);
  await expect(page.getByTestId('same-time-volume-unverified')).toHaveCount(0);
  await settleLayout(page);
  expect((await chip.locator('.stock-volume-chip-label').boundingBox())!.height).toBeLessThanOrEqual(26);
  await chip.click();
  const tip = page.getByRole('tooltip');
  await expect(tip).toContainText('4,750億元（10/07）');
  await expect(tip).toContainText('政府資料開放授權條款第1版');
  await page.screenshot({ path: info.outputPath('official-turnover.png') });
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: '週期 5m', exact: true }).click();
  await expect(chip).toContainText('10/08 成交 5,500億');
});

for (const [symbol, venue, id, provider] of [['^TWII', 'twse', '11672', '臺灣證券交易所'], ['^TWOII', 'tpex', '17248', '證券櫃檯買賣中心']] as const) {
  test(`${symbol} draws the exchange's daily money under its candles, in 億`, async ({ page, isMobile }, info) => {
    if (isMobile) await page.setViewportSize({ width: 390, height: 844 });
    await page.clock.install({ time: new Date('2026-10-08T16:30:00Z') });
    await indexCharts(page);
    await mockForecastCalendar(page);
    const base = venue === 'twse' ? 480e9 : 120e9, rows: object[] = [];
    for (let day = Date.parse('2024-01-01T00:00:00Z'); day <= Date.parse('2026-10-08T00:00:00Z'); day += 86_400_000) {
      if ([0, 6].includes(new Date(day).getUTCDay())) continue;
      rows.push({ date: new Date(day).toISOString().slice(0, 10), turnoverTwd: Math.round(base * (1 + (rows.length * 7 % 11 - 5) / 20)), shares: 7e9,
        officialClose: '39075.91', source: venue, fetchedAt: '2026-10-08T15:41:00Z' });
    }
    await page.route(`**/report/index-turnover/${venue}.json`, route => route.fulfill({ json: {
      version: 1, symbol, unit: 'TWD', shareUnit: 'shares', firstCheckedSession: '2026-10-08', generatedAt: '2026-10-08T15:41:00Z', asOf: '2026-10-08',
      source: { provider, publisher: '金融監督管理委員會證券期貨局', dataset: '每日市場成交資訊', datasetUrl: 'https://data.gov.tw/dataset/' + id,
        license: '政府資料開放授權條款第1版', licenseUrl: 'https://data.gov.tw/license', notice: '依政府資料開放授權條款第1版釋出。' },
      rows, pending: {},
    } }));
    await page.goto('./?page=chart&symbol=' + encodeURIComponent(symbol) + '&tf=1D');
    const legend = page.locator('.chart-stage .chart-plot-frame > .chart-overlay');
    const value = legend.locator('[data-volume-value]'), average = legend.locator('[data-volume-average]');
    for (const tf of ['1D', '1W', '1M']) {
      if (tf !== '1D') await page.getByRole('button', { name: '週期 ' + tf, exact: true }).click();
      await expect(legend.locator('[data-indicator-volume-label]')).toHaveText('成交金額');
      await expect(value).toHaveText(/^[\d,.]+[億兆]元$/);
      await expect(value).toHaveAttribute('title', /政府資料開放授權條款/);
      if (tf !== '1M') await expect(average).toHaveText(/^[\d,.]+[億兆]元$/);
      await settleLayout(page);
      if (isMobile && tf === '1D') expect((await legend.boundingBox())!.height, 'two phone rows').toBeLessThan(36);
      await page.screenshot({ path: info.outputPath(`money-${venue}-${tf}.png`) });
    }
    if (venue === 'tpex') return; // its short intervals need a permission this reader lacks
    // Five-minute bars keep their own source.
    await page.getByRole('button', { name: '週期 5m', exact: true }).click();
    await expect(legend.locator('[data-indicator-volume-label]')).not.toHaveText('成交金額');
  });
}
