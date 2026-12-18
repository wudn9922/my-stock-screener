import { afterEach, describe, expect, it, vi } from 'vitest';
import { ExtendedQuotePolls, WATCHLIST_SYMBOL_INTERVAL_MS, WatchlistExtendedBudget } from '../src/market-data/extendedQuotePolls';
import { type CalendarSession } from '../src/market-data/MarketCalendar';
import { LIVE_EXTENDED_INTERVAL_MS as minute, LiveExtendedResponseError, nextExtendedSnapshotWake, type LiveExtendedQuote } from '../src/market-data/liveExtendedQuotes';

const pre = Date.parse('2026-12-16T12:35:30Z');
const ok = (symbol: string): LiveExtendedQuote => ({ symbol, retrievedAt: Date.now() / 1000, pre: { price: 100, asOf: Date.now() / 1000 - 10 } });

function setup(start = pre, sessionForDate: (_market: 'TW' | 'US', _date: string) => CalendarSession | null | undefined = () => undefined) {
  vi.useFakeTimers();
  vi.setSystemTime(start);
  let shown = true;
  let scope = 'first';
  const target = new EventTarget();
  const access = new EventTarget();
  const calendar = { sessionForDate, ensure: vi.fn(async () => undefined) };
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
  it('rotates forty visible stocks at the paced rate with no viewport remount burst or first-screen starvation', async () => {
    const {shared, fetchQuote} = setup();
    const names = Array.from({ length: 40 }, (_, i) => `STK${i}`);
    const stops = names.map(s => shared.subscribe(s, 'board', vi.fn()));
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchQuote.mock.calls.map(([s]) => s)).toEqual([names[0]]);
    await vi.advanceTimersByTimeAsync(10 * minute - 2);
    expect(fetchQuote.mock.calls.map(([s]) => s)).toEqual(names.slice(0, 4));
    // Detach/reinsert and replace visible rows; neither can reset the shared clock.
    stops[0]!(); stops[1]!();
    stops.push(shared.subscribe(names[0]!, 'board', vi.fn()), shared.subscribe('EXTRA', 'board', vi.fn()));
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchQuote).toHaveBeenCalledTimes(4);
    await vi.advanceTimersByTimeAsync(105 * minute);
    const calls = fetchQuote.mock.calls.map(([s]) => s);
    expect(calls.slice(4)).not.toContain(names[1]);
    expect(new Set(calls.slice(0, 39)).size).toBe(39);
    expect(calls).toContain(names[39]);
    stops.forEach(stop => stop());
  });

  it('paces the full pre- and postmarket allowance through the last half hour without regular requests', async () => {
    const start = Date.parse('2026-12-16T09:00:00Z'); // 04:00 New York
    const open = Date.parse('2026-12-16T14:30:00Z');
    const close = Date.parse('2026-12-16T21:00:00Z');
    const end = Date.parse('2026-12-17T01:00:00Z');
    const { shared, fetchQuote } = setup(start);
    const attemptedAt: number[] = [];
    fetchQuote.mockImplementation(async symbol => { attemptedAt.push(Date.now()); return ok(symbol); });
    const off = Array.from({ length: 40 }, (_, i) => shared.subscribe(`STK${i}`, 'board', vi.fn()));
    await vi.advanceTimersByTimeAsync(end - start + 15 * minute);
    const premarket = attemptedAt.filter(t => t < open);
    expect(premarket).toHaveLength(120);
    expect(premarket.filter(t => t < start + 180 * minute).length).toBeLessThan(120);
    expect(premarket.some(t => t >= open - 30 * minute)).toBe(true);
    expect(attemptedAt.filter(t => t >= open && t < close)).toHaveLength(0);
    const post = attemptedAt.filter(t => t >= close);
    expect(post).toHaveLength(40);
    expect(post[0]).toBe(close);
    expect(post.filter(t => t < close + 60 * minute).length).toBeLessThan(40);
    expect(post.some(t => t >= end - 30 * minute)).toBe(true);
    expect(post.every(t => t < end)).toBe(true);
    off.forEach(stop => stop());
  });

  it('protects late-postmarket progress after yesterday’s 160 postmarket requests impede today’s premarket', async () => {
    const previousClose = Date.parse('2026-12-16T21:00:00Z'); // previous 16:00 ET
    const todayOpen = Date.parse('2026-12-17T14:30:00Z');
    const todayClose = Date.parse('2026-12-17T18:00:00Z'); // today’s 13:00 ET close (calendar fixture)
    const earliestExpiry = Date.parse('2026-12-17T21:00:00Z');
    const end = todayClose + 4 * 60 * minute;
    const { shared, fetchQuote } = setup(previousClose, (_market, date) => date === '2026-12-17'
      ? { open: todayOpen / 1000, close: todayClose / 1000, earlyClose: true }
      : undefined);
    const attempts: number[] = [];
    fetchQuote.mockImplementation(async symbol => { attempts.push(Date.now()); return ok(symbol); });
    const off = Array.from({ length: 40 }, (_, i) => shared.subscribe(`STK${i}`, 'board', vi.fn()));
    await vi.advanceTimersByTimeAsync(end - previousClose + 15 * minute);
    const earlier = attempts.filter(t => t < todayOpen);
    const today = attempts.filter(t => t >= todayClose);
    expect(earlier).toHaveLength(160);
    expect(attempts.filter(t => t >= todayOpen && t < todayClose)).toHaveLength(0);
    expect(today[0]).toBe(todayClose);
    const beforeExpiry = today.filter(t => t < earliestExpiry);
    expect(beforeExpiry.length).toBeGreaterThan(0);
    expect(beforeExpiry.length).toBeLessThan(40);
    expect(today.some(t => t >= end - 30 * minute)).toBe(true);
    expect(today.every(t => t < end)).toBe(true);
    for (const at of today) expect(attempts.filter(t => t <= at && at - t < 24 * 60 * minute).length).toBeLessThanOrEqual(200);
    off.forEach(stop => stop());
  });

  it.each([
    ['premarket', '2026-12-16T14:05:00Z', '2026-12-16T14:30:00Z'],
    ['postmarket', '2026-12-17T00:35:00Z', '2026-12-17T01:00:00Z'],
  ])('starts an eligible late %s tab immediately, but does not catch up by bursting', async (_mode, instant, close) => {
    const start = Date.parse(instant);
    const end = Date.parse(close);
    const { shared, fetchQuote, show } = setup(start);
    const attempts: [string, number][] = [];
    fetchQuote.mockImplementation(async symbol => { attempts.push([symbol, Date.now()]); return ok(symbol); });
    const off = Array.from({ length: 13 }, (_, i) => shared.subscribe(`STK${i}`, 'board', vi.fn()));
    await vi.advanceTimersByTimeAsync(1);
    expect(attempts).toEqual([['STK0', start]]);
    // Visibility churn neither widens the rate nor consumes the remainder in a short burst.
    show(false);
    show(true);
    await vi.advanceTimersByTimeAsync(minute);
    expect(attempts).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(end - start + minute);
    expect(attempts.at(-1)![1]).toBeGreaterThanOrEqual(end - 5 * minute);
    expect(attempts.every(([, t]) => t < end)).toBe(true);
    expect(new Set(attempts.map(([s]) => s)).size).toBeGreaterThanOrEqual(9);
    for (const [s, t] of attempts) {
      expect(attempts.filter(([, a]) => a <= t && t - a < 10 * minute).length).toBeLessThanOrEqual(8);
      expect(attempts.filter(([other, a]) => other === s && a <= t && t - a < 5 * minute)).toHaveLength(1);
    }
    off.forEach(stop => stop());
  });

  it('keeps the final shared slot for the end of the next premarket when the prior day is still rolling', async () => {
    const previousClose = Date.parse('2026-12-16T21:00:00Z');
    const start = Date.parse('2026-12-17T09:00:00Z');
    const open = Date.parse('2026-12-17T14:30:00Z');
    const { shared, fetchQuote } = setup(previousClose);
    const attempts: number[] = [];
    fetchQuote.mockImplementation(async symbol => { attempts.push(Date.now()); return ok(symbol); });
    const subscribe = () => Array.from({ length: 40 }, (_, i) => shared.subscribe(`STK${i}`, 'board', vi.fn()));
    const old = subscribe();
    await vi.advanceTimersByTimeAsync(238 * minute);
    expect(attempts).toHaveLength(159); // 119 shared + all 40 reserved yesterday.
    old.forEach(stop => stop());
    await vi.advanceTimersByTimeAsync(start - Date.now());
    const off = subscribe();
    await vi.advanceTimersByTimeAsync(open - start - 30 * minute - 1);
    expect(attempts).toHaveLength(159);
    await vi.advanceTimersByTimeAsync(1);
    expect(attempts).toHaveLength(160);
    expect(attempts.at(-1)).toBe(open - 30 * minute);
    await vi.advanceTimersByTimeAsync(30 * minute + 1);
    expect(attempts).toHaveLength(160);
    off.forEach(stop => stop());
  });

  it('does not send protected list quotes on a verified holiday', async () => {
    const day = Date.parse('2026-12-17T08:00Z');
    const { shared, fetchQuote } = setup(day, (_market, date) => date === '2026-12-17' ? null : undefined);
    const off = shared.subscribe('ANT', 'board', vi.fn());
    await vi.advanceTimersByTimeAsync(18 * 60 * minute);
    expect(fetchQuote).not.toHaveBeenCalled();
    off();
  });

  it('picks up an early close after a regular-hours calendar outage without requesting quotes during regular hours', async () => {
    const regular = Date.parse('2026-12-17T16:00:00Z');
    const close = Date.parse('2026-12-17T18:00:00Z');
    let loaded = false;
    const { shared, fetchQuote, calendar } = setup(regular, (_market, date) => loaded && date === '2026-12-17'
      ? { open: Date.parse('2026-12-17T14:30:00Z') / 1000, close: close / 1000, earlyClose: true }
      : undefined);
    const off = shared.subscribe('ANT', 'board', vi.fn());
    await vi.advanceTimersByTimeAsync(60 * minute);
    expect(calendar.ensure).toHaveBeenCalled();
    expect(fetchQuote).not.toHaveBeenCalled();
    loaded = true;
    await vi.advanceTimersByTimeAsync(60 * minute - 1);
    expect(fetchQuote).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchQuote).toHaveBeenCalledTimes(1);
    off();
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
      const postDay = step < 60 ? '2026-12-16' : step >= 22 * 60 && step < 23 * 60 ? '2026-12-17' : undefined;
      if (budget.reserve(now, postDay)) attempts.push(now);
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

  it('leaves the chart on its one-minute clock when the list is paced', async () => {
    const {shared, fetchQuote} = setup();
    const stops = Array.from({length: 16}, (_, index) => shared.subscribe(`STK${index}`, 'board', vi.fn()));
    await vi.advanceTimersByTimeAsync(minute);
    expect(fetchQuote).toHaveBeenCalledTimes(1);
    const off = shared.subscribe('NVDA', 'chart', vi.fn());
    await vi.advanceTimersByTimeAsync(minute + 1);
    expect(fetchQuote.mock.calls.slice(1).map(([symbol]) => symbol)).toEqual(['NVDA', 'NVDA']);
    off();
    stops.forEach(stop => stop());
  });

  it('pauses after transport errors and discards a pending response at logout', async () => {
    // The postmarket clock would allow the next symbol after 90s; the 2m error backoff wins.
    const {shared, fetchQuote, setScope} = setup(Date.parse('2026-12-17T00:10:00Z'));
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
