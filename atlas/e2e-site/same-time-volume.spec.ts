import { expectInspectionVolume } from '../e2e-support/inspection-format';
import { inspectCandle } from '../e2e-support/inspect-candle';
import { test } from '../e2e-support/test';
import { readFileSync } from 'node:fs';
import { expect, type Page } from '@playwright/test';
import { mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { dailyBars, mockSite, yahooChart } from './mocks';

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
  await page.goto(`./?page=chart&symbol=${encodeURIComponent(symbol)}&tf=${conflict ? '5m' : '1D'}`);
  await expect(page.getByTestId('ohlc-header')).not.toBeEmpty();
  return intraday;
}

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

test('late 5m data reports the actual lag without comparing a partial candle', async ({ page }) => {
  await chart(page, '2317.TW', [
    { date: '2026-10-07', buckets: 54, volume: () => 1000 },
    { date: '2026-10-08', buckets: 44, volume: () => 1350 },
  ], undefined, undefined, new Date('2026-10-08T04:57:00Z'));
  await expect(page.getByTestId('same-time-volume')).toHaveAttribute('title', /開盤至 12:40.*資料約延遲 17 分鐘/);
  await page.getByTestId('stock-tab-volume').click();
  await expect(page.getByRole('region', { name: '前一交易日同時間量比' })).toContainText('資料約延遲 17 分鐘');
});

test('the volume legend shows today’s volume against the previous session at the same time', async ({ page }) => {
  const intraday = await chart(page, '2330.TW', [
    { date: '2026-10-07', buckets: 54, volume: () => 1000 },
    { date: '2026-10-08', buckets: 18, volume: () => 1350 },
  ]);
  await expect(page.getByTestId('same-time-volume')).toHaveText('量比(同時間)1.35×');
  await expect(page.getByTestId('same-time-volume')).toHaveAttribute('title', /開盤至 10:30.*24,300 股.*18,000 股/);
  expect(intraday).toEqual(['2330.TW']);
  for (const tf of ['1W','1M','5m']) {
    await page.getByRole('button', { name: '週期 ' + tf, exact: true }).click();
    await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
  }
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(page.getByTestId('same-time-volume')).toHaveText('量比(同時間)1.35×');
  await page.getByTestId('stock-tab-volume').click();
  const panel = page.getByRole('region', { name: '前一交易日同時間量比' });
  await expect(panel).toContainText('本次 24 張 · 前次 18 張');
  await expect(panel.getByText('24 張', { exact: true })).toHaveAttribute('title', '24,300 股');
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
  await expect(legend.locator('.indicator-name')).toHaveText('來源量（口徑待確認）');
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
  await expect(legend.locator('.indicator-name')).toHaveText('來源量（口徑待確認）');
  const comparison = page.getByTestId('same-time-volume');
  await expect(comparison).toHaveText('量比(同時間)1.20×');
  await expect(comparison).toHaveAttribute('title', /累計 2,160 單位，.*同時段 1,800 單位/);
  await expect(comparison).not.toHaveAttribute('title', /[\d,]+ [股張]/);
});

test('an unreconstructed ^TWII daily source quantity and its tooltip do not guess shares or lots', async ({ page }) => {
  await chart(page, '^TWII', twii(100_000), 4_723_000);
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveText('4,723,000 單位');
  await expect(page.locator('[data-legacy-volume] .indicator-name')).toHaveText('來源量（口徑待確認）');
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
  await expect(page.getByTestId('ohlc-header')).toBeHidden();
  await expect(page.getByTestId('ohlc-header')).toContainText('10:25 量柱與同場累計量不符，疑似來源異常，保留原量');
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveText('7,808 張');
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveAttribute('title', /7,808,089 股/);
  await expect(page.getByTestId('same-time-volume-unverified')).toHaveCount(0);
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(page.getByTestId('same-time-volume-unverified')).toBeVisible();
  await page.getByTestId('stock-tab-volume').click();
  await expect(page.getByRole('region', { name:'前一交易日同時間量比' })).toContainText(
    '2026-10-08 分 K 加總與同場累計不符，保留原量，不計該日同時間量比');
});

for (const priorDayAvailable of [true, false]) test(`US same-time volume respects the actual prior session (available: ${priorDayAvailable})`, async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-07T14:46:00Z'));
  await mockSite(page);
  await mockCalendar(page);
  const present = [
    { date: '2026-12-03', buckets: 3, volume: () => 100 },
    ...(priorDayAvailable ? [{ date: '2026-12-04', buckets: 3, volume: () => 200 }] : []),
    { date: '2026-12-07', buckets: 3, volume: () => 200 },
  ];
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('symbol') !== 'AAPL' || url.searchParams.get('interval') !== '5m') return route.fallback();
    return route.fulfill({ json: fiveMinute('AAPL', present) });
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=5m');
  await expect(page.getByTestId('ohlc-header')).not.toBeEmpty();
  const chip = page.getByTestId('same-time-volume');
  await expect(chip).toHaveCount(0);
  await expect(page.getByTestId('same-time-volume-unverified')).toHaveCount(0);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  if (priorDayAvailable) {
    await expect(chip).toHaveText('量比(同時間)1.00×');
    await expect(chip).toHaveAttribute('title', /前一交易日 2026-12-04/);
  } else {
    await expect(chip).toHaveCount(0);
  }
  await page.getByTestId('stock-tab-volume').click();
  const panel = page.getByRole('region', { name: '前一交易日同時間量比' });
  if (priorDayAvailable) {
    await expect(panel).toContainText('1.00 倍');
    await expect(panel).toContainText('2026-12-04');
  } else {
    await expect(panel).toContainText('前一交易日 2026-12-04 缺少 5 分鐘資料');
    await expect(panel).not.toContainText('2.00 倍');
    await page.getByTestId('stock-tab-chart').click();
    await expect(page.getByTestId('ohlc-header')).not.toBeEmpty();
    await expect(chip).toHaveCount(0);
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
  await expect(page.getByTestId('same-time-volume-unverified')).toHaveCount(0);
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(page.getByTestId('same-time-volume-unverified')).toBeVisible();
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
  await page.getByTestId('stock-tab-volume').click();
  await expect(page.getByRole('region', {name:'前一交易日同時間量比'})).toContainText('2026-12-08 分 K 加總與同場累計不符');

  // A new response knows only today's total; yesterday's unchanged contradictory bars
  // are now the denominator. Reloading through the normal signed-in chart must keep the evidence.
  nextSession = true;
  await page.clock.setFixedTime(new Date((start + 86400 + 4600) * 1000));
  await page.goto('./?page=chart&symbol=NVDA&tf=5m');
  await expectInspectionVolume(page, page.locator('[data-legacy-volume] [data-volume-value]'), '3,000,000 股', '300萬股');
  await expect(page.getByTestId('same-time-volume-unverified')).toHaveCount(0);
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(page.getByTestId('same-time-volume-unverified')).toBeVisible();
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
  await page.getByTestId('stock-tab-volume').click();
  await expect(page.getByRole('region', {name:'前一交易日同時間量比'})).toContainText('2026-12-08 分 K 加總與同場累計不符');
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
    const payload = fiveMinute('NVDA', [
      { date: '2026-12-07', buckets: 4, volume: () => 1000 },
      { date: '2026-12-08', buckets: reconciled ? 4 : 3, volume: () => 1500 },
    ]);
    Object.assign(payload.chart.result[0]!.meta, { currency: 'USD', exchangeTimezoneName: 'America/New_York',
      instrumentType: 'EQUITY', dataGranularity: '5m', regularMarketTime: start + (reconciled ? 1200 : 900),
      regularMarketVolume: reconciled ? 6000 : 4000, currentTradingPeriod: { regular: { start, end: start + 390 * 60 } } });
    return route.fulfill({ json: payload });
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(page.getByTestId('same-time-volume-unverified')).toBeVisible();
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);

  reconciled = true;
  await page.clock.setFixedTime(new Date((start + 1220) * 1000));
  await page.reload();
  await expect(page.getByTestId('same-time-volume')).toContainText('1.50×');
  await expect(page.getByTestId('same-time-volume-unverified')).toHaveCount(0);
  await page.getByTestId('stock-tab-volume').click();
  await expect(page.getByRole('region', { name: '前一交易日同時間量比' })).toContainText('1.50');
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
  await expect(page.getByTestId('same-time-volume-unverified')).toBeVisible();
  reconciled = true;
  await page.clock.setFixedTime(new Date((close + 310) * 1000));
  await page.reload();
  const chip = page.getByTestId('same-time-volume');
  await expect(chip).toHaveText('量比(同時間)1.00×');
  await expect(chip).toHaveAttribute('title', /開盤至 13:00.*累計 4,200 股.*同時段 4,200 股/);
  await expect(page.getByTestId('same-time-volume-unverified')).toHaveCount(0);
});

test('background tabs do not request further same-time volume bars', async ({ page }) => {
  const requests = await chart(page, '2330.TW', [
    { date: '2026-10-07', buckets: 54, volume: () => 1000 },
    { date: '2026-10-08', buckets: 18, volume: () => 1350 },
  ]);
  await page.getByTestId('stock-tab-volume').click();
  await expect(page.getByRole('region', { name: '前一交易日同時間量比' })).toContainText('本次 24 張');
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
  const start = Date.parse('2026-12-11T14:30:00Z') / 1000;
  await page.clock.setFixedTime(new Date('2026-12-11T21:15:00Z'));
  await mockSite(page);
  await mockCalendar(page);
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const p = new URL(route.request().url()).searchParams;
    if (p.get('symbol') !== 'NVDA') return route.fallback();
    if (p.get('interval') === '5m') {
      const payload = fiveMinute('NVDA', [
        { date: '2026-12-10', buckets: 78, volume: () => 1_000_000 },
        { date: '2026-12-11', buckets: 78, volume: i => i === 13 ? 205_352_208 : 1_000_000 },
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
  await expect(page.getByTestId('same-time-volume-unverified')).toHaveText('全日成交量待確認');
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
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
