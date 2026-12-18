import { describe, expect, it } from 'vitest';
import type { CurrentPe } from '../src/fundamentals/peRiver';
import type { BarResult } from '../src/market-data/MarketDataProvider';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { weeklyPeBasis, weeklyPriceEvidence } from '../src/ui/financials/weeklyPeBasis';

const clock = (date: string) => Date.parse(date) / 1000;
const market = getMarketProfile('ORCL');
const monday = clock('2026-12-21T00:00:00Z'), thursdayClose = clock('2026-12-24T18:00:00Z');
const current: CurrentPe = {
  time: monday, pe: 15.2, eps: 6.48, basis: 'ttm', close: 98.6,
  epsPeriodEnd: '2026-08-31', percentile: 25, premiumPct: -12, median: 17,
};
const result = (more: Partial<BarResult>): BarResult => ({
  asOf: clock('2026-12-28T20:00:00Z'), adjusted: true, delayed: true, session: 'regular', source: 'test',
  bars: [{ time: monday, close: current.close, open: 90, high: 100, low: 88, volume: 100 }],
  ...more,
});
const holiday = { sessionForDate: (_market: 'US' | 'TW', day: string) => day === '2026-12-25' ? null :
  day === '2026-12-24' ? { open: thursdayClose - 12_600, close: thursdayClose, earlyClose: true } : undefined };

describe('weekly P/E input labels', () => {
  it('labels the authenticated last trading day, not week start, report day or clock observation', () => {
    const evidence = weeklyPriceEvidence(result({ archive: { status: 'archive', lastDate: '2026-12-24' } }), market, holiday);
    expect(weeklyPeBasis(current, evidence)).toBe('2026/12/24 週收盤 · 98.60 · 近四季 EPS 6.48');
    expect(weeklyPeBasis({ ...current, basis: 'annual' }, evidence)).toContain('年度 EPS 6.48');
  });
  it('does not call the last archive date a weekly close if later sessions are unknown', () => {
    const r = result({ archive: { status: 'archive', lastDate: '2026-12-24' } });
    expect(weeklyPeBasis(current, weeklyPriceEvidence(r, market, { sessionForDate: () => undefined })))
      .toBe('2026/12/24 週 K 參考價 · 98.60 · 近四季 EPS 6.48');
    expect(weeklyPeBasis(current, weeklyPriceEvidence(r, market, { sessionForDate: () => null }))).toContain('收盤日未確認');
  });
  it('never upgrades an intraday print or substitutes an unverified, later, or different-price receipt', () => {
    for (const [asOf, price, exact, expected] of [
      [thursdayClose - 60, current.close, true, '週 K 參考價'],
      [thursdayClose, current.close, false, '收盤日未確認'],
      [thursdayClose, current.close + 1, true, '收盤日未確認'],
      [thursdayClose + 4 * 86_400, current.close, true, '收盤日未確認'],
      [thursdayClose, current.close, true, '週收盤'],
    ] as const) {
      const quote = { symbol: 'ORCL', price, asOf, change: 1, changePercent: 1,
        ...(exact ? { regularSessionPrint: { price, asOf } } : {}) };
      expect(weeklyPeBasis(current, weeklyPriceEvidence(result({ quote }), market, holiday))).toContain(expected);
    }
  });
  it('does not attach a later archive or a different weekly candle date to the current multiple', () => {
    const evidence = weeklyPriceEvidence(result({ archive: { status: 'archive', lastDate: '2026-12-28' } }), market, holiday);
    expect(weeklyPeBasis(current, evidence)).toBe('2026/12/21 當週 · 收盤日未確認 · 98.60 · 近四季 EPS 6.48');
    expect(weeklyPeBasis({ ...current, time: monday - 7 * 86_400 }, evidence))
      .toBe('週 K · 收盤日未確認 · 98.60 · 近四季 EPS 6.48');
  });
});
