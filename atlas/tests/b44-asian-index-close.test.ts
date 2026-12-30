import { beforeAll, describe, expect, it, vi } from 'vitest';
import { LiveQuoteFeed, normalizeLive } from '../src/market-data/LiveQuotes';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import { MarketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';
import { worldClosedIndexQuote } from '../src/pages/worldPerformance';
import { indexCardPrice } from '../src/pages/indexCardPrice';
import { parseTpexIndexDaily } from '../../supabase/functions/market-chart/tpex-index-daily';

const day = '2026-12-30', prev = '2026-12-29';
const midnight = Date.parse(day + 'T00:00:00Z') / 1000, D = 86400;
// Published market-calendar sessions (UTC), and the 12/30 Yahoo cash-index prints.
// Raw packet layout mirrors market-chart?quotes; volumes below are fixtures, not measurements.
const specs = [
  { symbol: '^N225', market: 'JP', zone: 'Asia/Tokyo', currency: 'JPY', open: 0, close: 23400, print: 903, prior: 60755.81, ohlc: [60564.52, 61155.06, 60507.19, 61060.46] },
  { symbol: '^KS11', market: 'KR', zone: 'Asia/Seoul', currency: 'KRW', open: 0, close: 23400, print: 40, prior: 5238.44, ohlc: [5160.62, 5188.46, 5137.86, 5177.8] },
  { symbol: '^HSI', market: 'HK', zone: 'Asia/Hong_Kong', currency: 'HKD', open: 5400, close: 28800, print: 550, prior: 22496.09, ohlc: [22425.24, 22797.34, 22421.68, 22723.81] },
  { symbol: '^AXJO', market: 'AU', zone: 'Australia/Sydney', currency: 'AUD', open: -3600, close: 18000, print: 4694, prior: 9078, ohlc: [9078, 9085.8, 9038.7, 9075.8] },
] as const;
type Spec = typeof specs[number];
function part(zone: string, open: number, close: number) {
  return { timezone: zone, sessions: Object.fromEntries([[prev, -D], [day, 0]].map(([date, offset]) =>
    [date, { open: midnight + Number(offset) + open, close: midnight + Number(offset) + close, earlyClose: false }])) };
}
const markets = Object.fromEntries([
  ['TW', part('Asia/Taipei', 3600, 19800)], ['US', part('America/New_York', 52200, 75600)],
  ...specs.map(m => [m.market, part(m.zone, m.open, m.close)]),
]);
function storeWith(parts: typeof markets) {
  return new MarketCalendarStore({ url: 'https://local.test/calendar', fetcher: async () =>
    Response.json({ version: 1, generatedAt: day, validFrom: '2026-12-24', validTo: day, markets: parts }) });
}
const calendar = storeWith(markets);
beforeAll(() => calendar.ensure(midnight * 1000));

function packet(m: Spec, print: number, meta: Record<string, unknown> = {}) {
  const open = midnight + m.open, end = midnight + m.close;
  const [o, h, l, c] = m.ohlc;
  return { chart: { result: [{ meta: { symbol: m.symbol, exchangeTimezoneName: m.zone, currency: m.currency,
    instrumentType: 'INDEX', dataGranularity: '1d', regularMarketTime: print, regularMarketPrice: c,
    currentTradingPeriod: { regular: { start: open, end } }, ...meta }, timestamp: [open - D, open],
    indicators: { quote: [{ open: [m.prior, o], high: [m.prior, h], low: [m.prior, l], close: [m.prior, c] as (number | null)[], volume: [100, 200] }] } }], error: null } };
}
function final(m: Spec, raw: ReturnType<typeof packet>, seen: number) {
  const live = normalizeLive(raw, m.symbol, seen);
  return worldClosedIndexQuote(m.symbol, prev, live ?? undefined, seen, calendar);
}
const otc = { atlasTpexIndexDaily: parseTpexIndexDaily({ aaData: [
  ['115/12/29', '289.79', '301.39', '289.79', '300.75'],
  ['115/12/30', '300.80', '300.90', '296.80', '299.96'],
] }) };

describe('Asian dated cash-index closes, not request receipt times', () => {
  for (const m of specs) {
    const end = midnight + m.close;
    // Start at an already published final print, not one still in a closing
    // auction. On 12/30 the actual JP and AU publications were later (tested below).
    const auctionClose = end + (m.market === 'AU' ? 660 : m.market === 'HK' ? 550 : 0);
    it.each([10, 60, 240])(`${m.market} accepts a corroborated final fetched %i minutes after close, never an old intraday print`, minutes => {
      const seen = auctionClose + minutes * 60;
      const source = m.market === 'AU' ? {} : { currentTradingPeriod: undefined };
      const result = final(m, packet(m, auctionClose, source), seen);
      expect(result).toMatchObject({ day, last: m.ohlc[3] });
      // Compare to the actual immediately preceding venue day, not a daily row added on retrieval.
      expect(result?.r1d).toBeCloseTo((m.ohlc[3] / m.prior - 1) * 100);
      expect(final(m, packet(m, end - 60, source), seen)).toBeNull();
    });
    it(`${m.market}: replay 12/30 quote time against the matching session, never use a print before it exists`, () => {
      const print = end + m.print;
      const source = packet(m, print);
      const seen = Math.max(midnight + 9 * 3600 + 23 * 60, print); // 17:23 Taipei
      expect(final(m, source, seen)).toMatchObject({ day, last: m.ohlc[3] });
      expect(final(m, source, print - 10)).toBeNull();
    });
  }
  it.each([10, 60, 240])('the official OTC daily row advances both table and card %i minutes after close', minutes => {
    const seen = midnight + 19800 + minutes * 60;
    const live = normalizeLive(otc, '^TWOII', seen)!;
    expect(worldClosedIndexQuote('^TWOII', prev, live, seen, calendar)).toMatchObject({ day, last: 299.96, sourceDayOnly: true });
    const report = { symbol: '^TWOII', asOf: prev, close: 300.75, changePct: 4.11 };
    expect(indexCardPrice(report, null, live, seen)).toMatchObject({ day, close: 299.96, observation: '收盤 12/30（來源：櫃買中心官方日 K）' });
    expect(normalizeLive(otc, '^TWOII', midnight + 19799)).toBeNull();
    expect(normalizeLive({ atlasTpexIndexDaily: [otc.atlasTpexIndexDaily[0]] }, '^TWOII', seen)).toBeNull();
    const intraday = { ...live, officialTpexCloseDay: undefined, quote: { ...live.quote!, asOf: midnight + 19799, dataState: 'live' as const } };
    expect(worldClosedIndexQuote('^TWOII', prev, intraday, seen, calendar)).toBeNull();
  });

  it('rejects futures, repaired, duplicate, unstamped and conflicting rows even if received hours later', () => {
    const m = specs[0], print = midnight + m.close + m.print, seen = print + 3600;
    for (const weak of [{ currency: 'USD' }, { instrumentType: 'FUTURE' }, { dataGranularity: '5m' },
      { exchangeTimezoneName: 'America/New_York' }, { regularMarketPrice: 61000 }, { postMarketTime: print },
      { regularMarketTime: undefined }, { atlasIntradayFill: [day] }, { atlasIntradayFill: ['bad'] }]) {
      expect(final(m, packet(m, print, weak), seen)).toBeNull();
    }
    const repaired = packet(m, print);
    repaired.chart.result[0]!.indicators.quote[0]!.close[1] = null;
    expect(final(m, repaired, seen)).toBeNull();
    const repeated = packet(m, print);
    repeated.chart.result[0]!.timestamp.push(midnight);
    expect(final(m, repeated, seen)).toBeNull();
    const live = normalizeLive(packet(m, print), m.symbol, seen)!;
    live.quote!.indexObservation!.asOf = print - 1;
    expect(worldClosedIndexQuote(m.symbol, prev, live, seen, calendar)).toBeNull();
  });
  it('rejects an Australian price if that very stamp is marked as an extended rather than regular print', () => {
    const m = specs[3], print = midnight + m.close + m.print;
    expect(final(m, packet(m, print, { postMarketTime: print, postMarketPrice: m.ohlc[3] }), print + 600)).toBeNull();
  });
  it('does not label a Hong Kong auction indication as final, even when read four hours later', () => {
    const m = specs[2], end = midnight + m.close;
    expect(final(m, packet(m, end + 60), end + 4 * 3600)).toBeNull();
    expect(final(m, packet(m, end + m.print), end + 570)).toBeNull();
  });
  it('uses a published venue calendar for a rolled provider window, not a guessed weekday', async () => {
    const m = specs[1], end = midnight + m.close, seen = end + 3600;
    const source = packet(m, end + 40, { currentTradingPeriod: { regular: { start: midnight + D, end: end + D } } });
    const live = normalizeLive(source, m.symbol, seen)!;
    expect(live.quote!.indexObservation?.regular).toBeUndefined();
    expect(final(m, source, seen)).toMatchObject({ day });
    const invalid = storeWith({ ...markets, KR: part('America/New_York', 0, 23400) });
    await invalid.ensure(seen * 1000);
    expect(invalid.sessionForDate('JP', day)?.close).toBe(end);
    expect(invalid.sessionForDate('KR', day)).toBeUndefined();
    expect(worldClosedIndexQuote(m.symbol, prev, live, seen, invalid)).toBeNull();
    expect(calendar.sessionForDate('HK', '2026-12-25')).toBeNull();
    const holiday = { sessionForDate: () => null, recentSessions: () => [] };
    expect(worldClosedIndexQuote(m.symbol, prev, live, seen, holiday)).toBeNull();
  });

  it('an open page retries a missing OTC close only at bounded milestones; stops on the official day', async () => {
    const end = midnight + 19800;
    let now = (end + 1200) * 1000;
    const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json({ results: {} }))
      .mockResolvedValueOnce(Response.json({ results: { '^TWOII': otc } }));
    const feed = new LiveQuoteFeed('https://local.test/chart', { now: () => now, calendar, fetcher,
      visible: () => true, access: new MarketProxyAccess(staticTokenSource('test-token')) });
    const stop = feed.subscribe('^TWOII', () => {});
    try {
      await feed.poll(false);
      now = (end + 3600) * 1000;
      await feed.poll(true);
      expect(fetcher).toHaveBeenCalledTimes(1);
      now = (end + 90 * 60) * 1000;
      await feed.poll(true);
      expect(feed.latest('^TWOII')?.officialTpexCloseDay).toBe(day);
      expect(fetcher).toHaveBeenCalledTimes(2);
      now = (end + 240 * 60) * 1000;
      await feed.poll(true);
      expect(fetcher).toHaveBeenCalledTimes(2);
    } finally { stop(); }
  });
});
