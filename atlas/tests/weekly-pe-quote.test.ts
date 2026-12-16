import { describe, expect, it } from 'vitest';
import type { CurrentPe } from '../src/fundamentals/peRiver';
import type { BarResult, Quote } from '../src/market-data/MarketDataProvider';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { weeklyPeBasis, weeklyPePrices, weeklyPeQuote } from '../src/ui/financials/weeklyPeQuote';

const time = (date: string) => Date.parse(date) / 1000;
const market = getMarketProfile('ORCL');
const start = time('2026-12-07T00:00:00Z');
const friday = time('2026-12-11T21:00:00Z');
const current: CurrentPe = {
  time: start, pe: 15.2, close: 98.60, eps: 6.48, basis: 'ttm', epsPeriodEnd: '2026-08-31', percentile: 25, premiumPct: -12, median: 17,
};
const snapshot = (asOf: number, price: number): Quote => ({
  symbol: 'ORCL', asOf, price, change: 1, changePercent: 1,
});
const bars = (extra: Partial<BarResult> = {}): BarResult => ({
  asOf: time('2026-12-15T16:00:00Z'),
  bars: [{ time: start, open: 95, high: 100, low: 90, close: current.close, volume: 1 }],
  session: 'regular', source: 'test', delayed: true, adjusted: true, ...extra,
});

describe('C7 weekly P/E provenance', () => {
  it('uses the verified archive trading date, not later retrieval time or a week-start anchor', () => {
    const evidence = weeklyPeQuote(bars({ archive: { status: 'archive', lastDate: '2026-12-11' },
      quote: snapshot(time('2026-12-15T16:00:00Z'), current.close) }), market);
    expect(evidence).toEqual({ time: start, date: '2026-12-11', week: '2026-12-07', completed: true });
    expect(weeklyPeBasis(current, evidence)).toBe('2026/12/11 週收盤 · 近四季 EPS 6.48');
    expect(weeklyPeBasis({ ...current, basis: 'annual' }, evidence)).toContain('年度 EPS 6.48');
  });
  it('observes EPS at the actual shortened-week close rather than the Friday holiday or retrieval', () => {
    const thursday = time('2026-12-24T18:00:00Z');
    const monday = time('2026-12-21T00:00:00Z');
    const result = bars({
      bars: [ { time: monday, open: 95, high: 100, low: 90, close: 98.6, volume: 1 } ],
      archive: { status: 'archive', lastDate: '2026-12-24' },
      quote: snapshot(time('2026-12-28T20:00:00Z'), 98.60),
    });
    const calendar = { sessionForDate: (_market: 'US' | 'TW', date: string) =>
      date === '2026-12-24' ? { open: thursday - 12600, close: thursday, earlyClose: true } : null };
    const evidence = weeklyPeQuote(result, market);
    expect(weeklyPePrices(result, market, evidence, calendar)).toEqual([{ time: monday, close: 98.60, observedAt: thursday }]);
    expect(weeklyPePrices(result, market, evidence, { sessionForDate: () => undefined })).toEqual([{ time: monday, close: 98.60 }]);
  });
  it('does not turn a Friday intraday quote into a final weekly close', () => {
    const provisional = weeklyPeQuote(bars({ quote: snapshot(friday - 60, current.close) }), market);
    expect(weeklyPeBasis(current, provisional)).toBe('2026/12/11 週 K 暫值 · 近四季 EPS 6.48');
    const closed = weeklyPeQuote(bars({ quote: snapshot(friday, current.close) }), market);
    expect(weeklyPeBasis(current, closed)).toContain('2026/12/11 週收盤');
  });
  it('does not attach a newer or different-priced quote, or evidence belonging to a different bar', () => {
    for (const quote of [snapshot(friday, current.close + 1), snapshot(friday + 4 * 86_400, current.close)]) {
      const evidence = weeklyPeQuote(bars({ quote }), market);
      expect(weeklyPeBasis(current, evidence)).toBe('2026/12/07 當週 · 收盤日未確認 · 近四季 EPS 6.48');
    }
    const evidence = weeklyPeQuote(bars({ quote: snapshot(friday, current.close) }), market);
    expect(weeklyPeBasis({ ...current, time: start - 7 * 86_400 }, evidence)).toBe('週 K · 收盤日未確認 · 近四季 EPS 6.48');
  });
});
