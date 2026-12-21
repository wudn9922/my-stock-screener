import { describe, expect, it, vi } from 'vitest';
import { createFugleIntraday } from '../../supabase/functions/market-chart/fugle';

const date = '2026-12-08';
const open = Date.parse(date + 'T09:00:00+08:00') / 1000;
const close = open + 54 * 300;
const prev = open - 86400; // Monday, prior session
const params = (symbol: string) => new URLSearchParams({ volumeProfile: 'fugle-5m-v1', symbol });
const candle = (time: number, lots = 2) => ({
  date: new Date(time * 1000).toISOString(), open: 611, high: 611, low: 611, close: 611, volume: lots,
});

function harness(symbol = '2330.TW') {
  let ms = (open + 918) * 1000;
  const key = vi.fn((): string | undefined => 'offline-volume-test');
  const claim = vi.fn(async () => true);
  const base = { date, symbol: symbol.split('.')[0], exchange: symbol.endsWith('.TWO') ? 'TPEx' : 'TWSE',
    type: 'EQUITY', market: symbol.endsWith('.TWO') ? 'OTC' : 'TSE' };
  const ticker = { ...base, securityType: '01', securityStatus: 'NORMAL', boardLot: 1000, tradingCurrency: 'TWD' };
  const current = { ...base, timeframe: '5', data: [candle(open), candle(open + 300), candle(open + 600), candle(open + 900, 99999)] };
  const history = { symbol: base.symbol, exchange: base.exchange, timeframe: '5', sort: 'asc',
    data: [candle(prev, 7), candle(prev + 600), candle(prev + 54 * 300, 30)] };
  let historyStatus = 200;
  const fetcher = vi.fn(async (url: Request | URL | string, init?: RequestInit) => {
    const target = new URL(String(url));
    expect(init?.headers).toEqual({ 'X-API-KEY': 'offline-volume-test' });
    expect(init?.redirect).toBe('error');
    expect(target.origin).toBe('https://api.fugle.tw');
    if (target.pathname.includes('/intraday/ticker/')) return Response.json(ticker);
    expect(target.searchParams.get('timeframe')).toBe('5');
    expect(target.searchParams.has('type')).toBe(false);
    if (target.pathname.includes('/intraday/candles/')) return Response.json(current);
    expect(target.pathname).toBe('/marketdata/v1.0/stock/historical/candles/' + base.symbol);
    expect(Object.fromEntries(target.searchParams)).toEqual({ from: '2026-10-24', to: '2026-12-07',
      fields: 'volume', sort: 'asc', timeframe: '5' });
    return Response.json(history, { status: historyStatus });
  });
  const read = createFugleIntraday({ claim, key, now: () => ms, fetcher }).volumeProfile;
  return { key, claim, fetcher, current, history, ticker, at: (sec: number) => { ms = sec * 1000; },
    historyStatus: (n: number) => { historyStatus = n; },
    read: (allowed = true, query = params(symbol)) => read(query, allowed, { 'Access-Control-Allow-Origin': 'https://offline.test' }) };
}

describe('Fugle native Taiwan whole-lot closing-volume profile (offline)', () => {
  it.each(['2330.TW', '5274.TWO'])('isolates %s, converts native lots, drops forming bars, exposes only volume + provenance', async symbol => {
    const h = harness(symbol), r = await h.read();
    expect(r.status).toBe(200);
    expect(r.headers.get('Cache-Control')).toBe('private, no-store');
    expect(r.headers.get('Vary')).toMatch(/X-Atlas-Token, Authorization, Origin/);
    expect(await r.json()).toEqual({ version: 1, source: 'fugle-tw-regular-lot-5m', unit: 'shares',
      date, symbol, asOf: open + 918, completedThrough: open + 900, bars: [
        { time: prev, volume: 7000 }, { time: prev + 600, volume: 2000 }, { time: prev + 53 * 300, volume: 30000 },
        { time: open, volume: 2000 }, { time: open + 300, volume: 2000 }, { time: open + 600, volume: 2000 },
      ] });
    expect(h.claim).toHaveBeenCalledTimes(3);
  });
  it('preserves exact 54 native slots and a one-time closing auction, no synthetic final slot before the real match', async () => {
    const h = harness();
    h.at(close + 10);
    const intervals = Array.from({ length: 53 }, (_, i) => candle(open + i * 300));
    h.current.data = intervals;
    const before = await (await h.read()).json();
    // Even after wall-clock close there is no newer source observation to prove the final native bar.
    expect(before.completedThrough).toBe(open + 52 * 300);
    expect(before.bars.at(-1)).toEqual({ time: open + 51 * 300, volume: 2000 });
    h.at(close + 71);
    h.current.data = [...intervals, candle(close, 55)];
    const after = await (await h.read()).json();
    expect(after.completedThrough).toBe(close);
    expect(after.bars.slice(-54)).toEqual(Array.from({ length: 54 }, (_, i) => ({
      time: open + i * 300, volume: i === 53 ? 55000 : 2000,
    })));
    expect(h.fetcher).toHaveBeenCalledTimes(4);
  });
  it('never uses receipt time to close a delayed last row, and empty evidence is null, not zero', async () => {
    const h = harness();
    h.at(close + 120);
    h.current.data = [candle(open, 75)];
    const value = await (await h.read()).json();
    expect(value.completedThrough).toBeNull();
    expect(value.bars.every((b: { time: number }) => b.time < open)).toBe(true);
  });
  it.each(['auction-before-receipt', 'dual-final-slot', 'nonflat-match', 'wrong-current-date', 'off-grid'] as const)(
    'does not certify bad current evidence: %s', async why => {
      const h = harness(); h.at(why === 'auction-before-receipt' ? close - 1 : close + 15);
      h.current.data = [candle(open), ...(why === 'dual-final-slot' ? [candle(close - 300)] : []), candle(close)];
      if (why === 'nonflat-match') h.current.data[1]!.high++;
      if (why === 'wrong-current-date') h.current.date = '2026-12-07';
      if (why === 'off-grid') h.current.data[0] = candle(open + 1);
      const r = await h.read();
      expect(r.status).toBe(503); expect(await r.json()).toEqual({ status: 'unavailable' });
      expect(h.fetcher.mock.calls.some(([url]) => String(url).includes('/historical/'))).toBe(false);
    },
  );
  it.each(['cross-exchange', 'wrong-symbol', 'today-leak', 'outside-window', 'duplicate', 'wrong-units', 'daily'] as const)(
    'quarantines invalid history without losing qualified observed volume or substituting Yahoo/day K: %s', async why => {
      const h = harness();
      if (why === 'cross-exchange') h.history.exchange = 'TPEx';
      if (why === 'wrong-symbol') h.history.symbol = '6666';
      if (why === 'today-leak') h.history.data.push(candle(open));
      if (why === 'outside-window') h.history.data.unshift(candle(prev - 60 * 86400));
      if (why === 'duplicate') h.history.data.push(candle(prev + 54 * 300));
      if (why === 'wrong-units') h.history.data[0]!.volume = .123;
      if (why === 'daily') h.history.timeframe = 'D';
      const r = await h.read();
      expect(r.status).toBe(200); const value = await r.json();
      expect(value).toHaveProperty('historyUnavailable', true);
      expect(value.bars).toEqual([0, 1, 2].map(i => ({ time: open + i * 300, volume: 2000 })));
      expect(JSON.stringify(value)).not.toContain('offline-volume-test');
    },
  );
  it('revalidates authorization on a warm hit, coalesces cold requests, and uses actual quote age on cache hits', async () => {
    const h = harness();
    const denied = await h.read(false);
    expect(denied.status).toBe(403); expect(h.key).not.toHaveBeenCalled(); expect(h.claim).not.toHaveBeenCalled();
    expect((await Promise.all([h.read(), h.read()])).map(r => r.status)).toEqual([200,200]);
    expect(h.fetcher).toHaveBeenCalledTimes(3);
    const keyReads = h.key.mock.calls.length;
    expect((await h.read(false)).status).toBe(403);
    expect(h.key.mock.calls.length).toBe(keyReads);
    h.at(open+957); expect((await (await h.read()).json()).asOf).toBe(open+918);
    h.at(open+979); await h.read();
    expect(h.fetcher).toHaveBeenCalledTimes(4);
    expect(h.claim).toHaveBeenCalledTimes(4);
  });
  it('a failed historic entitlement is negative-cached without extra calls or paid fallback', async () => {
    const h = harness(); h.historyStatus(403);
    expect(await (await h.read()).json()).toHaveProperty('historyUnavailable', true);
    h.at(open+1000);
    expect(await (await h.read()).json()).toHaveProperty('historyUnavailable', true);
    expect(h.fetcher.mock.calls.filter(([u]) => String(u).includes('/historical/'))).toHaveLength(1);
    h.historyStatus(200); h.at(open + 1220);
    expect(await (await h.read()).json()).not.toHaveProperty('historyUnavailable');
    expect(h.fetcher.mock.calls.filter(([u]) => String(u).includes('/historical/'))).toHaveLength(2);
  });
  it('allows only a single ordinary TW stock, version and fixed date/range; no request can pick another upstream', async () => {
    const h = harness();
    for (const bad of ['^TWII','AAPL','0050.TW','2330.TW,2303.TW','..%2Fkeys.TW','2330.tw'])
      expect((await h.read(true, params(bad))).status).toBe(400);
    for (const extra of ['&range=5y','&type=oddlot', '&asOf=1990-01-01','&symbol=6000.TW','&quotes=2330.TW']) {
      expect((await h.read(true, new URLSearchParams(params('2330.TW') + extra))).status).toBe(400);
    }
    expect(h.key).not.toHaveBeenCalled(); expect(h.fetcher).not.toHaveBeenCalled();
    h.claim.mockResolvedValue(false);
    const r = await h.read(); expect(r.status).toBe(503);
    expect(h.fetcher).not.toHaveBeenCalled();
  });
  it('prepares strictly prior history without asking for a current candle before the session', async () => {
    const h = harness(); h.at(open-1800);
    const v = await (await h.read()).json();
    expect(v).toMatchObject({ date, completedThrough: null, asOf: open-1800 });
    expect(v.bars).toHaveLength(3);
    expect(h.fetcher).toHaveBeenCalledTimes(2);
    expect(h.fetcher.mock.calls.some(([u]) => String(u).includes('/intraday/candles/'))).toBe(false);
  });
  it('honors same-day official SUSPENDED, never guesses a lock from flat price, and rechecks before resumption', async () => {
    const h = harness(); h.ticker.securityStatus = 'SUSPENDED';
    const v = await (await h.read()).json();
    expect(v).toMatchObject({ tradingHalted: true, completedThrough: null, date });
    expect(v.bars).toHaveLength(3);
    h.ticker.securityStatus = 'NORMAL'; h.at(open+979);
    const resumed = await (await h.read()).json();
    expect(resumed).not.toHaveProperty('tradingHalted');
    expect(resumed.completedThrough).toBe(open+900);
  });
  it('fails closed for a stock on another board, unsupported lot size or TDR', async () => {
    for (const bad of [{ exchange:'TPEx' }, { boardLot:100 }, { securityType:'19' }]) {
      const h = harness();
      Object.assign(h.ticker, bad);
      expect((await h.read()).status).toBe(503);
      expect(h.fetcher).toHaveBeenCalledTimes(1);
    }
  });
});
