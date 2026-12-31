import { readFileSync } from 'node:fs';
import type { Page } from '@playwright/test';
import { yahooChart } from './mocks';

type Session = { open: number; close: number; earlyClose: boolean };
type Series = { date: string; buckets: number; volume: (slot: number) => number };
export const fixtureCalendar = JSON.parse(readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8')) as {
  markets: Record<'TW'|'US', { sessions: Record<string, Session> }>;
};
export const mockForecastCalendar = (page: Page) =>
  page.route('**/report/market-calendar.json', route => route.fulfill({ json: fixtureCalendar }));
const schedule = (market: 'TW'|'US', date: string) => fixtureCalendar.markets[market].sessions[date]!;
export function normalHistory(market: 'TW'|'US', date: string, perBar: number): Series[] {
  return Object.keys(fixtureCalendar.markets[market].sessions).filter(d => d < date).sort().slice(-25)
    .map(d => ({ date: d, buckets: (schedule(market, d).close - schedule(market, d).open) / 300, volume: () => perBar }));
}

/** Synthetic authorized payload: historical and current quantities are already native regular-lot shares. */
export async function mockTwForecast(page: Page, symbol: string, day: string, asOf: number,
  buckets: number, volume: number, historyPerBar = 20_000) {
  const requests: string[] = [];
  const open = schedule('TW', day).open;
  const rows = [...normalHistory('TW', day, historyPerBar), { date: day, buckets, volume: () => volume }];
  const bars = rows.flatMap(s => Array.from({ length: s.buckets }, (_, i) => ({
    time: schedule('TW', s.date).open + i * 300, volume: s.volume(i),
  })));
  await page.route('**/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('volumeProfile') !== 'fugle-5m-v1' || params.get('symbol') !== symbol) return route.fallback();
    requests.push(symbol);
    return route.fulfill({ headers: { 'Cache-Control': 'private, no-store' }, json: {
      version: 1, source: 'fugle-tw-regular-lot-5m', symbol, date: day, asOf,
      completedThrough: buckets ? open + buckets * 300 : null, unit: 'shares', bars,
    } });
  });
  return requests;
}

/** The same authorized shape for an index: market-wide money per five minutes, in TWD. */
export async function mockIndexTurnover(page: Page, symbol: '^TWII'|'^TWOII', day: string, asOf: number, buckets: number,
  perBar: number, historyPerBar: number) {
  const rows = [...normalHistory('TW', day, historyPerBar), { date: day, buckets, volume: () => perBar }];
  await page.route('**/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('volumeProfile') !== 'fugle-index-5m-v1' || params.get('symbol') !== symbol) return route.fallback();
    return route.fulfill({ headers: { 'Cache-Control': 'private, no-store' }, json: {
      version: 1, source: 'fugle-index-5m', metric: 'turnover', unit: 'TWD', symbol, date: day, asOf,
      completedThrough: schedule('TW', day).open + buckets * 300,
      bars: rows.flatMap(s => Array.from({ length: s.buckets }, (_, i) => ({ time: schedule('TW', s.date).open + i * 300, turnover: s.volume(i) }))),
    } });
  });
}

/** Yahoo-shaped US 5m fixture with an explicit, exchange-local session and bar START stamps. */
export function usForecastBars(symbol: string, sessions: Series[]) {
  const raw = yahooChart(symbol, '5m');
  const r = raw.chart.result[0]!;
  const today = sessions.at(-1)!, t = schedule('US', today.date);
  r.timestamp = sessions.flatMap(s => Array.from({ length: s.buckets }, (_, i) => schedule('US', s.date).open + i * 300));
  const volume = sessions.flatMap(s => Array.from({ length: s.buckets }, (_, i) => s.volume(i)));
  const close = r.meta.regularMarketPrice;
  r.indicators.quote[0] = { open: r.timestamp.map(() => close), high: r.timestamp.map(() => close),
    low: r.timestamp.map(() => close), close: r.timestamp.map(() => close), volume };
  Object.assign(r.meta, { range:'1mo', regularMarketTime: r.timestamp.at(-1),
    currentTradingPeriod: { regular: { start: t.open, end: t.close } } });
  return raw;
}
