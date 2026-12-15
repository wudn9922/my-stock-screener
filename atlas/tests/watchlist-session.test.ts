import { expect, it } from 'vitest';
import { confirmedRegularSessionPoints, sessionPath, sessionSeed, watchlistClosePublication, watchlistPrint } from '../src/ui/watchlistSession';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import type { BarResult, Quote } from '../src/market-data/MarketDataProvider';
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

const unix = (date: string) => Date.parse(date) / 1000;
const usOpen = unix('2026-12-14T14:30:00Z'), usClose = unix('2026-12-14T21:00:00Z');
const usNow = unix('2026-12-15T08:38:00Z');
const usDay = '2026-12-14';
const bounds = { day: usDay, open: usOpen, close: usClose };
const calendar = {
  sessionForDate: (_market: 'TW' | 'US', date: string) => date === usDay
    ? { open: usOpen, close: usClose, earlyClose: false }
    : date === '2026-12-15' ? { open: usOpen + 86400, close: usClose + 86400, earlyClose: false } : null,
};
function usQuote(symbol: string, price: number, asOf: number): Quote {
  return { symbol, price, asOf, change: 1, changePercent: 1, market: getMarketProfile(symbol),
    source: EDGE_YAHOO_SOURCE, dataState: 'delayed', cacheStatus: 'fresh',
    regularSessionPrint: { price, asOf } };
}

it.each([
  { symbol: 'META', seconds: 1, officialClose: 659.14, candleClose: 659.06 },
  { symbol: 'ORCL', seconds: 286, officialClose: 98.60, candleClose: 98.625 },
  { symbol: 'MU', seconds: 1, officialClose: 739.65, candleClose: 738.38 },
  { symbol: 'AVGO', seconds: 1, officialClose: 348.12, candleClose: 348.11 },
  { symbol: 'SPCX', seconds: 0, officialClose: 146.95, candleClose: 146.86 },
])('keeps $symbol closing registration and traded candles separate', ({ symbol, seconds, officialClose, candleClose }) => {
  const stamp = usClose + seconds, quote = usQuote(symbol, officialClose, stamp);
  const daily = { time: usOpen, close: officialClose }, late = watchlistClosePublication(symbol, quote, usNow, daily, calendar);
  const result: BarResult = {
    source: EDGE_YAHOO_SOURCE, dataState: 'delayed', delayed: true, adjusted: true,
    session: 'regular', market: getMarketProfile(symbol),
    yahooRegular5mIdentity: { symbol, currency: 'USD', timezone: 'America/New_York' },
    bars: [usClose - 600, usClose - 300, usClose, usClose + 300].map((time, i) => ({
      time, open: candleClose, high: candleClose, low: candleClose, close: i >= 2 ? officialClose : candleClose,
      volume: i === 2 ? 0 : 400,
    })),
  };
  if (seconds === 0) {
    expect(late).toBeNull();
    expect(watchlistPrint(symbol, quote, usNow, daily.time)).toMatchObject({ time: usClose, price: officialClose });
  } else {
    expect(watchlistPrint(symbol, quote, usNow, daily.time)).toBeNull();
    expect(late).toEqual({ ...bounds, reportedAt: stamp });
  }
  expect(confirmedRegularSessionPoints(symbol, result, bounds, usNow)).toEqual([
    { time: usClose - 300, price: candleClose }, { time: usClose, price: candleClose },
  ]);
  expect(confirmedRegularSessionPoints(symbol, { ...result, bars: result.bars.filter(b => b.time !== usClose - 300) }, bounds, usNow)).toEqual([]);
  expect(confirmedRegularSessionPoints(symbol, { ...result, session: 'extended' }, bounds, usNow)).toEqual([]);
  expect(confirmedRegularSessionPoints(symbol, { ...result, cacheStatus: 'stale' }, bounds, usNow)).toEqual([]);
  expect(confirmedRegularSessionPoints(symbol, { ...result, asOf: usNow + 1 }, bounds, usNow)).toEqual([]);
  expect(confirmedRegularSessionPoints(symbol, { ...result, yahooRegular5mIdentity: undefined }, bounds, usNow)).toEqual([]);
  expect(confirmedRegularSessionPoints(symbol, { ...result, yahooRegular5mIdentity: { ...result.yahooRegular5mIdentity!, symbol: 'OTHER' } }, bounds, usNow)).toEqual([]);
});

it('never uses a mismatched, stale, over-five-minute or next-session timestamp for the close-only path', () => {
  const valid = usQuote('META', 659.14, usClose + 1), daily = { time: usOpen, close: 659.14 };
  const gate = (quote = valid, now = usNow, bar = daily, clock = calendar) => watchlistClosePublication('META', quote, now, bar, clock);
  expect(gate()).not.toBeNull();
  expect(gate({ ...valid, symbol: 'MU' })).toBeNull();
  expect(gate({ ...valid, cacheStatus: 'stale' })).toBeNull();
  expect(gate({ ...valid, source: 'unverified' })).toBeNull();
  expect(gate({ ...valid, market: { ...getMarketProfile('META'), currency: 'TWD' } })).toBeNull();
  expect(gate({ ...valid, regularSessionPrint: undefined })).toBeNull();
  expect(gate({ ...valid, extended: { post: { price: 659.14, asOf: usClose + 1 } } })).toBeNull();
  expect(gate(valid, usClose)).toBeNull();
  expect(gate(valid, usOpen + 86400)).toBeNull();
  expect(gate(valid, usNow, { ...daily, time: usOpen - 86400 })).toBeNull();
  expect(gate(valid, usNow, { ...daily, close: daily.close + 0.01 })).toBeNull();
  expect(gate(usQuote('META', daily.close, usClose + 301))).toBeNull();
  expect(watchlistClosePublication('META', valid, usNow, daily, { sessionForDate: () => undefined })).toBeNull();
});

it('uses the real early close: a small close delay can qualify, a later normal-session stamp cannot', () => {
  const early = usClose - 3 * 3600;
  const clock = { sessionForDate: (m: 'TW' | 'US', d: string) => d === usDay
    ? { open: usOpen, close: early, earlyClose: true } : calendar.sessionForDate(m, d) };
  const daily = { time: usOpen, close: 100 };
  expect(watchlistClosePublication('META', usQuote('META', 100, early + 60), usNow, daily, clock)?.close).toBe(early);
  expect(watchlistClosePublication('META', usQuote('META', 100, usClose), usNow, daily, clock)).toBeNull();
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
