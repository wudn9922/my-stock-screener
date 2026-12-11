import { describe, expect, it } from 'vitest';
import { taiwanIndexObservation as stamp } from '../src/pages/taiwanIndexObservation';
import type { LiveDaily } from '../src/market-data/LiveQuotes';
const actual = Date.parse('2026-12-11T13:33:00+08:00') / 1000;
const received = Date.parse('2026-12-12T10:00:00+08:00') / 1000;
const symbol = '^TWII';
const bars = [{ time: actual - 4 * 3600, open: 100, high: 101, low: 95, close: 99, volume: 1 }];
const snapshot: LiveDaily = { symbol, retrievedAt: received, bars,
  quote: { symbol, asOf: actual, price: 100, change: 1, changePercent: 1 } };
describe('Taiwan index card observation', () => {
  it('attributes the chosen price to its print date, not the newer receipt or the older report', () => {
    expect(stamp(symbol, '2026-12-10', snapshot)).toBe('報價 2026/12/11 13:33 台北');
    expect(stamp(symbol, '2026-12-10', { ...snapshot, quote: undefined })).toBe('報告資料日 2026/12/10');
  });
  it('shows only the session date for a daily candle, and never invents missing observation times', () => {
    expect(stamp(symbol, null, { ...snapshot, quote: { ...snapshot.quote!, asOf: bars[0]!.time } })).toBe('日 K 資料日 2026/12/11（無成交時間）');
    expect(stamp(symbol, null)).toBe('報價時間未確認');
    expect(stamp('^TWOII', '2026-02-30')).toBe('報價時間未確認');
    expect(stamp(symbol, '2026-12-10', { ...snapshot, quote: { ...snapshot.quote!, asOf: received + 7200 } })).toBe('報價時間未確認');
    expect(stamp('^AXJO', '2026-12-10')).toBeNull();
  });
});
