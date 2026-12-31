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
  const run = createFugleIntraday({ claim, key, now: () => ms, fetcher });
  return { key, claim, fetcher, current, history, ticker, at: (sec: number) => { ms = sec * 1000; },
    hits: (part: string) => fetcher.mock.calls.filter(([url]) => new URL(String(url)).pathname.includes(part)).length,
    historyStatus: (n: number) => { historyStatus = n; },
    read: (allowed = true, query = params(symbol)) =>
      run.volumeProfile(query, allowed, { 'Access-Control-Allow-Origin': 'https://offline.test' }),
    chart: () => run({ chart: { result: [{
      meta: { symbol, currency: 'TWD', instrumentType: 'EQUITY', exchangeTimezoneName: 'Asia/Taipei', dataGranularity: '5m',
        regularMarketTime: open+900, currentTradingPeriod: { regular: { start: open, end: close } } },
      timestamp: [open], indicators: { quote: [{open:[611], high:[611], low:[611], close:[611], volume:[2000]}] },
    }] } }, symbol, '5m', { isAdmin: true }) };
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
  describe('intervals without a trade', () => {
    const slots = (day: number, skip: (i: number) => boolean, last = 54) => Array.from({ length: 54 }, (_, i) => i)
      .filter(i => i < last && !skip(i)).map(i => candle(day + (i === 53 ? 54 : i) * 300));
    const volumes = (bars: { time: number; volume: number }[], day: number) => bars.filter(b => b.time >= day && b.time < day + 54 * 300)
      .map(b => [(b.time - day) / 300, b.volume]);

    it('are explicit zeros for a thinly traded stock, up to the last received row of today', async () => {
      const h = harness('1618.TW');
      h.history.data = [...slots(prev - 3 * 86400, i => i % 3 === 1), ...slots(prev, i => i >= 20 && i < 38 || i === 53)];
      h.current.data = [candle(open + 300), candle(open + 900, 99999)];
      const body = await (await h.read()).json();
      expect(body.completedThrough).toBe(open + 600);
      expect(volumes(body.bars, open)).toEqual([[0, 0], [1, 2000]]); // nothing is assumed after the last completed row
      const friday = volumes(body.bars, prev - 3 * 86400), monday = volumes(body.bars, prev);
      expect(friday).toEqual(Array.from({ length: 54 }, (_, i) => [i, i % 3 === 1 ? 0 : 2000]));
      expect(monday).toHaveLength(54); // 18 quiet intervals in a row and no closing match
      expect(monday.filter(([, v]) => v === 0)).toHaveLength(19);
    });
    it('stay unknown when the gap may be a halt or an outage', async () => {
      const h = harness('1618.TW');
      h.history.data = [...slots(prev - 3 * 86400, i => i % 3 === 1), ...slots(prev, i => i >= 20 && i < 39)];
      expect(volumes((await (await h.read()).json()).bars, prev)).toHaveLength(35);
    });
    it('need a short gap and a real closing match on a stock that normally trades in every interval', async () => {
      const days = Array.from({ length: 4 }, (_, i) => prev - (i + 3) * 86400).reverse().flatMap(day => slots(day, () => false));
      for (const [skip, length] of [[(i: number) => i >= 20 && i < 26, 54], [(i: number) => i >= 20 && i < 27, 47], [(i: number) => i === 53, 53]] as const) {
        const h = harness();
        // Enough complete sessions that the last one's gap alone does not make the stock look thin.
        h.history.data = [...days, ...slots(prev, skip)];
        expect(volumes((await (await h.read()).json()).bars, prev)).toHaveLength(length);
      }
    });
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
  it.each([3, 5])('still rejects a live 13:%s late close instead of treating it as a historical exception', async minutes => {
    const h = harness(); h.at(close + 400);
    h.current.data = [candle(open), candle(close), candle(close + minutes * 60, 500)];
    const r = await h.read();
    expect(r.status).toBe(503);
    expect(await r.json()).toEqual({ status: 'unavailable' });
    expect(h.hits('/historical/')).toBe(0);
  });
  it.each([['00:00', -810 * 60], ['08:55', -275 * 60], ['10:00:00.123', -210 * 60 + .123],
    ['10:02', -208 * 60], ['13:25', -300], ['13:33', 180], ['13:35', 300], ['15:00', 90 * 60]] as const)(
    'quarantines the entire historical date with %s off its native grid, without discarding good dates',
    async (_clock, offset) => {
      const h = harness(), first = prev - 4 * 86400, bad = prev - 3 * 86400, last = prev;
      const day = (start: number, lots: number) => [
        ...Array.from({ length: 53 }, (_, i) => candle(start + i * 300, lots)),
        candle(start + 54 * 300, 10 + lots),
      ];
      h.history.data = [...day(first, 2), ...day(bad, 99), candle(bad + 54 * 300 + offset, 100),
        ...day(last, 4)].sort((a, b) => a.date.localeCompare(b.date));
      const expected = [
        ...[first, last].flatMap((start, d) => Array.from({ length: 54 }, (_, i) => ({
          time: start + i * 300, volume: 2000 + d * 2000 + (i === 53 ? 10_000 : 0),
        }))),
        ...[0, 1, 2].map(i => ({ time: open + i * 300, volume: 2000 })),
      ];
      const r = await h.read(), result = await r.json();
      expect(r.status).toBe(200);
      expect(result.untrustedDates).toEqual(['2026-12-04']);
      expect(result).not.toHaveProperty('historyUnavailable');
      expect(result.bars).toEqual(expected);
    },
  );
  it('isolates multiple affected dates, deduplicates the flags, and keeps the same projection on cached reads', async () => {
    const h = harness();
    const firstBad = prev - 5 * 86400, good = prev - 4 * 86400, secondBad = prev - 3 * 86400;
    h.history.data = [
      candle(firstBad), candle(firstBad + 53 * 300), candle(firstBad + 54 * 300), candle(firstBad + 54 * 300 + 180),
      candle(good, 17), candle(good + 54 * 300, 23),
      candle(secondBad + 54 * 300 + 300),
      candle(prev, 19), candle(prev + 54 * 300, 29),
    ];
    const expected = {
      untrustedDates: ['2026-12-02', '2026-12-04'],
      bars: [{ time: good, volume: 17000 }, { time: good + 53 * 300, volume: 23000 },
        { time: prev, volume: 19000 }, { time: prev + 53 * 300, volume: 29000 },
        ...[0, 1, 2].map(i => ({ time: open + i * 300, volume: 2000 }))],
    };
    expect(await (await h.read()).json()).toMatchObject(expected);
    h.at(open+979);
    expect(await (await h.read()).json()).toMatchObject(expected);
    expect(h.hits('/historical/')).toBe(1);
  });
  it.each(['cross-exchange', 'wrong-symbol', 'today-leak', 'outside-window', 'duplicate', 'duplicate-on-conflict',
    'duplicate-fractional', 'out-of-order', 'wrong-units', 'wrong-units-on-conflict', 'invalid-timestamp',
    'impossible-date', 'wrong-sort', 'daily'] as const)(
    'rejects an invalid history batch without losing qualified observed volume or substituting Yahoo/day K: %s', async why => {
      const h = harness();
      if (why === 'cross-exchange') h.history.exchange = 'TPEx';
      if (why === 'wrong-symbol') h.history.symbol = '6666';
      if (why === 'today-leak') h.history.data.push(candle(open));
      if (why === 'outside-window') h.history.data.unshift(candle(prev - 60 * 86400));
      if (why === 'duplicate') h.history.data.push(candle(prev + 54 * 300));
      if (why === 'duplicate-on-conflict') h.history.data.push(candle(prev + 54 * 300 + 180), candle(prev + 54 * 300 + 180));
      if (why === 'duplicate-fractional') h.history.data.push(
        { ...candle(prev), date:'2026-12-07T13:33:00.12+08:00' }, { ...candle(prev), date:'2026-12-07T05:33:00.120Z' });
      if (why === 'out-of-order') h.history.data.push(candle(prev + 54 * 300 + 300), candle(prev + 54 * 300 + 180));
      if (why === 'wrong-units') h.history.data[0]!.volume = .123;
      if (why === 'wrong-units-on-conflict') h.history.data.push(candle(prev + 54 * 300 + 300, Number.MAX_SAFE_INTEGER));
      if (why === 'invalid-timestamp') h.history.data.push({ ...candle(prev), date:'2026-12-07T13:31:00+0800' });
      if (why === 'impossible-date') h.history.data.unshift({ ...candle(prev), date:'2026-11-31T13:30:00+08:00' });
      if (why === 'wrong-sort') h.history.sort = 'desc';
      if (why === 'daily') h.history.timeframe = 'D';
      const r = await h.read();
      expect(r.status).toBe(200); const value = await r.json();
      expect(value).toHaveProperty('historyUnavailable', true);
      expect(value).not.toHaveProperty('untrustedDates');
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
  it('checks access for one qualified symbol without reading the key, either data cache, or the limiter', async () => {
    const h = harness(), valid = new URLSearchParams(params('2330.TW') + '&accessOnly=1');
    expect((await h.read(false, valid)).status).toBe(403);
    h.key.mockReturnValue(undefined);
    const r = await h.read(true, valid);
    expect(r.status).toBe(200);
    expect(r.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await r.json()).toEqual({ version:1, symbol:'2330.TW', authorized:true });
    for (const bad of [params('AAPL') + '&accessOnly=1', params('2330.TW') + '&accessOnly=0',
      valid + '&accessOnly=1', valid + '&symbol=2330.TW', valid + '&prepost=1'])
      expect((await h.read(true, new URLSearchParams(bad))).status).toBe(400);
    expect(h.key).not.toHaveBeenCalled();
    expect(h.claim).not.toHaveBeenCalled();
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
  it('recognizes a mid-session NORMAL → SUSPENDED → NORMAL even with a warm candle and status cache', async () => {
    const h = harness();
    expect(await (await h.read()).json()).toMatchObject({ completedThrough: open+900 });
    h.ticker.securityStatus = 'SUSPENDED';
    h.at(open+979); // Refresh candles after 61s; no extra ticker call within 120s.
    expect(await (await h.read()).json()).not.toHaveProperty('tradingHalted');
    expect(h.hits('/ticker/')).toBe(1);
    expect(h.hits('/intraday/candles/')).toBe(2);
    h.at(open+1037); // The just-refreshed candle response must not extend status validity past 120s.
    expect(await (await h.read()).json()).not.toHaveProperty('tradingHalted');
    h.at(open+1038);
    const halted = await Promise.all([h.read(), h.read()]);
    for (const r of halted) expect(await r.json()).toMatchObject({ tradingHalted: true, completedThrough: null });
    expect(h.hits('/ticker/')).toBe(2);
    expect(h.hits('/intraday/candles/')).toBe(2);
    h.ticker.securityStatus = 'NORMAL';
    h.at(open+1098);
    const resumed = await (await h.read()).json();
    expect(resumed).not.toHaveProperty('tradingHalted');
    expect(resumed.completedThrough).toBe(open+900);
    expect(h.hits('/ticker/')).toBe(3);
    expect(h.hits('/intraday/candles/')).toBe(3);
    expect(h.hits('/historical/')).toBe(1);
    expect(h.claim).toHaveBeenCalledTimes(7);
  });
  it('coalesces cold chart + forecast checks and does not change chart lot caching or reuse expired forecast status on denied refresh', async () => {
    const h = harness();
    const [forecast, chart] = await Promise.all([h.read(), h.chart()]);
    expect(forecast.status).toBe(200);
    expect(chart.live).toBe(true);
    expect(h.fetcher).toHaveBeenCalledTimes(3);
    h.at(open+1038);
    expect((await h.chart()).live).toBe(true);
    expect(h.hits('/ticker/')).toBe(1); // Opt-in forecasting only, no change to existing chart.
    h.claim.mockResolvedValueOnce(false);
    const denied = await h.read();
    expect(denied.status).toBe(503);
    expect(await denied.json()).toEqual({ status: 'unavailable' });
    expect(h.hits('/ticker/')).toBe(1); // No upstream call after quota admission declines.
    h.at(open+1054);
    expect((await h.chart()).live).toBe(true); // Failed forecast refresh never evicts the chart's good lot receipt.
    expect(h.hits('/ticker/')).toBe(1);
    expect(h.hits('/intraday/candles/')).toBe(3);
    expect(h.hits('/historical/')).toBe(1);
    expect(h.claim).toHaveBeenCalledTimes(6);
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
