import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { IndexCacheRpc } from '../../supabase/functions/market-chart/fugle-index';
import { createFugleIntraday } from '../../supabase/functions/market-chart/fugle';
import { MarketCalendarStore, parseMarketCalendar } from '../src/market-data/MarketCalendar';
import { forecastVolume } from '../src/market-data/VolumeEstimator';
import { fugleVolumeEvidence } from '../src/market-data/volumeForecastFeed';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { annotateRealtime } from '../src/market-data/twRealtime';

const day = '2026-12-08',
  amount = 50_000_000;
const raw = JSON.parse(readFileSync(new URL('./fixtures/market-calendar.json', import.meta.url), 'utf8'));
const sessions = parseMarketCalendar(raw)!.markets.TW.sessions;
const { open, close } = sessions[day];
const bar = (time: number) => ({
  date: new Date(time * 1000).toISOString(),
  open: 200,
  high: 201,
  low: 199,
  close: 200,
  volume: amount,
});
const rows = (start: number, count: number) => Array.from({ length: count }, (_, i) => bar(start + 300 * i));
const dates = Object.keys(sessions)
  .filter((d) => sessions[d].open >= open - 45 * 86400 && d < day)
  .sort();
function setup(symbol = '^TWII', shared?: IndexCacheRpc) {
  const id =
    symbol === '^TWII'
      ? { symbol: 'IX0001', exchange: 'TWSE', market: 'TSE' }
      : { symbol: 'IX0043', exchange: 'TPEx', market: 'OTC' };
  const ticker = { ...id, date: day, type: 'INDEX' };
  const live = { ...ticker, timeframe: '5', data: rows(open, 13) };
  const history = {
    ...id,
    type: 'INDEX',
    timeframe: '5',
    sort: 'asc',
    data: dates.flatMap((d) => rows(sessions[d].open, 55)),
  };
  const opts = { now: open + 3605, code: 200, tickerCode: 200, historyCode: 200, timeout: false };
  const quote = {
    ...ticker,
    isClose: false,
    closePrice: 200,
    total: { tradeValue: 13 * amount, tradeVolume: (13 * amount) / 100, time: opts.now * 1e6 },
  };
  const calls: string[] = [];
  const { indexFeed, volumeProfile } = createFugleIntraday({
    shared,
    key: () => 'offline',
    now: () => opts.now * 1000,
    claim: async () => true,
    fetcher: async (url) => {
      const path = new URL(String(url)).pathname;
      calls.push(path);
      if (path.includes('/ticker/') && opts.tickerCode !== 200) return new Response(null, { status: opts.tickerCode });
      if (path.includes('/historical/') && opts.historyCode !== 200)
        return new Response(null, { status: opts.historyCode });
      if (opts.timeout) throw new DOMException('sensitive', 'TimeoutError');
      if (opts.code !== 200) return new Response('sensitive', { status: opts.code });
      return Response.json(
        path.includes('/ticker/')
          ? ticker
          : path.includes('/quote/')
            ? quote
            : path.includes('/historical/')
              ? history
              : live,
      );
    },
  });
  const read = (allowed = true) =>
    volumeProfile(new URLSearchParams({ symbol, volumeProfile: 'fugle-index-5m-v1' }), allowed, {});
  const chart = (tf: string, yahoo?: unknown, allowed = true) => indexFeed(symbol, tf, allowed, {}, async () => yahoo);
  return { opts, live, quote, history, ticker, read, chart, calls };
}
describe('Taiwan index turnover, offline REST receipts', () => {
  it.each(['^TWII', '^TWOII'])(
    'shares one quote/candle pair across %s chart intervals and the tagged forecast',
    async (symbol) => {
      const h = setup(symbol);
      h.quote.total.tradeValue += 3_250_000;
      const frames = ['5m', '15m', '30m', '1H'] as const;
      const [response, ...charts] = await Promise.all([
        h.read(),
        ...frames.map((tf) => h.chart(tf === '1H' ? '60m' : tf)),
      ]);
      expect(response.headers.get('Cache-Control')).toBe('private, no-store');
      const packet = await response.json();
      expect(packet).toMatchObject({ metric: 'turnover', unit: 'TWD', completedThrough: open + 3600 });
      expect(packet.bars.at(-1)).toEqual({ time: open + 3300, turnover: amount });
      for (const [i, r] of charts.entries()) {
        const payload = await r.json(),
          tf = frames[i];
        const data = annotateRealtime(normalizeYahooResponse(payload, h.opts.now, tf, symbol), payload, symbol, tf);
        expect(data.bars).toHaveLength(
          [13, 5, 3, 2][i] + (symbol === '^TWOII' ? dates.length * [54, 18, 9, 5][i] : 0),
        );
        expect(data.bars.every((b) => b.volumeUnknown)).toBe(true);
        expect(data.realtime).toMatchObject({ kind: 'fugle', comparableShares: false, formingAt: open + 3600 });
      }
      expect(h.calls).toHaveLength(4);
      expect(h.calls.every((p) => p.endsWith(h.ticker.symbol))).toBe(true);
      const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(raw) });
      const now = h.opts.now;
      await calendar.ensure(now * 1000);
      const evidence = fugleVolumeEvidence(packet, symbol, now)!.evidence;
      const f = forecastVolume({ symbol, day, now, evidence, calendar });
      expect(f).toMatchObject({
        status: 'ok',
        timeKey: '10:00',
        validHistoryDays: 20,
        metric: 'turnover',
        unit: 'TWD',
        currentCumVolume: 12 * amount,
        refFullDayVolume: 55 * amount,
      });
      expect(f.estimatedFullDayVolume).toBeCloseTo(55 * amount, 3);
      expect(fugleVolumeEvidence({ ...packet, unit: 'shares' }, symbol, now)).toBeNull();
      expect(fugleVolumeEvidence(packet, '2330.TW', now)).toBeNull();
      expect(
        forecastVolume({ symbol, day, now, evidence: { ...evidence, source: 'yahoo-us-rth' }, calendar }).status,
      ).toBe('unavailable');
      const short = new MarketCalendarStore({ fetcher: async () => Response.json(raw) });
      await short.ensure(now * 1000);
      short.sessionForDate = () => ({ open, close: open + 7200, earlyClose: true });
      expect(forecastVolume({ symbol, day, now, evidence, calendar: short }).status).toBe('special_day_skipped');
      expect((await h.read(false)).status).toBe(403);
      h.opts.now += 60;
      h.quote.total.time = h.opts.now * 1e6;
      expect((await h.read()).status).toBe(200);
      expect(h.calls).toHaveLength(6);
      expect(h.calls.filter((p) => p.includes('/historical/'))).toHaveLength(1);
    },
  );
  it('coalesces simultaneous reads in independent isolates and fails closed on cache outage', async () => {
    const slots = new Map<string, unknown>();
    const rpc: IndexCacheRpc = async (args) => {
      const key = String(args.instrument) + args.channel;
      if (args.token) {
        slots.set(key, args.payload);
        return true;
      }
      if (slots.has(key)) return { receipt: slots.get(key) };
      slots.set(key, null);
      return { lease: 'offline' };
    };
    const a = setup('^TWII', rpc),
      b = setup('^TWII', rpc);
    const replies = await Promise.all([a.chart('15m'), b.read()]);
    expect(replies.map((r) => r.status)).toEqual([200, 200]);
    expect([...a.calls, ...b.calls]).toHaveLength(4);
    const c = setup('^TWII', rpc);
    expect((await c.read()).status).toBe(200);
    expect(c.calls).toEqual([]);
    const failed = setup('^TWII', async () => {
      throw new Error('private');
    });
    expect(await (await failed.read()).json()).toEqual({ status: 'unavailable', reason: 'unavailable' });
    expect(failed.calls).toEqual([]);
  });
  it('never admits denied accounts or calls upstream before the open', async () => {
    const h = setup();
    expect(await (await h.read(false)).json()).toEqual({ status: 'unavailable' });
    h.opts.now = open - 1;
    expect(await (await h.read()).json()).toEqual({ status: 'unavailable', reason: 'outside-session' });
    expect(h.calls).toEqual([]);
  });
  it.each<[string, (h: ReturnType<typeof setup>) => void]>([
    ['identity', (h) => (h.ticker.symbol = 'IX0043')],
    ['identity', (h) => (h.live.type = 'EQUITY')],
    ['identity', (h) => (h.live.exchange = 'TPEx')],
    ['identity', (h) => (h.quote.market = 'OTC')],
    ['identity', (h) => (h.history.timeframe = 'D')],
    ['identity', (h) => (h.history.symbol = 'IX0043')],
    ['wrong-date', (h) => (h.quote.date = '2026-12-07')],
    ['wrong-date', (h) => (h.live.date = '2026-12-07')],
    ['grid', (h) => Object.assign(h.ticker, { closeTime: '11:30:00' })],
    ['grid', (h) => (h.live.data[2] = bar(open + 610))],
    ['incomplete-coverage', (h) => h.live.data.splice(1, 1)],
    ['incomplete-coverage', (h) => (h.history.data = h.history.data.slice(0, 14 * 55))],
    ['unit-mismatch', (h) => h.history.data.forEach((b) => (b.volume /= 1000))],
    ['unit-mismatch', (h) => (h.quote.total.tradeValue *= 1000)],
    ['unit-mismatch', (h) => (h.quote.total.tradeValue *= 1.02)],
    ['unit-mismatch', (h) => (h.quote.total.tradeVolume = h.quote.total.tradeValue)],
    ['unit-mismatch', (h) => h.live.data.forEach((b) => (b.volume = 0))],
    ['rate-limit', (h) => (h.opts.code = 429)],
    ['timeout', (h) => (h.opts.timeout = true)],
  ])('fails closed with a fixed code %s', async (reason, change) => {
    const h = setup();
    change(h);
    const r = await h.read();
    expect(r.status).toBe(503);
    expect(await r.json()).toEqual({ status: 'unavailable', reason });
    const n = h.calls.length;
    await h.read();
    expect(h.calls).toHaveLength(n);
  });
  it.each([
    [55, false, true],
    [54, false, false],
    [54, true, true],
    [53, false, true],
  ] as const)('uses positive close evidence, count %i isClose %s final %s', async (count, flag, final) => {
    const h = setup();
    h.live.data = rows(open, count);
    if (count === 53) h.live.data.push(bar(close));
    h.opts.now = close + 1300;
    h.quote.total.time = close * 1e6;
    h.quote.isClose = flag;
    h.quote.total.tradeValue = h.live.data.length * amount;
    const packet = await (await h.read()).json();
    expect(packet.completedThrough).toBe(final ? close : close - 300);
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(raw) });
    await calendar.ensure(h.opts.now * 1000);
    const evidence = fugleVolumeEvidence(packet, '^TWII', h.opts.now)!.evidence;
    expect(forecastVolume({ symbol: '^TWII', day, now: h.opts.now, evidence, calendar })).toMatchObject({
      status: final ? 'post_close' : 'unavailable',
      timeKey: final ? '13:30' : '13:25',
      estimatedFullDayVolume: final ? h.live.data.length * amount : null,
      metric: 'turnover',
      unit: 'TWD',
    });
    expect(packet.bars.at(-1)).toEqual({
      time: packet.completedThrough - 300,
      turnover: amount * (count === 55 ? 2 : 1),
    });
  });
  it('compares completed prices without ticks or Yahoo quantities', async () => {
    const h = setup();
    const q = { open: [200, 200], high: [201, 201], low: [199, 199], close: [200.015, 200], volume: [0, 0] };
    const yahoo = {
      chart: {
        result: [
          {
            meta: {
              symbol: '^TWII',
              currency: 'TWD',
              exchangeTimezoneName: 'Asia/Taipei',
              instrumentType: 'INDEX',
              dataGranularity: '5m',
            },
            timestamp: [open, open + 300],
            indicators: { quote: [q] },
          },
        ],
      },
    };
    expect(normalizeYahooResponse(yahoo, h.opts.now, '5m', '^TWII').bars[0].volumeUnknown).toBe(true);
    expect((await (await h.chart('5m', yahoo)).json()).chart.result[0].meta.atlasRealtimeVerified).toBe(true);
    q.close[0] = 200.1;
    expect(await (await h.chart('5m', yahoo)).json()).toEqual({ status: 'unavailable', reason: 'cross-check' });
  });
});

function pricesFixture() {
  const h = setup();
  const closes = h.live.data.map((_, i) => 39000 + i * 3);
  h.live.data.forEach((b, i) =>
    Object.assign(b, { open: closes[i], high: closes[i] + 2, low: closes[i] - 2, close: closes[i] }),
  );
  h.quote.closePrice = closes.at(-1)!;
  const q = {
    open: closes.map((p) => p + 60),
    high: closes.map((p) => p + 100),
    low: closes.map((p) => p - 60),
    close: [...closes],
  };
  const data = {
    meta: {
      symbol: '^TWII',
      instrumentType: 'INDEX',
      currency: 'TWD',
      exchangeTimezoneName: 'Asia/Taipei',
      dataGranularity: '5m',
    },
    timestamp: closes.map((_, i) => open + i * 300),
    indicators: { quote: [q] },
  };
  const read = async () => (await h.chart('5m', { chart: { result: [data] } })).json();
  return { q, closes, data, read };
}

describe('completed index close overlap', () => {
  it('tolerates opening noise and isolated 39 point boundary prints without trusting OHLC extremes', async () => {
    const { q, read } = pricesFixture();
    q.close = q.close.map((p, i) => p + (i === 0 ? 75 : i === 7 ? 39 : 1));
    expect((await read()).chart.result[0].meta.atlasRealtimeCheck).toEqual({ verified: true, overlapBars: 12 });
  });
  it.each([-1, 1])('rejects a %i-slot displacement even inside the level tolerance', async (offset) => {
    const { closes, q, read } = pricesFixture();
    q.close = closes.map((p) => p + offset * 3);
    expect(await read()).toEqual({ status: 'unavailable', reason: 'cross-check' });
  });
  it('rejects the wrong scale', async () => {
    const { q, read } = pricesFixture();
    q.close = q.close.map((p) => p * 100);
    expect(await read()).toEqual({ status: 'unavailable', reason: 'cross-check' });
  });
  it('rejects many disagreements despite a good median', async () => {
    const { q, read } = pricesFixture();
    q.close = q.close.map((p, i) => (i < 5 ? p + 39 : p));
    expect(await read()).toEqual({ status: 'unavailable', reason: 'cross-check' });
  });
  it('rejects a different index with plausible prices', async () => {
    const { data, read } = pricesFixture();
    data.meta.symbol = '^TWOII';
    expect(await read()).toEqual({ status: 'unavailable', reason: 'identity' });
  });
  it('does not infer a shift from a missing opening print on an aligned clock', async () => {
    const { q, read } = pricesFixture();
    for (const values of Object.values(q)) Object.assign(values, { 0: null });
    expect((await read()).chart.result[0].meta.atlasRealtimeCheck).toEqual({ verified: true, overlapBars: 11 });
  });
  it('rejects timestamps shifted by one interval', async () => {
    const { data, read } = pricesFixture();
    data.timestamp = data.timestamp.slice(1);
    for (const a of Object.values(data.indicators.quote[0])) a.pop();
    expect(await read()).toEqual({ status: 'unavailable', reason: 'grid' });
  });
});

describe('historical TPEx intraday charts', () => {
  it('restores the profile after a failed historical read while live charts stay available', async () => {
    const h = setup('^TWOII');
    h.opts.historyCode = 429;
    expect((await (await h.read()).json()).reason).toBe('rate-limit');
    expect((await h.chart('15m')).status).toBe(200);
    h.opts.now += 600;
    h.live.data = rows(open, 15);
    h.quote.total.time = h.opts.now * 1e6;
    h.quote.total.tradeValue = 15 * amount;
    h.opts.historyCode = 200;
    const [first, second, chart] = await Promise.all([h.read(), h.read(), h.chart('15m')]);
    expect((await first.json()).completedThrough).toBe(open + 4200);
    expect((await second.json()).unit).toBe('TWD');
    expect(chart.status).toBe(200);
    expect(h.calls.filter((p) => p.includes('/historical/'))).toHaveLength(2);
  });

  it.each(['preopen', 'weekend', 'holiday', 'empty session', 'no ticker'])(
    'returns the previous dated chart only for %s',
    async (cause) => {
      const h = setup('^TWOII');
      if (cause === 'preopen') h.opts.now = open - 1;
      if (cause === 'weekend') {
        h.opts.now = open + 4 * 86400;
        h.history.data = h.history.data.filter((b) => Date.parse(b.date) / 1000 >= open - 41 * 86400);
      }
      if (cause === 'holiday') h.ticker.date = dates.at(-1)!;
      if (cause === 'empty session') h.live.data = [];
      if (cause === 'no ticker') h.opts.tickerCode = 404;
      for (const [tf, count] of [
        ['5m', 54],
        ['15m', 18],
        ['30m', 9],
        ['1H', 5],
      ] as const) {
        const r = await h.chart(tf === '1H' ? '60m' : tf);
        expect(r.headers.get('Cache-Control')).toBe('private, no-store');
        const payload = await r.json(),
          chart = payload.chart.result[0];
        expect(chart.meta).toMatchObject({ atlasRealtime: 'fugle-history', atlasLastTradingDate: dates.at(-1) });
        expect(chart.indicators.quote[0].volume.every((v: unknown) => v === null)).toBe(true);
        const data = annotateRealtime(
          normalizeYahooResponse(payload, h.opts.now, tf, '^TWOII'),
          payload,
          '^TWOII',
          tf,
        );
        expect(data.dataState).toBe('delayed');
        expect(data.source).toContain('最後交易日 ' + dates.at(-1));
        expect(data.source).not.toMatch(/即時|Yahoo/);
        expect(data.asOf).toBe(sessions[dates.at(-1)!].close);
        expect(data.bars.filter((b) => b.time >= sessions[dates.at(-1)!].open)).toHaveLength(count);
        expect(data.bars.at(-1)!.time).toBeLessThan(open);
      }
      expect(await (await h.read()).json()).toEqual({ status: 'unavailable', reason: 'outside-session' });
      expect(h.calls.filter((p) => p.includes('/historical/'))).toHaveLength(1);
      if (cause === 'weekend' || cause === 'preopen') expect(h.calls).toHaveLength(1);
    },
  );
  it('refuses unverified history, an unauthorized warm read and a live unit mismatch', async () => {
    const h = setup('^TWOII');
    h.opts.now = open - 1;
    h.history.type = 'EQUITY';
    expect((await (await h.chart('5m')).json()).reason).toBe('identity');
    const fresh = setup('^TWOII');
    fresh.opts.now = open - 1;
    expect((await fresh.chart('5m')).status).toBe(200);
    expect((await fresh.chart('5m', undefined, false)).status).toBe(403);
    fresh.opts.now = open + 3605;
    fresh.quote.total.tradeValue *= 1000;
    expect((await (await fresh.chart('5m')).json()).reason).toBe('unit-mismatch');
    const tw = setup();
    tw.opts.now = open - 1;
    expect((await (await tw.chart('5m')).json()).reason).toBe('outside-session');
    expect(tw.calls).toHaveLength(0);
  });
  it.each(['timeout', 'rate-limit'])('retries %s only after ten minutes and coalesces the retry', async (reason) => {
    const h = setup('^TWOII');
    h.opts.now = open - 1800;
    h.opts.timeout = reason === 'timeout';
    h.opts.code = reason === 'rate-limit' ? 429 : 200;
    expect((await (await h.chart('5m')).json()).reason).toBe(reason);
    h.opts.timeout = false;
    h.opts.code = 200;
    h.opts.now += 599;
    expect((await (await h.chart('5m')).json()).reason).toBe(reason);
    expect(h.calls).toHaveLength(1);
    h.opts.now++;
    const replies = await Promise.all(['5m', '15m', '30m', '60m'].map((tf) => h.chart(tf)));
    expect(replies.map((r) => r.status)).toEqual([200, 200, 200, 200]);
    h.opts.now += 610;
    expect((await h.chart('5m')).status).toBe(200);
    expect(h.calls).toHaveLength(2);
  });
});
