import { describe, expect, it, vi } from 'vitest';
import { annotateRealtime } from '../src/market-data/twRealtime';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { closedBars } from '../src/market-data/MarketTiming';
import { createFugleIntraday, type FugleRealtimeCheck } from '../../supabase/functions/market-chart/fugle';

const open = Date.parse('2026-12-08T09:00:00+08:00') / 1000, close = open + 270 * 60;
const user = { isAdmin: false, userId: 'fixture' }, admin = { ...user, isAdmin: true };
const t = (n: number) => new Date(n * 1000).toISOString();
const bar = (s: number, p = 300, lots = 2) => ({ date: t(s), open: p, low: p, high: p, close: p, volume: lots });
const identity = (id: string) => ({ date: '2026-12-08', type: 'EQUITY', symbol: id.split('.')[0], exchange: id.endsWith('.TWO') ? 'TPEx' : 'TWSE', market: id.endsWith('.TWO') ? 'OTC' : 'TSE' });
function yahoo(symbol: string, interval = '5m', now = open + 900) {
  return { chart: { result: [{ meta: { symbol, currency: 'TWD', exchangeTimezoneName: 'Asia/Taipei', instrumentType: symbol.startsWith('00') ? 'ETF' : 'EQUITY',
    regularMarketTime: now, dataGranularity: interval, currentTradingPeriod: { regular: { start: open, end: close } },
    atlasFiveMinuteVolumeConflicts: [{ session: open - 86400, suspectAt: null }] },
    timestamp: [open - 86400, open, open + 900], indicators: { quote: [{
      open: [290,300,301], low: [290,300,301], high: [290,300,301], close: [290,300,301], volume: [822,2000,111] }] } }] } };
}
type Raw = ReturnType<typeof yahoo>;
const result = (r: { payload: unknown }) => (r.payload as Raw).chart.result[0]!;
const reason = (r: { payload: unknown }) => (result(r).meta as Record<string, unknown>).atlasRealtime;
function harness(symbol = '2330.TW', tf = 5) {
  let now = open + 17 * 60;
  const claim = vi.fn(async () => true);
  const key = vi.fn((): string | undefined => 'offline-fixture');
  const ticker = { ...identity(symbol), tradingCurrency: 'TWD', securityType: symbol.startsWith('00') ? '24' : '01', boardLot: 1000, securityStatus: 'NORMAL' };
  const candles = { ...identity(symbol), timeframe: String(tf), data: [bar(open), bar(open + tf * 60), bar(open + 3 * tf * 60, 301)] };
  const fetcher = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    expect(init?.headers).toEqual({ 'X-API-KEY': 'offline-fixture' });
    expect(init?.redirect).toBe('error');
    const u = new URL(String(url));
    expect(u.origin).toBe('https://api.fugle.tw');
    if (u.pathname.endsWith('/ticker/' + ticker.symbol)) return Response.json(ticker);
    expect(u.pathname.endsWith('/candles/' + ticker.symbol)).toBe(true);
    expect(u.searchParams.get('timeframe')).toBe(String(tf));
    expect(u.searchParams.has('type')).toBe(false);
    return Response.json(candles);
  });
  const run = createFugleIntraday({ key, fetcher, claim, now: () => now * 1000 });
  return { now: (s: number) => { now = s; }, ticker, candles, fetcher, claim, key,
    read: (raw = yahoo(symbol), who = admin, deadline?: number) => run(raw, symbol, raw.chart.result[0]!.meta.dataGranularity, who, deadline) };
}
describe('opt-in Fugle board-lot intraday overlay, all providers injected and offline', () => {
  it.each(['2330.TW','6488.TWO','0050.TW'])('keeps prior Yahoo and conflict flags, converts verified board lots, annotates forming %s', async symbol => {
    const h = harness(symbol), raw = yahoo(symbol), r = await h.read(raw);
    expect(reason(r)).toBe('fugle');
    expect(result(r).timestamp).toEqual([open - 86400, open, open + 300, open + 900]);
    expect(result(r).indicators.quote[0]!.volume).toEqual([822,2000,2000,2000]);
    expect(result(r).meta).toMatchObject({ atlasRealtimeFormingAt: open + 900, atlasRealtimeObservedAt: open + 17 * 60, atlasRealtimeVolumeUnit: 'shares', atlasRealtimeVolumeComparable: false,
      atlasFiveMinuteVolumeConflicts: raw.chart.result[0]!.meta.atlasFiveMinuteVolumeConflicts });
    expect(raw.chart.result[0]!.timestamp).toHaveLength(3);
    expect(h.claim).toHaveBeenCalledTimes(2); // ticker reference and candles each share the same distributed cap
    expect(JSON.stringify(r.payload)).not.toContain('offline-fixture');
  });
  it('denies non-admins without reading the key, calling the limiter, or serving a warmed admin result', async () => {
    const h = harness();
    const denied = async () => {
      const r = await h.read(undefined,user);
      expect(reason(r)).toBe('unavailable');
      expect(result(r).meta).not.toHaveProperty('atlasRealtimeCheck'); expect(result(r).meta).not.toHaveProperty('atlasRealtimeVerified');
      expect(result(r).timestamp).toEqual(yahoo('2330.TW').chart.result[0]!.timestamp);
    };
    await denied(); expect(h.key).not.toHaveBeenCalled(); expect(h.claim).not.toHaveBeenCalled();
    await Promise.all([h.read(),h.read()]); expect(h.fetcher).toHaveBeenCalledTimes(2);
    await denied(); expect(h.claim).toHaveBeenCalledTimes(2);
    h.now(open + 17*60 + 14); await h.read(); expect(h.fetcher).toHaveBeenCalledTimes(2);
    h.now(open + 17*60 + 15); await h.read(); expect(h.fetcher).toHaveBeenCalledTimes(3);
  });
  it('keeps Fugle for 2454.TW regular-lot vs real-shaped Yahoo odd-volume examples and reports signed deltas without leaking raw packets', async () => {
    const h = harness('2454.TW'), raw = yahoo('2454.TW'), row = raw.chart.result[0]!;
    row.timestamp=[open-86400,open,open+300];
    for (const k of ['open','high','low','close'] as const) row.indicators.quote[0]![k] = [290,300,300];
    row.indicators.quote[0]!.volume=[822,41_645,93_836];
    h.candles.data=[bar(open,300,40),bar(open+300,300,94),bar(open+600,301,1)];
    const r = await h.read(raw), m=result(r).meta as { atlasRealtimeCheck?:FugleRealtimeCheck };
    expect(reason(r)).toBe('fugle'); expect(result(r).meta).toHaveProperty('atlasRealtimeVerified', true); expect(result(r).indicators.quote[0]!.volume).toEqual([822,40_000,94_000,1000]);
    expect(m.atlasRealtimeCheck).toMatchObject({verified:true,overlapBars:2,maxPriceDiffTicks:0,
      volumeDelta:{samples:2,maxShares:1645,medianShares:740.5,maxAbsShares:1645,maxPct:4.1125}});
    expect(m.atlasRealtimeCheck!.volumeDelta.medianPct).toBeCloseTo((4.1125 - 100*164/94000)/2);
    expect(Object.keys(m.atlasRealtimeCheck!).sort()).toEqual(['maxPriceDiffTicks','overlapBars','verified','volumeDelta']);
  });
  it('shows an unverified realtime candle before the delayed Yahoo session overlaps (no invented zero difference)', async () => {
    const h = harness(), raw = yahoo('2330.TW'), row = raw.chart.result[0]!;
    row.timestamp = [open-86400]; row.meta.regularMarketTime = open-86400;
    for (const k of Object.keys(row.indicators.quote[0]!) as (keyof typeof row.indicators.quote[0])[]) row.indicators.quote[0]![k]=[20];
    const r=await h.read(raw); expect(reason(r)).toBe('fugle');
    expect(result(r).meta).toMatchObject({atlasRealtimeVerified:false,atlasRealtimeCheck:{verified:false,overlapBars:0,maxPriceDiffTicks:null,
      volumeDelta:{samples:0,maxShares:null,medianShares:null,maxAbsShares:null,maxPct:null,medianPct:null}}});
  });
  it.each(['stale-tail', 'interior-gap'] as const)('does not replace newer or fuller Yahoo candles after a valid overlap (%s)', async gap => {
    const h = harness(), raw = yahoo('2330.TW'), row = raw.chart.result[0]!;
    const slot = (i: number) => open + i * 300;
    h.now(open + 7200);
    row.meta.regularMarketTime = slot(21);
    row.timestamp = Array.from({ length: 21 }, (_, i) => slot(i));
    for (const k of ['open','high','low','close'] as const) row.indicators.quote[0]![k] = row.timestamp.map(() => 300);
    row.indicators.quote[0]!.volume = row.timestamp.map(() => 2000);
    h.candles.data = gap === 'stale-tail' ? [bar(slot(0)),bar(slot(1))]
      : Array.from({ length: 25 }, (_, i) => bar(slot(i))).filter((_, i) => i !== 1);
    const r = await h.read(raw);
    expect(r.live).toBe(false);
    expect(reason(r)).toBe('incomplete-coverage');
    expect(result(r).timestamp).toEqual(row.timestamp);
    expect(result(r).indicators).toEqual(row.indicators);
    expect(result(r).meta).toMatchObject({atlasRealtimeVerified:false,atlasRealtimeCheck:{
      verified:false,overlapBars:gap === 'stale-tail' ? 2 : 20,maxPriceDiffTicks:0,
    }});
  });
  it('a zero Fugle volume is a real share delta but no defined percentage', async () => {
    const h=harness(); h.candles.data[0]=bar(open,300,0); const r=await h.read();
    expect(reason(r)).toBe('fugle');
    expect(result(r).meta).toMatchObject({atlasRealtimeCheck:{verified:true,volumeDelta:{samples:1,maxShares:2000,maxPct:null,medianPct:null}}});
  });
  it('returns existing Yahoo in the remaining chart budget; a stalled shared admission never starts Fugle', async () => {
    vi.useFakeTimers();
    try {
      const h = harness(), deadline = (open + 17*60)*1000 + 250;
      let release!: (accepted: boolean) => void;
      h.claim.mockImplementationOnce(async () => new Promise(resolve => { release = resolve; }));
      const pending = h.read(undefined,admin,deadline);
      await vi.advanceTimersByTimeAsync(250);
      expect(reason(await pending)).toBe('timeout');
      h.now(open+17*60+1); release(true);
      await vi.advanceTimersByTimeAsync(0);
      expect(h.fetcher).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });
  it('never starts a second upstream when the cold reference consumed the feature budget', async () => {
    const h = harness(), actual = h.fetcher.getMockImplementation()!;
    h.fetcher.mockImplementationOnce(async (...args) => {
      const result = await actual(...args);
      h.now(open+17*60+5);
      return result;
    });
    expect(reason(await h.read(undefined,admin))).toBe('timeout');
    expect(h.claim).toHaveBeenCalledTimes(1); expect(h.fetcher).toHaveBeenCalledTimes(1);
  });
  it('uses a verified nonstandard ETF lot and the stock/ETF-specific tick, not a global conversion', async () => {
    const h = harness('0050.TW'), raw = yahoo('0050.TW');
    h.ticker.boardLot = 100; raw.chart.result[0]!.indicators.quote[0]!.volume[1] = 200;
    h.candles.data[0] = bar(open,300.05);
    expect(reason(await h.read(raw))).toBe('fugle');
    h.now(open + 18*60); h.candles.data[0] = bar(open,300.06);
    expect(reason(await h.read(raw))).toBe('cross-check');
  });
  it.each(['missing-key','rate-limit','timeout','unavailable','wrong-date','cross-check','invalid-data'] as const)('returns the whole original Yahoo chart + only a safe reason on %s', async why => {
      const h = harness();
      if (why === 'missing-key') h.key.mockReturnValue(undefined);
      if (why === 'rate-limit') h.claim.mockResolvedValue(false);
      if (why === 'timeout') h.fetcher.mockRejectedValue(new DOMException('private upstream detail', 'TimeoutError'));
      if (why === 'unavailable') h.fetcher.mockResolvedValue(Response.json({ secret: 'private error' }, { status: 503 }));
      if (why === 'wrong-date') h.candles.date = '2026-12-07';
      if (why === 'cross-check') h.candles.data[0] = bar(open,302,3);
      if (why === 'invalid-data') h.candles.data[1] = bar(open + 299);
      const raw = yahoo('2330.TW'), r = await h.read(raw);
      expect(r.live).toBe(false); expect(reason(r)).toBe(why);
      const copy = structuredClone(raw); Object.assign(copy.chart.result[0]!.meta, { atlasRealtime: why });
      if (why === 'cross-check') Object.assign(copy.chart.result[0]!.meta, { atlasRealtimeVerified:false, atlasRealtimeCheck: { verified:false, overlapBars:1, maxPriceDiffTicks:4,
        volumeDelta:{samples:1,maxShares:-1000,medianShares:-1000,maxAbsShares:1000,maxPct:-100/3,medianPct:-100/3} } });
      expect(r.payload).toEqual(copy);
      if (['missing-key','rate-limit'].includes(why)) expect(h.fetcher).not.toHaveBeenCalled();
    });
  it('rejects insecure identity/scope, out-of-session, non-eligible or non-trading-day requests before contacting candles', async () => {
    for (const sym of ['AAPL','^TWII','^TWOII','064123.TW','020001.TW']) {
      const h = harness(sym); expect(reason(await h.read())).toBe('unsupported'); expect(h.fetcher).not.toHaveBeenCalled();
    }
    const h = harness(); expect(reason(await h.read(yahoo('2330.TW','1d')))).toBe('unsupported');
    const raw = yahoo('2330.TW'); raw.chart.result[0]!.meta.currentTradingPeriod.regular.start -= 86400;
    expect(reason(await h.read(raw))).toBe('outside-session');
    for(const n of [open-1,close+1200,close+1800]) {
      h.now(n); expect(reason(await h.read(yahoo('2330.TW','15m')))).toBe('outside-session');
    }
    expect(h.fetcher).not.toHaveBeenCalled();
    h.now(close+1260); h.ticker.market = 'ESB'; expect(reason(await h.read())).toBe('invalid-data');
    expect(h.claim).toHaveBeenCalledTimes(1);
  });
  it('uses the actual matched post-close five-minute auction bucket, never a late receipt or cumulative difference', async () => {
    const h = harness('2330.TW',5); h.now(close+3600);
    const input = yahoo('2330.TW','5m');
    expect(reason(await h.read(input))).toBe('incomplete-coverage');
    const matching = harness('2330.TW',5); matching.now(close+3600);
    matching.candles.data = [bar(open), bar(open+300), bar(close, 247, 3660)];
    const response = await matching.read(input);
    expect(reason(response)).toBe('fugle');
    expect(result(response).timestamp.at(-1)).toBe(close);
    expect(result(response).indicators.quote[0]!.volume.at(-1)).toBe(3_660_000);
    const normalized = annotateRealtime(normalizeYahooResponse(response.payload, close+3600, '5m', '2330.TW'), response.payload, '2330.TW', '5m');
    expect(normalized.sessionCloseObservations ?? []).not.toContain(close);
    expect(closedBars(normalized, '5m', close - 1).some(bar => bar.time === close)).toBe(false);
    expect(closedBars(normalized, '5m', close + 3600).at(-1)).toMatchObject({time:close,close:247,volume:3_660_000});
  });
  it.each([5,15,30,60])('uses 09:00 grid for %i minutes in the #650 closing-read window, with no made-up closing bucket', async tf => {
    const h = harness('2330.TW',tf), raw = yahoo('2330.TW',tf+'m'); h.now(close+1260);
    h.candles.data = [bar(open), bar(open + 3*3600), bar(close)];
    raw.chart.result[0]!.timestamp = [open - 86400,open,close-1];
    expect(reason(await h.read(raw))).toBe('fugle');
    const r = await h.read(raw); expect(result(r).meta).toMatchObject({ atlasRealtimeFormingAt:null });
    expect(result(r).timestamp.at(-1)).toBe(close);
  });
  it('does not compare the delayed Yahoo forming bar to a newer finalized update; once both are complete it must agree', async () => {
    const h = harness(), raw = yahoo('2330.TW'); h.now(open+36*60);
    h.candles.data[2]=bar(open+900,310);
    expect(reason(await h.read(raw))).toBe('fugle');
    raw.chart.result[0]!.meta.regularMarketTime = open+20*60;
    expect(reason(await h.read(raw))).toBe('cross-check');
  });
});
