import type { Page } from '@playwright/test';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';
import { mockMarketLogin } from './account-fixture';
import { buildReport, mockSite, yahooChart } from './mocks';

/** Synthetic public Friday archive + Monday authenticated close, observed Tuesday at 13:00 Taipei. */
export async function mockIndexDataDays(page: Page, signedIn: boolean, hasPrint = true) {
  const stamp = (s: string) => Date.parse(s) / 1000;
  const now = new Date('2026-12-22T13:00:00+08:00');
  await page.clock.setFixedTime(now);
  if (signedIn) await mockMarketLogin(page);
  const report = buildReport(2);
  Object.assign(report, { reportDate: '2026-12-21', generatedAt: '2026-12-21T09:00:00Z' });
  type Entry = { symbol: string; asOf: string; close: number; changePct: number; maList: number[] };
  const entries = (report.markets as { key: string; indices: Entry[] }[]).find(m => m.key === 'us')!.indices;
  const closes = new Map(entries.map((entry, index) => {
    const close = 6000 + 500 * index;
    Object.assign(entry, { asOf: '2026-12-18', close, changePct: -1,
      maValues: Object.fromEntries(entry.maList.map((period, i) => [period, close * (0.99 - 0.01 * i)])) });
    return [entry.symbol, close] as const;
  }));
  await mockSite(page, { report });
  const dates = Array.from({ length: 75 }, (_, offset) => new Date(Date.UTC(2026, 11, 18 - 74 + offset)))
    .filter(d => d.getUTCDay() !== 0 && d.getUTCDay() !== 6).map(d => d.toISOString().slice(0, 10));
  function csv(close: number) {
    return 'Date,Open,High,Low,Close,Volume\n' + dates.map((d, i) => {
      const remaining = dates.length - 1 - i;
      const c = close - 4 * remaining + Math.round(35 * Math.sin(remaining / 4));
      return `${d},${c - 4},${c + 12},${c - 12},${c},1000000`;
    }).join('\n') + '\n';
  }
  await page.route('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/**', route => {
    const path = decodeURIComponent(decodeURIComponent(new URL(route.request().url()).pathname));
    for (const [symbol, price] of closes) {
      if (path.endsWith(`/index/us/${symbol}.json`)) return route.fulfill({ json: archiveIndexFixture(symbol, { 2026: csv(price) }) });
      if (path.endsWith(`/us/${symbol}/2026.csv`)) return route.fulfill({ contentType: 'text/csv', body: csv(price) });
    }
    return route.fallback();
  });
  const session = (open: string, end: string) => ({ open: stamp(open), close: stamp(end), earlyClose: false });
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: {
    version: 1, generatedAt: '2026-12-21T22:00:00Z', validFrom: '2026-12-18', validTo: '2026-12-22',
    markets: { US: { timezone: 'America/New_York', sessions: {
      '2026-12-18': session('2026-12-18T14:30:00Z', '2026-12-18T21:00:00Z'),
      '2026-12-21': session('2026-12-21T14:30:00Z', '2026-12-21T21:00:00Z'),
    } },
      TW: { timezone: 'Asia/Taipei', sessions: { '2026-12-21': session('2026-12-21T01:00:00Z', '2026-12-21T05:30:00Z') } } },
  } }));
  let requests = 0;
  await page.route('**/functions/v1/market-chart?**', route => {
    const query = new URL(route.request().url()).searchParams.get('quotes');
    if (!query) return route.fallback();
    requests++;
    const result = Object.fromEntries(query.split(',').filter(symbol => closes.has(symbol)).map(symbol => {
      const history = yahooChart(symbol, '1d');
      const r = history.chart.result[0]!, friday = closes.get(symbol)!, monday = friday * 1.02;
      r.timestamp = ['2026-12-18T14:30:00Z', '2026-12-21T14:30:00Z'].map(stamp);
      Object.assign(r.meta, { regularMarketTime: stamp('2026-12-21T21:00:00Z'), regularMarketPrice: monday, chartPreviousClose: friday });
      if (!hasPrint) Reflect.deleteProperty(r.meta, 'regularMarketTime'); // daily rows, no print timestamp
      r.indicators.quote = [{ open: [friday - 4, friday + 20], high: [friday + 12, monday + 10], low: [friday - 12, friday + 10],
        close: [friday, monday], volume: [1_000_000, 1_200_000] }];
      return [symbol, history];
    }));
    return route.fulfill({ json: { asOf: now.getTime() / 1000, results: result, errors: {} } });
  });
  return { closes, batchRequests: () => requests };
}
