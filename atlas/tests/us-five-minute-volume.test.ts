import 'fake-indexeddb/auto';
import { CachedMarketDataProvider } from '../src/market-data/CachedMarketDataProvider';
import { carryYahooVolumeBound } from '../src/market-data/YahooVolumeCarry';
import { describe, expect, it } from 'vitest';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { sameTimeVolume } from '../src/market-data/SameTimeVolume';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import calendarFixture from './fixtures/market-calendar.json';

const start = Date.parse('2026-12-08T14:30:00Z') / 1000;
const now = start + 4 * 3600 + 60;
const meta = { symbol: 'NVDA', instrumentType: 'EQUITY', currency: 'USD', dataGranularity: '5m',
  exchangeTimezoneName: 'America/New_York', regularMarketTime: now, regularMarketVolume: 144_253_361,
  currentTradingPeriod: { regular: { start, end: start + 390 * 60 } } };
type Row = [number, number];
function check(rows: Row[], overrides: Record<string, unknown> = {}, retrieved = now, calendar?: Parameters<typeof normalizeYahooResponse>[4]) {
  const p = rows.map(() => 100);
  return normalizeYahooResponse({ chart: { result: [{ meta: { ...meta, ...overrides },
    timestamp: rows.map(([time]) => time), indicators: { quote: [{ open: p, close: p, high: p, low: p,
      volume: rows.map(([, volume]) => volume) }] } }] } }, retrieved, '5m', 'NVDA', calendar);
}

describe('US equity native five-minute session volume', () => {
  it('preserves the observed NVDA 10:35 bar and rejects its misleading relative volume', () => {
    const result = check([[start - 86400, 1_000_000], [start, 8_000_000], [start + 13 * 300, 205_352_208]]);
    expect(result.bars.at(-1)).toStrictEqual({ time: start + 13 * 300, open: 100, high: 100, low: 100, close: 100, volume: 205_352_208 });
    expect(result.volumeConflictDates).toEqual(['2026-12-08']);
    expect(sameTimeVolume(result, 'NVDA', now)).toMatchObject({ status: 'unavailable', volumeUnverified: true });
  });
  it('checks the sum of distinct completed buckets; no single bar must exceed the bound', () => {
    expect(check([[start, 60], [start + 300, 41]], { regularMarketVolume: 100 }).volumeConflictDates).toEqual(['2026-12-08']);
  });
  it('allows equality and excludes extended hours, previous days, off-grid, forming and later bars', () => {
    const rows: Row[] = [[start - 86400, 999], [start - 300, 999], [start, 60], [start + 300, 40],
      [start + 302, 999], [start + 600, 999], [start + 900, 999], [start + 390 * 60, 999]];
    expect(check(rows, { regularMarketVolume: 100, regularMarketTime: start + 604 }).volumeConflictDates).toBeUndefined();
  });
  it('does not double-count a repeated time', () => {
    expect(check([[start, 90], [start, 90]], {regularMarketVolume:100}).volumeConflictDates).toBeUndefined();
  });
  it.each([
    { regularMarketVolume: undefined }, { regularMarketVolume: 0 }, { regularMarketTime: now + 1 },
    { regularMarketTime: start - 86400 }, { regularMarketTime: start + 390 * 60 + 1 }, { dataGranularity: '1m' },
    { currentTradingPeriod: undefined }, { currentTradingPeriod: { regular: { start: start - 3600, end: start + 390 * 60 } } },
    { instrumentType: 'INDEX' }, { exchangeTimezoneName: 'Europe/London' },
  ])('does not assert a mismatch without comparable evidence: %j', (overrides) => {
    expect(check([[start, 205_352_208]], overrides).volumeConflictDates).toBeUndefined();
  });
  it('honors the actual end of a half-day and the New York summer opening hour', () => {
    const open = Date.parse('2026-07-02T13:30:00Z') / 1000, close = open + 210 * 60;
    const short = { regularMarketTime: close, regularMarketVolume: 100,
      currentTradingPeriod: { regular: { start: open, end: close } } };
    expect(check([[open, 101]], short, close).volumeConflictDates).toEqual(['2026-07-02']);
    expect(check([[close, 999]], short, close).volumeConflictDates).toBeUndefined();
  });
});

const next = start + 86400;
const sessions = (spike = 205_352_208): Row[] => Array.from({length:15}, (_, i): Row =>
  [start + i * 300, i === 13 ? spike : 3_000_000]);
const previousSession = check(sessions());
const rollover = (spike?: number) => check([...sessions(spike), ...sessions(3_000_000).map(([t, v]): Row => [t + 86400, v])],
  {regularMarketTime:next + 4600, regularMarketVolume:50_000_000, currentTradingPeriod:{regular:{start:next, end:next + 23400}}}, next + 4600);

it.each(['manual', 'automatic'])('carries the session-specific contradiction across %s chart refresh and releases a corrected bar', async (mode) => {
  let payload = previousSession;
  const cache = new CachedMarketDataProvider({ id:'yahoo', supportedTimeframes:['5m'], getBars:async () => payload,
    getQuote:async () => { throw Error('no quote expected'); } }, {ttlMs:0, dbName:'volume-rollover-' + mode});
  await cache.getBars('NVDA', '5m');
  payload = rollover();
  const fetchBars = () => mode === 'manual' ? cache.refreshBars('NVDA','5m') : cache.getBars('NVDA','5m');
  const held = await fetchBars();
  expect(held.bars).toEqual(payload.bars);
  expect(sameTimeVolume(held, 'NVDA', next + 4600)).toMatchObject({status:'unavailable',volumeUnverified:true});
  expect(held.volumeConflictDates).toEqual(['2026-12-08']);
  payload = rollover(3_000_000);
  expect(sameTimeVolume(await fetchBars(), 'NVDA', next+4600)).toMatchObject({status:'ok',ratio:1});
});

it('does not invent a daily total on a cold device or borrow one across symbols, sources, or rebased prices', () => {
  const fresh = rollover();
  expect(carryYahooVolumeBound('NVDA', fresh)).toBe(fresh);
  expect(carryYahooVolumeBound('AAPL', fresh, previousSession)).toBe(fresh);
  const another = {...fresh,source:'different feed'};
  expect(carryYahooVolumeBound('NVDA', another, previousSession)).toBe(another);
  const rebased = {...fresh, bars:fresh.bars.map(b => ({...b, open:50, high:50, low:50, close:50}))};
  expect(carryYahooVolumeBound('NVDA', rebased, previousSession)).toBe(rebased);
});

it('keeps a witnessed volume contradiction through a one-cent price-only correction, but not a wholesale rebase', () => {
  const nextDay = rollover();
  const spikeTime = start + 13 * 300;
  const revised = {...nextDay, bars:nextDay.bars.map(b => b.time === spikeTime ? {...b, high:b.high + 0.01} : b)};
  const retained = carryYahooVolumeBound('NVDA', revised, previousSession);
  expect(retained.bars).toEqual(revised.bars);
  expect(sameTimeVolume(retained, 'NVDA', next+4600)).toMatchObject({status:'unavailable',volumeUnverified:true});
  const newBasis = {...nextDay, bars:nextDay.bars.map(b => ({...b, open:b.open + 0.01,
    high:b.high + 0.01, low:b.low + 0.01, close:b.close + 0.01}))};
  expect(carryYahooVolumeBound('NVDA', newBasis, previousSession)).toBe(newBasis);
  const largeRevision = {...nextDay, bars:nextDay.bars.map(b => b.time === spikeTime ? {...b, high:b.high + 0.02} : b)};
  expect(carryYahooVolumeBound('NVDA', largeRevision, previousSession)).toBe(largeRevision);
});


it('recovers a warm same-date contradiction only with complete exact-cutoff agreement', async () => {
  const oldRead = check([[start, 75], [start + 300, 30]], { regularMarketTime: start + 600, regularMarketVolume: 100 });
  expect(oldRead.volumeConflictDates).toEqual(['2026-12-08']);
  const now = start + 910;
  const buckets: Row[] = [[start - 86400, 50], [start - 86100, 25], [start - 85800, 25],
    [start, 75], [start + 300, 30], [start + 600, 45]];
  const good = check(buckets, { regularMarketTime: start + 900, regularMarketVolume: 150 }, now);
  expect(good.yahooVolumeReconciled).toEqual({ symbol: 'NVDA', date: '2026-12-08', start, asOf: start + 900, shares: 150 });
  let reading = oldRead;
  const cache = new CachedMarketDataProvider({ id: 'yahoo', supportedTimeframes: ['5m'],
    getBars: async () => reading, getQuote: async () => { throw Error('no quote expected'); } },
  { ttlMs: 0, dbName: 'volume-exact-cutoff-recovery' });
  await cache.getBars('NVDA', '5m');

  const cases: [string, Row[], number, number, number][] = [
    ['source clock in a still forming candle', buckets, start + 905, 150, now],
    ['more shares is not evidence of exact cutoff', buckets, start + 900, 151, now],
    ['a gap even if the supplied values sum to metadata', buckets.slice(0, -1), start + 900, 105, now],
    ['duplicate raw timestamp', [...buckets, buckets.at(-1)!], start + 900, 150, now],
    ['a completed candle later than the matched cutoff', [...buckets, [start + 900, 70]], start + 900, 150, start + 1200],
  ];
  for (const [label, rows, stamp, cap, asOf] of cases) {
    reading = check(rows, { regularMarketTime: stamp, regularMarketVolume: cap }, asOf);
    expect(reading.yahooVolumeReconciled, label).toBeUndefined();
    const held = await cache.refreshBars('NVDA', '5m');
    expect(held.volumeConflictDates, label).toEqual(['2026-12-08']);
  }

  reading = good;
  const updated = await cache.refreshBars('NVDA', '5m');
  expect(updated.volumeConflictDates).toBeUndefined();
  expect(updated.bars).toStrictEqual(good.bars);
  expect(sameTimeVolume(updated, 'NVDA', now)).toMatchObject({
    status: 'ok', ratio: 1.5, currentVolume: 150, previousVolume: 100, cutoff: '09:45',
  });
});


it('reconciles only regular shares at a verified half-day close and keeps after-hours bars raw', async () => {
  const open = Date.parse('2026-11-27T14:30:00Z') / 1000;
  const close = open + 42 * 300;
  const priorOpen = Date.parse('2026-11-25T14:30:00Z') / 1000;
  const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
  await calendar.ensure(close * 1000);
  expect(calendar.sessionForDate('US', '2026-11-27')).toEqual({ open, close, earlyClose: true });
  expect(calendar.sessionForDate('US', '2026-11-25')?.earlyClose).toBe(false);
  const buckets = (t: number, n: number) => Array.from({ length: n }, (_, i): Row => [t + i * 300, 100]);
  const rawBars = [...buckets(priorOpen, 43), ...buckets(open, 42), [close, 8000] satisfies Row];
  // Deliberately inaccurate Yahoo close; the exchange calendar is authoritative.
  const read = (stamp: number, cap: number, official?: MarketCalendarStore) => check(rawBars, {
    regularMarketTime: stamp, regularMarketVolume: cap,
    currentTradingPeriod: { regular: { start: open, end: open + 390 * 60 } },
  }, close + 300, official);

  const prior = read(close, 4_000, calendar);
  expect(prior.volumeConflictDates).toEqual(['2026-11-27']);
  const late = read(close + 300, 12_200, calendar);
  expect(late.yahooVolumeReconciled).toBeUndefined();
  expect(carryYahooVolumeBound('NVDA', late, prior, calendar).volumeConflictDates).toEqual(['2026-11-27']);
  // Simulate a normalizer that ran before the official calendar was available.
  const lateFallback = read(close + 300, 12_200, new MarketCalendarStore());
  expect(lateFallback.yahooVolumeReconciled?.asOf).toBe(close + 300);
  expect(carryYahooVolumeBound('NVDA', lateFallback, prior, calendar).volumeConflictDates).toEqual(['2026-11-27']);

  const good = read(close, 4_200, calendar);
  expect(good.yahooVolumeReconciled).toMatchObject({ asOf: close, shares: 4_200 });
  const unlocked = carryYahooVolumeBound('NVDA', good, prior, calendar);
  expect(unlocked.volumeConflictDates).toBeUndefined();
  expect(unlocked.bars).toEqual(good.bars);
  expect(unlocked.bars.at(-1)).toMatchObject({ time: close, volume: 8_000 });
  for (const schedule of [calendar, new MarketCalendarStore()]) {
    expect(sameTimeVolume(unlocked, 'NVDA', close + 300, schedule))
      .toMatchObject({ status: 'ok', ratio: 1, cutoff: '13:00', currentVolume: 4_200, previousVolume: 4_200 });
  }
});

it('never uses a straddling 5m bucket to certify an irregular close', () => {
  const close = start + 42 * 300 + 120;
  const rows: Row[] = Array.from({ length: 43 }, (_, i) => [start + i * 300, i === 42 ? 8_000 : 100]);
  const caps = { regularMarketVolume: 12_200, regularMarketTime: close,
    currentTradingPeriod: { regular: { start, end: close } } };
  const result = check(rows, caps, start + 43 * 300);
  expect(result.yahooVolumeReconciled).toBeUndefined();
  expect(result.bars.at(-1)).toMatchObject({ time: start + 42 * 300, volume: 8_000 });
  expect(result.yahooVolumeSession).toEqual({ date: '2026-12-08', start, end: close });
});
