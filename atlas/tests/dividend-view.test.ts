import { describe, expect, it } from 'vitest';
import type { Bar } from '../src/market-data/MarketDataProvider';
import type { ChartAction } from '../src/chart/CorporateEventRail';
import { restoreDividends } from '../src/chart/dividendView';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { aggregateBars } from '../src/market-data/StaticSeriesProvider';

const tw = getMarketProfile('2412.TW');
const at = (day: string) => Date.parse(day + 'T09:00:00+08:00') / 1000;
const bar = (day: string, close: number, open = close): Bar =>
  ({ time: at(day), open, high: Math.max(open, close) + 1, low: Math.min(open, close) - 1, close, volume: 1000 });
const cash = (day: string, value: number): ChartAction => ({ type: 'dividend', time: at(day), value });
// Wed 2026-07-08 closes 100; Thu goes ex 5 and opens flat at 95.
const daily = [bar('2026-07-01', 98), bar('2026-07-06', 98), bar('2026-07-07', 99), bar('2026-07-08', 100), bar('2026-07-09', 95), bar('2026-07-10', 96), bar('2026-07-13', 97)];

describe('dividend-restored candles', () => {
  it('removes the ex-dividend gap, keeps the traded price from the ex-date on and never edits its input', () => {
    const before = structuredClone(daily);
    const shown = restoreDividends(daily, [cash('2026-07-09', 5)], '1D', tw);
    expect(shown[3]!.close).toBeCloseTo(95);
    expect(shown[0]!.low).toBeCloseTo(97 * .95);
    expect(shown.slice(4)).toEqual(daily.slice(4));
    expect(shown.map(b => [b.time, b.volume])).toEqual(daily.map(b => [b.time, b.volume]));
    expect(daily).toEqual(before);
  });
  it('compounds several payouts, adds a same-day special and ignores splits, future dates and dates before the history', () => {
    const shown = restoreDividends(daily, [
      cash('2026-07-07', 2), cash('2026-07-09', 3), cash('2026-07-09', 2), cash('2026-06-01', 9), cash('2026-12-31', 9),
      { type: 'split', time: at('2026-07-08'), value: 2 },
    ], '1D', tw);
    expect(shown[1]!.close).toBeCloseTo(98 * (1 - 2 / 98) * .95);
    expect(shown[2]!.close).toBeCloseTo(99 * .95);
    expect(shown.at(-1)).toEqual(daily.at(-1));
    expect(restoreDividends(daily, [cash('2026-06-01', 9)], '1D', tw)).toBe(daily);
    // A payout as large as the price is bad data, not a zero or negative candle.
    expect(restoreDividends(daily, [cash('2026-07-09', 100)], '1D', tw)).toBe(daily);
  });
  it.each(['1W', '1M'] as const)('builds the %s candle that contains the ex-date from restored days', timeframe => {
    const bars = aggregateBars(daily, timeframe, tw);
    const actions = [cash('2026-07-09', 5)];
    const expected = aggregateBars(restoreDividends(daily, actions, '1D', tw), timeframe, tw);
    const shown = restoreDividends(bars, actions, timeframe, tw, daily);
    shown.forEach((b, i) => {
      for (const key of ['open', 'high', 'low', 'close', 'volume'] as const) expect(b[key]).toBeCloseTo(expected[i]![key]);
      expect(b.time).toBe(bars[i]!.time);
    });
  });
  it('keeps the live price of the current week when its daily rows lag', () => {
    const bars = aggregateBars(daily.slice(0, 6), '1W', tw);
    bars.at(-1)!.close = 99;
    const last = restoreDividends(bars, [cash('2026-07-09', 5)], '1W', tw, daily.slice(0, 5)).at(-1)!;
    expect(last.close).toBe(99);
    expect(last.high).toBeGreaterThanOrEqual(99);
  });
  it('uses the previous period close for years older than the daily history', () => {
    const bars = aggregateBars(daily, '1W', tw);
    const shown = restoreDividends(bars, [cash('2026-07-09', 5)], '1W', tw);
    expect(shown[0]!.close).toBeCloseTo(98 * (1 - 5 / 98));
    expect(shown.slice(1)).toEqual(bars.slice(1));
  });
  it('lowers every intraday bar before the ex-date session', () => {
    const minute = (day: string, clock: string, close: number): Bar => ({ ...bar(day, close), time: Date.parse(`${day}T${clock}:00+08:00`) / 1000 });
    const rows = [minute('2026-07-08', '09:00', 99), minute('2026-07-08', '13:25', 100), minute('2026-07-09', '09:00', 95)];
    expect(restoreDividends(rows, [cash('2026-07-09', 5)], '5m', tw).map(b => b.close)).toEqual([99 * .95, 95, 95]);
  });
});
