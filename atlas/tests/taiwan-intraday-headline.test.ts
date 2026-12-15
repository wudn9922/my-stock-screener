import { describe, expect, it } from 'vitest';
import type { BarResult, Quote } from '../src/market-data/MarketDataProvider';
import { retainTaiwanPrint, taiwanIntradayHeadline } from '../src/market-data/taiwanIntradayHeadline';
import { formatHeaderChange } from '../src/ui/format';

const symbol = '2330.TW';
const t = Date.parse('2026-12-15T09:00:00+08:00') / 1000;
const series: BarResult = {
  bars: [{ time: t, open: 1995, high: 2000, low: 1995, close: 2000, volume: 1500 }],
  source: '富果即時', session: 'regular', delayed: false, adjusted: false, asOf: t + 50,
  realtime: { kind: 'fugle', formingAt: t, observedAt: t + 40, crossVerified: true, comparableShares: false },
};
function print(price: number, asOf: number, dataState: Quote['dataState'] = 'live'): Quote {
  return { symbol, price, asOf, dataState, retrievedAt: Math.max(t + 53, asOf), change: price - 1990,
    changePercent: (price / 1990 - 1) * 100, regularSessionPrint: { price, asOf } };
}

describe('Taiwan intraday paired headline and candle', () => {
  it.each(['5m', '15m', '30m', '1H'] as const)('uses the verified newer print in the same %s bar without changing raw OHLCV', (tf) => {
    const updated = print(2005, t + 44);
    const view = taiwanIntradayHeadline(symbol, tf, series, [updated, print(2010, t + 23, 'delayed')])!;
    expect(view).toMatchObject({ price: 2005, change: 15, changePercent: updated.changePercent, live: true });
    expect(view.status).toContain('成交於 09:00:44 台北');
    expect(view.chart.bars).toEqual([{ time: t, open: 1995, high: 2005, low: 1995, close: 2005, volume: 1500 }]);
    expect(series.bars[0]!.close).toBe(2000);
  });

  it('keeps the realtime close over a delayed print within an unorderable bucket', () => {
    const view = taiwanIntradayHeadline(symbol, '5m', series, [print(2005, t + 23, 'delayed')])!;
    expect(view.chart).toBe(series);
    expect(view).toMatchObject({ price: 2000, change: 10, live: true });
    expect(view.status).toContain('讀取於 09:00:40 台北');
  });

  it('does not synthesize a candle for a later bucket', () => {
    const view = taiwanIntradayHeadline(symbol, '5m', series, [print(2005, t + 300)])!;
    expect(view.price).toBe(2005);
    expect(view.chart).toBe(series);
  });

  it('does not rewrite a completed earlier candle when the verified print comes from the next interval', () => {
    const completed: BarResult = { ...series, asOf: t + 400,
      realtime: { kind: 'fugle', formingAt: null, observedAt: t + 390, crossVerified: true, comparableShares: false } };
    const view = taiwanIntradayHeadline(symbol, '5m', completed, [print(2010, t + 300)])!;
    expect(view.price).toBe(2010);
    expect(view.chart).toBe(completed);
  });

  it('retains a validated instant across older delayed responses and transient failures', () => {
    const fresh = print(2005, t + 44);
    expect(retainTaiwanPrint(fresh, print(2010, t + 23, 'delayed'))).toBe(fresh);
    expect(retainTaiwanPrint(fresh, undefined)).toBe(fresh);
    expect(retainTaiwanPrint(undefined, { ...fresh, retrievedAt: t - 1 })).toBeUndefined();
  });

  it('does not treat another symbol, day, out-of-session trade or daily bucket timestamp as a newer print', () => {
    const view = taiwanIntradayHeadline(symbol, '5m', series, [
      { ...print(2020, t + 46), symbol: '2317.TW' }, print(2020, t + 86400),
      { ...print(2020, t + 48, 'delayed'), regularSessionPrint: undefined },
      print(2020, t + 5 * 3600),
    ])!;
    expect(view.price).toBe(2000);
    expect(view.chart).toBe(series);
    expect(taiwanIntradayHeadline(symbol, '5m', series, [print(2020, t - 86400)])?.change).toBeNull();
  });

  it('does not change UTC/U.S. or daily headlines', () => {
    expect(taiwanIntradayHeadline('AAPL', '5m', series, [])).toBeNull();
    expect(taiwanIntradayHeadline(symbol, '1D', series, [])).toBeNull();
  });
});

describe('top quote change formatter', () => {
  it('uses native Taiwan increments without padded zeros, including cross-tier changes', () => {
    expect([.25, -.05, .01, .1, 1.5, 1250, -.00000001].map(value => formatHeaderChange(value, 'TW')))
      .toEqual(['0.25', '-0.05', '0.01', '0.1', '1.5', '1,250', '0']);
  });

  it('leaves sub-dollar and larger US changes unchanged', () => {
    expect(formatHeaderChange(.25, 'US')).toBe('0.2500');
    expect(formatHeaderChange(-2, 'US')).toBe('-2.00');
  });
});
