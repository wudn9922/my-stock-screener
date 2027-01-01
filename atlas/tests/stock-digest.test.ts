import { describe, expect, it } from 'vitest';
import { digestText, stockDigestSchema, visibleDigest } from '../src/report/stockDigest';

describe('stock digest', () => {
  it('validates schema and filters by stock and 30-day inclusive age', () => {
    const data = stockDigestSchema.parse({ version: 1, generatedAt: '2026-11-28T00:00:00Z', stocks: {
      AAPL: [
        { kind: 'gross-margin', date: '2026-10-29', period: '2026Q3', before: 42.1, after: 38.6 },
        { kind: 'sec-restatement', date: '2026-10-28', period: '2025-12-31' },
        { kind: 'sec-restatement', date: '2026-11-29', period: '2025-12-31' },
      ],
      '2330.TW': [{ kind: 'trust-reversal', date: '2026-11-27', direction: 'sell' }],
    } });
    const visible = visibleDigest(data, 'AAPL', '2026-11-28');
    expect(visible).toHaveLength(1);
    expect(digestText(visible[0]!)).toBe('2026Q3 毛利率 42.1% → 38.6%（-3.5 個百分點）');
    expect(visibleDigest(data, 'MSFT', '2026-11-28')).toEqual([]);
    expect(visibleDigest(data, '2330.TW', '2026-11-28')).toEqual([]);
    expect(stockDigestSchema.safeParse({ ...data, version: 2 }).success).toBe(false);
    expect(stockDigestSchema.safeParse({ ...data, stocks: { AAPL: [{ kind: 'sec-restatement', date: '2026-02-30', period: '2025-12-31' }] } }).success).toBe(false);
  });
  it('reads old v1 reports without passing institutional rows on to display', () => {
    const date = '2026-11-27';
    const legacy = [{ kind: 'foreign-reversal', date, direction: 'buy' }, { kind: 'trust-reversal', date, direction: 'sell' }];
    const report = { version: 1, generatedAt: '2026-11-28T00:00:00Z', stocks: {
      '3105.TWO': legacy,
      '2382.TW': [...legacy, { kind: 'gross-margin', date, period: '2026Q3', before: 42, after: 39 },
        { kind: 'operating-margin', date, period: '2026Q3', before: 7, after: 11 }],
      AAPL: [{ kind: 'sec-restatement', date, period: '2025-12-31' }],
    } };
    const data = stockDigestSchema.parse(report);
    expect(data.stocks['3105.TWO']).toEqual([]);
    expect(visibleDigest(data, '2382.TW', date).map(digestText)).toEqual([
      '2026Q3 毛利率 42.0% → 39.0%（-3.0 個百分點）',
      '2026Q3 營益率 7.0% → 11.0%（+4.0 個百分點）',
    ]);
    expect(visibleDigest(data, 'AAPL', date).map(digestText)).toEqual(['SEC 財報重編：2025-12-31 期間']);
    expect(stockDigestSchema.safeParse({ ...report, stocks: { '3105.TWO': [{ ...legacy[0], direction: 'unknown' }] } }).success).toBe(false);
    expect(stockDigestSchema.safeParse({ ...report, stocks: { AAPL: [{ kind: 'unknown-event', date }] } }).success).toBe(false);
  });
});
