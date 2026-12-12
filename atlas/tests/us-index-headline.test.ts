import { describe, expect, it } from 'vitest';
import { archiveQuote } from '../src/market-data/ArchiveFirstProvider';
import { normalizeLive } from '../src/market-data/LiveQuotes';
import { archiveSource } from '../src/market-data/KlineArchive';
import type { BarResult, Quote } from '../src/market-data/MarketDataProvider';
import { isUsIndexDailyHeadline, newestIndexQuote, usIndexHeadlineStatus } from '../src/market-data/usIndexHeadline';

const stamp = (s: string) => Date.parse(s) / 1000;
const now = stamp('2026-12-11T18:13:49Z'), symbol = '^GSPC';
const previous = [stamp('2026-12-09T14:30:00Z'), stamp('2026-12-10T14:30:00Z')];
const archived = archiveQuote(symbol, { source: archiveSource(), asOf: now,
  bars: previous.map((time, i) => ({ time, close: [7258.07, 7046.57][i]! })) } as BarResult);
function packet(date: string, price: number, readAt = now): Quote {
  const dateTime = stamp(date), last = date.slice(0, 10);
  const raw = { chart: { result: [{ meta: { symbol, currency: 'USD', exchangeTimezoneName: 'America/New_York',
    regularMarketTime: dateTime, regularMarketPrice: price },
    timestamp: [stamp(last === '2026-12-11' ? '2026-12-10T14:30:00Z' : '2026-12-09T14:30:00Z'), stamp(last + 'T14:30:00Z')],
    indicators: { quote: [{ open: [7046.57, price], high: [7047, price + 1], low: [7046, price - 1], close: [7046.57, price], volume: [100, 200] }] } }] } };
  return normalizeLive(raw, symbol, readAt)!.quote!;
}
describe('US benchmark daily headline', () => {
  it('keeps a later observed index price and its own close-to-close comparison even if the archive completed last', () => {
    const observed = packet('2026-12-11T18:13:42Z', 7110.71, now - 7);
    expect(archived.price).toBe(7046.57);
    expect(newestIndexQuote(symbol, archived, observed, now)).toBe(observed);
    expect(observed.changePercent).toBeCloseTo(0.91023, 3);
    expect(usIndexHeadlineStatus(observed)).toContain('2026/12/11 13:13:42 紐約');
    expect(usIndexHeadlineStatus(archived)).toBe('封存收盤 2026/12/10 紐約');
  });
  it('a freshly retrieved prior-day regularMarketTime does not supersede today, but a genuinely newer quote need not equal the plotted candle', () => {
    const stale = packet('2026-12-10T20:54:00Z', 7046.57), merged = packet('2026-12-11T18:13:42Z', 7110.71, now - 7);
    expect(newestIndexQuote(symbol, stale, merged, now)).toBe(merged);
    const latest = packet('2026-12-11T18:13:48Z', 7111.11);
    expect(newestIndexQuote(symbol, latest, merged, now)).toBe(latest);
    expect(usIndexHeadlineStatus(stale)).toContain('2026/12/10 15:54:00 紐約');
  });
  it('an unknown/invalid reading is not current proof, including timestamps ahead of now or other symbols', () => {
    const real = packet('2026-12-11T18:13:42Z', 7110.71);
    expect(newestIndexQuote(symbol, { ...real, symbol: '^DJI' }, archived, now)).toBe(archived);
    expect(newestIndexQuote(symbol, {...real, asOf: now + 1800}, archived, now)).toBe(archived);
    expect(newestIndexQuote(symbol, { ...real, asOf: NaN }, null, now)).toBe(null);
    const daily = {...real, regularSessionPrint: undefined, asOf: stamp('2026-12-11T00:00:00Z')};
    expect(usIndexHeadlineStatus(daily)).toBe('日線資料日 2026/12/11 紐約');
    expect(newestIndexQuote(symbol, {...real, regularSessionPrint: undefined}, real, now)).toBe(real);
  });
  it('does not change stock, foreign-index, Taiwan, demo or intraday source policies', () => {
    expect(isUsIndexDailyHeadline(symbol, '1D', 'market')).toBe(true);
    for (const other of ['^HSI','^N225','^AXJO','^TWII','AAPL']) expect(isUsIndexDailyHeadline(other, '1D', 'market')).toBe(false);
    expect(isUsIndexDailyHeadline(symbol, '5m', 'market')).toBe(false);
    expect(isUsIndexDailyHeadline(symbol, '1D', 'demo')).toBe(false);
  });
});
