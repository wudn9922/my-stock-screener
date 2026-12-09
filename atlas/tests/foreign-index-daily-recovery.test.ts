import { describe, expect, it } from 'vitest';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';

const epoch = (stamp: string) => Date.parse(stamp) / 1000;

describe('foreign index latest daily row recovery', () => {
  const opening = '2026-12-07T23:00:00Z'; // Named Sydney session: Dec 8, 10:00.
  const print = '2026-12-08T00:10:00Z'; // Same Sydney session, different UTC date.
  function read(row: string, quote: string, close: number | null, high: number, symbol = '^AXJO',
    sourceZone: string | undefined = 'Australia/Sydney') {
    const stamp = epoch(row), quoteTime = epoch(quote);
    const packet = { chart: { result: [{
      meta: { symbol, exchangeTimezoneName: sourceZone, regularMarketTime: quoteTime, regularMarketPrice: 101 },
      timestamp: [stamp - 86400, stamp],
      indicators: { quote: [{ open: [98, 100], high: [99, high], low: [97, 99], close: [98, close], volume: [3, 4] }] },
    }] } };
    return normalizeYahooResponse(packet, Math.max(quoteTime, stamp) + 60, '1D', symbol);
  }

  it('heals only the latest Sydney null close across UTC midnight', () => {
    const result = read(opening, print, null, 102);
    expect(result.bars.at(-1)).toMatchObject({ time: epoch(opening), close: 101, high: 102, volume: 4 });
    expect(result.normalization?.healedDailyClose).toMatchObject({ time: epoch(opening), quoteAsOf: epoch(print) });
  });
  it('widens the same Sydney row to its own open and close, not the price in metadata', () => {
    const result = read(opening, print, 103, 102);
    expect(result.bars.at(-1)).toMatchObject({ time: epoch(opening), high: 103, close: 103 });
    expect(result.normalization?.liveBarBounds).toMatchObject({ time: epoch(opening), quoteAsOf: epoch(print) });
  });
  it.each([
    ['2026-12-07T00:00:00Z', '2026-12-07T23:10:00Z', 'Australia/Sydney'], // New local session on the same UTC date.
    [opening, '2026-12-07T22:59:59Z', 'Australia/Sydney'], // Older print.
    [opening, '2026-12-07T23:10:00Z', 'America/New_York'], // Same UTC date alone is not evidence.
    [opening, '2026-12-07T23:10:00Z', ''], // Missing zone.
  ])('rejects both recovery paths without a trustworthy same-session print: %s / %s / %s', (row, quote, zone) => {
    for (const close of [null, 103]) {
      const result = read(row, quote, close, 102, '^AXJO', zone);
      expect(result.bars.map(bar => bar.time)).toEqual([epoch(row) - 86400]);
      expect(result.normalization).toBeUndefined();
    }
  });
  it('reads a Toronto UTC-midnight bar as a date label, not the prior evening', () => {
    const row = '2026-12-07T00:00:00Z', quote = '2026-12-07T15:10:00Z';
    const result = read(row, quote, null, 102, '^GSPTSE', 'America/Toronto');
    expect(result.normalization?.healedDailyClose).toMatchObject({ time: epoch(row), quoteAsOf: epoch(quote) });
  });
});
