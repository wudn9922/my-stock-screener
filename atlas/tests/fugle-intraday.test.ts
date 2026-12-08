import { describe, expect, it, vi } from 'vitest';
import { createFugleIntraday } from '../../supabase/functions/market-chart/fugle';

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
  const grants = vi.fn(async (_id: string) => true), claim = vi.fn(async () => true);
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
  const run = createFugleIntraday({ key, fetcher, granted: grants, claim, now: () => now * 1000 });
  return { now: (s: number) => { now = s; }, ticker, candles, fetcher, grants, claim, key,
    read: (raw = yahoo(symbol), who = user, deadline?: number) => run(raw, symbol, raw.chart.result[0]!.meta.dataGranularity, who, deadline) };
}
describe('opt-in Fugle board-lot intraday overlay, all providers injected and offline', () => {
  it.each(['2330.TW','6488.TWO','0050.TW'])('keeps prior Yahoo and conflict flags, converts verified board lots, annotates forming %s', async symbol => {
    const h = harness(symbol), raw = yahoo(symbol), r = await h.read(raw);
    expect(reason(r)).toBe('fugle');
    expect(result(r).timestamp).toEqual([open - 86400, open, open + 300, open + 900]);
    expect(result(r).indicators.quote[0]!.volume).toEqual([822,2000,2000,2000]);
    expect(result(r).meta).toMatchObject({ atlasRealtimeFormingAt: open + 900, atlasRealtimeVolumeUnit: 'shares', atlasRealtimeVolumeComparable: false,
      atlasFiveMinuteVolumeConflicts: raw.chart.result[0]!.meta.atlasFiveMinuteVolumeConflicts });
    expect(raw.chart.result[0]!.timestamp).toHaveLength(3);
    expect(h.grants).toHaveBeenCalledWith(user.userId, expect.any(AbortSignal));
    expect(h.claim).toHaveBeenCalledTimes(2); // ticker reference and candles each share the same distributed cap
    expect(JSON.stringify(r.payload)).not.toContain('offline-fixture');
  });
  it('authorizes before looking in a warm cache; admin bypasses grant, not distributed admission', async () => {
    const h = harness();
    await Promise.all([h.read(undefined, admin), h.read(undefined, admin)]);
    expect(h.grants).not.toHaveBeenCalled(); expect(h.fetcher).toHaveBeenCalledTimes(2);
    h.grants.mockResolvedValueOnce(false).mockRejectedValueOnce(new Error('details not public'));
    for (let i=0;i<2;i++) {
      const r = await h.read(); expect(reason(r)).toBe('not-authorized');
      expect(result(r).timestamp).toEqual(yahoo('2330.TW').chart.result[0]!.timestamp);
    }
    expect(h.fetcher).toHaveBeenCalledTimes(2);
    h.now(open + 17*60 + 14); await h.read();
    expect(h.fetcher).toHaveBeenCalledTimes(2);
    h.now(open + 17*60 + 15); await h.read();
    expect(h.fetcher).toHaveBeenCalledTimes(3);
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
  it.each(['not-authorized','missing-key','rate-limit','timeout','unavailable','wrong-date','cross-check','invalid-data'] as const)('returns the whole original Yahoo chart + only a safe reason on %s', async why => {
      const h = harness();
      if (why === 'not-authorized') h.grants.mockRejectedValue(new Error('private identifier'));
      if (why === 'missing-key') h.key.mockReturnValue(undefined);
      if (why === 'rate-limit') h.claim.mockResolvedValue(false);
      if (why === 'timeout') h.fetcher.mockRejectedValue(new DOMException('private upstream detail', 'TimeoutError'));
      if (why === 'unavailable') h.fetcher.mockResolvedValue(Response.json({ secret: 'private error' }, { status: 503 }));
      if (why === 'wrong-date') h.candles.date = '2026-12-07';
      if (why === 'cross-check') h.candles.data[0] = bar(open,300,3);
      if (why === 'invalid-data') h.candles.data[1] = bar(open + 299);
      const raw = yahoo('2330.TW'), r = await h.read(raw);
      expect(r.live).toBe(false); expect(reason(r)).toBe(why);
      const copy = structuredClone(raw); Object.assign(copy.chart.result[0]!.meta, { atlasRealtime: why });
      expect(r.payload).toEqual(copy);
      if (['not-authorized','missing-key','rate-limit'].includes(why)) expect(h.fetcher).not.toHaveBeenCalled();
    });
  it('rejects insecure identity/scope, out-of-session, non-eligible or non-trading-day requests before contacting candles', async () => {
    for (const sym of ['AAPL','^TWII','^TWOII','064123.TW','020001.TW']) {
      const h = harness(sym); expect(reason(await h.read())).toBe('unsupported'); expect(h.fetcher).not.toHaveBeenCalled();
    }
    const h = harness(); expect(reason(await h.read(yahoo('2330.TW','1d')))).toBe('unsupported');
    const raw = yahoo('2330.TW'); raw.chart.result[0]!.meta.currentTradingPeriod.regular.start -= 86400;
    expect(reason(await h.read(raw))).toBe('outside-session');
    for(const n of [open-1,close+1200,close+1800]) { h.now(n); expect(reason(await h.read())).toBe('outside-session'); }
    expect(h.fetcher).not.toHaveBeenCalled();
    h.now(close+1260); h.ticker.market = 'ESB'; expect(reason(await h.read())).toBe('invalid-data');
    expect(h.claim).toHaveBeenCalledTimes(1);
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
    expect(reason(await h.read(raw))).toBe('fugle');
    raw.chart.result[0]!.meta.regularMarketTime = open+20*60;
    expect(reason(await h.read(raw))).toBe('cross-check');
  });
});
