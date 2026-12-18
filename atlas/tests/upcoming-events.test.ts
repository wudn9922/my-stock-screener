import { describe, expect, it, vi } from 'vitest';
import { eventDayLabel, fetchUpcomingEvents, retainedEventsStamp, fomcSource, fomcTime, generatedDateTaipei, groupUpcomingEvents, upcomingEventsSchema, type UpcomingEvent, type UpcomingEvents } from '../src/events/UpcomingEvents';
import { initialUpcomingEventsRefresh, refreshUpcomingEvents, type UpcomingEventsRefreshState } from '../src/events/UpcomingEventsRefresh';

const row = (symbol: string | null, date: string, kind: UpcomingEvent['kind'] = 'earnings'): UpcomingEvent =>
  ({ symbol, market: 'US', date, kind, detail: 'test', source: 'fixture' });

describe('upcoming events', () => {
  it('keeps one distinguishable holiday per market even with identical date and detail', () => {
    for (const date of ['2026-12-25', '2027-01-01']) {
      const us = { ...row(null, date, 'holiday'), detail: '交易所休市' };
      const tw = { ...us, market: 'TW' as const };
      const groups = groupUpcomingEvents([tw, us, tw, us], [], Date.parse(date + 'T14:00:00Z'));
      expect(groups[0]?.rows.map(r => r.market).sort()).toEqual(['TW', 'US']);
    }
  });
  it('groups by market-local day, intersects and excludes outside 0–14 days', () => {
    const now = Date.parse('2026-11-28T02:00:00Z'); // still Nov 27 in New York
    const groups = groupUpcomingEvents([
      row('NVDA', '2026-11-27'), row('AAPL', '2026-11-27'), row('MSFT', '2026-11-27'),
      row(null, '2026-11-27', 'holiday'), row('NVDA', '2026-12-11'),
      row('NVDA', '2026-12-12'), row('AAPL', '2026-11-26'), row('AAPL', '2026-11-27'),
    ], ['NVDA', 'AAPL', 'NVDA'], now);
    expect(groups.map(g => [g.date, g.rows.length])).toEqual([['2026-11-27', 3], ['2026-12-11', 1]]);
    expect(groups[0]?.rows.map(r => r.days)).toEqual([0, 0, 0]);
    expect(groups[1]?.rows[0]?.days).toBe(14);
  });
  it('disambiguates the same civil date during early Taipei morning', () => {
    const date = '2026-12-11';
    const [group] = groupUpcomingEvents([row('NVDA', date), { ...row('2330.TW', date), market: 'TW' }],
      ['NVDA', '2330.TW'], Date.parse('2026-12-11T01:00:00+08:00'));
    expect(group.rows.map(eventDayLabel)).toEqual(['美東 明天', '今天']);
  });
  it('groups only officially timed decisions in Taipei; rejects unrelated source links', () => {
    const day = { ...row(null, '2026-12-09', 'fomc'), source: 'https://www.federalreserve.gov/newsevents/2026-December.htm' };
    const event = { ...day, startsAt: '2026-12-09T14:00:00-05:00' };
    expect(fomcTime(event)).toBe('台北 2026-12-10 03:00 · 美東 2026-12-09 14:00');
    expect(fomcTime(day)).toBeUndefined();
    expect(fomcSource({ ...event, source: 'javascript:alert(1)' })).toBeUndefined();
    expect(fomcTime({ ...event, source: 'https://www.federalreserve.gov.example.com' })).toBeUndefined();
    const now = Date.parse('2026-12-09T15:30:00Z');
    expect(groupUpcomingEvents([event], [], now)[0]).toMatchObject({ date: '2026-12-10', rows: [{ days: 1 }] });
    expect(groupUpcomingEvents([day], [], now)[0]).toMatchObject({ date: '2026-12-09', rows: [{ days: 0 }] });
  });
  it('preserves optional retention evidence without inventing dates for older snapshots', () => {
    const base = report([]);
    const revised = { ...base, coverage: { ...base.coverage, retainedAlertHistories: 1 } };
    expect(upcomingEventsSchema.parse(revised)).toEqual(revised);
    expect(upcomingEventsSchema.parse({ ...revised, retainedAlertHistoryThrough: '2026-12-07' }))
      .toMatchObject({ retainedAlertHistoryThrough: '2026-12-07' });
    expect(upcomingEventsSchema.safeParse({ ...revised, retainedAlertHistoryThrough: '2026-02-30' }).success).toBe(false);
    expect(upcomingEventsSchema.parse({ ...base, alertSourceUpdates: { 'TWO:notice': {
      status: 'retained', through: '2026-12-07',
    } } }).alertSourceUpdates?.['TWO:notice']).toEqual({ status: 'retained', through: '2026-12-07' });
    expect(upcomingEventsSchema.parse({ ...base, alertSourceUpdates: { 'TWO:notice': {
      status: 'unavailable',
    } } }).alertSourceUpdates?.['TWO:notice']).toEqual({ status: 'unavailable' });
  });
  it('rejects invalid dates and inconsistent sample metrics', () => {
    const doc = { version: 1, generatedAt: '2026-11-28T02:00:00Z',
      coverage: { earnings: 1, alerts: 1, dividends: 1, cashDividends: 0 }, events: [row('AAPL', '2026-02-30')],
      moves: {} };
    expect(upcomingEventsSchema.safeParse(doc).success).toBe(false);
    expect(upcomingEventsSchema.safeParse({ ...doc, events: [], moves: {
      AAPL: { samples: 1, gapPct: null, dayPct: 4, first: '2026-10-01', last: '2026-10-01' },
    } }).success).toBe(false);
  });
});

describe('generatedDateTaipei', () => {
  it('shows the build date in Taiwan time, not UTC', () => {
    expect(generatedDateTaipei('2026-12-02T17:27:59+00:00')).toBe('2026-12-03');
    expect(generatedDateTaipei('2026-12-02T09:00:00+00:00')).toBe('2026-12-02');
    expect(generatedDateTaipei('2026-12-02')).toBe('2026-12-02');
  });
});

function refreshHarness() {
  let state = initialUpcomingEventsRefresh;
  return {
    get state() { return state; },
    update(change: (current: UpcomingEventsRefreshState) => UpcomingEventsRefreshState) { state = change(state); },
  };
}

const report = (events: UpcomingEvent[], age = 0): UpcomingEvents => ({
  version: 1, generatedAt: new Date(Date.now() - age).toISOString(),
  coverage: { earnings: 1, alerts: 0, dividends: 0, cashDividends: 0 }, events, moves: {},
});

describe('upcoming events refresh', () => {
  it('only surfaces retained reports with a valid timestamped receipt', async () => {
    const http = vi.fn();
    const signal = new AbortController().signal;
    const kept = { version: 1, status: 'kept', checkedAt: new Date().toISOString(), artifactGeneratedAt: new Date(Date.now() - 3600000).toISOString() };
    vi.stubGlobal('fetch', http);
    try {
      http.mockResolvedValueOnce(Response.json(kept));
      expect(await retainedEventsStamp(signal)).toBe(kept.artifactGeneratedAt);
      for (const patch of [{ status: 'updated' }, { checkedAt: 'bad' }, { artifactGeneratedAt: null }, { checkedAt: new Date(0).toISOString() }]) {
        http.mockResolvedValueOnce(Response.json({ ...kept, ...patch }));
        expect(await retainedEventsStamp(signal)).toBeNull();
      }
      http.mockResolvedValueOnce(new Response('unavailable', { status: 503 }));
      expect(await retainedEventsStamp(signal)).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });
  it('distinguishes first 503, stale nonempty, stale empty, valid empty and recovery using the real report loader', async () => {
    const old = report([row('NVDA', '2026-12-04')], 3600000);
    const empty = report([]);
    const recovered = report([row('AAPL', '2026-12-05')]);
    const http = vi.fn();
    vi.stubGlobal('fetch', http);
    try {
      const h = refreshHarness(), signal = new AbortController().signal;
      const refresh = () => refreshUpcomingEvents(fetchUpcomingEvents, signal, h.update);
      const unavailable = () => new Response('unavailable', { status: 503 });
      http.mockResolvedValueOnce(unavailable());
      await refresh();
      expect(h.state).toEqual({ data: null, status: 'failed' });
      http.mockResolvedValueOnce(Response.json(old));
      await refresh();
      expect(h.state).toEqual({ data: old, status: 'ready' });
      http.mockResolvedValueOnce(unavailable());
      const pending = refresh();
      expect(h.state).toEqual({ data: old, status: 'loading' });
      await pending;
      expect(h.state).toEqual({ data: old, status: 'failed' });
      http.mockResolvedValueOnce(Response.json(empty));
      await refresh();
      expect(h.state).toEqual({ data: empty, status: 'ready' });
      http.mockResolvedValueOnce(unavailable());
      await refresh();
      expect(h.state).toEqual({ data: empty, status: 'failed' });
      // An HTTP 200 with an invalid document or an expired report is not a successful refresh.
      http.mockResolvedValueOnce(Response.json({ ...recovered, version: 2 }));
      await refresh();
      expect(h.state).toEqual({ data: empty, status: 'failed' });
      http.mockResolvedValueOnce(Response.json(report([], 5 * 86400000)));
      await refresh();
      expect(h.state).toEqual({ data: empty, status: 'failed' });
      http.mockResolvedValueOnce(Response.json(recovered));
      await refresh();
      expect(h.state).toEqual({ data: recovered, status: 'ready' });
      expect(http).toHaveBeenCalledTimes(8);
      for (const [url, options] of http.mock.calls) {
        expect(new URL(url).search).toBe('');
        expect(String(url)).not.toContain('NVDA');
        expect(options).toMatchObject({ cache: 'no-cache', signal });
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('ignores late successful or failed responses from a closed or inactive card', async () => {
    const old = report([row('NVDA', '2026-12-04')], 3600000);
    const fresh = report([]);
    for (const fails of [false, true]) {
      const h = refreshHarness(), controller = new AbortController();
      let settle!: () => void;
      const pending = refreshUpcomingEvents(() => new Promise((resolve, reject) => {
        settle = () => fails ? reject(new Error('503')) : resolve(old);
      }), controller.signal, h.update);
      controller.abort();
      await refreshUpcomingEvents(async () => fresh, new AbortController().signal, h.update);
      settle();
      await pending;
      expect(h.state).toEqual({ data: fresh, status: 'ready' });
    }
  });
});
