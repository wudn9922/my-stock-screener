import { afterEach, describe, expect, it, vi } from 'vitest';
import fixture from './fixtures/market-calendar.json';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import { MarketProxyAccess, staticTokenSource, MarketLoginRequiredError } from '../src/market-data/marketProxyAccess';
import { selectExtendedQuote, type ExtendedSnapshot } from '../src/market-data/extendedQuotes';
import type { Quote } from '../src/market-data/MarketDataProvider';
import {
  extendedFromChart,
  extendedWindowAt,
  fetchLiveExtendedQuote,
  LIVE_EXTENDED_SOURCE,
  liveExtendedUrl,
  watchLiveExtendedQuote,
  type LiveExtendedQuote,
} from '../src/market-data/liveExtendedQuotes';

const sec = (iso: string) => Date.parse(iso) / 1000;
async function publishedCalendar() {
  const store = new MarketCalendarStore({ fetcher: vi.fn(async () => Response.json(fixture)) });
  await store.ensure(Date.parse('2026-12-10T12:00:00Z'));
  return store;
}
/** No published calendar (fetch failed): weekday + fixed-hour fallback. */
async function missingCalendar() {
  const store = new MarketCalendarStore({ fetcher: vi.fn(async () => new Response('', { status: 404 })) });
  await store.ensure(Date.parse('2026-12-10T12:00:00Z'));
  return store;
}
afterEach(() => { vi.useRealTimers(); });

describe('New York extended-session windows', () => {
  it('detects pre-market 04:00–09:30 and post-market 16:00–20:00 on a trading day (EST)', async () => {
    const calendar = await publishedCalendar();
    const at = (iso: string) => extendedWindowAt(sec(iso), calendar)?.mode ?? null;
    expect(at('2026-12-10T08:59:00Z')).toBeNull(); // 03:59
    expect(at('2026-12-10T09:00:00Z')).toBe('pre'); // 04:00
    expect(at('2026-12-10T14:29:00Z')).toBe('pre'); // 09:29
    expect(at('2026-12-10T14:30:00Z')).toBeNull(); // regular open
    expect(at('2026-12-10T20:59:00Z')).toBeNull(); // 15:59
    expect(at('2026-12-10T21:00:00Z')).toBe('post'); // 16:00
    expect(at('2026-12-11T00:59:00Z')).toBe('post'); // 19:59 on 12/10
    expect(at('2026-12-11T01:00:00Z')).toBeNull(); // 20:00
  });

  it('has no window on weekends or calendar holidays, and a 13:00–17:00 post session after an early close', async () => {
    const calendar = await publishedCalendar();
    const at = (iso: string) => extendedWindowAt(sec(iso), calendar)?.mode ?? null;
    expect(at('2026-12-12T10:00:00Z')).toBeNull(); // Saturday pre-market hours
    expect(at('2026-12-13T22:00:00Z')).toBeNull(); // Sunday post-market hours
    expect(at('2026-11-26T10:00:00Z')).toBeNull(); // Thanksgiving
    expect(at('2026-11-26T22:00:00Z')).toBeNull();
    expect(at('2026-12-25T10:00:00Z')).toBeNull(); // Christmas
    expect(at('2026-11-27T18:30:00Z')).toBe('post'); // 13:30 after the 13:00 early close
    expect(at('2026-11-27T21:59:00Z')).toBe('post'); // 16:59
    expect(at('2026-11-27T22:00:00Z')).toBeNull(); // 17:00
  });

  it('falls back to weekday fixed hours, including daylight saving, without a calendar', async () => {
    const calendar = await missingCalendar();
    const at = (iso: string) => extendedWindowAt(sec(iso), calendar)?.mode ?? null;
    expect(at('2026-12-10T10:00:00Z')).toBe('pre');
    expect(at('2026-07-15T08:30:00Z')).toBe('pre'); // 04:30 EDT
    expect(at('2026-07-15T08:00:00Z')).toBe('pre'); // 04:00 EDT
    expect(at('2026-07-15T07:59:00Z')).toBeNull(); // 03:59 EDT (04:59 if read as EST)
    expect(at('2026-07-15T23:30:00Z')).toBe('post'); // 19:30 EDT
    expect(at('2026-12-12T10:00:00Z')).toBeNull(); // Saturday
  });
});

function chart(rows: [string, number | null, number | null][], meta: Record<string, unknown> = {}) {
  return {
    chart: {
      result: [{
        meta: { symbol: 'AAPL', regularMarketPrice: 100, ...meta },
        timestamp: rows.map(([time]) => sec(time)),
        indicators: { quote: [{
          open: rows.map(([, close]) => close), high: rows.map(([, close]) => close), low: rows.map(([, close]) => close),
          close: rows.map(([, close]) => close), volume: rows.map(([, , volume]) => volume),
        }] },
      }],
      error: null,
    },
  };
}

describe('extended price from 1-minute prepost bars', () => {
  it('uses the last bar with volume in each window, timed at the bar, and skips zero-volume bars', async () => {
    const calendar = await publishedCalendar();
    const raw = chart([
      ['2026-12-10T10:00:00Z', 98, 50], // pre 05:00
      ['2026-12-10T10:01:00Z', 97, 0], // pre, zero volume: not a trade
      ['2026-12-10T20:59:00Z', 99, 1000], // regular
      ['2026-12-10T21:00:00Z', 101, 120], // post 16:00
      ['2026-12-10T21:01:00Z', 150, 0], // post, zero volume
      ['2026-12-10T21:02:00Z', null, null],
    ]);
    const value = extendedFromChart(raw, 'AAPL', sec('2026-12-10T21:03:00Z'), calendar);
    expect(value).toEqual({
      symbol: 'AAPL', retrievedAt: sec('2026-12-10T21:03:00Z'),
      pre: { price: 98, asOf: sec('2026-12-10T10:00:00Z'), source: LIVE_EXTENDED_SOURCE },
      post: { price: 101, asOf: sec('2026-12-10T21:00:00Z'), source: LIVE_EXTENDED_SOURCE },
    });
  });

  it('falls back to meta pre/postMarketPrice only when it is consistent', async () => {
    const calendar = await publishedCalendar();
    const zeroOnly: [string, number, number][] = [['2026-12-10T20:59:00Z', 99, 1000], ['2026-12-10T21:01:00Z', 150, 0]];
    const retrieved = sec('2026-12-10T21:10:00Z');
    expect(extendedFromChart(chart(zeroOnly, { postMarketPrice: 103, postMarketTime: sec('2026-12-10T21:05:00Z') }), 'AAPL', retrieved, calendar)?.post)
      .toEqual({ price: 103, asOf: sec('2026-12-10T21:05:00Z'), source: LIVE_EXTENDED_SOURCE });
    // Meta time inside the regular session, from an earlier date, labelled as the other session, or in the future: ignored.
    for (const meta of [
      { postMarketPrice: 103, postMarketTime: sec('2026-12-10T18:00:00Z') },
      { postMarketPrice: 103, postMarketTime: sec('2026-12-09T21:05:00Z') },
      { preMarketPrice: 103, preMarketTime: sec('2026-12-10T21:05:00Z') },
      { postMarketPrice: 103, postMarketTime: sec('2026-12-10T22:00:00Z') },
    ]) expect(extendedFromChart(chart(zeroOnly, meta), 'AAPL', retrieved, calendar)).toBeNull();
    // A volume bar wins over meta.
    expect(extendedFromChart(chart([['2026-12-10T21:00:00Z', 101, 5]], { postMarketPrice: 103, postMarketTime: sec('2026-12-10T21:05:00Z') }), 'AAPL', retrieved, calendar)?.post?.price).toBe(101);
  });

  it.each([
    ['pre', '2026-12-24T10:55:00Z', '2026-12-24T10:57:00Z'],
    ['post', '2026-12-24T18:03:00Z', '2026-12-24T18:04:00Z'], // early close
  ] as const)('keeps today’s %s quote when the minute array still ends yesterday', async (mode, observed, now) => {
    const calendar = await publishedCalendar();
    const raw = chart([['2026-12-23T11:00:00Z', 98, 75], ['2026-12-24T00:59:00Z', 101, 100]], {
      [mode + 'MarketPrice']: 105, [mode + 'MarketTime']: sec(observed),
    });
    expect(extendedFromChart(raw, 'AAPL', sec(now), calendar)).toEqual({
      symbol: 'AAPL', retrievedAt: sec(now), [mode]: { price: 105, asOf: sec(observed), source: LIVE_EXTENDED_SOURCE },
    });
  });

  it('reads a dated quote without manufacturing minute bars when indicators are absent', async () => {
    const calendar = await publishedCalendar();
    const at = sec('2026-12-24T10:55:00Z');
    const result = { meta: { symbol: 'AAPL', preMarketTime: at, preMarketPrice: 105 } };
    expect(extendedFromChart({ chart: { result: [result] } }, 'AAPL', at + 60, calendar)?.pre)
      .toEqual({ price: 105, asOf: at, source: LIVE_EXTENDED_SOURCE });
  });

  it('ignores extended bars from an earlier New York date in the same response', async () => {
    const calendar = await publishedCalendar();
    const raw = chart([['2026-12-09T22:00:00Z', 95, 10], ['2026-12-10T10:00:00Z', 98, 5]]);
    expect(extendedFromChart(raw, 'AAPL', sec('2026-12-10T10:05:00Z'), calendar)).toEqual({ symbol: 'AAPL', retrievedAt: sec('2026-12-10T10:05:00Z'),
      pre: { price: 98, asOf: sec('2026-12-10T10:00:00Z'), source: LIVE_EXTENDED_SOURCE } });
  });

  it('rejects another symbol and malformed payloads', async () => {
    const calendar = await publishedCalendar();
    expect(extendedFromChart(chart([['2026-12-10T21:00:00Z', 101, 5]]), 'NVDA', sec('2026-12-10T21:10:00Z'), calendar)).toBeNull();
    expect(extendedFromChart({ chart: { result: [] } }, 'AAPL', 0, calendar)).toBeNull();
    expect(extendedFromChart(null, 'AAPL', 0, calendar)).toBeNull();
  });
});

describe('live extended request', () => {
  it('requests 1m with prepost=1 for one symbol through the signed-in gate', async () => {
    const calendar = await publishedCalendar();
    const fetcher = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => Response.json(chart([['2026-12-10T21:00:00Z', 101, 5]])));
    const value = await fetchLiveExtendedQuote('AAPL', { proxyUrl: 'https://edge.test/functions/v1/market-chart', fetcher,
      access: new MarketProxyAccess(staticTokenSource('token-1')), calendar, now: () => Date.parse('2026-12-10T21:01:00Z') });
    expect(value?.post?.price).toBe(101);
    const url = new URL(String(fetcher.mock.calls[0]![0]));
    expect(Object.fromEntries(url.searchParams)).toEqual({ symbol: 'AAPL', interval: '1m', range: '1d', events: '0', prepost: '1' });
    expect(new Headers(fetcher.mock.calls[0]![1]!.headers).get('X-Atlas-Token')).toBe('token-1');
    expect(liveExtendedUrl('https://edge.test/f?x=1', 'BRK-B')).toBe('https://edge.test/f?x=1&symbol=BRK-B&interval=1m&range=1d&events=0&prepost=1');
  });

  it('only marks a checked empty session for a valid same-ticker minute response', async () => {
    const at = Date.parse('2026-12-10T12:31:00Z');
    const calendar = await publishedCalendar();
    const access = new MarketProxyAccess(staticTokenSource('token-1'));
    const meta = { hasPrePostMarketData: true, dataGranularity: '1m', exchangeTimezoneName: 'America/New_York' };
    const receive = (raw: unknown) => fetchLiveExtendedQuote('AAPL', {
      proxyUrl: 'https://edge.test/f', access, calendar, now: () => at, fetcher: async () => Response.json(raw),
    });
    const expected = { symbol: 'AAPL', retrievedAt: at / 1000, emptySessionStart: sec('2026-12-10T09:00:00Z') };
    expect(await receive(chart([], meta))).toEqual(expected);
    expect(await receive(chart([['2026-12-10T12:30:00Z', 150, 0]], meta))).toEqual(expected);
    expect(await receive(chart([], { ...meta, symbol: 'NVDA' }))).toBeNull();
    expect(await receive(chart([], { ...meta, dataGranularity: '1d' }))).toBeNull();
    expect(await receive(chart([['2026-12-10T12:30:00Z', 150, null]], meta))).toBeNull();
    expect(await receive(chart([['2026-12-09T16:30:00Z', 150, 75]], meta))).toBeNull();
    const wrongShape = chart([], meta);
    expect(await receive({ chart: { result: [{ ...wrongShape.chart.result[0], timestamp: 'not an array' }] } })).toBeNull();
  });

  it('sends nothing while signed out and throws on an HTTP failure', async () => {
    const fetcher = vi.fn(async () => new Response('', { status: 502 }));
    await expect(fetchLiveExtendedQuote('AAPL', { proxyUrl: 'https://edge.test/f', fetcher, access: new MarketProxyAccess(staticTokenSource(null)) }))
      .rejects.toBeInstanceOf(MarketLoginRequiredError);
    expect(fetcher).not.toHaveBeenCalled();
    await expect(fetchLiveExtendedQuote('AAPL', { proxyUrl: 'https://edge.test/f', fetcher, access: new MarketProxyAccess(staticTokenSource('t')) }))
      .rejects.toThrow('HTTP 502');
    await expect(fetchLiveExtendedQuote('AAPL', { proxyUrl: '', fetcher })).rejects.toThrow();
  });
});

describe('60-second live extended polling', () => {
  const live = (price: number, asOf: number): LiveExtendedQuote => ({ symbol: 'AAPL', retrievedAt: asOf, post: { price, asOf } });
  async function setup(start: string, calendar?: MarketCalendarStore) {
    const store = calendar ?? await publishedCalendar();
    vi.useFakeTimers();
    vi.setSystemTime(Date.parse(start));
    let shown = true;
    const target = new EventTarget();
    const fetchQuote = vi.fn(async (_symbol: string, _signal: AbortSignal) => live(101, Date.now() / 1000));
    const listener = vi.fn();
    const onError = vi.fn();
    const stop = watchLiveExtendedQuote('AAPL', listener, { fetchQuote, calendar: store, visible: () => shown, visibilityTarget: target, onError });
    const setVisible = (value: boolean) => { shown = value; target.dispatchEvent(new Event('visibilitychange')); };
    return { fetchQuote, listener, onError, stop, setVisible };
  }

  it('polls once a minute in post-market and stops when the session ends', async () => {
    const h = await setup('2026-12-11T00:57:30Z'); // 19:57:30 ET
    await vi.advanceTimersByTimeAsync(0);
    expect(h.fetchQuote).toHaveBeenCalledTimes(1);
    expect(h.listener).toHaveBeenCalledWith(expect.objectContaining({ post: expect.objectContaining({ price: 101 }) }));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(h.fetchQuote).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(60_000); // 19:59:30
    expect(h.fetchQuote).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(10 * 60_000); // past 20:00: session over
    expect(h.fetchQuote).toHaveBeenCalledTimes(3);
    h.stop();
  });

  it('stops while the tab is hidden, aborts a pending request, and resumes when visible again', async () => {
    const h = await setup('2026-12-10T10:00:00Z'); // 05:00 ET pre-market
    await vi.advanceTimersByTimeAsync(0);
    expect(h.fetchQuote).toHaveBeenCalledTimes(1);
    h.setVisible(false);
    await vi.advanceTimersByTimeAsync(5 * 60_000);
    expect(h.fetchQuote).toHaveBeenCalledTimes(1);
    h.setVisible(true);
    await vi.advanceTimersByTimeAsync(0);
    expect(h.fetchQuote).toHaveBeenCalledTimes(2);
    // Hidden during a request: it is aborted and its result is not shown.
    let release!: () => void;
    h.fetchQuote.mockImplementationOnce((_symbol, signal) => new Promise((resolve) => { release = () => resolve(live(120, 1)); void signal; }));
    await vi.advanceTimersByTimeAsync(60_000);
    expect(h.fetchQuote).toHaveBeenCalledTimes(3);
    const signal = h.fetchQuote.mock.calls[2]![1];
    h.setVisible(false);
    expect(signal.aborted).toBe(true);
    release();
    await vi.advanceTimersByTimeAsync(0);
    expect(h.listener).not.toHaveBeenCalledWith(expect.objectContaining({ post: expect.objectContaining({ price: 120 }) }));
    h.stop();
  });

  it('sends nothing during the regular session, on weekends and holidays, or after stop', async () => {
    for (const start of ['2026-12-10T16:00:00Z', '2026-12-12T10:00:00Z', '2026-11-26T22:00:00Z']) {
      const h = await setup(start);
      await vi.advanceTimersByTimeAsync(5 * 60_000);
      expect(h.fetchQuote).not.toHaveBeenCalled();
      h.stop();
      vi.useRealTimers();
    }
    const h = await setup('2026-12-10T21:30:00Z');
    await vi.advanceTimersByTimeAsync(0);
    h.stop();
    await vi.advanceTimersByTimeAsync(5 * 60_000);
    expect(h.fetchQuote).toHaveBeenCalledTimes(1);
  });

  it('stops Christmas fallback polling when the calendar recovers during the same UTC day', async () => {
    const fetcher = vi.fn(async () => Response.json(fixture)).mockRejectedValueOnce(new TypeError('offline'));
    const calendar = new MarketCalendarStore({ fetcher });
    const h = await setup('2026-12-25T22:30:00Z', calendar); // Friday, 17:30 ET
    try {
      await vi.advanceTimersByTimeAsync(0);
      expect(h.fetchQuote).toHaveBeenCalledTimes(1); // Original weekday fallback while unavailable.
      await vi.advanceTimersByTimeAsync(5 * 60_000);
      expect(fetcher).toHaveBeenCalledTimes(2);
      expect(calendar.sessionForDate('US', '2026-12-25')).toBeNull();
      expect(h.fetchQuote).toHaveBeenCalledTimes(1);
    } finally { h.stop(); }
  });

  it('keeps polling after a failure without replacing the last value', async () => {
    const h = await setup('2026-12-10T21:30:00Z');
    h.fetchQuote.mockRejectedValueOnce(new Error('HTTP 502'));
    await vi.advanceTimersByTimeAsync(0);
    expect(h.onError).toHaveBeenCalledTimes(1);
    expect(h.listener).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(h.listener).toHaveBeenCalledTimes(1);
    h.stop();
  });
});

describe('live price, published snapshot and the stale rule', () => {
  const now = sec('2026-12-10T21:30:00Z');
  const quote: Quote = { symbol: 'AAPL', price: 100, change: 1, changePercent: 1, asOf: sec('2026-12-10T21:00:00Z') };
  const snapshot: ExtendedSnapshot = { version: 1, symbol: 'AAPL', checkedAt: '2026-12-10T21:20:00Z', source: 'Nasdaq 公開快照（非即時）',
    pre: { status: 'unavailable' }, post: { status: 'ok', price: 102, asOf: '2026-12-10T21:15:00Z' } };

  it('prefers a newer live trade, labelled as Yahoo delayed data', () => {
    const value = selectExtendedQuote('AAPL', quote, snapshot, now, { live: { symbol: 'AAPL', post: { price: 104, asOf: sec('2026-12-10T21:28:00Z') } } });
    expect(value).toMatchObject({ mode: 'post', price: 104, source: 'Yahoo 延遲行情' });
  });

  it('falls back to the published snapshot when the live poll failed or found nothing', () => {
    for (const live of [undefined, null, { symbol: 'AAPL' }, { symbol: 'NVDA', post: { price: 104, asOf: now - 60 } }])
      expect(selectExtendedQuote('AAPL', quote, snapshot, now, { live })).toMatchObject({ price: 102, source: 'Nasdaq 公開快照（非即時）' });
    // An older live trade loses to a newer snapshot trade.
    expect(selectExtendedQuote('AAPL', quote, snapshot, now, { live: { symbol: 'AAPL', post: { price: 101, asOf: sec('2026-12-10T21:05:00Z') } } })?.price).toBe(102);
  });

  it('hides an old snapshot that a later regular session supersedes when there is no live trade', () => {
    const old: ExtendedSnapshot = { ...snapshot, post: { status: 'stale', price: 84.27, asOf: '2026-11-26T00:59:58Z' } };
    expect(selectExtendedQuote('AAPL', quote, old, now, { live: null })).toBeUndefined();
    expect(selectExtendedQuote('AAPL', quote, old, now, { live: { symbol: 'AAPL', post: { price: 101, asOf: sec('2026-12-10T21:29:00Z') } } })?.price).toBe(101);
  });
});

describe('Yahoo extended minute references without a verified trade', () => {
  const received = sec('2026-12-16T12:35:30Z');
  const meta = { symbol: 'ANT', dataGranularity: '1m', hasPrePostMarketData: true, exchangeTimezoneName: 'America/New_York' };
  function sample() {
    const raw = chart([['2026-12-16T12:35:00Z', 134.74, 0], ['2026-12-16T12:36:00Z', 134.8, 0]], meta);
    const bars = raw.chart.result[0]!.indicators.quote[0]!;
    Object.assign(bars, { open: [134.6, 134.74], high: [134.75, 134.8], low: [134.5401, 134.65] });
    return { raw, bars };
  }
  it('shows the changing ANT 07:35 bar without inventing a trade, then picks up the next minute', () => {
    const { raw } = sample();
    expect(extendedFromChart(raw, 'ANT', received)?.pre).toMatchObject({ price: 134.74, asOf: received - 30, indicative: true });
    expect(extendedFromChart(raw, 'ANT', received + 60)?.pre).toMatchObject({ price: 134.8, asOf: received + 30, indicative: true });
    expect(extendedFromChart(raw, 'NVDA', received)).toBeNull();
  });
  it('rejects malformed, flat and wrong-feed bars; a newer verified quote wins', () => {
    const { raw, bars } = sample();
    const info = raw.chart.result[0]!.meta;
    Object.assign(info, { preMarketPrice: 135, preMarketTime: received - 1 });
    expect(extendedFromChart(raw, 'ANT', received)?.pre).toEqual({ price: 135, asOf: received - 1, source: LIVE_EXTENDED_SOURCE });
    Object.assign(info, { preMarketPrice: undefined, dataGranularity: '1d' });
    expect(extendedFromChart(raw, 'ANT', received)).toBeNull();
    Object.assign(info, { dataGranularity: '1m' });
    bars.low[0] = 135;
    expect(extendedFromChart(raw, 'ANT', received)).toBeNull();
    bars.low[0] = bars.high[0] = bars.open[0] = 134.74;
    expect(extendedFromChart(raw, 'ANT', received)).toBeNull();
  });
  it('does not freeze on a 16:00 auction volume if a later after-hours bar moves', () => {
    const raw = chart([['2026-12-16T21:00:00Z', 131.3836, 840005], ['2026-12-17T00:30:00Z', 132.7507, 0]], meta);
    Object.assign(raw.chart.result[0]!.indicators.quote[0]!, { open: [131.49,132.85], high: [131.5,132.9], low: [131.28,132.75] });
    expect(extendedFromChart(raw, 'ANT', sec('2026-12-17T00:31:00Z'))?.post).toMatchObject({
      price: 132.7507, asOf: sec('2026-12-17T00:30:00Z'), indicative: true,
    });
  });
});
