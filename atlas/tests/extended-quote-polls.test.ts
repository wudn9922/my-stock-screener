import { afterEach, describe, expect, it, vi } from 'vitest';
import { ExtendedQuotePolls, WATCHLIST_SYMBOL_INTERVAL_MS, WatchlistExtendedBudget } from '../src/market-data/extendedQuotePolls';
import { LIVE_EXTENDED_INTERVAL_MS as minute, LiveExtendedResponseError, nextExtendedSnapshotWake, type LiveExtendedQuote } from '../src/market-data/liveExtendedQuotes';

const pre = Date.parse('2026-12-16T12:35:30Z');
const ok = (symbol: string): LiveExtendedQuote => ({ symbol, retrievedAt: Date.now() / 1000, pre: { price: 100, asOf: Date.now() / 1000 - 10 } });

function setup() {
  vi.useFakeTimers();
  vi.setSystemTime(pre);
  let shown = true;
  let scope = 'first';
  const target = new EventTarget();
  const access = new EventTarget();
  const calendar = { sessionForDate: () => undefined, ensure: vi.fn(async () => undefined) };
  const fetchQuote = vi.fn(async (symbol: string, _signal: AbortSignal) => ok(symbol));
  const shared = new ExtendedQuotePolls({
    fetchQuote, calendar, now: Date.now,
    visible: () => shown,
    visibilityTarget: target, canRequest: () => !!scope, scope: () => scope || undefined,
    subscribeAccess: listener => {
      access.addEventListener('change', listener);
      return () => access.removeEventListener('change', listener);
    },
  });
  return {
    shared, fetchQuote, calendar,
    show(value: boolean) { shown = value; target.dispatchEvent(new Event('visibilitychange')); },
    setScope(value: string) { scope = value; access.dispatchEvent(new Event('change')); },
  };
}
afterEach(() => vi.useRealTimers());

describe('shared US watchlist extended-session budget', () => {
  it('rotates forty visible stocks, one first request, at most eight in ten mins, with no first-screen starvation', async () => {
    const {shared, fetchQuote} = setup();
    const names = Array.from({ length: 40 }, (_, i) => `STK${i}`);
    const stops = names.map(s => shared.subscribe(s, 'board', vi.fn()));
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchQuote.mock.calls.map(([s]) => s)).toEqual([names[0]]);
    await vi.advanceTimersByTimeAsync(10 * minute - 2);
    expect(fetchQuote.mock.calls.map(([s]) => s)).toEqual(names.slice(0, 8));
    // Detach/reinsert and replace visible rows after exhausting the budget; neither can reset it.
    stops[0]!(); stops[1]!();
    stops.push(shared.subscribe(names[0]!, 'board', vi.fn()), shared.subscribe('EXTRA', 'board', vi.fn()));
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchQuote).toHaveBeenCalledTimes(9);
    await vi.advanceTimersByTimeAsync(70 * minute);
    const calls = fetchQuote.mock.calls.map(([s]) => s);
    expect(calls.slice(8)).not.toContain(names[1]);
    expect(new Set(calls.slice(0, 39)).size).toBe(39);
    expect(calls).toContain(names[39]);
    stops.forEach(stop => stop());
  });

  it('always spaces the same row by five minutes even on remount and counts aborted attempts', async () => {
    const {shared, fetchQuote, show} = setup();
    let stop = shared.subscribe('ANT', 'board', vi.fn());
    await vi.advanceTimersByTimeAsync(1);
    stop();
    stop = shared.subscribe('ANT', 'board', vi.fn());
    await vi.advanceTimersByTimeAsync(WATCHLIST_SYMBOL_INTERVAL_MS - 2);
    expect(fetchQuote).toHaveBeenCalledTimes(1);
    show(false);
    await vi.advanceTimersByTimeAsync(minute);
    expect(fetchQuote).toHaveBeenCalledTimes(1);
    show(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchQuote).toHaveBeenCalledTimes(2);
    stop();
  });

  it('does not let viewport churn reset the 1h or 24h budget', () => {
    const budget = new WatchlistExtendedBudget();
    const attempts: number[] = [];
    const first = pre;
    for (let step = 0; step < 27 * 60; step++) {
      const now = first + step * minute;
      if (budget.reserve(now)) attempts.push(now);
      expect(attempts.filter(t => now - t < 10 * minute).length).toBeLessThanOrEqual(8);
      expect(attempts.filter(t => now - t < 60 * minute).length).toBeLessThanOrEqual(40);
      expect(attempts.filter(t => now - t < 24 * 60 * minute).length).toBeLessThanOrEqual(200);
    }
    expect(attempts.filter(t => t < first + 24 * 60 * minute)).toHaveLength(200);
    expect(attempts.some(t => t >= first + 24 * 60 * minute)).toBe(true);
  });

  it('deduplicates a pending list request with a chart for that symbol, without throttling the chart to five minutes', async () => {
    const {shared, fetchQuote} = setup();
    let resolve!: (value: LiveExtendedQuote) => void;
    fetchQuote.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    const list = vi.fn(), chart = vi.fn();
    const offList = shared.subscribe('NVDA', 'board', list);
    await vi.advanceTimersByTimeAsync(1);
    const offChart = shared.subscribe('NVDA', 'chart', chart);
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchQuote).toHaveBeenCalledTimes(1);
    resolve(ok('NVDA'));
    await vi.advanceTimersByTimeAsync(1);
    expect(list).toHaveBeenCalledTimes(1);
    expect(chart).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(minute + 1);
    expect(fetchQuote.mock.calls.map(([symbol]) => symbol)).toEqual(['NVDA','NVDA']);
    expect(chart).toHaveBeenCalledTimes(2);
    offList(); offChart();
  });

  it('backs off the list on Retry-After but allows an active chart, then rotates when the delay ends', async () => {
    const {shared, fetchQuote} = setup();
    fetchQuote.mockImplementationOnce(async () => { throw new LiveExtendedResponseError(503, pre + 7 * minute); });
    const offA = shared.subscribe('NVDA', 'board', vi.fn());
    const offB = shared.subscribe('ANT', 'board', vi.fn());
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchQuote.mock.calls.map(([symbol]) => symbol)).toEqual(['NVDA']);
    const offChart = shared.subscribe('AAPL', 'chart', vi.fn());
    await vi.advanceTimersByTimeAsync(3 * minute);
    expect(fetchQuote.mock.calls.slice(1).every(([symbol]) => symbol === 'AAPL')).toBe(true);
    offChart();
    await vi.advanceTimersByTimeAsync(4 * minute);
    expect(fetchQuote.mock.calls.at(-1)?.[0]).toBe('ANT');
    offA(); offB();
  });

  it('leaves chart headroom when the list hits its rolling 10m limit', async () => {
    const {shared, fetchQuote} = setup();
    const stops = Array.from({length: 16}, (_, index) => shared.subscribe(`STK${index}`, 'board', vi.fn()));
    await vi.advanceTimersByTimeAsync(8 * minute);
    expect(fetchQuote).toHaveBeenCalledTimes(8);
    const off = shared.subscribe('NVDA', 'chart', vi.fn());
    await vi.advanceTimersByTimeAsync(minute + 1);
    expect(fetchQuote.mock.calls.slice(8).map(([symbol]) => symbol)).toEqual(['NVDA', 'NVDA']);
    off();
    stops.forEach(stop => stop());
  });

  it('pauses after transport errors and discards a pending response at logout', async () => {
    const {shared, fetchQuote, setScope} = setup();
    fetchQuote.mockRejectedValueOnce(new TypeError('offline'));
    let resolve!: (value: LiveExtendedQuote) => void;
    fetchQuote.mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    const listener = vi.fn();
    const offA = shared.subscribe('NVDA', 'board', listener);
    const offB = shared.subscribe('ANT', 'board', listener);
    await vi.advanceTimersByTimeAsync(minute);
    expect(fetchQuote).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(minute);
    expect(fetchQuote.mock.calls.map(([symbol]) => symbol)).toEqual(['NVDA', 'ANT']);
    const signal = fetchQuote.mock.calls.at(-1)![1];
    setScope('');
    expect(signal.aborted).toBe(true);
    resolve(ok('ANT'));
    await vi.advanceTimersByTimeAsync(15 * minute);
    expect(listener).not.toHaveBeenCalled();
    expect(fetchQuote).toHaveBeenCalledTimes(2);
    offA(); offB();
  });
});

describe('public snapshot wake time', () => {
  it('only wakes during extended hours or at the next phase boundary, including over the weekend', () => {
    const regular = Date.parse('2026-12-16T19:00Z');
    const end = Date.parse('2026-12-16T14:30Z');
    const friday = Date.parse('2026-12-18T21:00Z');
    const fallback = { sessionForDate: () => undefined };
    expect(nextExtendedSnapshotWake(regular, 5 * minute, fallback)).toBe(Date.parse('2026-12-16T21:00Z'));
    expect(nextExtendedSnapshotWake(end - minute, 5 * minute, fallback)).toBe(end);
    expect(nextExtendedSnapshotWake(friday + 5 * 3600_000, 5 * minute, fallback)).toBe(Date.parse('2026-12-21T09:00Z'));
  });
});
