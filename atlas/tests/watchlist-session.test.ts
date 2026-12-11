import { expect, it } from 'vitest';
import { sessionPath, sessionSeed, watchlistPrint } from '../src/ui/watchlistSession';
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
