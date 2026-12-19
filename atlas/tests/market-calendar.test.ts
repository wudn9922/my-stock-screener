import { afterEach, describe, expect, it, vi } from 'vitest';
import fixture from './fixtures/market-calendar.json';
import { calendarSessionOpen, MarketCalendarStore, parseMarketCalendar } from '../src/market-data/MarketCalendar';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { LiveQuoteFeed } from '../src/market-data/LiveQuotes';
import { barEndTime, closedBars } from '../src/market-data/MarketTiming';
import { marketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';

// These suites exercise a signed-in session; tests/market-proxy-access.test.ts covers the signed-out gate.
marketProxyAccess.useTokenSource(staticTokenSource('test-token'));

const us = getMarketProfile('AAPL'), tw = getMarketProfile('2330.TW');
const at = (date: string) => Date.parse(date);
const store = (value: unknown = fixture) => new MarketCalendarStore({ fetcher: vi.fn(async () => Response.json(value)) });
afterEach(() => vi.useRealTimers());

describe('published exchange calendar', () => {
  it('parses XTAI/XNYS sessions and rejects corrupt bounds, zones, rows and dates', () => {
    expect(parseMarketCalendar(fixture)?.version).toBe(1);
    const variants = [null, {}, { ...fixture, version: 2 }, { ...fixture, validTo: '2026-02-30' },
      { ...fixture, validFrom: '2028-01-01' }, { ...fixture, generatedAt: 'bad' }];
    for (const value of variants) expect(parseMarketCalendar(value)).toBeNull();
    for (const mutate of [
      (x: typeof fixture) => { x.markets.US.timezone = 'Asia/Taipei'; },
      (x: typeof fixture) => { x.markets.US.sessions['2026-11-27'].close = 0; },
      (x: typeof fixture) => { x.markets.US.sessions['2026-11-27'].open += 86400; },
      (x: typeof fixture) => { x.markets.US.sessions = {} as typeof fixture.markets.US.sessions; },
    ]) {
      const value = structuredClone(fixture); mutate(value); expect(parseMarketCalendar(value)).toBeNull();
    }
  });

  it('knows Taiwan national/Lunar holidays, US Thanksgiving and weekends', async () => {
    const calendar = store(); await calendar.ensure(at('2026-10-08T12:00:00Z'));
    for (const [profile, date] of [[tw, '2026-10-09T03:00:00Z'], [tw, '2027-02-08T03:00:00Z'],
      [us, '2026-11-26T16:00:00Z'], [us, '2026-11-28T16:00:00Z']] as const)
      expect(calendarSessionOpen(calendar, profile, at(date))).toBe(false);
  });

  it('stops at the exact 13:00 NY early close and retains normal final-print grace', async () => {
    const calendar = store(); await calendar.ensure(at('2026-11-27T17:59:59Z'));
    expect(calendarSessionOpen(calendar, us, at('2026-11-27T17:59:59Z'))).toBe(true);
    expect(calendarSessionOpen(calendar, us, at('2026-11-27T18:00:00Z'))).toBe(false);
    expect(calendarSessionOpen(calendar, us, at('2026-11-27T18:10:00Z'))).toBe(false);
    expect(calendarSessionOpen(calendar, us, at('2026-11-04T21:10:00Z'))).toBe(true);
    expect(calendarSessionOpen(calendar, us, at('2026-11-04T21:10:00Z'), 0)).toBe(false);
  });

  it('uses actual DST opens and treats missing/out-of-range calendars as unknown', async () => {
    const calendar = store(); await calendar.ensure(at('2026-10-08T12:00:00Z'));
    expect(calendarSessionOpen(calendar, us, at('2026-10-08T13:29:59Z'))).toBe(false);
    expect(calendarSessionOpen(calendar, us, at('2026-10-08T13:30:00Z'))).toBe(true);
    expect(calendarSessionOpen(calendar, us, at('2026-11-04T14:29:59Z'))).toBe(false);
    expect(calendarSessionOpen(calendar, us, at('2026-11-04T14:30:00Z'))).toBe(true);
    expect(calendarSessionOpen(calendar, tw, at('2028-01-05T03:00:00Z'))).toBeUndefined();
    const invalid = store({}); await invalid.ensure(at('2026-11-04T16:00:00Z'));
    expect(calendarSessionOpen(invalid, us, at('2026-11-04T16:00:00Z'))).toBeUndefined();
  });

  it('deduplicates concurrent reads, refreshes next day, and fails softly on HTTP/network errors', async () => {
    const fetcher = vi.fn(async () => Response.json(fixture));
    const calendar = new MarketCalendarStore({ fetcher });
    const now = at('2026-11-04T16:00:00Z');
    await Promise.all([calendar.ensure(now), calendar.ensure(now)]);
    expect(fetcher).toHaveBeenCalledTimes(1);
    await calendar.ensure(now + 86400_000); expect(fetcher).toHaveBeenCalledTimes(2);
    for (const fail of [async () => new Response('', { status: 404 }), async () => { throw new Error('offline'); }]) {
      const missing = new MarketCalendarStore({ fetcher: vi.fn(fail) });
      await missing.ensure(now); expect(missing.session(us, now)).toBeUndefined();
    }
  });

  it('retries failed calendar reads on demand with backoff, but keeps a valid document for the day', async () => {
    const fetcher = vi.fn(async () => Response.json(fixture))
      .mockRejectedValueOnce(new DOMException('timed out', 'TimeoutError'))
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(Response.json({ version: 2 }));
    const calendar = new MarketCalendarStore({ fetcher });
    const now = at('2026-12-25T10:00:00Z');
    let elapsed = 0;
    for (const delay of [60_000, 120_000, 240_000]) {
      const count = fetcher.mock.calls.length;
      await Promise.all([calendar.ensure(now + elapsed), calendar.ensure(now + elapsed)]);
      expect(calendar.session(us, now)).toBeUndefined();
      elapsed += delay;
      await calendar.ensure(now + elapsed - 1);
      expect(fetcher).toHaveBeenCalledTimes(count + 1);
    }
    await Promise.all([calendar.ensure(now + elapsed), calendar.ensure(now + elapsed)]);
    expect(calendar.session(us, now)).toBeNull();
    await calendar.ensure(now + 3600_000);
    expect(fetcher).toHaveBeenCalledTimes(4);
  });

  it('does not let an earlier UTC day overwrite a new day or defer its next read', async () => {
    let rejectOld!: () => void;
    const old = new Promise<Response>((_, reject) => { rejectOld = () => reject(new Error('late failure')); });
    const fetcher = vi.fn(async () => Response.json(fixture)).mockReturnValueOnce(old);
    const calendar = new MarketCalendarStore({ fetcher });
    const midnight = at('2026-12-25T00:00:00Z');
    const pending = calendar.ensure(midnight - 1);
    await calendar.ensure(midnight);
    rejectOld();
    await pending;
    await calendar.ensure(midnight + 60_000);
    expect(calendar.sessionForDate('US', '2026-12-25')).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(2);
  });
});

describe('US backtest on shortened sessions', () => {
  const seconds = (value: string) => at(value) / 1000;
  it('admits the real AAPL Nov. 27 daily bar after early close but never promotes a pre-close retrieval', async () => {
    const calendar = store();
    await calendar.ensure(at('2026-11-27T18:05:00Z'));
    const time = seconds('2026-11-27T00:00:00Z');
    const row = { time, open: 358.44, high: 359.5, low: 355.64, close: 358.54, volume: 22683910 };
    const before = seconds('2026-11-27T17:59:59Z');
    const after = seconds('2026-11-27T18:05:00Z');
    expect(closedBars({ bars: [row], market: us, asOf: before }, '1D', after, calendar)).toEqual([]);
    expect(closedBars({ bars: [row], market: us, asOf: after }, '1D', before, calendar)).toEqual([]);
    expect(closedBars({ bars: [row], market: us, asOf: after }, '1D', after, calendar)).toEqual([row]);
    expect(closedBars({ bars: [row], market: us, asOf: after }, '1D', after)).toEqual([]);
  });

  it('truncates the last hour, excludes after-hours, and completes the Christmas week on Thursday', async () => {
    const calendar = store();
    await calendar.ensure(at('2026-12-24T18:05:00Z'));
    const close = seconds('2026-12-24T18:00:00Z');
    expect(barEndTime(seconds('2026-12-24T17:30:00Z'), '1H', us, calendar)).toBe(close);
    expect(barEndTime(seconds('2026-12-24T18:00:00Z'), '5m', us, calendar)).toBe(Infinity);
    expect(barEndTime(seconds('2026-12-25T15:30:00Z'), '1H', us, calendar)).toBe(Infinity);
    expect(barEndTime(seconds('2026-12-21T00:00:00Z'), '1W', us, calendar)).toBe(close);
    expect(barEndTime(seconds('2026-12-25T00:00:00Z'), '1D', us, calendar)).toBe(Infinity);
  });

  it('keeps normal closes, monthly timing, Taiwan timing, and out-of-coverage fallbacks', async () => {
    const calendar = store();
    await calendar.ensure(at('2026-11-27T18:05:00Z'));
    const day = seconds('2026-11-04T00:00:00Z');
    expect(barEndTime(day, '1D', us, calendar)).toBe(seconds('2026-11-04T21:00:00Z'));
    for (const [time, timeframe, market] of [
      [day, '1M', us], [day, '1D', tw], [seconds('2028-01-05T00:00:00Z'), '1D', us],
      [seconds('2028-01-05T15:30:00Z'), '1H', us],
    ] as const) {
      expect(barEndTime(time, timeframe, market, calendar)).toBe(barEndTime(time, timeframe, market));
    }
  });
});

describe('existing LiveQuoteFeed with calendar', () => {
  function setup(date: string, responseOk = true, calendar = store(), symbol = 'AAPL') {
    let now = at(date);
    const fetcher = vi.fn(async () => responseOk ? Response.json({ results: {}, errors: {} }) : new Response('', { status: 502 }));
    const feed = new LiveQuoteFeed('https://edge.test/market-chart', { fetcher, calendar, now: () => now, visible: () => true });
    const unsubscribe = feed.subscribe(symbol, () => undefined);
    return { feed, fetcher, unsubscribe, advance: (ms: number) => { now += ms; } };
  }

  it('polls Sydney final cash prints in its own verified window, not the New York session', async () => {
    const date = '2026-12-18';
    const au = { timezone: 'Australia/Sydney', sessions: { [date]: {
      open: at('2026-12-17T23:00:00Z') / 1000, close: at(date + 'T05:00:00Z') / 1000, earlyClose: false,
    } } };
    const calendar = store({ ...fixture, markets: { ...fixture.markets, AU: au } });
    const { feed, fetcher, unsubscribe, advance } = setup(date + 'T05:14:00Z', true, calendar, '^AXJO');
    try {
      await feed.poll(false);
      expect(fetcher).toHaveBeenCalledTimes(1);
      advance(120_000);
      await feed.poll(true);
      expect(fetcher).toHaveBeenCalledTimes(2);
      advance(15 * 60_000);
      await feed.poll(true);
      expect(fetcher).toHaveBeenCalledTimes(2);
      advance(10 * 60 * 60_000); // New York session is now open.
      await feed.poll(true);
      expect(fetcher).toHaveBeenCalledTimes(2);
    } finally { unsubscribe(); }
  });

  it.each([
    ['US Thanksgiving', '2026-11-26T16:00:00Z', 'AAPL'],
    ['Taiwan national holiday', '2026-10-09T03:00:00Z', '2330.TW'],
    ['Taiwan Lunar holiday', '2027-02-08T03:00:00Z', '6488.TWO'],
  ])('%s reads last close once, without periodic polling', async (_, date, symbol) => {
    vi.useFakeTimers(); const value = setup(date, true, store(), symbol);
    try {
      await value.feed.poll(false); expect(value.fetcher).toHaveBeenCalledTimes(1);
      for (let n = 0; n < 3; n++) { value.advance(60_000); await value.feed.poll(true); }
      expect(value.fetcher).toHaveBeenCalledTimes(1);
    } finally { value.unsubscribe(); }
  });

  it.each([
    ['still offline', '2026-11-04T16:00:00Z', false, 2],
    ['recovered session', '2026-11-04T16:00:00Z', true, 2],
    ['recovered holiday', '2026-11-26T16:00:00Z', true, 1],
  ] as const)('coalesces a minute tick during a subscription calendar retry: %s', async (_, date, recovered, batches) => {
    vi.useFakeTimers();
    let release!: (response: Response) => void;
    const retry = new Promise<Response>(resolve => { release = resolve; });
    const fetcher = vi.fn(async () => retry).mockRejectedValueOnce(new Error('offline'));
    const value = setup(date, true, new MarketCalendarStore({ fetcher }));
    try {
      await value.feed.poll(false);
      value.advance(60_000);
      const kick = value.feed.poll(false);
      expect(fetcher).toHaveBeenCalledTimes(2);
      expect(value.feed.poll(true)).toBe(kick);
      release(recovered ? Response.json(fixture) : new Response(null, { status: 503 }));
      await kick;
      expect(value.fetcher).toHaveBeenCalledTimes(batches);
      value.advance(60_000);
      await value.feed.poll(false);
      expect(value.fetcher).toHaveBeenCalledTimes(batches);
    } finally { value.unsubscribe(); }
  });

  it('does not periodically retry failed initial quotes on a known holiday', async () => {
    vi.useFakeTimers(); const value = setup('2026-11-26T16:00:00Z', false);
    try {
      await value.feed.poll(false); value.advance(300_000); await value.feed.poll(true);
      expect(value.fetcher).toHaveBeenCalledTimes(1);
    } finally { value.unsubscribe(); }
  });

  it('updates before early close, then stops at 13:00 without normal close grace', async () => {
    vi.useFakeTimers(); const value = setup('2026-11-27T17:57:00Z');
    try {
      await value.feed.poll(false); value.advance(60_000); await value.feed.poll(true);
      expect(value.fetcher).toHaveBeenCalledTimes(2);
      value.advance(120_000); await value.feed.poll(true);
      value.advance(600_000); await value.feed.poll(true);
      expect(value.fetcher).toHaveBeenCalledTimes(2);
    } finally { value.unsubscribe(); }
  });

  it('falls back to original weekday session rules if calendar is unavailable', async () => {
    vi.useFakeTimers(); const value = setup('2026-11-04T16:00:00Z', true, store({}));
    try {
      await value.feed.poll(false); value.advance(60_000); await value.feed.poll(true);
      expect(value.fetcher).toHaveBeenCalledTimes(2);
    } finally { value.unsubscribe(); }
  });
});


it('validates optional AU independently; missing/malformed AU is not an invented holiday', async () => {
  const date = '2026-12-24';
  const au = { timezone: 'Australia/Sydney', sessions: { [date]: {
    open: at('2026-12-23T23:00:00Z') / 1000, close: at('2026-12-24T03:10:00Z') / 1000, earlyClose: true,
  } } };
  const load = async (value: unknown) => {
    const calendar = store(value);
    await calendar.ensure(at('2026-12-24T03:26:00Z'));
    return calendar;
  };
  const valid = await load({ ...fixture, markets: { ...fixture.markets, AU: au } });
  expect(valid.sessionForDate('AU', date)).toEqual(au.sessions[date]);
  expect(valid.sessionForDate('AU', '2026-12-25')).toBeNull();
  const invalid = await load({ ...fixture, markets: { ...fixture.markets, AU: { ...au, timezone: 'Asia/Taipei' } } });
  expect(invalid.sessionForDate('AU', date)).toBeUndefined();
  expect(invalid.sessionForDate('US', '2026-11-27')).toEqual(fixture.markets.US.sessions['2026-11-27']);
});
