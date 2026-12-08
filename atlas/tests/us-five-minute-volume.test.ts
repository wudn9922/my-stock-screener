import { describe, expect, it } from 'vitest';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { sameTimeVolume } from '../src/market-data/SameTimeVolume';

const start = Date.parse('2026-12-08T14:30:00Z') / 1000;
const now = start + 4 * 3600 + 60;
const meta = { symbol: 'NVDA', instrumentType: 'EQUITY', currency: 'USD', dataGranularity: '5m',
  exchangeTimezoneName: 'America/New_York', regularMarketTime: now, regularMarketVolume: 144_253_361,
  currentTradingPeriod: { regular: { start, end: start + 390 * 60 } } };
type Row = [number, number];
function check(rows: Row[], overrides: Record<string, unknown> = {}, retrieved = now) {
  const p = rows.map(() => 100);
  return normalizeYahooResponse({ chart: { result: [{ meta: { ...meta, ...overrides },
    timestamp: rows.map(([time]) => time), indicators: { quote: [{ open: p, close: p, high: p, low: p,
      volume: rows.map(([, volume]) => volume) }] } }] } }, retrieved, '5m', 'NVDA');
}

describe('US equity native five-minute session volume', () => {
  it('preserves the observed NVDA 10:35 bar and rejects its misleading relative volume', () => {
    const result = check([[start - 86400, 1_000_000], [start, 8_000_000], [start + 13 * 300, 205_352_208]]);
    expect(result.bars.at(-1)).toStrictEqual({ time: start + 13 * 300, open: 100, high: 100, low: 100, close: 100, volume: 205_352_208 });
    expect(result.volumeConflictDates).toEqual(['2026-12-08']);
    expect(sameTimeVolume(result, 'NVDA', now)).toMatchObject({ status: 'unavailable', volumeUnverified: true });
  });
  it('checks the sum of distinct completed buckets; no single bar must exceed the bound', () => {
    expect(check([[start, 60], [start + 300, 41]], { regularMarketVolume: 100 }).volumeConflictDates).toEqual(['2026-12-08']);
  });
  it('allows equality and excludes extended hours, previous days, off-grid, forming and later bars', () => {
    const rows: Row[] = [[start - 86400, 999], [start - 300, 999], [start, 60], [start + 300, 40],
      [start + 302, 999], [start + 600, 999], [start + 900, 999], [start + 390 * 60, 999]];
    expect(check(rows, { regularMarketVolume: 100, regularMarketTime: start + 604 }).volumeConflictDates).toBeUndefined();
  });
  it('does not double-count a repeated time', () => {
    expect(check([[start, 90], [start, 90]], {regularMarketVolume:100}).volumeConflictDates).toBeUndefined();
  });
  it.each([
    { regularMarketVolume: undefined }, { regularMarketVolume: 0 }, { regularMarketTime: now + 1 },
    { regularMarketTime: start - 86400 }, { regularMarketTime: start + 390 * 60 + 1 }, { dataGranularity: '1m' },
    { currentTradingPeriod: undefined }, { currentTradingPeriod: { regular: { start: start - 3600, end: start + 390 * 60 } } },
    { instrumentType: 'INDEX' }, { exchangeTimezoneName: 'Europe/London' },
  ])('does not assert a mismatch without comparable evidence: %j', (overrides) => {
    expect(check([[start, 205_352_208]], overrides).volumeConflictDates).toBeUndefined();
  });
  it('honors the actual end of a half-day and the New York summer opening hour', () => {
    const open = Date.parse('2026-07-02T13:30:00Z') / 1000, close = open + 210 * 60;
    const short = { regularMarketTime: close, regularMarketVolume: 100,
      currentTradingPeriod: { regular: { start: open, end: close } } };
    expect(check([[open, 101]], short, close).volumeConflictDates).toEqual(['2026-07-02']);
    expect(check([[close, 999]], short, close).volumeConflictDates).toBeUndefined();
  });
});
