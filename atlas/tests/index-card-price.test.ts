import { describe, expect, it } from 'vitest';
import { archivedIndexCardPrice } from '../src/pages/indexCardPrice';
import { getMarketProfile, marketDateTime } from '../src/market-data/MarketProfile';
import type { BarResult } from '../src/market-data/MarketDataProvider';
import type { LiveDaily } from '../src/market-data/LiveQuotes';

describe('completed market index card close', () => {
  for (const [symbol, previous, close] of [['^TWII', 36102.06, 36866.52], ['^TWOII', 280.77, 290.92], ['^GSPC', 6984.58, 6893.46]] as const) {
    const market = getMarketProfile(symbol);
    const now = Date.parse('2026-12-18T03:00:00Z') / 1000;
    const bar = (date: string, value: number) => ({ time: marketDateTime(date, market.sessionOpenMinutes, market),
      open: value, high: value, low: value, close: value, volume: 1 });
    const bars = [bar('2026-12-15', previous), bar('2026-12-16', close), bar('2026-12-17', 42)];
    const archive = { status: 'live', lastDate: '2026-12-16' } as const;
    const daily: BarResult = { bars, market, archive, source: 'fixture', session: 'regular', delayed: false, adjusted: false };
    it(`${symbol}: uses the last completed archive day and prior close, not a newer forming bar or old daily report`, () => {
      expect(archivedIndexCardPrice(symbol, '2026-12-15', daily, undefined, now)).toMatchObject({
        close, changePct: (close / previous - 1) * 100, day: '2026-12-16',
      });
      expect(archivedIndexCardPrice(symbol, '2026-12-17', daily, undefined, now)).toBeNull();
      expect(archivedIndexCardPrice(symbol, null, { ...daily, archive: { ...archive, status: 'split' } }, undefined, now)).toBeNull();
    });
    it(`${symbol}: retains a newer valid quote but ignores older quotes and impossible timestamps`, () => {
      const quote: LiveDaily = { symbol, bars, retrievedAt: now,
        quote: { symbol, asOf: bars[2]!.time, price: 42, change: -1, changePercent: -1 } };
      expect(archivedIndexCardPrice(symbol, null, daily, quote, now)).toBeNull();
      for (const stamp of [bars[0]!.time, now + 1]) {
        expect(archivedIndexCardPrice(symbol, null, daily, { ...quote, quote: { ...quote.quote!, asOf: stamp } }, now)?.close).toBe(close);
      }
    });
  }
});
