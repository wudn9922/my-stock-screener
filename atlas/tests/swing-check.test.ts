import { describe, expect, it, vi } from 'vitest';
import * as automatic from '../src/risk/autoStop';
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
const usNoCash = { symbol: 'AAPL', result: { status: 'available' as const, events: [], source: 'test', asOf: now / 1000 } };
const levelsOf = (rows: Bar[], extra: Partial<BarResult> = {}, session: typeof completed | null = completed) =>
  swingLevels('AAPL', result(rows, extra), session, now, 'unverified', undefined, usNoCash);
const holding = (averageCost: string, quantity = '10'): Holding => ({ id: 'h', accountId: 'a', symbol: 'AAPL', market: 'US', quantity, averageCost,
  costCurrency: 'USD', source: 'import', updatedAt: '2026-10-01T00:00:00.000Z' });
const quote = (price: string, asOf = '2026-10-08'): HoldingQuote => ({ price, previous: null, asOf, source: 'test' });
const LEVELS: SwingLevels = { ok: true, stop: '95', reason: 'r', atr: 2, close: 100, day: '2026-10-08', since: '2026-10-08', brokenOn: null, behind: false };
const stateAt = (price: string, cost: string, levels = LEVELS) => { const c = swingCheck(holding(cost), quote(price), levels); return c.ok && c.state; };

describe('swing levels', () => {
  it('suggests a stop from completed bars', () => {
    expect(levelsOf(bars())).toMatchObject({ ok: true, stop: '98.5', since: '2026-10-08', brokenOn: null, behind: false, day: '2026-10-08', reason: expect.stringContaining('EMA 20') });
  });
  it('compares the latest close with the stop of the previous session, not with its own', () => {
    const fall = (close: number) => levelsOf(bars({ 0: { low: close - 1, close } }));
    expect(fall(98)).toMatchObject({ ok: true, brokenOn: '2026-10-08', stop: '98.5' });
    // Exactly at the stop is not below it, and the stop stays where it was.
    const equal = fall(98.5);
    expect(equal).toMatchObject({ ok: true, brokenOn: null, stop: '98.5', since: '2026-10-07' });
    expect(swingCheck(holding('90'), quote('98.5'), equal)).toMatchObject({ state: 'near', distancePct: '0',
      notes: ['10/07 起的停損價，只上移不下移', '現價已到停損價'] });
    // An intraday dip under the stop that closes back above it is not a break.
    expect(levelsOf(bars({ 0: { low: 90, close: 100 } }))).toMatchObject({ brokenOn: null });
  });
  /** Closes for the last sessions, oldest first, after quiet days at 100. */
  const closing = (...closes: number[]) => bars(Object.fromEntries(closes.map((close, i) =>
    [closes.length - 1 - i, { open: close, high: close + 1, low: close - 1, close }])));
  it('keeps the stop on a slow decline', () => {
    // 10/04 closes under the MA, so the 20-day low (98.8) takes over; later sessions alone would give lower stops.
    const rows = closing(99.8, 99.6, 99.4, 99.2, 99), levels = levelsOf(rows);
    const alone = automatic.autoStop(rows, { entry: '99', tickRule: 'unverified' });
    expect(alone.ok && Number(alone.price)).toBeLessThan(98.8);
    expect(levels).toMatchObject({ ok: true, stop: '98.8', brokenOn: null, since: '2026-10-04' });
    expect(swingCheck(holding('90'), quote('99'), levels)).toMatchObject({ state: 'near', notes: ['10/04 起的停損價，只上移不下移'] });
  });
  it('keeps a break, with its first day and stop, until a close is back', () => {
    const levels = levelsOf(closing(97, 96, 95, 96));
    expect(levels).toMatchObject({ ok: true, brokenOn: '2026-10-05', stop: '98.5', reason: expect.stringContaining('EMA 20') });
    expect(swingCheck(holding('90'), quote('96'), levels)).toMatchObject({ state: 'broken', notes: ['10/05 收盤跌破停損價，之後還沒站回'] });
    expect(swingCheck(holding('90'), quote('99', '2026-10-09T15:00:00.000Z'), levels))
      .toMatchObject({ state: 'broken', notes: ['10/05 收盤跌破停損價，現價已站回，收盤還沒確認'] });
  });
  it('a close back at the stop ends the break and restarts from that session', () => {
    const levels = levelsOf(closing(97, 96, 98.5));
    expect(levels).toMatchObject({ ok: true, brokenOn: null, since: '2026-10-08' });
    expect(levels.ok && Number(levels.stop)).toBeLessThan(98.5);
  });
  it('rises with a new high and does not give it back', () => {
    const up = levelsOf(closing(103, 106, 109)), pulledBack = levelsOf(closing(103, 106, 109, 108));
    expect(up.ok && Number(up.stop)).toBeGreaterThan(98.5);
    expect(up).toMatchObject({ since: '2026-10-08' });
    expect(pulledBack.ok && up.ok && Number(pulledBack.stop) >= Number(up.stop)).toBe(true);
  });
  it('forgets a break older than 20 sessions', () => {
    const fall = (days: number) => levelsOf(closing(...Array.from({ length: days }, () => 90)));
    expect(fall(19)).toMatchObject({ brokenOn: '2026-09-20', stop: '98.5' });
    expect(fall(20)).toMatchObject({ brokenOn: null });
  });
  it('replays once while the bars and the completed session are unchanged', () => {
    const spy = vi.spyOn(automatic, 'stopLevels'), data = result(bars());
    const run = (nowMs: number) => swingLevels('AAPL', data, completed, nowMs, 'unverified', undefined, usNoCash);
    const first = run(now), calls = spy.mock.calls.length;
    expect(calls).toBeGreaterThan(0);
    expect(run(now + 60_000)).toEqual(first);
    expect(spy.mock.calls.length).toBe(calls);
    spy.mockRestore();
  });
  it('ignores an unfinished bar', () => {
    const today: Bar = { time: LAST + DAY, open: 100, high: 100, low: 80, close: 80, volume: 1 };
    expect(levelsOf([...bars(), today])).toMatchObject({ day: '2026-10-08', brokenOn: null });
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
    expect(stateAt('100', '90', { ...LEVELS, brokenOn: '2026-10-08' })).toBe('broken');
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

describe('point-in-time TW cash basis (no holdings book or chart writes)', () => {
  const day = '2026-10-09', issuer = '2330.TW', known = Date.parse(day + 'T00:35:00Z');
  const event = { day, at: known, factor: 0.95 };
  it('lowers the stop before the opening print, preserves its original price and raw closing price', () => {
    const data = result(bars()), before = JSON.stringify(data);
    const run = (at: number) => swingLevels(issuer, data, completed, at, 'tw-stock', [event]);
    expect(run(known - 1)).toMatchObject({ ok: true, stop: '98.5', close: 100 });
    const levels = run(known);
    expect(levels).toMatchObject({ ok: true, originalStop: '98.5', stop: '93.5', close: 100, brokenOn: null });
    const position = { ...holding('90'), market: 'TW' as const, symbol: issuer, costCurrency: 'TWD' as const };
    const resultAtStop = swingCheck(position, undefined, levels);
    expect(resultAtStop).toMatchObject({ ok: true, price: '100', priceDay: '2026-10-08', stop: '93.5',
      originalStopForProfit: '98.5', profit: '85' }); // 10 shares × (original 98.5 − cost 90), not (93.5 − 90).
    const previous = swingCheck(position, undefined, swingLevels(issuer, data, completed, now, 'tw-stock'));
    expect(previous.ok && resultAtStop.ok && [resultAtStop.profit, resultAtStop.profitPct]).toEqual(previous.ok && [previous.profit, previous.profitPct]);
    expect(resultAtStop.ok && resultAtStop.notes.join(' ')).toContain('原停損價 98.5');
    expect(Number(resultAtStop.ok && resultAtStop.distancePct)).toBeCloseTo((95 - 93.5) / 95 * 100);
    expect(position.averageCost).toBe('90');
    expect(JSON.stringify(data)).toBe(before);
  });
  it('compares the ex-date close on the same basis; an actual break still freezes the stop', () => {
    const settle = { day, closesAt: Date.parse(day + 'T05:30:00Z') / 1000 };
    const end = (p: number) => result([...bars(), { time: LAST + DAY, open: p, high: p + 1, low: p - 1, close: p, volume: 100 }]);
    const run = (p: number) => swingLevels(issuer, end(p), settle, now, 'tw-stock', [event]);
    expect(run(95)).toMatchObject({ ok: true, brokenOn: null });
    expect(run(92)).toMatchObject({ ok: true, brokenOn: day, stop: '93.5', close: 92 });
  });
  it('only withholds a known unresolved issuer/day, never changes a US holding or an index', () => {
    const data = result(bars()), unresolved = [{ ...event, factor: null }];
    expect(swingLevels(issuer, data, completed, known, 'unverified', unresolved)).toMatchObject({ ok: false, reason: '除息未確認，暫不判定停損' });
    for (const symbol of ['AAPL', '^TWII']) {
      const raw = swingLevels(symbol, data, completed, known, 'unverified');
      expect(swingLevels(symbol, data, completed, known, 'unverified', [event])).toEqual(raw);
    }
    expect(swingLevels(issuer, data, completed, known, 'unverified', []))
      .toEqual(swingLevels(issuer, data, completed, known, 'unverified'));
  });
});
