import { describe, expect, it } from 'vitest';
import { alignedRegularQuote, latestTradedReadout } from '../src/chart/IntradayPriceReadout';
import type { Bar, BarResult, Quote } from '../src/market-data/MarketDataProvider';
import { exceedsYahooCumulativeVolume } from '../src/market-data/YahooVolumeBound';

const time = Date.parse('2026-12-16T16:15:00Z') / 1000;
const traded: Bar = { time: time - 300, open: 109.11, high: 109.12, low: 109.09, close: 109.1, volume: 100 };
const tail: Bar = { time, open: 109.1, high: 109.1, low: 109.1, close: 109.1, volume: 0 };
const result: BarResult = { bars: [traded, tail], source: 'Yahoo', session: 'regular', adjusted: true, delayed: true };
const quote: Quote = { symbol: 'ORCL', price: 109.14, asOf: time + 75,
  change: 0.04, changePercent: 0.04, regularSessionPrint: { price: 109.14, asOf: time + 75 } };

describe('Batch 17 intraday facts', () => {
  it('does not turn a flat zero-volume tail into a trade or borrow a prior session', () => {
    expect(latestTradedReadout(result.bars, true)).toBe(traded);
    expect(latestTradedReadout(result.bars, false)).toBe(tail);
    expect(latestTradedReadout([{ ...traded, time: traded.time - 86400 }, tail], true)).toBe(tail);
    expect(latestTradedReadout([traded, { ...tail, volumeSuspect: true }], true)?.time).toBe(time);
    expect(latestTradedReadout(result.bars, true, [time])).toBe(tail);
    expect(tail.volume).toBe(0);
  });
  it('uses only the same verified timely regular print as the header', () => {
    expect(alignedRegularQuote('ORCL', '5m', result, quote, time + 90)).toEqual(quote.regularSessionPrint);
    expect(alignedRegularQuote('ORCL', '5m', result, quote, time + 1900)).toBeNull();
    expect(alignedRegularQuote('ORCL', '5m', result, { ...quote, symbol: 'AAPL' }, time + 90)).toBeNull();
    expect(alignedRegularQuote('ORCL', '5m', result, { ...quote, price: 109.15 }, time + 90)).toBeNull();
    expect(alignedRegularQuote('ORCL', '5m', result, { ...quote, regularSessionPrint: undefined }, time + 90)).toBeNull();
    expect(alignedRegularQuote('ORCL', '1D', result, quote, time + 90)).toBeNull();
  });
  it('tolerates only bounded timing skew without masking the known NVDA contradiction', () => {
    expect(exceedsYahooCumulativeVolume(101, 100)).toBe(true);
    expect(exceedsYahooCumulativeVolume(10_090_000, 10_000_000)).toBe(false);
    expect(exceedsYahooCumulativeVolume(10_110_000, 10_000_000)).toBe(true);
    expect(exceedsYahooCumulativeVolume(100_250_001, 100_000_000)).toBe(true);
    expect(exceedsYahooCumulativeVolume(205_352_208, 144_253_361)).toBe(true);
  });
});
