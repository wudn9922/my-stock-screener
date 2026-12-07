import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { dailyBars, mockSite, yahooChart } from './mocks';

// Thursday 2026-10-08 10:32 in Taipei: the fixture's last daily bar is today's, the session is open.
const NOW = new Date('2026-10-08T02:32:00Z');
const open = (date: string) => Date.parse(`${date}T01:00:00Z`) / 1000;
type Session = { date: string; buckets: number; volume: (i: number) => number };

/** Yahoo-shaped 5m payload for the given Taiwan sessions (synthetic). */
function fiveMinute(symbol: string, sessions: Session[]) {
  const payload = yahooChart(symbol, '5m');
  const data = payload.chart.result[0]!;
  const timestamp: number[] = [], volume: number[] = [];
  for (const s of sessions) for (let i = 0; i < s.buckets; i++) {
    timestamp.push(open(s.date) + i * 300);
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

async function chart(page: Page, symbol: string, sessions: Session[], todayDailyVolume?: number, conflict?: { session:number; suspectAt:number | null }, now = NOW) {
  await page.clock.install({ time: now });
  await mockSite(page);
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
    if (todayDailyVolume !== undefined) volume[volume.length - 1] = todayDailyVolume;
    return route.fulfill({ json: payload });
  });
  await page.goto(`./?page=chart&symbol=${encodeURIComponent(symbol)}&tf=${conflict ? '5m' : '1D'}`);
  await expect(page.getByTestId('ohlc-header')).not.toBeEmpty();
  return intraday;
}

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

test('the volume legend shows today’s volume against the previous session at the same time', async ({ page }) => {
  const intraday = await chart(page, '2330.TW', [
    { date: '2026-10-07', buckets: 54, volume: () => 1000 },
    { date: '2026-10-08', buckets: 18, volume: () => 1350 },
  ]);
  await expect(page.getByTestId('same-time-volume')).toHaveText('量比(同時間)1.35×');
  await expect(page.getByTestId('same-time-volume')).toHaveAttribute('title', /開盤至 10:30.*24,300 股.*18,000 股/);
  expect(intraday).toEqual(['2330.TW']);
  await page.getByTestId('stock-tab-volume').click();
  const panel = page.getByRole('region', { name: '前一交易日同時間量比' });
  await expect(panel).toContainText('本次 24 張 · 前次 18 張');
  await expect(panel.getByText('24 張', { exact: true })).toHaveAttribute('title', '24,300 股');
});

const history = dailyBars('^TWII');
const daily = (date: string) => history.find((bar) => new Date(bar.time * 1000).toISOString().startsWith(date))!.volume;
const twii = (today: number): Session[] => [
  { date: '2026-10-06', buckets: 54, volume: () => daily('2026-10-06') / 54 },
  { date: '2026-10-07', buckets: 54, volume: () => daily('2026-10-07') / 54 },
  { date: '2026-10-08', buckets: 18, volume: () => today },
];

test('a live ^TWII bar without source volume takes the verified 5m volume', async ({ page }) => {
  await chart(page, '^TWII', twii(100_000), 0);
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveText('1,800 張');
  await expect(page.getByTestId('index-volume-missing')).toHaveCount(0);
  await expect(page.getByTestId('same-time-volume')).toBeVisible();
});

test('a live ^TWII bar says so when no same-unit intraday volume exists, with no ratio', async ({ page }) => {
  await chart(page, '^TWII', twii(0), 0);
  const missing = page.getByTestId('index-volume-missing');
  await expect(missing).toHaveText('今日量：盤中來源未提供');
  await expect(missing).toHaveAttribute('title', /台灣交易所 MIS/);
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
  await expect(page.getByTestId('ohlc-header')).toContainText('10:25 量柱與同場累計量不符，疑似來源異常，保留原量');
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveText('7,808 張');
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveAttribute('title', /7,808,089 股/);
  await expect(page.getByTestId('same-time-volume-unverified')).toBeVisible();
  await page.getByTestId('stock-tab-volume').click();
  await expect(page.getByRole('region', { name:'前一交易日同時間量比' })).toContainText(
    '2026-10-08 分 K 加總與同場累計不符，保留原量，不計該日同時間量比');
});
