import { describe, expect, it } from 'vitest';
import { sortSwing, swingCheck, swingLevels, type SwingCheck, type SwingLevels } from '../src/holdings/swingCheck';
import type { Holding, HoldingQuote } from '../src/holdings/model';
import type { Bar, BarResult } from '../src/market-data/MarketDataProvider';

const DAY = 86400, LAST = Date.UTC(2026, 9, 8, 13, 30) / 1000;
const completed = { day: '2026-10-08', closesAt: Date.UTC(2026, 9, 8, 20) / 1000 };
const now = Date.UTC(2026, 9, 9, 6);
/** Quiet days (high 101, low 99, close 100) ending 10/08; EMA 20 is 100, so the stop is 98.5. Patches count back from the last bar. */
const bars = (patch: Record<number, Partial<Bar>> = {}, count = 40): Bar[] => Array.from({ length: count }, (_, i) =>
  ({ time: LAST - (count - 1 - i) * DAY, open: 100, high: 101, low: 99, close: 100, volume: 1, ...patch[count - 1 - i] }));
const result = (rows: Bar[], extra: Partial<BarResult> = {}): BarResult => ({
  bars: rows, source: 'test', session: 'regular', delayed: true, adjusted: true, priceBasis: 'split-adjusted', asOf: now / 1000, ...extra,
});
const levelsOf = (rows: Bar[], extra: Partial<BarResult> = {}, session: typeof completed | null = completed) =>
  swingLevels('AAPL', result(rows, extra), session, now, 'unverified');
const holding = (averageCost: string, quantity = '10'): Holding => ({ id: 'h', accountId: 'a', symbol: 'AAPL', market: 'US', quantity, averageCost,
  costCurrency: 'USD', source: 'import', updatedAt: '2026-10-01T00:00:00.000Z' });
const quote = (price: string, asOf = '2026-10-08'): HoldingQuote => ({ price, previous: null, asOf, source: 'test' });
const LEVELS: SwingLevels = { ok: true, stop: '95', reason: 'r', atr: 2, close: 100, day: '2026-10-08', broken: false, behind: false };
const stateAt = (price: string, cost: string, levels = LEVELS) => { const c = swingCheck(holding(cost), quote(price), levels); return c.ok && c.state; };

describe('swing levels', () => {
  it('suggests a stop from completed bars', () => {
    expect(levelsOf(bars())).toMatchObject({ ok: true, stop: '98.5', broken: false, behind: false, day: '2026-10-08', reason: expect.stringContaining('EMA 20') });
  });
  it('compares the latest close with the stop of the previous session, not with its own', () => {
    const fall = (close: number) => levelsOf(bars({ 0: { low: close - 1, close } }));
    expect(fall(98)).toMatchObject({ ok: true, broken: true, stop: '98.5' });
    // Exactly at the stop is not below it; the suggestion is then recomputed from the new close.
    expect(fall(98.5)).toMatchObject({ ok: true, broken: false });
    // An intraday dip under the stop that closes back above it is not a break.
    expect(levelsOf(bars({ 0: { low: 90, close: 100 } }))).toMatchObject({ broken: false });
  });
  it('ignores an unfinished bar', () => {
    const today: Bar = { time: LAST + DAY, open: 100, high: 100, low: 80, close: 80, volume: 1 };
    expect(levelsOf([...bars(), today])).toMatchObject({ day: '2026-10-08', broken: false });
  });
  it('explains missing, short, old and incompatible bars', () => {
    expect(swingLevels('AAPL', null, completed, now, 'unverified')).toMatchObject({ ok: false, reason: expect.stringContaining('讀取失敗') });
    expect(levelsOf([])).toMatchObject({ ok: false, reason: '沒有可用的日 K' });
    // 14 bars give today an ATR but not the previous session, so a break could not be ruled out.
    expect(levelsOf(bars({}, 14))).toMatchObject({ ok: false, reason: '日 K 資料不足' });
    expect(levelsOf(bars({}, 40).map(b => ({ ...b, time: b.time - 30 * DAY })))).toMatchObject({ ok: false, reason: '日 K 只到 2026/09/08，資料太舊' });
    expect(levelsOf(bars(), { priceBasis: 'unadjusted' })).toMatchObject({ ok: false, reason: expect.stringContaining('分割') });
    expect(levelsOf(bars(), { dataState: 'simulated' })).toMatchObject({ ok: false, reason: expect.stringContaining('模擬') });
  });
  it('says so when a finished session is not in the bars yet', () => {
    const levels = levelsOf(bars().slice(0, -1));
    expect(levels).toMatchObject({ ok: true, behind: true, day: '2026-10-07' });
    expect(swingCheck(holding('90'), quote('100'), levels)).toMatchObject({ notes: [expect.stringContaining('日 K 只到 10/07')] });
  });
});

describe('swing check', () => {
  it('gives each state', () => {
    expect(stateAt('100', '96')).toBe('normal');
    expect(stateAt('100', '95')).toBe('locked');
    expect(stateAt('96.9', '90')).toBe('near'); // 1.96%
    expect(stateAt('97', '90')).toBe('locked');
    expect(stateAt('98', '90', { ...LEVELS, atr: 6 })).toBe('near'); // half an ATR
    expect(stateAt('100', '90', { ...LEVELS, broken: true })).toBe('broken');
  });
  it('a live price under the stop is near until the close confirms it', () => {
    expect(swingCheck(holding('90'), quote('85', '2026-10-09T15:00:00.000Z'), LEVELS))
      .toMatchObject({ state: 'near', distancePct: expect.stringMatching(/^-11\.7/), notes: ['現價已到停損價，收盤還沒確認'] });
  });
  it('compares the stop with average cost', () => {
    expect(swingCheck(holding('100'), quote('100'), LEVELS)).toMatchObject({ distancePct: '5', profit: '-50', profitPct: '-5' });
    expect(swingCheck(holding('76'), quote('100'), LEVELS)).toMatchObject({ profit: '190', profitPct: '25' });
    expect(swingCheck(holding('0'), quote('100'), LEVELS)).toMatchObject({ profit: '950', profitPct: null });
  });
  it('uses the last completed close when the page quote is missing or older', () => {
    for (const q of [undefined, quote('50', '2026-10-07')])
      expect(swingCheck(holding('90'), q, LEVELS)).toMatchObject({ price: '100', priceDay: '2026-10-08' });
    expect(swingCheck(holding('90'), quote('101'), LEVELS)).toMatchObject({ price: '101', priceDay: null });
  });
  it('sorts broken, near, the rest by distance, then rows without a result', () => {
    const at = (state: string, distancePct: string) => ({ ok: true, state, distancePct }) as SwingCheck;
    const rows = [null, at('normal', '6'), at('locked', '4'), at('near', '1'), at('broken', '9'), at('locked', '8')].map(check => ({ check }));
    expect(sortSwing(rows).map(({ check }) => check?.ok ? check.state + check.distancePct : '-')).toEqual(['broken9', 'near1', 'locked4', 'normal6', 'locked8', '-']);
  });
});
