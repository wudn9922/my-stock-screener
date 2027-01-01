import { expect, it } from 'vitest';
import { sessionPath, sessionSeed, watchlistPrint } from '../src/ui/watchlistSession';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import type { Quote } from '../src/market-data/MarketDataProvider';
import { EDGE_YAHOO_SOURCE } from '../src/market-data/YahooSource';
const t = Date.parse('2026-12-11T02:00:00Z') / 1000,
  open = t - 3600,
  day = '2026-12-11',
  close = open + 16200;
const quote: Quote = {
  symbol: '1783.TW',
  price: 33,
  asOf: t,
  source: EDGE_YAHOO_SOURCE,
  dataState: 'delayed',
  change: 1,
  changePercent: 3,
};
it('distinguishes a genuine Taiwan print from a daily bucket, stale or future data', () => {
  expect(watchlistPrint('1783.TW', quote, t, open)).toMatchObject({ price: 33, day });
  for (const invalid of [quote, { ...quote, asOf: t + 1 }, { ...quote, cacheStatus: 'stale' as const }])
    expect(watchlistPrint('1783.TW', invalid, t, invalid === quote ? t : open)).toBeNull();
  expect(watchlistPrint('OTHER', quote, t, open)).toBeNull();
});
it('seeds only completed traded session bars, then replaces duplicate timestamps with observed prices', () => {
  const bars = [-300, 0, 300, 600, 900, 1050].map((offset, i) => ({
    time: open + offset,
    open: 20,
    high: 23,
    low: 19,
    close: 21,
    volume: i === 2 ? 0 : 10,
  }));
  const seed = sessionSeed(bars, { day, open, close }, open + 905);
  expect(seed).toEqual([
    { time: open + 300, price: 21 },
    { time: open + 900, price: 21 },
  ]);
  const base = sessionPath(seed, [], { day, open, close }),
    updated = sessionPath(
      seed,
      [
        { time: open + 900, price: 22 },
        { time: open + 965, price: 19 },
      ],
      { day, open, close },
    );
  expect(updated.line).not.toBe(base.line);
  expect(updated.line.split(' ')).toHaveLength(3);
  expect(updated.trend).toBe(-2);
  expect(sessionPath([], [{ time: open - 1, price: 10 }], { day, open, close }).line).toBe('');
});

it('counts only distinct valid trade times; a duplicate quote and seed do not make a line', () => {
  const bounds = { day, open, close };
  const first = { time: open + 300, price: 12 };
  expect(sessionPath([], [], bounds).count).toBe(0);
  expect(sessionPath([first, { time: open + 299, price: NaN }], [first], bounds).count).toBe(1);
  expect(sessionPath([first], [{ time: open + 301, price: 12 }], bounds).count).toBe(2);
});

const unix = (date: string) => Date.parse(date) / 1000;
const usOpen = unix('2026-12-14T14:30:00Z'), usClose = unix('2026-12-14T21:00:00Z');
const usNow = unix('2026-12-15T08:38:00Z');
const usDay = '2026-12-14';
function usQuote(symbol: string, price: number, asOf: number): Quote {
  return { symbol, price, asOf, change: 1, changePercent: 1, market: getMarketProfile(symbol),
    source: EDGE_YAHOO_SOURCE, dataState: 'delayed', cacheStatus: 'fresh',
    regularSessionPrint: { price, asOf } };
}

it.each([
  { symbol: 'META', seconds: 1 }, { symbol: 'ORCL', seconds: 286 }, { symbol: 'SPCX', seconds: 0 }, { symbol: 'MU', seconds: -1800 },
])('drops the intraday line of $symbol after the close, whatever time the source stamped', ({ symbol, seconds }) => {
  const quote = usQuote(symbol, 100, usClose + seconds);
  for (const now of [Math.max(usClose, quote.asOf), usClose + 3600, usNow, usOpen + 86400 + 60])
    expect(watchlistPrint(symbol, quote, now, usOpen)).toBeNull();
});

it('keeps the intraday line until the bell for both markets', () => {
  const trade = usClose - 60;
  expect(watchlistPrint('META', usQuote('META', 100, trade), usClose - 1, usOpen)).toMatchObject({ day: usDay, time: trade, close: usClose });
  expect(watchlistPrint('META', usQuote('META', 100, trade), usClose, usOpen)).toBeNull();
  const last = { ...quote, asOf: close - 360 }; // An illiquid stock whose last trade was at 13:24.
  expect(watchlistPrint('1783.TW', last, close - 1, open)).toMatchObject({ day, time: close - 360 });
  for (const now of [close, close + 12 * 3600]) expect(watchlistPrint('1783.TW', last, now, open)).toBeNull();
});

it('reports five-minute identity only when the real Yahoo symbol, USD and exchange timezone are explicit', () => {
  const packet = (meta: { symbol: string; currency?: string; exchangeTimezoneName?: string }) => ({
    chart: { error: null, result: [{
      meta: { ...meta, instrumentType: 'EQUITY', dataGranularity: '5m' },
      timestamp: [usClose - 600, usClose - 300],
      indicators: { quote: [{ open: [100, 100.2], high: [100.1, 100.3], low: [99, 100.1], close: [100, 100.2], volume: [10, 20] }] },
    }] },
  });
  const meta = { symbol: 'META', currency: 'USD', exchangeTimezoneName: 'America/New_York' };
  const raw = normalizeYahooResponse(packet(meta), usNow, '5m', 'META');
  expect(raw.yahooRegular5mIdentity).toEqual({ symbol: 'META', currency: 'USD', timezone: 'America/New_York' });
  const missing = normalizeYahooResponse(packet({ ...meta, currency: undefined }), usNow, '5m', 'META');
  expect(missing.yahooRegular5mIdentity).toBeUndefined();
  expect(missing.bars).toEqual(raw.bars); // Existing data consumers are unaffected.
  expect(normalizeYahooResponse(packet({ ...meta, exchangeTimezoneName: 'UTC' }), usNow, '5m', 'META').yahooRegular5mIdentity).toBeUndefined();
  expect(() => normalizeYahooResponse(packet({ ...meta, currency: 'CAD' }), usNow, '5m', 'META')).toThrow(/USD/);
  expect(() => normalizeYahooResponse(packet({ ...meta, symbol: 'MU' }), usNow, '5m', 'META')).toThrow(/mismatch/);
});
