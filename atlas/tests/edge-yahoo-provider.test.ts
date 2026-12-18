import { readFileSync } from 'node:fs';
import { describe, expect, it, vi } from 'vitest';
import {
  EDGE_PROXY_NOT_CONFIGURED,
  EDGE_YAHOO_SOURCE,
  EdgeYahooProvider,
  alignIndexCurrency,
} from '../src/market-data/EdgeYahooProvider';
import { MarketDataUnavailableError, MarketSymbolNotFoundError } from '../src/market-data/ProviderErrors';
import { normalizeYahooCalendarResponse, normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { marketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';

// These suites exercise a signed-in session; tests/market-proxy-access.test.ts covers the signed-out gate.
marketProxyAccess.useTokenSource(staticTokenSource('test-token'));

const PROXY = 'https://proj.supabase.co/functions/v1/market-chart';
const asOfMs = Date.parse('2026-10-07T20:05:00Z');

function fixture(name: string): unknown {
  return JSON.parse(readFileSync(new URL(`./fixtures/market/${name}`, import.meta.url), 'utf8'));
}

const smci: Record<string, unknown> = {
  '1d': fixture('SMCI-current-1d.json'),
  '1wk': fixture('SMCI-current-1wk.json'),
  '1mo': fixture('SMCI-current-1mo.json'),
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

/** Mock of the Edge Function: serves fixtures by `interval`, records every request. */
function edgeFetch(payloads: Record<string, unknown> = smci) {
  const calls: { url: URL; signal?: AbortSignal }[] = [];
  const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    calls.push({ url, signal: init?.signal ?? undefined });
    const payload = payloads[url.searchParams.get('interval') ?? ''];
    return payload ? json(payload) : json({ error: { code: 'not_found' } }, 404);
  });
  return { fetcher: fetcher as unknown as typeof fetch, calls, mock: fetcher };
}

const us5mGrid = Date.parse('2026-12-07T15:00:00Z') / 1000;
const us5mPrint = us5mGrid + 119;
function us5mTail(volume: number | null = 0, price = 129.71, stamp = us5mPrint, grid = us5mGrid) {
  return { chart: { result: [{
    meta: { symbol: 'NVDA', currency: 'USD', exchangeTimezoneName: 'America/New_York',
      regularMarketTime: stamp, regularMarketPrice: price },
    timestamp: [us5mGrid - 300, grid, stamp],
    indicators: { quote: [{ open: [129, 130, 129.71], high: [131, 131, 129.71],
      low: [128, 129, 129.71], close: [130, 129.72, 129.71], volume: [2500, 1700, volume] }] },
  }] } };
}

describe('US five-minute quote tails', () => {
  it.each([
    ['2026-12-11T14:30Z', 390], ['2026-07-02T13:30Z', 210],
  ] as const)('drops only explicit flat zero-size 5m snapshots at or after close (%s)', (date, length) => {
    const start = Date.parse(date) / 1000, end = start + length * 60;
    const times = [end - 300, end, end + 1, end + 2, end + 3, end + 4];
    const prices = times.map(() => 127.53);
    const raw = { chart: { result: [{ meta: { symbol: 'NVDA', currency: 'USD', exchangeTimezoneName: 'America/New_York',
      currentTradingPeriod: { regular: { start, end } } }, timestamp: times, indicators: { quote: [{
      open: prices, high: [...prices.slice(0, -1), 128], low: prices, close: prices, volume: [0, 0, 0, 1, null, 0],
    }] } }] } };
    const value = normalizeYahooResponse(raw, end + 5, '5m', 'NVDA');
    expect(value.bars.map(b => b.time)).toEqual([end - 300, end + 2, end + 3, end + 4]);
    expect(value.missingVolumeAt).toEqual([end + 3]);
  });

  it('separates the quote in the captured AAPL Yahoo response without rounding the grid candle', () => {
    const raw = fixture('AAPL-5m-quote-tail-2026-12-07.json');
    const collectedAt = Date.parse('2026-12-07T15:24:32.764Z') / 1000;
    const value = normalizeYahooResponse(raw, collectedAt, '5m', 'AAPL');
    expect(value.bars).toEqual([{ time: 1796656800, open: 348.31500244140625,
      high: 348.51959228515625, low: 347.9200134277344, close: 348.5050048828125, volume: 277516 }]);
    expect(value.intradayQuoteObservation).toEqual({ time: 1796657072, price: 348.41 });
  });
  it('separates the exact zero-size observation without changing either scheduled candle', async () => {
    const { fetcher } = edgeFetch({ '5m': us5mTail() });
    const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => (us5mPrint + 1) * 1000 });
    const value = await provider.getBars('NVDA', '5m');
    expect(value.bars).toEqual([
      { time: us5mGrid - 300, open: 129, high: 131, low: 128, close: 130, volume: 2500 },
      { time: us5mGrid, open: 130, high: 131, low: 129, close: 129.72, volume: 1700 },
    ]);
    expect(value.latestBarAt).toBe(us5mGrid);
    expect(value.intradayQuoteObservation).toEqual({ time: us5mPrint, price: 129.71 });
    const past = await provider.getBars('NVDA', '5m', { to: us5mGrid - 1 });
    expect(past.intradayQuoteObservation).toBeUndefined();
  });

  it.each([
    ['positive volume', us5mTail(30), '5m'],
    ['unknown volume', us5mTail(null), '5m'],
    ['different meta price', us5mTail(0, 129.72), '5m'],
    ['without a scheduled candle in the same bucket', us5mTail(0, 129.71, us5mPrint, us5mGrid - 600), '5m'],
    ['on the grid', us5mTail(0, 129.71, us5mGrid + 300), '5m'],
    ['15m without native interval/session evidence', us5mTail(), '15m'],
  ] as const)('preserves the last source row for %s', (_, raw, timeframe) => {
    const value = normalizeYahooResponse(raw, us5mGrid + 301, timeframe, 'NVDA');
    expect(value.latestBarAt).toBe(raw.chart.result[0]!.timestamp.at(-1));
    expect(value.intradayQuoteObservation).toBeUndefined();
  });
});

describe('US native interval quote timestamps', () => {
  const at = (s: string) => Date.parse(s) / 1000;
  function response(tf: '15m'|'30m'|'1H', open: number, end: number, grid: number, time: number, volume: number|null = 0) {
    const interval = tf === '1H' ? '60m' : tf;
    return { chart: { result: [{ meta: { symbol:'AAPL', currency:'USD', exchangeTimezoneName:'America/New_York',
      regularMarketPrice:341.52, regularMarketTime:time, dataGranularity:interval, currentTradingPeriod:{regular:{start:open,end}} },
      timestamp:[grid,time], indicators:{quote:[{open:[341,Math.fround(341.52)],high:[343,Math.fround(341.52)],
        low:[340,Math.fround(341.52)],close:[342,Math.fround(341.52)],volume:[1500,volume]}]} }] } };
  }
  const open=at('2026-12-11T14:30Z'), end=open+390*60, print=at('2026-12-11T18:11:56Z');
  it.each([['15m','18:00'], ['30m','18:00'], ['1H','17:30']] as const)('uses the %s regular-session grid and preserves the print separately', async (tf,clock) => {
    const grid=at('2026-12-11T'+clock+'Z');
    const raw=response(tf,open,end,grid,print);
    const {fetcher}=edgeFetch({[tf==='1H'?'60m':tf]:raw});
    const provider=new EdgeYahooProvider(PROXY,{fetcher,now:()=>(print+1)*1000});
    const value=await provider.getBars('AAPL',tf);
    expect(value.bars).toEqual([{time:grid,open:341,high:343,low:340,close:342,volume:1500}]);
    expect(value.latestBarAt).toBe(grid);
    expect(value.intradayQuoteObservation).toEqual({time:print,price:341.52});
  });
  it('uses the half-hour grid in summer, including the shortened final half hour of an early close', () => {
    const start=at('2026-07-02T13:30Z'), close=start+210*60, grid=close-1800;
    for (const time of [close-1,close,close+1]) {
      const x=normalizeYahooResponse(response('1H',start,close,grid,time),time,'1H','AAPL');
      expect(x.latestBarAt).toBe(time<close?grid:time);
      expect(x.intradayQuoteObservation?.time).toBe(time<close?time:undefined);
    }
  });
  it.each([null,75])('does not discard an off-grid tail with volume %s', volume => {
    const x=normalizeYahooResponse(response('15m',open,end,at('2026-12-11T18:00Z'),print,volume),print,'15m','AAPL');
    expect(x.bars.at(-1)?.time).toBe(print);
    expect(x.intradayQuoteObservation).toBeUndefined();
  });
  it('preserves an actual on-grid candle even if it is flat, zero-volume and matches the quote',()=>{
    const time=at('2026-12-11T18:15Z');
    const x=normalizeYahooResponse(response('15m',open,end,time-900,time),time,'15m','AAPL');
    expect(x.latestBarAt).toBe(time);
    expect(x.intradayQuoteObservation).toBeUndefined();
  });
});

describe('EdgeYahooProvider', () => {
  it('requests the function with the Atlas interval/range and normalizes 1D exactly like the backend', async () => {
    const { fetcher, calls } = edgeFetch();
    const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => asOfMs });
    const result = await provider.getBars('smci', '1D');
    expect(calls[0]!.url.toString()).toBe(`${PROXY}?symbol=SMCI&interval=1d&range=5y&events=1`);
    const expected = normalizeYahooResponse(smci['1d'], asOfMs / 1000, '1D', 'SMCI');
    expect(result.bars).toEqual(expected.bars);
    expect(result.source).toBe(EDGE_YAHOO_SOURCE);
    expect(result.quote).toMatchObject({ symbol: 'SMCI', price: 44.94, source: EDGE_YAHOO_SOURCE });
    expect(result.market).toMatchObject({ market: 'US', currency: 'USD' });
    expect(result.latestBarAt).toBe(expected.bars.at(-1)!.time);
  });

  it('only opts in to the verified-volume representation on Taiwan security 5m requests', () => {
    const provider = new EdgeYahooProvider(PROXY);
    for (const symbol of ['2454.TW', '6488.TWO', '00673R.TW']) {
      expect(new URL(provider.requestUrl(symbol, '5m')).searchParams.get('twVolume')).toBe('v1');
      for (const tf of ['15m', '1D', '1W'] as const)
        expect(new URL(provider.requestUrl(symbol, tf)).searchParams.has('twVolume')).toBe(false);
    }
    for (const symbol of ['AAPL', '^TWII', '^TWOII'])
      expect(new URL(provider.requestUrl(symbol, '5m')).searchParams.has('twVolume')).toBe(false);
  });

  it('rebuilds the current week/month from verified daily rows (same as refresh-market)', async () => {
    const { fetcher, calls } = edgeFetch();
    const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => asOfMs });
    const weekly = await provider.getBars('SMCI', '1W');
    const expected = normalizeYahooCalendarResponse(smci['1wk'], smci['1d'], asOfMs / 1000, '1W', 'SMCI');
    expect(weekly.bars).toEqual(expected.bars);
    expect(weekly.bars.at(-1)).toMatchObject({ time: Date.parse('2026-10-05T00:00:00Z') / 1000, close: 44.94, volume: 90284251 });
    expect(weekly.normalization?.currentPeriod).toMatchObject({ method: 'daily-ohlcv', timeframe: '1W' });
    expect(weekly.source).toContain('本週 K由日 K彙總');
    expect(calls.map((call) => call.url.searchParams.get('interval')).sort()).toEqual(['1d', '1wk']);
    const monthly = await provider.getBars('SMCI', '1M');
    expect(monthly.bars.at(-1)!.time).toBe(Date.parse('2026-10-01T00:00:00Z') / 1000);
    // The cached daily payload is reused for the monthly request.
    expect(calls.map((call) => call.url.searchParams.get('interval')).sort()).toEqual(['1d', '1mo', '1wk']);
  });

  it('falls back to native aggregates when the current period cannot be verified', async () => {
    const brokenDaily = structuredClone(smci['1d']) as { chart: { result: { meta: { regularMarketTime: number } }[] } };
    brokenDaily.chart.result[0]!.meta.regularMarketTime = 1; // stale metadata → verification fails
    const { fetcher } = edgeFetch({ ...smci, '1d': brokenDaily });
    const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => asOfMs });
    const weekly = await provider.getBars('SMCI', '1W');
    expect(weekly.bars).toEqual(normalizeYahooResponse(smci['1wk'], asOfMs / 1000, '1W', 'SMCI').bars);
    expect(weekly.source).toContain('本週 K 未經日 K 校驗');
  });

  it('dedupes concurrent requests and serves bars, quote and events from one daily download', async () => {
    const { fetcher, mock } = edgeFetch();
    const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => asOfMs });
    const [bars, quote, events] = await Promise.all([
      provider.getBars('SMCI', '1D'),
      provider.getQuote('SMCI'),
      provider.getCorporateEvents('SMCI'),
    ]);
    expect(mock).toHaveBeenCalledTimes(1);
    expect(quote.price).toBe(bars.quote!.price);
    expect(events.status).toBe('available');
    if (events.status === 'available') {
      expect(events.events.some((event) => event.type === 'split')).toBe(true);
      expect(events.source).toBe(EDGE_YAHOO_SOURCE);
    }
  });

  it('keeps a short in-memory cache (60 s intraday, 5 min daily)', async () => {
    let now = asOfMs;
    const { fetcher, mock } = edgeFetch();
    const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => now });
    await provider.getBars('SMCI', '1D');
    now += 4 * 60_000;
    await provider.getBars('SMCI', '1D');
    expect(mock).toHaveBeenCalledTimes(1);
    now += 2 * 60_000;
    await expect(provider.getBars('SMCI', '1D')).resolves.toBeDefined();
    expect(mock).toHaveBeenCalledTimes(2);
  });

  it('aborts the shared request only when every waiter has aborted', async () => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const signals: AbortSignal[] = [];
    const fetcher = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      signals.push(init!.signal!);
      await gate;
      init!.signal!.throwIfAborted();
      return json(smci['1d']);
    }) as typeof fetch;
    const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => asOfMs });
    const first = new AbortController();
    const firstRequest = provider.getBars('SMCI', '1D', undefined, first.signal);
    const second = provider.getBars('SMCI', '1D');
    await Promise.resolve();
    first.abort();
    await expect(firstRequest).rejects.toMatchObject({ name: 'AbortError' });
    expect(signals[0]!.aborted).toBe(false);
    release();
    await expect(second).resolves.toMatchObject({ source: EDGE_YAHOO_SOURCE });

    let releaseLone!: () => void;
    const loneGate = new Promise<void>((resolve) => (releaseLone = resolve));
    const loneSignals: AbortSignal[] = [];
    const lone = new EdgeYahooProvider(PROXY, {
      now: () => asOfMs,
      fetcher: (async (_input: RequestInfo | URL, init?: RequestInit) => {
        loneSignals.push(init!.signal!);
        await loneGate;
        return json(smci['1d']);
      }) as typeof fetch,
    });
    const only = new AbortController();
    const onlyRequest = lone.getBars('SMCI', '1D', undefined, only.signal);
    await Promise.resolve();
    only.abort();
    await expect(onlyRequest).rejects.toMatchObject({ name: 'AbortError' });
    expect(loneSignals[0]!.aborted).toBe(true);
    releaseLone();
  });

  it('reports clear Chinese errors; transient failures are MarketDataUnavailableError', async () => {
    const failing = (status: number) =>
      new EdgeYahooProvider(PROXY, { now: () => asOfMs, fetcher: (async () => json({ error: { code: 'not_found' } }, status)) as typeof fetch });
    const unavailable = failing(503).getBars('NVDA', '1D');
    await expect(unavailable).rejects.toBeInstanceOf(MarketDataUnavailableError);
    await expect(unavailable).rejects.toThrow('NVDA 行情服務暫時無法使用（HTTP 503）');
    await expect(failing(502).getQuote('2330.TW')).rejects.toThrow('2330.TW 行情服務暫時無法使用（HTTP 502）');
    const notFound = failing(404).getBars('ZZZZ', '1D');
    await expect(notFound).rejects.toThrow('找不到 ZZZZ 的行情資料');
    await expect(notFound).rejects.toBeInstanceOf(MarketSymbolNotFoundError);
    await expect(failing(404).getBars('ZZZZ', '5m')).rejects.not.toBeInstanceOf(MarketSymbolNotFoundError);
    const missingRoute = new EdgeYahooProvider(PROXY, { now: () => asOfMs, fetcher: (async () => json({}, 404)) as typeof fetch });
    await expect(missingRoute.getBars('ZZZZ', '1D')).rejects.toBeInstanceOf(MarketDataUnavailableError);
    const offline = new EdgeYahooProvider(PROXY, {
      now: () => asOfMs,
      fetcher: (async () => {
        throw new TypeError('Failed to fetch');
      }) as typeof fetch,
    });
    await expect(offline.getBars('NVDA', '5m')).rejects.toThrow('NVDA 無法連線至行情來源');
    const timeout = new EdgeYahooProvider(PROXY, {
      now: () => asOfMs,
      timeoutMs: 5,
      fetcher: ((_input: RequestInfo | URL, init?: RequestInit) =>
        new Promise((_, reject) => init!.signal!.addEventListener('abort', () => reject(init!.signal!.reason)))) as typeof fetch,
    });
    await expect(timeout.getBars('NVDA', '1D')).rejects.toBeInstanceOf(MarketDataUnavailableError);
    await expect(new EdgeYahooProvider('', { now: () => asOfMs }).getBars('NVDA', '1D')).rejects.toThrow(EDGE_PROXY_NOT_CONFIGURED);
    await expect(new EdgeYahooProvider(PROXY).getBars('NVDA', '4H')).rejects.toThrow('4H');
    await expect(new EdgeYahooProvider(PROXY).getBars('bad symbol!', '1D')).rejects.toThrow('請輸入有效的股票或指數代號');
  });

  it('retains valid daily bars on both sides of an invalid historical Yahoo row', async () => {
    const raw = { chart: { result: [{
      meta: { symbol: 'AAPL', currency: 'USD' },
      timestamp: ['2026-10-01', '2026-10-02', '2026-10-05'].map(day => Date.parse(day + 'T13:30:00Z') / 1000),
      indicators: { quote: [{ open: [100, 100, 102], high: [102, 99, 104], low: [99, 98, 101], close: [101, 100, 103], volume: [10, 20, 30] }] },
    }] } };
    const { fetcher } = edgeFetch({ '1d': raw });
    const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => asOfMs });
    const result = await provider.getBars('AAPL', '1D');
    expect(result.bars.map(bar => bar.time)).toEqual([raw.chart.result[0]!.timestamp[0], raw.chart.result[0]!.timestamp[2]]);
    expect(result.bars.map(bar => bar.close)).toEqual([101, 103]);
  });

  it('wraps payloads that fail validation (e.g. symbol mismatch) with the symbol', async () => {
    const { fetcher } = edgeFetch();
    const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => asOfMs });
    await expect(provider.getBars('NVDA', '1D')).rejects.toThrow(/^NVDA 行情資料未通過驗證/);
  });

  it('serves Taiwan intraday bars with session-close provenance and TWD metadata', async () => {
    const now = Date.parse('2026-10-08T06:00:00Z');
    const raw = JSON.parse(readFileSync(new URL('./fixtures/market/taiwan/2330_TW_5m.json', import.meta.url), 'utf8'));
    const provider = new EdgeYahooProvider(PROXY, { now: () => now, fetcher: (async () => json(raw)) as typeof fetch });
    const result = await provider.getBars('2330.TW', '5m');
    const expected = normalizeYahooResponse(raw, now / 1000, '5m', '2330.TW');
    expect(result.bars).toEqual(expected.bars);
    expect(result.market).toMatchObject({ market: 'TW', currency: 'TWD', exchange: 'TWSE' });
    expect(result.source.startsWith(EDGE_YAHOO_SOURCE)).toBe(true);
    expect(result.sessionCloseObservations ?? []).toEqual(expected.sessionCloseObservations ?? []);
  });

  it('accepts world indices quoted in points but never relabels a stock currency', async () => {
    const raw = structuredClone(fixture('NFLX.json')) as { chart: { result: { meta: { symbol: string; currency: string } }[] } };
    raw.chart.result[0]!.meta.symbol = '^N225';
    raw.chart.result[0]!.meta.currency = 'JPY';
    const aligned = alignIndexCurrency(raw, '^N225') as typeof raw;
    expect(aligned.chart.result[0]!.meta.currency).toBe('JPY');
    expect(raw.chart.result[0]!.meta.currency).toBe('JPY');
    const provider = new EdgeYahooProvider(PROXY, { now: () => Date.parse('2026-10-07T20:05:00Z'), fetcher: (async () => json(raw)) as typeof fetch });
    await expect(provider.getBars('^N225', '1D')).resolves.toMatchObject({ market: { market: 'US' } });
    const stock = structuredClone(fixture('NFLX.json')) as typeof raw;
    stock.chart.result[0]!.meta.currency = 'EUR';
    expect(alignIndexCurrency(stock, 'NFLX')).toBe(stock);
    const twIndex = structuredClone(raw);
    twIndex.chart.result[0]!.meta.symbol = '^TWII';
    expect(alignIndexCurrency(twIndex, '^TWII')).toBe(twIndex);
  });
});

it('manual refresh bypasses raw/HTTP caches and primes the next daily read', async () => {
  const { fetcher, mock, calls } = edgeFetch();
  const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => asOfMs });
  await provider.getBars('SMCI', '1D');
  await provider.getBars('SMCI', '1D');
  expect(mock).toHaveBeenCalledTimes(1);
  await provider.refreshBars('SMCI', '1D');
  expect(mock).toHaveBeenCalledTimes(2);
  expect(calls[1].url.searchParams.get('_refresh')).toBeTruthy();
  expect(mock.mock.calls[1][1]).toMatchObject({ cache: 'no-store' });
  await provider.getQuote('SMCI');
  expect(mock).toHaveBeenCalledTimes(2);
});

it('manual calendar refresh downloads native and daily bars for the same symbol', async () => {
  const { fetcher, calls } = edgeFetch();
  const provider = new EdgeYahooProvider(PROXY, { fetcher, now: () => asOfMs });
  await provider.getBars('SMCI', '1W');
  calls.length = 0;
  await provider.refreshBars('SMCI', '1W');
  expect(calls.map(call => call.url.searchParams.get('interval')).sort()).toEqual(['1d', '1wk']);
  expect(calls.every(call => call.url.searchParams.get('symbol') === 'SMCI' && call.url.searchParams.has('_refresh'))).toBe(true);
});
