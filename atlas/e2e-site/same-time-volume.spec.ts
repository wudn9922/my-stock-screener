import { expectInspectionVolume } from '../e2e-support/inspection-format';
import { inspectCandle } from '../e2e-support/inspect-candle';
import { test } from '../e2e-support/test';
import { readFileSync } from 'node:fs';
import { expect, type Page } from '@playwright/test';
import { accessEnvelope, DEVICE_USER_ID, mockDeviceAccount, mockMarketLogin, SECOND_USER_ID } from './account-fixture';
import { searchSymbol } from '../e2e/site-helpers';
import { archives } from './archive-fixture';
import { dailyBars, mockSite, yahooChart } from './mocks';
import { normalHistory, mockTwForecast, usForecastBars } from './volume-forecast-fixture';
import { calendarDateOffset, marketCalendarWindow } from '../tests/fixtures/marketCalendarWindow';

// Thursday 2026-10-08 10:32 in Taipei: the fixture's last daily bar is today's, the session is open.
const NOW = new Date('2026-10-08T02:32:00Z');
const calendar = JSON.parse(readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8'));
const mockCalendar = (page: Page) => page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
const open = (date: string) => Date.parse(`${date}T01:00:00Z`) / 1000;
type Session = { date: string; buckets: number; volume: (i: number) => number };

/** Yahoo-shaped 5m payload for the given Taiwan sessions (synthetic). */
function fiveMinute(symbol: string, sessions: Session[]) {
  const payload = yahooChart(symbol, '5m');
  const data = payload.chart.result[0]!;
  const timestamp: number[] = [], volume: number[] = [];
  for (const s of sessions) for (let i = 0; i < s.buckets; i++) {
    timestamp.push((symbol.endsWith('.TW') || symbol.endsWith('.TWO') || symbol === '^TWII' || symbol === '^TWOII'
      ? open(s.date) : Date.parse(s.date + 'T14:30:00Z') / 1000) + i * 300);
    volume.push(s.volume(i));
  }
  const price = data.meta.regularMarketPrice;
  data.timestamp = timestamp;
  data.meta.regularMarketTime = timestamp.at(-1)!;
  data.meta.range = '1mo';
  data.indicators.quote[0] = { open: timestamp.map(() => price), high: timestamp.map(() => price), low: timestamp.map(() => price),
    close: timestamp.map(() => price), volume };
  return payload;
}

async function chart(page: Page, symbol: string, sessions: Session[], todayDailyVolume?: number, conflict?: { session:number; suspectAt:number | null }, now = NOW, priorTwiiVolume?: number) {
  await page.clock.install({ time: now });
  await mockSite(page);
  await mockCalendar(page);
  const intraday: string[] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', (route) => {
    const params = new URL(route.request().url()).searchParams;
    if (params.has('quotes') || params.get('symbol') !== symbol) return route.fallback();
    if (params.get('interval') === '5m') {
      intraday.push(symbol);
      const payload = fiveMinute(symbol, sessions);
      if (conflict && params.get('twVolume') === 'v1')
        Object.assign(payload.chart.result[0]!.meta, { atlasFiveMinuteVolumeConflicts:[conflict] });
      return route.fulfill({ json: payload });
    }
    const payload = yahooChart(symbol, params.get('interval') ?? '1d');
    const volume = payload.chart.result[0]!.indicators.quote[0]!.volume;
    if (priorTwiiVolume !== undefined && symbol === '^TWII')
      volume.splice(volume.length - 3, 2, priorTwiiVolume, priorTwiiVolume);
    if (todayDailyVolume !== undefined) volume[volume.length - 1] = todayDailyVolume;
    return route.fulfill({ json: payload });
  });
  let profileReads: string[] | undefined;
  if (/\.TWO?$/.test(symbol) && !conflict) {
    const day = sessions.at(-1)!;
    // Different volume scope on purpose: do not let a Yahoo chart provide a Fugle estimate.
    profileReads = await mockTwForecast(page, symbol, day.date, now.getTime() / 1000, day.buckets, 27_000);
  } else if (conflict) {
    // An upstream outage cannot opt this conflicted bar into the legacy ratio.
    await page.route('**/market-chart?*volumeProfile=*', route => route.fulfill({ status:503, json:{status:'unavailable'} }));
  }
  await page.goto(`./?page=chart&symbol=${encodeURIComponent(symbol)}&tf=${conflict ? '5m' : '1D'}`);
  await expect(page.getByTestId('ohlc-header')).not.toBeEmpty();
  return profileReads ?? intraday;
}

const estimateChip = (page: Page) => page.getByTestId('stock-volume-forecast');
const estimatePanel = (page: Page) => page.getByRole('region', { name:'盤中收盤成交量', exact:true });

async function openForecastDetails(page: Page) {
  const chip = estimateChip(page);
  if (!await page.evaluate(() => matchMedia('(any-pointer: coarse)').matches)) {
    await chip.click();
    return;
  }
  const target = await chip.evaluate(button => {
    const { left, right, top, bottom, width, height } = button.getBoundingClientRect();
    const band = button.closest('.ws-stock-view-row, .chart-series-status')!;
    const row = band.getBoundingClientRect();
    const tabs = band.querySelector('.stock-tabs')?.getBoundingClientRect();
    const label = button.querySelector('.stock-volume-chip-label')!.getBoundingClientRect();
    return {
      width, height, visualHeight: label.height, visualTop: label.top - top,
      withinRow: left >= row.left && right <= row.right && top >= row.top && bottom <= row.bottom,
      tabsRemainClear: !tabs || tabs.right <= left && tabs.top < bottom && tabs.bottom > top,
      missedPoints: [left + 1, left + width / 2, right - 1].flatMap(x =>
        [top + 1, top + height / 2, bottom - 1].flatMap(y => {
          const hit = document.elementFromPoint(x, y);
          return button.contains(hit) ? [] : [{ x: x - left, y: y - top, hit: hit?.className }];
        })),
    };
  });
  expect(target.width).toBeGreaterThanOrEqual(44);
  expect(target.height).toBeGreaterThanOrEqual(44);
  expect(target.visualHeight).toBeLessThanOrEqual(24);
  expect(target.visualTop).toBeGreaterThan(2);
  expect(target.withinRow).toBe(true);
  expect(target.tabsRemainClear).toBe(true);
  expect(target.missedPoints).toEqual([]);
  // The added space is usable, not just a larger visual outline.
  await chip.tap({ position: { x: target.width / 2, y: 2 } });
}

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

test('a confirmed Taiwan holiday shows 今日休市 without reading a new forecast', async ({ page }) => {
  await page.clock.install({ time: new Date('2027-01-01T02:32:00Z') });
  await mockSite(page);
  await mockCalendar(page);
  const reads: string[] = [];
  await page.route('**/market-chart?*volumeProfile=*', route => {
    reads.push(route.request().url());
    return route.fallback();
  });
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(estimateChip(page)).toHaveAttribute('data-status', 'market_closed');
  await expect(estimateChip(page)).toContainText('今日休市');
  await expect(estimateChip(page)).not.toContainText('收盤量暫不估算');
  expect(reads).toEqual([]);
});

test('late 5m data reports the actual lag without comparing a partial candle', async ({ page }) => {
  await chart(page, '2317.TW', [
    { date: '2026-10-07', buckets: 54, volume: () => 1000 },
    { date: '2026-10-08', buckets: 44, volume: () => 1350 },
  ], undefined, undefined, new Date('2026-10-08T04:57:00Z'));
  const chip = estimateChip(page);
  await expect(chip).toHaveAttribute('data-status', 'ok');
  await chip.click();
  await expect(page.getByRole('tooltip')).toContainText('累計至 12:40（台北） · 截止時點落後 17 分鐘');
  await expect(page.getByRole('tooltip')).toContainText('1,188,000 股');
  await page.getByTestId('stock-tab-analysis').click();
  await expect(estimatePanel(page)).toContainText('累計至 12:40（台北） · 截止時點落後 17 分鐘');
});

test('stock legend replaces raw same-time ratio with the full-day estimate; touch opens source-matched details', async ({ page }, info) => {
  const intraday = await chart(page, '2330.TW', [
    { date: '2026-10-07', buckets: 54, volume: () => 1000 },
    { date: '2026-10-08', buckets: 18, volume: () => 1350 },
  ]);
  const chip = estimateChip(page);
  await expect(chip).toContainText('估量較昨 +21.6%');
  await expect(chip).not.toContainText('1.35×');
  await openForecastDetails(page);
  const tip = page.getByRole('tooltip');
  await expect(tip).toContainText('累計至 10:30（台北）');
  for (const text of ['486,000 股', '1,080,000 股', '1,313,442 股', '1.35×', '富果', '2026/10/07'])
    await expect(tip).toContainText(text);
  const box = (await tip.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(page.viewportSize()!.width + 1);
  expect(await tip.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  if (info.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    const path = info.outputPath('tw-volume-forecast-390.png');
    await page.screenshot({ path, scale:'css' });
    await info.attach('tw-volume-forecast-390.png', { path, contentType:'image/png' });
  }
  expect(intraday).toEqual(['2330.TW']);
  await page.keyboard.press('Escape');
  await expect(tip).toHaveCount(0);
  const more = page.getByTestId('stock-more-toggle');
  if (await more.isVisible()) {
    await page.locator('.chart-toolbar').getByRole('button', { name:'全螢幕圖表', exact:true }).click();
    await expect(page.locator('.chart-series-status').getByTestId('stock-volume-forecast')).toContainText('估量較昨 +21.6%');
    await page.getByRole('button', { name:'離開全螢幕', exact:true }).click();
    await expect(page.locator('.ws-stock-view-row').getByTestId('stock-volume-forecast')).toContainText('估量較昨 +21.6%');
  }
  for (const tf of ['1W','1M','5m']) {
    await page.getByRole('button', { name:'週期 ' + tf, exact:true }).click();
    await expect(chip).toHaveCount(0);
  }
  await page.getByRole('button', { name:'週期 1D', exact:true }).click();
  await expect(chip).toContainText('估量較昨 +21.6%');
  await page.getByTestId('stock-tab-analysis').click();
  const panel = estimatePanel(page);
  await expect(panel).toContainText('486 張（486,000 股）');
  await expect(panel).toContainText('基準日同期量比1.35×');
  await expect(panel).not.toContainText('24,300 股');
});

const history = dailyBars('^TWII');
const daily = (date: string) => history.find((bar) => new Date(bar.time * 1000).toISOString().startsWith(date))!.volume;
const twii = (today: number, priorBucket?: number): Session[] => [
  { date: '2026-10-06', buckets: 54, volume: () => priorBucket ?? daily('2026-10-06') / 54 },
  { date: '2026-10-07', buckets: 54, volume: () => priorBucket ?? daily('2026-10-07') / 54 },
  { date: '2026-10-08', buckets: 18, volume: () => today },
];

test('a live ^TWII bar reconstructs the 5m quantity without certifying its source unit', async ({ page }) => {
  await chart(page, '^TWII', twii(100_000), 0);
  const legend = page.locator('[data-legacy-volume]');
  await expect(legend.locator('[data-volume-value]')).toHaveText('1,800,000 單位');
  await expect(legend.locator('[data-volume-value]')).toHaveAttribute('title', /5 分 K 累計.*未轉成股或張/);
  await expect(legend.locator('.indicator-name')).toHaveText('成交量（參考）');
  await expect(page.getByTestId('index-volume-missing')).toHaveCount(0);
  const comparison = page.getByTestId('same-time-volume');
  await expect(comparison).toBeVisible();
  await expect(comparison).toHaveAttribute('title', /累計 1,800,000 單位，.*同時段 [\d,]+ 單位/);
  await expect(comparison).not.toHaveAttribute('title', /[\d,]+ [股張]/);
});

test('matching ^TWII daily and 5m history in lots is not proof of shares', async ({ page }) => {
  // Both mock feeds use lots but expose only raw numbers. The matched historical ratio is 1.
  await chart(page, '^TWII', twii(120, 100), 0, undefined, NOW, 5_400);
  const legend = page.locator('[data-legacy-volume]');
  await expect(legend.locator('[data-volume-value]')).toHaveText('2,160 單位');
  await expect(legend.locator('.indicator-name')).toHaveText('成交量（參考）');
  const comparison = page.getByTestId('same-time-volume');
  await expect(comparison).toHaveText('量比(同時間)1.20×');
  await expect(comparison).toHaveAttribute('title', /累計 2,160 單位，.*同時段 1,800 單位/);
  await expect(comparison).not.toHaveAttribute('title', /[\d,]+ [股張]/);
});

test('an unreconstructed ^TWII daily source quantity and its tooltip do not guess shares or lots', async ({ page }) => {
  await chart(page, '^TWII', twii(100_000), 4_723_000);
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveText('4,723,000 單位');
  await expect(page.locator('[data-legacy-volume] .indicator-name')).toHaveText('成交量（參考）');
  await expect(page.getByTestId('same-time-volume')).toHaveAttribute('title', /累計 1,800,000 單位，.*同時段 [\d,]+ 單位/);
  await expect(page.getByTestId('same-time-volume')).not.toHaveAttribute('title', /[\d,]+ [股張]/);
});

test('a live ^TWII bar says so when no same-unit intraday volume exists, with no ratio', async ({ page }) => {
  await chart(page, '^TWII', twii(0), 0);
  const missing = page.getByTestId('index-volume-missing');
  await expect(missing).toHaveText('今日量：盤中來源未提供');
  await expect(missing).toHaveAttribute('title', /台灣交易所 MIS/);
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveText('—');
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
});

test('[B18 R5] the Taiwan index after close does not display zero or a live-session volume notice', async ({ page }) => {
  await chart(page, '^TWII', twii(0), 0, undefined, new Date('2026-10-08T06:45:00Z'));
  const missing = page.getByTestId('index-volume-missing');
  await expect(missing).toHaveText('收盤量：日線來源未提供');
  await expect(missing).not.toHaveAttribute('title', /盤中來源/);
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveText('—');
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
});

test('an unavailable DAX volume does not cite the Taiwan MIS', async ({ page }) => {
  await chart(page, '^GDAXI', [], 0, undefined, new Date('2026-10-08T14:00:00Z'));
  const missing = page.getByTestId('index-volume-missing');
  await expect(missing).toHaveText('今日量：盤中來源未提供');
  await expect(missing).toHaveAttribute('title', /缺少可驗證且與日線口徑一致的成交量/);
  await expect(missing).not.toHaveAttribute('title', /MIS/);
});

test('conflicted TW five-minute chart keeps the suspect bar and the research panel explains the missing ratio', async ({ page }) => {
  const date = '2026-10-08', time = open(date) + 17*300;
  await chart(page, '2454.TW', [
    { date:'2026-10-07', buckets:54, volume:() => 10_000 },
    { date, buckets:18, volume:i => i === 17 ? 7_808_089 : 50_000 },
  ], undefined, {session:open(date), suspectAt:time});
  await expect(page.getByTestId('latest-candle-warning')).toBeVisible();
  // Batch 23: the latest candle, including its source warning, is readable without holding.
  await expect(page.getByTestId('ohlc-header')).toBeVisible();
  await expect(page.getByTestId('ohlc-header')).toContainText('10:25 量柱與同場累計量不符，疑似來源異常，保留原量');
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveText('7,808 張');
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveAttribute('title', /7,808,089 股/);
  await expect(estimateChip(page)).toHaveCount(0);
  await page.getByRole('button', { name:'週期 1D', exact:true }).click();
  await expect(estimateChip(page)).toHaveAttribute('data-status', 'unavailable');
  await expect(estimateChip(page)).not.toContainText('估量較');
  await page.getByTestId('stock-tab-analysis').click();
  const panel = estimatePanel(page);
  await expect(panel).toContainText(/富果|授權/);
  await expect(panel).not.toContainText('7,808,089');
  await expect(panel).not.toContainText('基準日同期量比');
});

for (const priorDayAvailable of [true, false]) test(`US same-time volume respects the actual prior session (available: ${priorDayAvailable})`, async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-07T14:46:00Z'));
  await mockSite(page);
  await mockCalendar(page);
  const present = [
    { date: '2026-12-03', buckets: 78, volume: () => 100 },
    ...(priorDayAvailable ? [{ date: '2026-12-04', buckets: 78, volume: () => 200 }] : []),
    { date: '2026-12-07', buckets: 4, volume: (i:number) => i === 3 ? 90000 : 200 },
  ];
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('symbol') !== 'AAPL' || url.searchParams.get('interval') !== '5m') return route.fallback();
    return route.fulfill({ json: usForecastBars('AAPL', present) });
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=5m');
  await expect(page.getByTestId('ohlc-header')).not.toBeEmpty();
  const chip = estimateChip(page);
  await expect(chip).toHaveCount(0);
  await page.getByRole('button', { name:'週期 1D', exact:true }).click();
  await expect(chip).toBeVisible();
  await expect(chip).not.toContainText('估量較');
  await page.getByTestId('stock-tab-analysis').click();
  const panel = estimatePanel(page);
  await expect(panel).toContainText('600 股');
  if (priorDayAvailable) {
    await expect(panel).toContainText('基準日同期量比1.00×');
    await expect(panel).toContainText('2026/12/04');
  } else {
    await expect(panel).not.toContainText('基準日同期量比');
    await expect(panel).not.toContainText('2026/12/03');
    // 12/03 contributes to historical RVOL with its true sample count; it cannot silently become yesterday.
    await expect(panel).toContainText('20 日同期量比2.00×（有效 1 日）');
    await expect(panel).not.toContainText('估量較基準日');
    await expect(panel).not.toContainText('基準日正式盤總量');
    await page.getByTestId('stock-tab-chart').click();
    await expect(page.getByTestId('ohlc-header')).not.toBeEmpty();
    await expect(chip).not.toContainText('估量較');
  }
});

test('NVDA keeps the raw five-minute volume bars but hides the contradictory same-time ratio', async ({ page }) => {
  await mockDeviceAccount(page); // A device grant also exercises IndexedDB across a chart reload.
  await page.clock.setFixedTime(new Date('2026-12-08T18:31:00Z'));
  await mockSite(page);
  await mockCalendar(page);
  const start = Date.parse('2026-12-08T14:30:00Z') / 1000;
  let nextSession = false;
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const p = new URL(route.request().url()).searchParams;
    if (p.get('symbol') !== 'NVDA' || p.get('interval') !== '5m') return route.fallback();
    // The 10:35 volume and timed total reflect the observation; other candles are synthetic.
    const payload = fiveMinute('NVDA', [
      { date:'2026-12-07', buckets:48, volume:() => 1_000_000 },
      { date:'2026-12-08', buckets:48, volume:i => i === 13 ? 205_352_208 : 1_000_000 },
      ...(nextSession ? [{ date:'2026-12-09', buckets:15, volume:() => 3_000_000 }] : []),
    ]);
    Object.assign(payload.chart.result[0]!.meta, { currency:'USD', exchangeTimezoneName:'America/New_York',
      instrumentType:'EQUITY', dataGranularity:'5m', regularMarketTime:start + 4*3600 + 60,
      regularMarketVolume:144_253_361, currentTradingPeriod:{ regular:{ start, end:start + 390*60 } } });
    if (nextSession) {
      // Quantity and time are unchanged; a one-cent Yahoo price correction does not resolve the contradiction.
      const data = payload.chart.result[0]!;
      data.indicators.quote[0]!.high[data.timestamp.indexOf(start + 13 * 300)] += 0.01;
      Object.assign(data.meta, { regularMarketTime:start + 86400 + 4600,
        regularMarketVolume:50_000_000, currentTradingPeriod:{ regular:{ start:start + 86400, end:start + 86400 + 390*60 } } });
    }
    return route.fulfill({ json:payload });
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=5m');
  // A session mismatch is not proof of which bar is wrong: the OHLC header and volume
  // legend still show prices and the unmodified final bar, not a fabricated single-bar warning.
  await expect(page.getByTestId('ohlc-header')).toContainText(/O [\d,.]+.*C [\d,.]+/);
  await expectInspectionVolume(page, page.locator('[data-legacy-volume] [data-volume-value]'), '1,000,000 股', '100萬股');
  await expect(estimateChip(page)).toHaveCount(0);
  await page.getByRole('button', { name:'週期 1D', exact:true }).click();
  await expect(estimateChip(page)).not.toContainText('估量較昨');
  await page.getByTestId('stock-tab-analysis').click();
  await expect(estimatePanel(page).locator('.forecast-stamp')).toBeVisible();
  await expect(estimatePanel(page)).not.toContainText('今日實際累計量');
  await expect(estimatePanel(page)).not.toContainText('基準日同期量比');

  // A new response knows only today's total; yesterday's unchanged contradictory bars
  // are now the denominator. Reloading through the normal signed-in chart must keep the evidence.
  nextSession = true;
  await page.clock.setFixedTime(new Date((start + 86400 + 4600) * 1000));
  await page.goto('./?page=chart&symbol=NVDA&tf=5m');
  await expectInspectionVolume(page, page.locator('[data-legacy-volume] [data-volume-value]'), '3,000,000 股', '300萬股');
  await expect(estimateChip(page)).toHaveCount(0);
  await page.getByRole('button', { name:'週期 1D', exact:true }).click();
  await expect(estimateChip(page)).not.toContainText('估量較昨');
  await page.getByTestId('stock-tab-analysis').click();
  await expect(estimatePanel(page).locator('.forecast-stamp')).toBeVisible();
  await expect(estimatePanel(page)).not.toContainText('基準日正式盤總量');
  await expect(estimatePanel(page)).not.toContainText('基準日同期量比');
});

test('NVDA recovers a cached same-day volume conflict after the provider matches the exact regular cutoff', async ({ page }) => {
  await mockDeviceAccount(page);
  const start = Date.parse('2026-12-08T14:30:00Z') / 1000;
  await page.clock.setFixedTime(new Date((start + 920) * 1000));
  await mockSite(page);
  await mockCalendar(page);
  let reconciled = false;
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('symbol') !== 'NVDA' || params.get('interval') !== '5m') return route.fallback();
    const payload = usForecastBars('NVDA', [
      ...normalHistory('US', '2026-12-08', 1_000),
      { date:'2026-12-08', buckets:reconciled ? 4 : 3, volume:() => 1_500 },
    ]);
    Object.assign(payload.chart.result[0]!.meta, { currency: 'USD', exchangeTimezoneName: 'America/New_York',
      instrumentType: 'EQUITY', dataGranularity: '5m', regularMarketTime: start + (reconciled ? 1200 : 900),
      regularMarketVolume: reconciled ? 6000 : 4000, currentTradingPeriod: { regular: { start, end: start + 390 * 60 } } });
    return route.fulfill({ json: payload });
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(estimateChip(page)).toHaveAttribute('data-status','unavailable');
  await expect(estimateChip(page)).not.toContainText('估量較昨');
  reconciled = true;
  await page.clock.setFixedTime(new Date((start + 1220) * 1000));
  await page.reload();
  await expect(estimateChip(page)).toContainText('估量較昨');
  await page.getByTestId('stock-tab-analysis').click();
  await expect(estimatePanel(page)).toContainText('基準日同期量比1.50×');
  await expect(estimatePanel(page)).toContainText('20 日同期量比1.50×');
});

test('NVDA half-day source evidence excludes a 13:00 after-hours bucket from the restored ratio', async ({ page }) => {
  await mockDeviceAccount(page);
  const start = Date.parse('2026-11-27T14:30:00Z') / 1000, close = start + 42 * 300;
  await page.clock.setFixedTime(new Date((close + 1) * 1000));
  await mockSite(page);
  // The chart must honor the same regular window supplied by the 5m source even
  // if the exchange calendar temporarily cannot be read. No network is used.
  await page.route('**/report/market-calendar.json', route => route.fulfill({ status: 503 }));
  let reconciled = false;
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('symbol') !== 'NVDA' || params.get('interval') !== '5m') return route.fallback();
    const payload = fiveMinute('NVDA', [
      { date: '2026-11-25', buckets: 43, volume: () => 100 },
      { date: '2026-11-27', buckets: reconciled ? 43 : 42, volume: i => i === 42 ? 8_000 : 100 },
    ]);
    Object.assign(payload.chart.result[0]!.meta, {
      currency: 'USD', exchangeTimezoneName: 'America/New_York', instrumentType: 'EQUITY',
      dataGranularity: '5m', regularMarketTime: close, regularMarketVolume: reconciled ? 4_200 : 4_000,
      currentTradingPeriod: { regular: { start, end: close } },
    });
    return route.fulfill({ json: payload });
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(estimateChip(page)).toContainText('特殊日略過估量');
  await estimateChip(page).click();
  await expect(page.getByRole('tooltip')).toContainText('今日實際累計量—');
  reconciled = true;
  await page.clock.setFixedTime(new Date((close + 310) * 1000));
  await page.reload();
  await expect(estimateChip(page)).toContainText('特殊日略過估量');
  await estimateChip(page).click();
  const tip = page.getByRole('tooltip');
  await expect(tip).toContainText('累計至 13:00（紐約）');
  await expect(tip).toContainText('今日實際累計量4,200 股');
  await expect(tip).not.toContainText('12,200');
  await expect(tip).not.toContainText('估量較基準日');
});

test('background tabs do not request further same-time volume bars', async ({ page }) => {
  const requests = await chart(page, '2330.TW', [
    { date: '2026-10-07', buckets: 54, volume: () => 1000 },
    { date: '2026-10-08', buckets: 18, volume: () => 1350 },
  ]);
  await page.getByTestId('stock-tab-analysis').click();
  await expect(estimatePanel(page)).toContainText('今日實際累計量486 張');
  const before = requests.length;
  expect(before).toBeGreaterThan(0);
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await page.clock.fastForward(180_000);
  expect(requests).toHaveLength(before);
});

test('NVDA daily legend keeps the complete volume and MA20 visible alongside an unverified ratio', async ({ page }) => {
  const start = Date.parse('2026-12-10T14:30:00Z') / 1000;
  await page.clock.setFixedTime(new Date('2026-12-10T21:15:00Z'));
  await mockSite(page);
  await mockCalendar(page);
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const p = new URL(route.request().url()).searchParams;
    if (p.get('symbol') !== 'NVDA') return route.fallback();
    if (p.get('interval') === '5m') {
      const payload = fiveMinute('NVDA', [
        { date: '2026-12-09', buckets: 78, volume: () => 1_000_000 },
        { date: '2026-12-10', buckets: 78, volume: i => i === 13 ? 205_352_208 : 1_000_000 },
      ]);
      Object.assign(payload.chart.result[0]!.meta, { regularMarketTime: start + 390 * 60, regularMarketVolume: 271_591_579,
        currentTradingPeriod: { regular: { start, end: start + 390 * 60 } } });
      return route.fulfill({ json: payload });
    }
    const payload = yahooChart('NVDA', '1d');
    const data = payload.chart.result[0]!;
    data.meta.regularMarketTime = start + 390 * 60;
    data.timestamp[data.timestamp.length - 1] = start;
    data.indicators.quote[0]!.volume.fill(271_591_579);
    return route.fulfill({ json: payload });
  });
  // The daily route first resolves the main series, then makes its distinct volume request.
  const volume = page.waitForResponse(response => {
    const params = new URL(response.url()).searchParams;
    return params.get('symbol') === 'NVDA' && params.get('interval') === '5m';
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  expect((await volume).ok()).toBe(true);
  await expect(estimateChip(page)).toHaveAttribute('data-status', 'unavailable');
  await expect(estimateChip(page)).not.toContainText(/收盤量?較昨/);
  if (page.viewportSize()!.width >= 1100) {
    const icon = (await page.locator('.ws-symbol-icon').boundingBox())!;
    const tag = (await page.locator('.ws-symbol .ws-market-tag').boundingBox())!;
    const price = (await page.getByTestId('header-quote').locator('b').boundingBox())!;
    expect(tag.x + tag.width).toBeLessThanOrEqual(icon.x);
    expect(icon.x + icon.width).toBeLessThanOrEqual(price.x);
  }
  await inspectCandle(page, undefined, true);
  for (const selector of ['[data-volume-value]', '[data-volume-average]']) {
    const field = page.locator(selector);
    await expect(field).toBeVisible();
    await expectInspectionVolume(page, field, '271,591,579 股', '2.72億股');
    expect(await field.evaluate(el => {
      const strip = el.closest('.indicator-chips')!.getBoundingClientRect();
      const range = document.createRange();
      range.selectNodeContents(el);
      const rect = range.getBoundingClientRect();
      return rect.left >= strip.left - 1 && rect.right <= strip.right + 1 &&
        rect.top >= strip.top - 1 && rect.bottom <= strip.bottom + 1;
    })).toBe(true);
  }
});


test('US live chart uses only completed Yahoo bars and exposes both time and trading scope', async ({ page }) => {
  const d = '2026-12-07', start = Date.parse(d + 'T14:30:00Z') / 1000;
  const asOf = start + 77 * 60; // 10:47 New York; only 10:30 is evidenced complete.
  await page.clock.setFixedTime(new Date(asOf * 1000));
  await mockSite(page);
  await mockCalendar(page);
  await page.route('**/functions/v1/market-chart**', route => {
    const p = new URL(route.request().url()).searchParams;
    if (p.get('symbol') !== 'AAPL' || p.get('interval') !== '5m') return route.fallback();
    const raw = usForecastBars('AAPL', [
      ...normalHistory('US', d, 20_000), {date:d,buckets:13,volume:i => i === 12 ? 99_000_000 : 30_000},
    ]);
    return route.fulfill({json:raw});
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  const chip = estimateChip(page);
  await expect(chip).toHaveAttribute('data-status','ok');
  await expect(chip).toContainText('估量較昨 +22.3%');
  await expect(chip).toContainText('至 10:30 ET');
  if (await page.evaluate(() => matchMedia('(hover: hover) and (pointer: fine)').matches)) {
    await chip.hover();
    await expect(page.getByRole('tooltip')).toContainText('360,000 股');
    await page.mouse.move(0, 0);
    await expect(page.getByRole('tooltip')).toHaveCount(0);
    await chip.focus();
    await page.keyboard.press('Enter');
    await expect(chip).toHaveAttribute('aria-expanded', 'true');
    await page.keyboard.press('Escape');
    await expect(page.getByRole('tooltip')).toHaveCount(0);
  }
  await openForecastDetails(page);
  await expect(page.getByRole('tooltip')).toContainText('累計至 10:30（紐約） · 截止時點落後 17 分鐘');
  await expect(page.getByRole('tooltip')).toContainText('今日實際累計量360,000 股');
  await expect(page.getByRole('tooltip')).toContainText('基準日同期量比1.50×');
  await expect(page.getByRole('tooltip')).toContainText('非回測 SIP');
  await expect(page.getByRole('tooltip')).not.toContainText('99,000,000');
  await page.getByTestId('active-symbol').click();
  await expect(page.getByRole('tooltip')).toHaveCount(0);
});


test('US January chart fills 20 normal days with one bounded lookback despite a missing close', async ({ page }) => {
  const day = '2027-01-04', start = Date.parse(day + 'T14:30:00Z') / 1000;
  await page.clock.install({ time: new Date((start + 77 * 60) * 1000) });
  await mockSite(page);
  let calendarReads = 0, historyReads = 0;
  await page.route('**/report/market-calendar.json', route => {
    calendarReads++;
    return route.fulfill({ json: marketCalendarWindow(day, 65) });
  });
  const history = normalHistory('US', day, 20_000).map(s => s.date === '2026-12-30' ? { ...s, buckets: 77 } : s);
  await page.route('**/functions/v1/market-chart**', route => {
    const p = new URL(route.request().url()).searchParams;
    if (p.get('symbol') !== 'AAPL' || p.get('interval') !== '5m') return route.fallback();
    const lookback = p.get('volumeLookback') === 'us-v1';
    if (lookback) historyReads++;
    return route.fulfill({ json: usForecastBars('AAPL', [
      ...history.filter(s => s.date >= calendarDateOffset(day, lookback ? -56 : -30)),
      { date: day, buckets: 13, volume: () => 30_000 },
    ]) });
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  const chip = estimateChip(page);
  await expect(chip).toHaveAttribute('data-status', 'ok');
  await expect(chip).toContainText('估量較昨 +22.3%');
  await openForecastDetails(page);
  await expect(page.getByRole('tooltip')).toContainText('有效正常歷史20 日（最多 20 日）');
  await expect(page.getByRole('tooltip')).toContainText('基準日2026/12/31');
  await page.clock.fastForward('02:00');
  expect(calendarReads).toBe(1);
  expect(historyReads).toBe(1);
});

test('TW first session after MSCI names its actual comparison in the chart and the details', async ({ page }) => {
  const day = '2026-12-01', now = Date.parse(day + 'T02:32:00Z') / 1000;
  await page.clock.setFixedTime(new Date(now * 1000));
  await mockSite(page);
  await mockCalendar(page);
  await mockTwForecast(page, '2330.TW', day, now, 18, 27_000);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const chip = estimateChip(page);
  await expect(chip).toContainText('估量較 11/27 +21.6%');
  await expect(chip).not.toContainText('較昨');
  await chip.click();
  const tip = page.getByRole('tooltip');
  await expect(tip).toContainText('基準日2026/11/27');
  await expect(tip).toContainText('2026-11-30 台股 MSCI 指數調整日');
  await expect(tip).toContainText('基準日同期量比1.35×');
});

test('US 5m chart to volume tab keeps advancing from the last completed candle, not the still-forming one', async ({ page }) => {
  const day = '2026-12-07', start = Date.parse(day + 'T14:30:00Z') / 1000;
  await page.clock.install({ time: new Date((start + 64 * 60) * 1000) }); // 10:34 ET
  await mockSite(page);
  await mockCalendar(page);
  let newBucket = false;
  const isAapl5m = (url: string) => {
    const u = new URL(url);
    return u.pathname.endsWith('/market-chart') && u.searchParams.get('symbol') === 'AAPL' && u.searchParams.get('interval') === '5m';
  };
  await page.route('**/functions/v1/market-chart**', route => {
    if (!isAapl5m(route.request().url())) return route.fallback();
    const n = newBucket ? 14 : 13;
    return route.fulfill({ json: usForecastBars('AAPL', [
      ...normalHistory('US', day, 20_000), { date:day, buckets:n, volume:i => i === n - 1 ? 99_000_000 : 30_000 },
    ]) });
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=5m');
  await expect(page.getByTestId('ohlc-header')).not.toBeEmpty();
  await page.getByTestId('stock-tab-analysis').click();
  const panel = estimatePanel(page);
  await expect(panel).toContainText('累計至 10:30（紐約）');
  await expect(panel).toContainText('今日實際累計量360,000 股');
  // Observe both the successor request and rendered result. No wall-clock sleep or chart-tab round trip.
  newBucket = true;
  await Promise.all([page.waitForResponse(r => isAapl5m(r.url()) && r.ok()), page.clock.fastForward('02:00')]);
  await expect(panel).toContainText('累計至 10:35（紐約）');
  await expect(panel).toContainText('今日實際累計量390,000 股');
  await expect(panel).not.toContainText('99,000,000');
});

const legacyTwSymbol = '2330.TW';
const secondLegacyTwSymbol = '2454.TW';
const legacyTwDay = '2026-10-08';
const legacyChip = (page: Page) => page.getByTestId('same-time-volume');
const profileRequest = (url: string) => new URL(url).searchParams.get('volumeProfile') === 'fugle-5m-v1';

async function mockLegacyTwReads(page: Page, profileStatus: (symbol: string, token: string) => number | null | Promise<number | null>) {
  const profileReads: { symbol: string; token: string }[] = [];
  const legacyReads: { symbol: string; token: string; realtime: string | null }[] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const params = new URL(route.request().url()).searchParams, symbol = params.get('symbol') ?? '';
    if (symbol !== legacyTwSymbol && symbol !== secondLegacyTwSymbol) return route.fallback();
    const token = route.request().headers()['x-atlas-token'] ?? '';
    if (params.get('volumeProfile') === 'fugle-5m-v1') {
      profileReads.push({ symbol, token });
      const status = await profileStatus(symbol, token);
      return status === null ? route.fallback() : route.fulfill({ status, json:{ status:'unavailable' } });
    }
    if (params.get('interval') !== '5m') return route.fallback();
    legacyReads.push({ symbol, token, realtime: params.get('twRealtime') });
    return route.fulfill({ json: fiveMinute(symbol, [
      { date:'2026-10-07', buckets:54, volume:() => 1_000 },
      { date:legacyTwDay, buckets:19, volume:i => i === 18 ? 9_000_000 : 1_350 },
    ]) });
  });
  return { profileReads, legacyReads };
}

test('TW verified entitlement denial shares one legacy 1.35× read and backs off across tabs and symbols', async ({ page }) => {
  await page.clock.install({ time: NOW });
  await mockSite(page);
  await mockCalendar(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const { profileReads, legacyReads } = await mockLegacyTwReads(page, async () => { await pending; return 403; });
  try {
    const access = page.waitForRequest(req => profileRequest(req.url()));
    await page.goto(`./?page=chart&symbol=${legacyTwSymbol}&tf=1D`);
    await access;
    expect(legacyReads).toEqual([]);
    await expect(legacyChip(page)).toHaveCount(0);
    release();
    await expect(legacyChip(page).locator('.indicator-value')).toHaveText('1.35×');
    await expect(legacyChip(page)).toContainText('量比(同時間)');
    await expect(legacyChip(page)).toHaveAttribute('title', /2026-10-08.*10:30.*2026-10-07/);
    await expect(estimateChip(page)).toHaveCount(0);
    expect(legacyReads.map(r => [r.symbol, r.realtime])).toEqual([[legacyTwSymbol, null]]);

    await page.getByTestId('stock-tab-analysis').click();
    const panel = page.getByRole('region', { name:'前一交易日同時間量比', exact:true });
    await expect(panel).toContainText('1.35 倍');
    await expect(panel).toContainText('累計至 10:30');
    await expect(estimatePanel(page)).toHaveCount(0);
    await page.getByTestId('stock-tab-chart').click();
    await expect(legacyChip(page)).toContainText('1.35×');
    expect(legacyReads.map(r => r.symbol)).toEqual([legacyTwSymbol]);
    expect(profileReads.map(r => r.symbol)).toEqual([legacyTwSymbol]);

    // The same signed-in account should not need a fresh private grant/vendor probe for another stock.
    await searchSymbol(page, '2454');
    await expect(page.getByTestId('active-symbol')).toHaveText(secondLegacyTwSymbol);
    await page.mouse.move(0, 0);
    await expect(legacyChip(page).locator('.indicator-value')).toHaveText('1.35×');
    expect(legacyReads.map(r => [r.symbol, r.realtime])).toEqual([[legacyTwSymbol, null], [secondLegacyTwSymbol, null]]);
    expect(profileReads.map(r => r.symbol)).toEqual([legacyTwSymbol]);
    const visibility = (hidden: boolean) => page.evaluate(value => {
      Object.defineProperty(document,'hidden',{ configurable:true, value });
      Object.defineProperty(document,'visibilityState',{ configurable:true, value:value ? 'hidden' : 'visible' });
      document.dispatchEvent(new Event('visibilitychange'));
    }, hidden);
    const beforeHidden = legacyReads.length;
    await visibility(true);
    await page.clock.fastForward('02:00');
    expect(profileReads).toHaveLength(1);
    expect(legacyReads).toHaveLength(beforeHidden);
    await visibility(false);
    await expect(legacyChip(page)).toContainText('1.35×');
    // Allow the normal quote poll, but only the private grant's 15-minute expiry may recheck it.
    await page.clock.fastForward('12:00');
    expect(profileReads).toHaveLength(1);
    const retry = page.waitForResponse(res => profileRequest(res.url()) && res.status() === 403);
    await page.clock.fastForward('02:00');
    await retry;
    expect(profileReads.map(r => r.symbol)).toEqual([legacyTwSymbol, secondLegacyTwSymbol]);
  } finally {
    release();
  }
});

test('TW temporary profile 503 never reads or renders the legacy ratio even when public 5m data is available', async ({ page }) => {
  await page.clock.install({ time: NOW });
  await mockSite(page);
  await mockCalendar(page);
  const { profileReads, legacyReads } = await mockLegacyTwReads(page, () => 503);
  const unavailable = page.waitForResponse(res => profileRequest(res.url()) && res.status() === 503);
  await page.goto(`./?page=chart&symbol=${legacyTwSymbol}&tf=1D`);
  await unavailable;
  await expect(estimateChip(page)).toHaveAttribute('data-status','unavailable');
  await expect(estimateChip(page)).toContainText('收盤量暫不估算');
  await expect(legacyChip(page)).toHaveCount(0);
  await page.getByTestId('stock-tab-analysis').click();
  await expect(estimatePanel(page)).toContainText('無法驗證富果');
  await expect(page.getByRole('region', { name:'前一交易日同時間量比', exact:true })).toHaveCount(0);
  await page.clock.fastForward('02:00');
  expect(profileReads.length).toBeGreaterThanOrEqual(1);
  expect(legacyReads).toEqual([]);
});

test('TW verified entitlement denial after close preserves the original daily 2.40× and its auction disclosure', async ({ page }) => {
  const close = Date.parse(legacyTwDay + 'T05:30:00Z');
  await page.clock.install({ time: new Date(close + 20 * 60_000) });
  await mockSite(page);
  await mockCalendar(page);
  const { legacyReads } = await mockLegacyTwReads(page, () => 403);
  const daily = yahooChart(legacyTwSymbol, '1d');
  const snapshot = daily.chart.result[0]!;
  snapshot.meta.regularMarketTime = close / 1000;
  snapshot.indicators.quote[0]!.volume.splice(-2,2,5_000,12_000);
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('quotes')?.split(',').includes(legacyTwSymbol))
      return route.fulfill({ json:{ results:{ [legacyTwSymbol]:daily }, errors:{} } });
    if (params.get('symbol') === legacyTwSymbol && params.get('interval') === '1d') return route.fulfill({ json:daily });
    return route.fallback();
  });
  await page.goto(`./?page=chart&symbol=${legacyTwSymbol}&tf=1D`);
  await expect(legacyChip(page)).toContainText('量比（全日）');
  await expect(legacyChip(page).locator('.indicator-value')).toHaveText('2.40×');
  await expect(legacyChip(page)).toHaveAttribute('title', /包含收盤集合競價，不使用 5 分 K 加總/);
  await expect(estimateChip(page)).toHaveCount(0);
  await page.getByTestId('stock-tab-analysis').click();
  const panel = page.getByRole('region', { name:'全日量比', exact:true });
  await expect(panel).toContainText('2.40 倍');
  await expect(panel).toContainText('含收盤集合競價');
  await expect(panel).not.toContainText('累計至');
  await expect(estimatePanel(page)).toHaveCount(0);
  expect(legacyReads).toEqual([]);
});

test('TW same-tab account switch cannot reuse the previous account’s denial or legacy bars', async ({ page }) => {
  const secondToken = 'test-volume-account-b';
  await page.clock.install({ time: NOW });
  await mockSite(page);
  await mockCalendar(page);
  let releaseSettingsB!: () => void;
  const settingsPending = new Promise<void>(resolve => { releaseSettingsB = resolve; });
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON() as { action?: string; idToken?: string };
    if (body.action !== 'access.get') return route.fallback();
    if (body.idToken === secondToken) await settingsPending;
    return route.fulfill({ json:accessEnvelope(body.idToken === secondToken ? SECOND_USER_ID : DEVICE_USER_ID, 'none') });
  });
  await mockTwForecast(page, legacyTwSymbol, legacyTwDay, NOW.getTime() / 1000, 18, 27_000);
  let releaseB!: () => void;
  const pendingB = new Promise<void>(resolve => { releaseB = resolve; });
  const { profileReads, legacyReads } = await mockLegacyTwReads(page, async (_symbol, token) => {
    if (token !== secondToken) return 403;
    await pendingB;
    return null;
  });
  const accepted: string[] = [];
  page.on('response', res => {
    if (res.ok() && profileRequest(res.url())) accepted.push(res.request().headers()['x-atlas-token'] ?? '');
  });
  try {
    await page.goto(`./?page=chart&symbol=${legacyTwSymbol}&tf=1D`);
    await expect(legacyChip(page)).toContainText('1.35×');
    const settingsB = page.waitForRequest(req => new URL(req.url()).pathname.endsWith('/user-settings') &&
      req.method() === 'POST' && req.postDataJSON()?.action === 'access.get' && req.postDataJSON()?.idToken === secondToken);
    await page.evaluate(({ userId, token }) => {
      const state = globalThis as unknown as { __lineAccount: string; __lineToken: string };
      state.__lineAccount = userId;
      state.__lineToken = token;
      window.dispatchEvent(new Event('focus'));
    }, { userId:SECOND_USER_ID, token:secondToken });
    await settingsB;
    await expect(legacyChip(page)).toHaveCount(0);
    await page.clock.fastForward('01:00');
    // The unresolved account epoch may render placeholders but must send no private read.
    expect(profileReads.map(r => r.token)).toEqual(['test-token']);
    expect(legacyReads.map(r => r.token)).toEqual(['test-token']);
    const requestB = page.waitForRequest(req => profileRequest(req.url()) && req.headers()['x-atlas-token'] === secondToken);
    releaseSettingsB();
    await requestB;
    await expect(legacyChip(page)).toHaveCount(0);
    await expect(estimateChip(page)).not.toContainText('估量較昨');
    expect(legacyReads.map(r => r.token)).toEqual(['test-token']);
    const acceptedB = page.waitForResponse(res => res.ok() && profileRequest(res.url())
      && res.request().headers()['x-atlas-token'] === secondToken);
    releaseB();
    await acceptedB;
    await expect(estimateChip(page)).toContainText('估量較昨 +21.6%');
    // One new private read for B, not one per view, and no reuse of the old public A quantity.
    expect(profileReads.map(r => r.token)).toEqual(['test-token', secondToken]);
    await page.getByTestId('stock-tab-analysis').click();
    await expect(estimatePanel(page)).toContainText('486,000 股');
    await expect(estimatePanel(page)).not.toContainText('24,300 股');
    expect(accepted).toEqual([secondToken]);
    expect(profileReads.map(r => r.token)).toEqual(['test-token', secondToken]);
    expect(legacyReads.map(r => r.token)).toEqual(['test-token']);
  } finally {
    releaseSettingsB();
    releaseB();
  }
});

test('a signed-out stock page identifies a current archived close as daily volume, not a forecast', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-10-08T06:10:00Z') });
  await mockSite(page);
  await mockCalendar(page);
  await archives(page, ['2330.TW'], () => ['2026-10-06','2026-10-07','2026-10-08'].map(day => ({
    time:open(day), open:99, high:101, low:98, close:100, volume:16_697_000,
  })));
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const chip = page.getByTestId('stock-volume-forecast').filter({ visible:true });
  await expect(chip).toContainText('收盤量 16,697 張');
  await chip.click();
  await expect(page.getByRole('tooltip')).toContainText('日 K 收盤成交量');
  await expect(page.getByRole('tooltip')).not.toContainText('估量較基準日');
});

test('US close-volume estimate uses the loaded daily reference and leaves same-time volume native', async ({page}) => {
  const day = '2026-12-07', start = calendar.markets.US.sessions[day].open as number;
  await page.clock.install({time:new Date((start+77*60)*1000)});
  // Native daily receipts carry fractional seconds: even an immediate render in the
  // same wall-clock second must not mistake a completed prior-session receipt for future data.
  await page.clock.setFixedTime(new Date((start+77*60)*1000+500));
  await mockSite(page);
  await mockCalendar(page);
  const history = normalHistory('US',day,20_000);
  const baseline = history.at(-1)!.date;
  const daily = yahooChart('AAPL','1d'), r = daily.chart.result[0]!;
  r.timestamp = history.map(s => calendar.markets.US.sessions[s.date].open as number);
  const prices = history.map(()=>r.meta.regularMarketPrice);
  r.indicators.quote[0] = {open:prices,high:prices,low:prices,close:prices,
    volume:history.map(s => s.date === baseline ? 2_808_000 : 2_340_000)};
  let dailyReads = 0;
  await page.route('**/functions/v1/market-chart**', route => {
    const p = new URL(route.request().url()).searchParams;
    if (p.get('symbol') !== 'AAPL') return route.fallback();
    if (p.get('interval') === '1d') { dailyReads++; return route.fulfill({json:daily}); }
    if (p.get('interval') === '5m') return route.fulfill({json:usForecastBars('AAPL',[
      ...history,{date:day,buckets:13,volume:()=>30_000},
    ])});
    return route.fallback();
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  const chip = estimateChip(page);
  await expect(chip).toHaveAttribute('data-status','ok');
  await openForecastDetails(page);
  const tip = page.getByRole('tooltip');
  await expect(tip).toContainText('基準日日 K 成交量2,808,000 股');
  await expect(tip).toContainText('今日實際累計量360,000 股');
  await expect(tip).toContainText('基準日同期量比1.50×');
  const loaded = dailyReads;
  const beforeAdvance = await page.evaluate(()=>Date.now());
  await page.clock.setSystemTime(new Date(beforeAdvance));
  await page.clock.fastForward('03:00');
  expect(await page.evaluate(()=>Date.now())).toBeGreaterThanOrEqual(beforeAdvance+180_000);
  expect(dailyReads).toBe(loaded);
});

for (const [symbol, source, type] of [['^GSPC', '^GSPC', 'INDEX'], ['^SOX', 'SOXX', 'ETF'], ['SPY', 'SPY', 'ETF']] as const)
  test(`${symbol} shows the full-day estimate instead of the old same-time ratio`, async ({ page }, info) => {
    const day = '2026-12-08', asOf = Date.parse(day + 'T14:30:00Z') / 1000 + 13 * 300 + 60;
    await page.clock.setFixedTime(new Date(asOf * 1000));
    await mockSite(page);
    await mockCalendar(page);
    const reads: string[] = [];
    await page.route('**/functions/v1/market-chart**', route => {
      const p = new URL(route.request().url()).searchParams;
      if (p.get('interval') !== '5m') return route.fallback();
      reads.push(p.get('symbol')!);
      const raw = usForecastBars(source, [...normalHistory('US', day, 20_000), { date: day, buckets: 14, volume: () => 30_000 }]);
      Object.assign(raw.chart.result[0]!.meta, { instrumentType: type });
      return route.fulfill({ json: raw });
    });
    await page.goto(`./?page=chart&symbol=${encodeURIComponent(symbol)}&tf=1D`);
    const chip = estimateChip(page);
    await expect(chip).toContainText(/估量較昨 \+\d+\.\d%/);
    await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
    await expect(page.getByTestId('index-volume-missing')).toHaveCount(0);
    expect(new Set(reads)).toEqual(new Set([source]));
    await openForecastDetails(page);
    const tip = page.getByRole('tooltip');
    await expect(tip).toContainText('20 日同期量比1.50×');
    if (symbol === 'SPY') await expect(tip).toContainText('390,000 股');
    else {
      // Index sums are not the published day volume, so no quantity is printed.
      await expect(tip).not.toContainText('股');
      await expect(tip).toContainText(symbol === '^SOX' ? '改用 SOXX' : '指數 5 分量');
    }
    if (symbol === '^SOX') await expect(chip).toContainText('以 SOXX 估');
    await info.attach(`${source}.png`, { body: await page.screenshot({ path: info.outputPath(`${source}.png`) }), contentType: 'image/png' });
  });

// The index/ETF estimate route introduced in #1314 must use one and the same source
// for both volume legs. A larger baseline daily ratio proves the percentage is calibrated,
// not simply a change to the words on the old native comparison.
for (const [symbol, source, type] of [['^GSPC','^GSPC','INDEX'],['^IXIC','^IXIC','INDEX'],['^DJI','^DJI','INDEX'],
  ['^SOX','SOXX','ETF'],['SPY','SPY','ETF'],['^NDX','^NDX','INDEX']] as const) {
  test(`${symbol} daily-volume calibration keeps the native same-time ratio`, async ({ page }) => {
    const day='2026-12-08', start=calendar.markets.US.sessions[day].open as number;
    const now=(start+13*300+60)*1000+500;
    await page.clock.install({time:new Date(now)});
    await page.clock.setFixedTime(new Date(now));
    // SOX needs the single authorized extra SOXX daily read; the other symbols
    // reuse their already-open daily chart (NDX must not be calibrated at all).
    await mockDeviceAccount(page);
    await mockSite(page);
    await mockCalendar(page);
    const history=normalHistory('US',day,20_000);
    const baseline=history.at(-1)!.date;
    const daily=yahooChart(source,'1d'), r=daily.chart.result[0]!;
    r.meta.instrumentType=type;
    r.timestamp=history.map(s=>calendar.markets.US.sessions[s.date].open as number);
    const price=history.map(()=>r.meta.regularMarketPrice);
    r.indicators.quote[0]={open:price,high:price,low:price,close:price,
      volume:history.map(s=>s.date===baseline ? 2_808_000 : 2_340_000)};
    const native=yahooVolumeFixture(source,type);
    function yahooVolumeFixture(ticker:string, instrumentType:string) {
      const raw=usForecastBars(ticker,[...history,{date:day,buckets:14,volume:()=>30_000}]);
      raw.chart.result[0]!.meta.instrumentType=instrumentType;
      return raw;
    }
    const dailyReads:string[]=[], reads:string[]=[];
    await page.route('**/functions/v1/market-chart**', route=>{
      const p=new URL(route.request().url()).searchParams, requested=p.get('symbol');
      if (p.get('interval')==='1d' && requested) {
        dailyReads.push(requested);
        if (requested===source) return route.fulfill({json:daily});
      }
      if (p.get('interval')==='5m' && requested) {
        reads.push(requested);
        if(requested===source) return route.fulfill({json:native});
      }
      return route.fallback();
    });
    await page.goto(`./?page=chart&symbol=${encodeURIComponent(symbol)}&tf=1D`);
    const chip=estimateChip(page), calibrated=symbol!=='^NDX';
    await expect(chip).toContainText(calibrated ? '估量較昨 +5.0%' : '估量較昨 +23.3%');
    await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
    await openForecastDetails(page);
    const tip=page.getByRole('tooltip');
    await expect(tip).toContainText('20 日同期量比1.50×');
    if(calibrated) await expect(tip).toContainText('日 K 成交量校正');
    else await expect(tip).not.toContainText('日 K 成交量校正');
    if(symbol==='SPY') await expect(tip).toContainText('基準日日 K 成交量2,808,000 股');
    else await expect(tip).not.toContainText('股');
    if(symbol==='^SOX') {
      await expect(chip).toContainText('以 SOXX 估');
      await expect(tip).toContainText('改用 SOXX');
    }
    expect(new Set(reads)).toEqual(new Set([source]));
    expect(dailyReads.filter(s=>s===source)).toHaveLength(1);
    const beforeAdvance=await page.evaluate(()=>Date.now());
    await page.clock.setSystemTime(new Date(beforeAdvance));
    await page.clock.fastForward('03:00');
    expect(await page.evaluate(()=>Date.now())).toBeGreaterThanOrEqual(beforeAdvance+180_000);
    expect(dailyReads.filter(s=>s===source)).toHaveLength(1);
  });
}
