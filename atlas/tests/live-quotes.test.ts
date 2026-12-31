import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  inRegularSession,
  LIVE_INTERVAL_MS,
  LIVE_MAX_INTERVAL_MS,
  LiveQuoteFeed,
  MAX_BATCH,
  mergeDailyBars,
  mergePeriodBars,
  quotesUrl,
  sameBars,
} from '../src/market-data/LiveQuotes';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { WORLD_ASSETS } from '../src/market-data/worldAssets';
import type { Bar } from '../src/market-data/MarketDataProvider';
import {
  MAX_QUOTE_SYMBOLS,
  quoteChartRequest,
  slimChartPayload,
  validateQuotesRequest,
} from '../../supabase/functions/market-chart/validate.ts';
import { MarketProxyAccess, marketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';

// These suites exercise a signed-in session; tests/market-proxy-access.test.ts covers the signed-out gate.
marketProxyAccess.useTokenSource(staticTokenSource('test-token'));

const DAY = 86400;
// 2026-10-01 (Thursday) 13:30 UTC, the US daily row convention.
const OCT1 = Date.UTC(2026, 9, 1, 13, 30) / 1000;
const bar = (time: number, close: number, extra: Partial<Bar> = {}): Bar => ({ time, open: close, high: close + 1, low: close - 1, close, volume: 100, ...extra });

/** US trading days from 2026-10-01 through 2026-11-03 at 13:30 UTC. */
function tradingDays(): number[] {
  const days: number[] = [];
  for (let t = OCT1; t <= Date.UTC(2026, 10, 3, 13, 30) / 1000; t += DAY) {
    const weekday = new Date(t * 1000).getUTCDay();
    if (weekday !== 0 && weekday !== 6) days.push(t);
  }
  return days;
}

function yahooPayload(symbol: string, times: readonly number[], closes: readonly number[], metaPrice = closes.at(-1)!) {
  return {
    chart: {
      result: [{
        meta: { symbol, currency: 'USD', exchangeTimezoneName: 'America/New_York', regularMarketPrice: metaPrice, regularMarketTime: times.at(-1)! + 3600, validRanges: ['1d', '5d'] },
        timestamp: [...times],
        indicators: { quote: [{ open: [...closes], high: closes.map((c) => c + 1), low: closes.map((c) => c - 1), close: [...closes], volume: closes.map(() => 100) }] },
      }],
      error: null,
    },
  };
}

describe('market-chart quote batch validation', () => {
  it('accepts a de-duplicated, upper-cased list and rejects bad or too many symbols', () => {
    expect(validateQuotesRequest('aapl, 2330.TW,AAPL,^GSPC')).toEqual({ ok: true, symbols: ['AAPL', '2330.TW', '^GSPC'] });
    expect(validateQuotesRequest('AAPL,../etc')).toMatchObject({ ok: false, code: 'invalid_symbol' });
    expect(validateQuotesRequest('')).toMatchObject({ ok: false, code: 'invalid_symbol' });
    const many = Array.from({ length: MAX_QUOTE_SYMBOLS + 1 }, (_, i) => `A${i}`).join(',');
    expect(validateQuotesRequest(many)).toMatchObject({ ok: false, code: 'too_many_symbols' });
    expect(MAX_BATCH).toBe(MAX_QUOTE_SYMBOLS);
    expect(quoteChartRequest('AAPL')).toEqual({ symbol: 'AAPL', interval: '1d', range: '1mo', events: false });
  });

  it('slims the payload to what the normalizer reads', () => {
    const raw = yahooPayload('AAPL', [OCT1], [10]);
    (raw.chart.result[0] as Record<string, unknown>).events = { dividends: {} };
    const slim = slimChartPayload(raw) as typeof raw;
    expect(slim.chart.result[0]!.meta).not.toHaveProperty('validRanges');
    expect(slim.chart.result[0]).not.toHaveProperty('events');
    expect(slim.chart.result[0]!.indicators.quote[0]!.close).toEqual([10]);
  });
});

describe('live bar merging', () => {
  it('replaces the forming bar, appends new sessions and never rewrites older history', () => {
    const existing = [bar(OCT1, 10), bar(OCT1 + DAY, 11)];
    const merged = mergeDailyBars(existing, [bar(OCT1 - DAY, 1), bar(OCT1 + DAY, 12), bar(OCT1 + 2 * DAY, 13)]);
    expect(merged.map((b) => [b.time, b.close])).toEqual([[OCT1, 10], [OCT1 + DAY, 12], [OCT1 + 2 * DAY, 13]]);
    expect(mergeDailyBars([], [bar(OCT1, 5)])).toEqual([bar(OCT1, 5)]);
    expect(sameBars(existing, [...existing])).toBe(true);
    expect(sameBars(existing, merged)).toBe(false);
  });

  it('inserts a session the existing series is missing (a day the source left empty, later rebuilt)', () => {
    const existing = [bar(OCT1, 10), bar(OCT1 + 2 * DAY, 12)];
    const merged = mergeDailyBars(existing, [bar(OCT1 + DAY, 11), bar(OCT1 + 2 * DAY, 13)]);
    expect(merged.map((b) => [b.time, b.close])).toEqual([[OCT1, 10], [OCT1 + DAY, 11], [OCT1 + 2 * DAY, 13]]);
  });

  it('rebuilds the current week and month from the daily rows', () => {
    const market = getMarketProfile('AAPL');
    const days = tradingDays();
    const daily = days.map((t, i) => bar(t, 100 + i, { volume: 10 }));
    // Existing weekly bars end with this week's (Mon 2026-11-02) partial bar.
    const weekStart = Date.UTC(2026, 10, 2) / 1000;
    const weekly = [bar(weekStart - 7 * DAY, 90), bar(weekStart, 91)];
    const week = mergePeriodBars(weekly, daily, '1W', market)!;
    expect(week).toHaveLength(2);
    expect(week.at(-1)).toEqual({ time: weekStart, open: daily.at(-2)!.open, high: daily.at(-1)!.high, low: daily.at(-2)!.low, close: daily.at(-1)!.close, volume: 20 });
    const monthStart = Date.UTC(2026, 10, 1) / 1000;
    const month = mergePeriodBars([bar(Date.UTC(2026, 9, 1) / 1000, 80), bar(monthStart, 81)], daily, '1M', market)!;
    expect(month.at(-1)).toMatchObject({ time: monthStart, close: daily.at(-1)!.close, volume: 20 });
    // Rows that start inside the period cannot rebuild it.
    expect(mergePeriodBars(weekly, daily.slice(-2), '1W', market)).toBeNull();
  });
});

describe('regular session window', () => {
  const us = getMarketProfile('AAPL'),
    tw = getMarketProfile('2330.TW');
  it('follows each market clock with a short grace period after the close', () => {
    // Tue 2026-11-03: US opens 14:30 UTC (EST), closes 21:00 UTC.
    expect(inRegularSession(us, Date.UTC(2026, 10, 3, 14, 29))).toBe(false);
    expect(inRegularSession(us, Date.UTC(2026, 10, 3, 14, 31))).toBe(true);
    expect(inRegularSession(us, Date.UTC(2026, 10, 3, 21, 10))).toBe(true);
    expect(inRegularSession(us, Date.UTC(2026, 10, 3, 21, 20))).toBe(false);
    // Taiwan 09:00–13:30 +08:00.
    expect(inRegularSession(tw, Date.UTC(2026, 10, 3, 1, 5))).toBe(true);
    expect(inRegularSession(tw, Date.UTC(2026, 10, 3, 6, 0))).toBe(false);
    // Saturday.
    expect(inRegularSession(us, Date.UTC(2026, 10, 7, 16, 0))).toBe(false);
  });
});

describe('LiveQuoteFeed', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const days = tradingDays().slice(-3);
  function setup(inSession = true, initial = Date.UTC(2026, 10, 3, 16)) {
    let now = initial;
    const urls: string[] = [];
    let respond: (symbols: string[]) => Response | Promise<Response> = (symbols) =>
      Response.json({ results: Object.fromEntries(symbols.map((s) => [s, yahooPayload(s, days, [10, 11, 12 + urls.length])])), errors: {} });
    const fetcher = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input));
      urls.push(url.href);
      return respond(url.searchParams.get('quotes')!.split(','));
    }) as unknown as typeof fetch;
    const feed = new LiveQuoteFeed('https://x.supabase.co/functions/v1/market-chart', {
      fetcher, now: () => now, visible: () => true, inSession: () => inSession,
    });
    return {
      feed, urls,
      advance: async (ms: number) => { now += ms; await vi.advanceTimersByTimeAsync(ms); },
      setResponse: (next: typeof respond) => { respond = next; },
    };
  }

  it('after grace only the opened Taiwan chart retries a stale trade; a final 13:30 print ends the wait', async () => {
    const wall = Date.parse('2026-12-28T13:46:00+08:00'), ticker = '2382.TW';
    const {feed,urls,advance,setResponse} = setup(false,wall);
    let final = false;
    setResponse(symbols => Response.json({results:Object.fromEntries(symbols.map(symbol=>{
      const ts = Date.parse('2026-12-28T09:00:00+08:00') / 1000, close = final ? 295.5 : 286;
      const data = yahooPayload(symbol,[ts-4*DAY,ts],[296,close]);
      Object.assign(data.chart.result[0]!.meta,{currency:'TWD',exchangeTimezoneName:'Asia/Taipei',
        regularMarketDayHigh:close+1,regularMarketDayLow:close-1,
        regularMarketTime:Date.parse('2026-12-28T'+(final?'13:30':'13:12')+':00+08:00')/1000});
      return [symbol,data];
    }))}));
    const a = feed.subscribe(ticker,()=>{}, {awaitTaiwanClose:true});
    const b = feed.subscribe('2330.TW',()=>{});
    await advance(300);
    expect(new URL(urls[0]!).searchParams.get('twClose')).toBe(ticker);
    final = true;
    await advance(LIVE_INTERVAL_MS);
    expect(urls).toHaveLength(2);
    expect(new URL(urls[1]!).searchParams.get('quotes')).toBe(ticker);
    expect(feed.latest(ticker)?.quote?.price).toBe(295.5);
    await advance(3*LIVE_INTERVAL_MS);
    expect(urls).toHaveLength(2);
    a(); b();
  });

  it('a slow Yahoo response during the normal closing grace cannot undo a confirmed auction', async () => {
    const ticker = '2382.TW', ts = Date.parse('2026-12-28T09:00:00+08:00')/1000;
    const {feed,urls,advance,setResponse} = setup(true, Date.parse('2026-12-28T13:36:00+08:00'));
    setResponse(()=> {
      const final = urls.length === 1, price = final ? 295.5 : 286;
      const data=yahooPayload(ticker,[ts-4*DAY,ts],[296,price]);
      Object.assign(data.chart.result[0]!.meta,{currency:'TWD',exchangeTimezoneName:'Asia/Taipei',
        regularMarketDayHigh:price+1,regularMarketDayLow:price-1,
        regularMarketTime:Date.parse('2026-12-28T'+(final?'13:30':'13:12')+':00+08:00')/1000});
      return Response.json({results:{[ticker]:data},listedFlow:final});
    });
    const stop = feed.subscribe(ticker,()=>{}, {awaitTaiwanClose:true});
    await advance(300);
    expect(feed.latest(ticker)?.listedFlow).toBe(true);
    await advance(LIVE_INTERVAL_MS);
    expect(urls).toHaveLength(2);
    expect(feed.latest(ticker)?.quote?.price).toBe(295.5);
    expect(feed.latest(ticker)?.bars.at(-1)?.close).toBe(295.5);
    expect(feed.latest(ticker)?.listedFlow).toBeUndefined();
    stop();
  });

  it.each(['^TWII', '2382.TW'])('a missed exchange answer never moves %s back to the delayed price', async (ticker) => {
    const at = (clock: string) => Date.parse(`2026-12-28T${clock}+08:00`) / 1000, open = at('09:00:00');
    const { feed, urls, advance, setResponse } = setup(true, at('11:12:10') * 1000);
    let answer = { live: true, time: '11:12:00', price: 295, high: 299 };
    setResponse(() => {
      const data = yahooPayload(ticker, [open - 4 * DAY, open], [296, answer.price]);
      const row = data.chart.result[0]!;
      Object.assign(row.meta, { currency: 'TWD', exchangeTimezoneName: 'Asia/Taipei', regularMarketTime: at(answer.time),
        ...(answer.live ? { atlasLiveSource: 'twse-mis', chartPreviousClose: 296 } : {}) });
      row.indicators.quote[0]!.high[1] = answer.high;
      return Response.json({ results: { [ticker]: data }, errors: {} });
    });
    const seen: (string | undefined)[] = [];
    const stop = feed.subscribe(ticker, value => seen.push(`${value.quote?.price} ${value.quote?.dataState} ${value.bars.at(-1)?.high}`));
    await advance(300);
    answer = { live: false, time: '10:54:20', price: 290, high: 291 };
    await advance(LIVE_INTERVAL_MS);
    expect(feed.latest(ticker)?.quote?.asOf).toBe(at('11:12:00'));
    for (let i = 0; i < 3; i++) await advance(LIVE_INTERVAL_MS);
    // Still the newest known print, but no longer called live.
    expect(seen).toEqual(['295 live 299', '295 live 299', '295 live 299', '295 delayed 299', '295 delayed 299']);
    answer = { live: false, time: '11:13:00', price: 297, high: 299 };
    await advance(LIVE_INTERVAL_MS);
    expect(seen.at(-1)).toBe('297 delayed 299');
    answer = { live: true, time: '11:18:00', price: 298, high: 299 };
    await advance(LIVE_INTERVAL_MS);
    expect(seen.at(-1)).toBe('298 live 299');
    expect(urls).toHaveLength(7);
    stop();
  });

  it('fetches new subscribers at once in one batch, then once a minute in session', async () => {
    const { feed, urls, advance } = setup();
    const seen: number[] = [];
    const stopA = feed.subscribe('AAPL', (value) => seen.push(value.bars.at(-1)!.close));
    const stopB = feed.subscribe('msft', () => undefined);
    feed.subscribe(WORLD_ASSETS[0]!.symbol, () => undefined); // world asset: never polled
    feed.subscribe('not a symbol', () => undefined);
    await advance(300);
    expect(urls).toEqual([quotesUrl('https://x.supabase.co/functions/v1/market-chart', ['AAPL', 'MSFT'])]);
    expect(seen).toEqual([13]);
    await advance(LIVE_INTERVAL_MS);
    expect(urls).toHaveLength(2);
    expect(seen).toEqual([13, 14]);
    stopA();
    stopB();
    await advance(LIVE_INTERVAL_MS * 3);
    expect(urls).toHaveLength(2);
  });

  it('outside the session only the first fetch happens', async () => {
    const { feed, urls, advance } = setup(false);
    feed.subscribe('AAPL', () => undefined);
    await advance(300);
    await advance(LIVE_INTERVAL_MS * 3);
    expect(urls).toHaveLength(1);
  });

  it('refreshes an older watchlist quote on chart entry without replaying it first', async () => {
    const { feed, urls, advance } = setup();
    const stopWatching = feed.subscribe('AAPL', () => undefined);
    await advance(300);
    await advance(25_000);
    const prices: number[] = [];
    const close = feed.subscribe('AAPL', value => prices.push(value.bars.at(-1)!.close), { freshOnSubscribe: true });
    await advance(300);
    expect(urls).toHaveLength(2);
    expect(prices).toEqual([14]);
    close();
    stopWatching();
  });

  it('fetches a chart opened during another batch without waiting for the next minute', async () => {
    const { feed, urls, advance, setResponse } = setup();
    let release!: () => void;
    const first = new Promise<void>(resolve => { release = resolve; });
    setResponse(async (symbols) => {
      if (symbols.includes('AAPL')) await first;
      return Response.json({ results: Object.fromEntries(symbols.map(s => [s, yahooPayload(s, days, [10, 11, 12])])) });
    });
    const stopFirst = feed.subscribe('AAPL', () => undefined);
    await advance(300);
    const received = vi.fn();
    const close = feed.subscribe('MSFT', received, { freshOnSubscribe: true });
    await advance(300);
    expect(urls).toHaveLength(1);
    release();
    await advance(0);
    await advance(300);
    expect(urls).toHaveLength(2);
    expect(received).toHaveBeenCalledTimes(1);
    close();
    stopFirst();
  });

  it('backs off on rate limiting or failures and recovers after a success', async () => {
    const { feed, urls, advance, setResponse } = setup();
    setResponse(() => Response.json({ results: {}, errors: { AAPL: 'rate_limited' } }));
    feed.subscribe('AAPL', () => undefined);
    await advance(300);
    expect(feed.currentInterval).toBe(LIVE_INTERVAL_MS * 2);
    setResponse(() => new Response('', { status: 503 }));
    await advance(LIVE_INTERVAL_MS * 2);
    expect(feed.currentInterval).toBe(LIVE_INTERVAL_MS * 4);
    await advance(LIVE_INTERVAL_MS * 4);
    expect(feed.currentInterval).toBe(LIVE_MAX_INTERVAL_MS);
    const before = urls.length;
    setResponse((symbols) => Response.json({ results: Object.fromEntries(symbols.map((s) => [s, yahooPayload(s, days, [1, 2, 3])])), errors: {} }));
    await advance(LIVE_MAX_INTERVAL_MS);
    expect(urls.length).toBe(before + 1);
    expect(feed.currentInterval).toBe(LIVE_INTERVAL_MS);
  });

  it('reports the receive time of each batch for the update-time labels', async () => {
    const { feed, advance } = setup();
    const times: number[] = [];
    const stop = feed.onUpdate((at) => times.push(at));
    feed.subscribe('AAPL', () => undefined);
    await advance(300);
    await advance(LIVE_INTERVAL_MS);
    stop();
    await advance(LIVE_INTERVAL_MS);
    expect(times).toHaveLength(2);
    expect(feed.lastUpdatedAt).toBeGreaterThan(times[1]!);
  });

  it('a later subscriber gets the last value without a new request', async () => {
    const { feed, urls, advance } = setup();
    feed.subscribe('AAPL', () => undefined);
    await advance(300);
    const late = vi.fn();
    feed.subscribe('AAPL', late);
    await advance(300);
    expect(late).toHaveBeenCalledTimes(1);
    expect(urls).toHaveLength(1);
  });

  it('C5 mini-chart subscriptions do not refresh before five minutes', async () => {
    const { feed, urls, advance } = setup();
    const stop=feed.subscribe('AAPL',()=>undefined,{minIntervalMs:300_000});
    await advance(300);
    for(let i=0;i<4;i++)await advance(60_000);
    expect(urls).toHaveLength(1);
    await advance(60_000);expect(urls).toHaveLength(2);stop();
  });
  it('C5 the shortest active subscriber wins and removal restores the longer interval',async()=>{
    const {feed,urls,advance}=setup();
    const slow=feed.subscribe('AAPL',()=>undefined,{minIntervalMs:300_000});
    await advance(300);await advance(60_000);
    const fast=feed.subscribe('AAPL',()=>undefined);
    await advance(300);expect(urls).toHaveLength(2);
    await advance(60_000);expect(urls).toHaveLength(3);fast();
    for(let i=0;i<4;i++)await advance(60_000);
    expect(urls).toHaveLength(3);
    await advance(60_000);expect(urls).toHaveLength(4);slow();
  });
  it('C5 scrolling away and back reuses a five-minute quote without a new request',async()=>{
    const {feed,urls,advance}=setup();const seen=vi.fn();
    let stop=feed.subscribe('AAPL',seen,{minIntervalMs:300_000});await advance(300);stop();
    await advance(100_000);stop=feed.subscribe('AAPL',seen,{minIntervalMs:300_000});await advance(300);
    expect(urls).toHaveLength(1);expect(seen).toHaveBeenCalledTimes(2);stop();
    await advance(201_000);stop=feed.subscribe('AAPL',seen,{minIntervalMs:300_000});await advance(300);
    expect(urls).toHaveLength(2);stop();
  });
  it('C2 notifies the archive UI for invalid payloads and allows an explicit batched retry',async()=>{
    const {feed,advance,setResponse}=setup();const failed=vi.fn();
    setResponse(()=>Response.json({results:{}}));
    const stop=feed.subscribe('AAPL',()=>undefined,{onError:failed});await advance(300);
    expect(failed).toHaveBeenCalledTimes(1);
    setResponse(symbols=>Response.json({results:Object.fromEntries(symbols.map(s=>[s,yahooPayload(s,days,[10,11,12])]))}));
    const refreshed=await feed.refresh('AAPL');expect(refreshed.symbol).toBe('AAPL');stop();
  });
  it('a genuinely stalled quote request times out, notifies archive subscribers and releases the batch',async()=>{
    const failed=vi.fn();
    const fetcher=vi.fn((_input:RequestInfo|URL,init?:RequestInit)=>new Promise<Response>((_resolve,reject)=>{
      init!.signal!.addEventListener('abort',()=>reject(init!.signal!.reason),{once:true});
    })) as typeof fetch;
    const feed=new LiveQuoteFeed('https://edge.test/market-chart',{fetcher,timeoutMs:100,visible:()=>true,inSession:()=>true});
    const stop=feed.subscribe('AAPL',()=>undefined,{onError:failed});
    await vi.advanceTimersByTimeAsync(351);
    expect(failed).toHaveBeenCalledTimes(1);expect(feed.currentInterval).toBe(120_000);
    stop();
  });

  it('starts the opening quote alongside the calendar, but waits to deliver and to poll', async () => {
    const calendar = new MarketCalendarStore();
    let release!: () => void;
    const waiting = new Promise<void>(resolve => { release = resolve; });
    let releasePoll!: () => void;
    const polling = new Promise<void>(resolve => { releasePoll = resolve; });
    vi.spyOn(calendar, 'ensure').mockReturnValueOnce(waiting).mockReturnValue(polling);
    const session = vi.spyOn(calendar, 'session').mockReturnValue(null); // confirmed holiday
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async () => Response.json({
      results: { AAPL: yahooPayload('AAPL', days, [10, 11, 12]) },
    }));
    const feed = new LiveQuoteFeed('https://edge.test/market-chart', { calendar, fetcher, visible: () => true });
    const received = vi.fn();
    const stop = feed.subscribe('AAPL', received);
    try {
      await vi.advanceTimersByTimeAsync(251);
      expect(calendar.ensure).toHaveBeenCalledOnce();
      expect(fetcher).toHaveBeenCalledOnce();
      expect(received).not.toHaveBeenCalled();
      release();
      await vi.advanceTimersByTimeAsync(0);
      expect(received).toHaveBeenCalledOnce();
      await vi.advanceTimersByTimeAsync(LIVE_INTERVAL_MS);
      expect(calendar.ensure).toHaveBeenCalledTimes(2);
      expect(session).not.toHaveBeenCalled();
      releasePoll();
      await vi.advanceTimersByTimeAsync(0);
      expect(session).toHaveBeenCalled();
      expect(fetcher).toHaveBeenCalledOnce();
    } finally {
      release();
      releasePoll();
      stop();
    }
  });

  it.each(['authorization', 'calendar'] as const)('does not send a late quote after leaving during %s, even after restoration', async stage => {
    let lifetime = new AbortController(), release!: () => void;
    const waiting = new Promise<void>(resolve => { release = resolve; });
    let settled = stage !== 'authorization';
    const access = new MarketProxyAccess({
      ...staticTokenSource('test-token'), settled: () => settled,
      ready: async () => { await waiting; settled = true; },
    });
    const calendar = new MarketCalendarStore();
    vi.spyOn(calendar, 'ensure').mockImplementation(() => stage === 'calendar' ? waiting : Promise.resolve());
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async () => Response.json({
      results: { AAPL: yahooPayload('AAPL', days, [10, 11, 12]) },
    }));
    const feed = new LiveQuoteFeed('https://edge.test/market-chart', {
      access, calendar, fetcher, visible: () => true, lifetime: () => lifetime.signal,
    });
    const received = vi.fn(), failed = vi.fn();
    const stop = feed.subscribe('AAPL', received, { onError: failed });
    const pending = feed.poll(false);
    lifetime.abort();
    lifetime = new AbortController();
    release();
    await pending;
    expect(fetcher).not.toHaveBeenCalled();
    expect(failed).not.toHaveBeenCalled();
    await feed.poll(false);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(received).toHaveBeenCalledTimes(1);
    stop();
  });

  it.each(['fetch', 'body', 'unsubscribed'] as const)('cancels a departing document during %s without publishing or backing off, then refreshes immediately', async stage => {
    let lifetime = new AbortController(), requestSignal!: AbortSignal, release!: () => void;
    const waiting = new Promise<void>(resolve => { release = resolve; });
    const payload = { results: { AAPL: yahooPayload('AAPL', days, [10, 11, 12]) } };
    const fetcher = vi.fn<typeof fetch>().mockImplementationOnce(async (_url, init) => {
      requestSignal = init!.signal!;
      if (stage === 'body') {
        const response = Response.json(payload);
        vi.spyOn(response, 'json').mockImplementation(async () => { await waiting; return payload; });
        return response;
      }
      return new Promise<Response>((_resolve, reject) => {
        requestSignal.addEventListener('abort', () => reject(new TypeError('Load failed')), { once: true });
      });
    }).mockImplementation(async () => Response.json(payload));
    const feed = new LiveQuoteFeed('https://edge.test/market-chart', {
      fetcher, visible: () => true, inSession: () => true, lifetime: () => lifetime.signal,
    });
    const received = vi.fn(), failed = vi.fn(), updated = vi.fn();
    const stopUpdates = feed.onUpdate(updated);
    let stop = feed.subscribe('AAPL', received, { onError: failed });
    const pending = feed.poll(false);
    await vi.advanceTimersByTimeAsync(0);
    if (stage === 'unsubscribed') stop();
    lifetime.abort();
    expect(requestSignal.aborted).toBe(true);
    lifetime = new AbortController();
    release();
    await pending;
    expect(received).not.toHaveBeenCalled();
    expect(failed).not.toHaveBeenCalled();
    expect(updated).not.toHaveBeenCalled();
    expect(feed.currentInterval).toBe(LIVE_INTERVAL_MS);
    if (stage === 'unsubscribed') stop = feed.subscribe('AAPL', received, { onError: failed });
    await feed.poll(false);
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(received).toHaveBeenCalledTimes(1);
    expect(updated).toHaveBeenCalledTimes(1);
    stop();
    stopUpdates();
  });

  it('ignores rows that fail validation', async () => {
    const { feed, advance, setResponse } = setup();
    setResponse(() => Response.json({ results: { AAPL: yahooPayload('MSFT', days, [1, 2, 3]) }, errors: {} }));
    const listener = vi.fn();
    feed.subscribe('AAPL', listener);
    await advance(300);
    expect(listener).not.toHaveBeenCalled();
  });
});
