import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { ExtendedQuoteLine, extendedLineText } from '../src/ui/ExtendedQuotes';
import { extendedSuperseded, loadExtendedSnapshot, requestExtendedRefresh, onExtendedRefresh, selectExtendedQuote, type ExtendedSnapshot } from '../src/market-data/extendedQuotes';
import type { Quote } from '../src/market-data/MarketDataProvider';
import { marketCalendar, MarketCalendarStore } from '../src/market-data/MarketCalendar';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import fixture from './fixtures/market-calendar.json';
const now = Date.parse('2026-11-04T22:30:00Z') / 1000;
const unix = (time: string) => Date.parse(time) / 1000;
const calendar = new MarketCalendarStore({ url: 'fixture', fetcher: async () => Response.json(fixture) });
beforeAll(async () => { await calendar.ensure(now * 1000); });
const regularQuote = (symbol: string, price: number, asOf: number): Quote => ({
  symbol, price, asOf, change: 1, changePercent: 1, regularSessionPrint: { price, asOf },
});
const quote = regularQuote('AAPL', 100, now - 5400);
const snapshot: ExtendedSnapshot = { version: 1, symbol: 'AAPL', checkedAt: '2026-11-04T22:30:00Z', source: 'Nasdaq', pre: { status: 'ok', price: 99, asOf: '2026-11-04T14:00:00Z' }, post: { status: 'ok', price: 102, asOf: '2026-11-04T21:45:00Z' } };
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });
it('selects the latest valid session, prefers a newer batch quote, and does not change the regular quote', () => {
  expect(selectExtendedQuote('AAPL', quote, snapshot, now, { calendar })).toMatchObject({ mode: 'post', price: 102, changePercent: expect.closeTo(2, 10), source: 'Nasdaq' });
  const live = { ...quote, extended: { post: { price: 105, asOf: now - 1800 } } };
  expect(selectExtendedQuote('AAPL', live, snapshot, now, { calendar })).toMatchObject({ price: 105, changePercent: expect.closeTo(5, 10), source: 'Yahoo 延遲行情' });
  expect(live.price).toBe(100);
  expect(selectExtendedQuote('AAPL', { ...live, extended: { post: { price: 999, asOf: now + 3600 } } }, snapshot, now, { calendar })?.price).toBe(102);
});
it('rejects mismatched symbols, invalid prices/dates, and omits an invalid comparison with a later regular trade', () => {
  expect(selectExtendedQuote('NVDA', quote, snapshot, now, { calendar })).toBeUndefined();
  expect(selectExtendedQuote('AAPL', { ...quote, extended: { post: { price: NaN, asOf: now } } }, undefined, now, { calendar })).toBeUndefined();
  expect(selectExtendedQuote('AAPL', regularQuote('AAPL', 100, now), snapshot, now, { calendar })?.changePercent).toBeUndefined();
  expect(selectExtendedQuote('AAPL', null, { ...snapshot, post: { status: 'unavailable', price: 999, asOf: snapshot.post.asOf } }, now)?.mode).toBe('pre');
});
it('renders no placeholder when there is no trade, and exposes a price directly when one exists', () => {
  vi.useFakeTimers(); vi.setSystemTime(now * 1000);
  expect(renderToStaticMarkup(<ExtendedQuoteLine symbol="AAPL" quote={quote} />)).toBe('');
  vi.spyOn(marketCalendar, 'session').mockImplementation(calendar.session.bind(calendar));
  const html = renderToStaticMarkup(<ExtendedQuoteLine symbol="AAPL" quote={{ ...quote, extended: { post: { price: 105, asOf: now - 1800 } } }} />);
  expect(html).toContain('盤後 105.00 +5.00%');
  expect(html).not.toContain('盤前／後');
});
it('labels historic dates in New York instead of presenting them as today', () => {
  expect(extendedLineText({ mode: 'post', price: 102, asOf: now - 2700 }, false, now * 1000)).toBe('盤後 102.00（16:45 紐約）');
  expect(extendedLineText({ mode: 'post', price: 102, asOf: now - 2700 }, true, (now + 86400) * 1000)).toContain('11/04 16:45紐約');
});
it('dates a newer post trade across the Christmas holiday and weekend in New York, not UTC', () => {
  const trade = { mode: 'post' as const, price: 141.81, asOf: unix('2026-12-29T00:59:58Z') };
  const clock = Date.parse('2026-12-29T04:28:00Z');
  expect(extendedLineText(trade, false, clock, '2026-12-24')).toBe('盤後 141.81（12/28 19:59 紐約） · 12/28 收盤尚未載入');
  expect(extendedLineText(trade, false, clock, '2026-12-28')).toBe('盤後 141.81（19:59 紐約）');
  expect(extendedLineText(trade, false, clock)).toBe('盤後 141.81（19:59 紐約）');
  expect(extendedLineText(trade, true, clock, '2026-12-24')).toBe('盤後 141.81 · 19:59紐約');
});
it('dates a premarket trade on a newer New York session without changing the price', () => {
  const trade = { mode: 'pre' as const, price: 142.13, asOf: unix('2026-12-28T09:36:00Z') };
  expect(extendedLineText(trade, false, Date.parse('2026-12-28T10:57:00Z'), '2026-12-24'))
    .toBe('盤前 142.13（12/28 04:36 紐約） · 12/28 收盤尚未載入');
});
it('shares one static request between row/header/details, with explicit retry and no timer', async () => {
  const fetcher = vi.fn(async () => Response.json({ ...snapshot, symbol: 'CACHE' }));
  vi.stubGlobal('fetch', fetcher);
  const [a, b] = await Promise.all([loadExtendedSnapshot('CACHE'), loadExtendedSnapshot('CACHE')]);
  expect(a).toBe(b);
  await loadExtendedSnapshot('CACHE');
  expect(fetcher).toHaveBeenCalledTimes(1);
  await loadExtendedSnapshot('CACHE', true);
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it('uses the verified NVDA NY-session close and never the previous day or a partial same-day print', () => {
  const trade = '2026-12-05T00:59:59Z'; // 12/4 19:59:59 in New York.
  const recorded: ExtendedSnapshot = { ...snapshot, symbol: 'NVDA', checkedAt: trade, pre: { status: 'unavailable' },
    post: { status: 'ok', price: 133.6251, asOf: trade } };
  const safety = new MarketCalendarStore();
  const at = unix(trade) + 1;
  for (const regular of [
    regularQuote('NVDA', 150.57, unix('2026-12-03T21:00:00Z')),
    regularQuote('NVDA', 150.57, unix('2026-12-04T20:59:59Z')),
    regularQuote('NVDA', 138.81, unix('2026-12-04T22:00:00Z')),
    { ...regularQuote('NVDA', 138.81, unix('2026-12-04T21:00:00Z')), regularSessionPrint: undefined },
  ]) {
    expect(selectExtendedQuote('NVDA', regular, recorded, at, { calendar })).toMatchObject({ price: 133.6251, asOf: unix(trade) });
    expect(selectExtendedQuote('NVDA', regular, recorded, at, { calendar })?.changePercent).toBeUndefined();
  }
  const verified = regularQuote('NVDA', 138.81, unix('2026-12-04T21:00:00Z'));
  expect(selectExtendedQuote('NVDA', verified, recorded, at, { calendar })?.changePercent).toBeCloseTo(-3.73525, 4);
  const staleHeader = regularQuote('NVDA', 150.57, unix('2026-12-03T21:00:00Z'));
  expect(selectExtendedQuote('NVDA', staleHeader, recorded, at, { calendar, closeQuotes: [verified] })?.changePercent).toBeCloseTo(-3.73525, 4);
  expect(staleHeader.price).toBe(150.57);
  expect(selectExtendedQuote('NVDA', staleHeader, recorded, at, { calendar, closeQuotes: [{ ...verified, symbol: 'TSLA' }] })
    ?.changePercent).toBeUndefined();
  expect(selectExtendedQuote('NVDA', verified, recorded, at, { calendar: safety })?.changePercent).toBeUndefined();
});

it.each([
  // Monday premarket after spring DST change: Friday's 16:00 EST was 21:00 UTC.
  { pre: '2027-03-15T12:00:00Z', close: '2027-03-12T21:00:00Z', wrong: '2027-03-12T20:00:00Z' },
  // The day after Thanksgiving skips the holiday, not just the weekend.
  { pre: '2026-11-27T13:00:00Z', close: '2026-11-25T21:00:00Z', wrong: '2026-11-26T21:00:00Z' },
  // The Monday after Thanksgiving requires Friday's shortened session close.
  { pre: '2026-11-30T13:00:00Z', close: '2026-11-27T18:00:00Z', wrong: '2026-11-27T21:00:00Z' },
])('premarket $pre uses previous completed regular session $close only', ({ pre, close, wrong }) => {
  const inline = { pre: { price: 138, asOf: unix(pre) } };
  const match = { ...regularQuote('NVDA', 138.81, unix(close)), extended: inline };
  expect(selectExtendedQuote('NVDA', match, undefined, unix(pre), { calendar })?.changePercent).toBeCloseTo((138 / 138.81 - 1) * 100);
  const mismatch = { ...regularQuote('NVDA', 150, unix(wrong)), extended: inline };
  expect(selectExtendedQuote('NVDA', mismatch, undefined, unix(pre), { calendar })?.changePercent).toBeUndefined();
});

it('only attaches regular-print provenance when actual Yahoo metadata agrees with the daily row', () => {
  const stamp = unix('2026-12-04T21:00:00Z');
  const asOf = unix('2026-12-05T01:00:00Z');
  const raw = (lastClose: number | null, time?: number) => ({
    chart: { result: [{ meta: { symbol: 'NVDA', currency: 'USD', exchangeTimezoneName: 'America/New_York',
      regularMarketTime: time, regularMarketPrice: 138.81 },
    timestamp: [unix('2026-12-03T14:30:00Z'), unix('2026-12-04T14:30:00Z')],
    indicators: { quote: [{ open: [150, 145], high: [151, 146], low: [149, 137], close: [150.57, lastClose],
      volume: [100, 200] }] } }] },
  });
  // Yahoo daily floating precision can differ from its public quote's cent display.
  expect(normalizeYahooResponse(raw(138.80999755859375, stamp), asOf, '1D', 'NVDA').quote?.regularSessionPrint)
    .toEqual({ price: 138.81, asOf: stamp });
  expect(normalizeYahooResponse(raw(139, stamp), asOf, '1D', 'NVDA').quote?.regularSessionPrint).toBeUndefined();
  expect(normalizeYahooResponse(raw(null, stamp), asOf, '1D', 'NVDA').quote?.regularSessionPrint).toBeUndefined();
  expect(normalizeYahooResponse(raw(138.81), asOf, '1D', 'NVDA').quote?.regularSessionPrint).toBeUndefined();
  expect(normalizeYahooResponse(raw(138.81, unix('2026-12-03T21:00:00Z')), asOf, '1D', 'NVDA')
    .quote?.regularSessionPrint).toBeUndefined();
});

it('hides an extended trade superseded by a later regular session (ANT 11/25 post on 12/10)', () => {
  const at = Date.parse('2026-12-10T22:00:00Z') / 1000;
  const regular: Quote = { symbol: 'ANT', price: 90, change: 1, changePercent: 1, asOf: Date.parse('2026-12-10T14:30:00Z') / 1000 };
  const stale: ExtendedSnapshot = { version: 1, symbol: 'ANT', checkedAt: '2026-11-26T01:41:00Z', source: 'Nasdaq',
    pre: { status: 'unavailable' }, post: { status: 'stale', price: 84.27, asOf: '2026-11-26T00:59:58Z' } };
  expect(selectExtendedQuote('ANT', regular, stale, at, { calendar })).toBeUndefined();
  expect(extendedSuperseded({ price: 84.27, asOf: Date.parse('2026-11-26T00:59:58Z') / 1000 }, regular, 'ANT')).toBe(true);
  // Without a regular quote there is nothing to compare; the snapshot price stays visible.
  expect(selectExtendedQuote('ANT', null, stale, at, { calendar })?.price).toBe(84.27);
  // Today's post-market trade after today's regular bar remains.
  expect(selectExtendedQuote('ANT', regular, { ...stale, post: { status: 'ok', price: 91, asOf: '2026-12-10T21:30:00Z' } }, at, { calendar })?.price).toBe(91);
});
it('broadcasts a forced snapshot refresh only to views of the same symbol', () => {
  vi.stubGlobal('window', new EventTarget());
  const ant = vi.fn(), aapl = vi.fn();
  const stopAnt = onExtendedRefresh('ANT', ant), stopAapl = onExtendedRefresh('AAPL', aapl);
  requestExtendedRefresh('ANT');
  expect(ant).toHaveBeenCalledTimes(1);
  expect(aapl).not.toHaveBeenCalled();
  stopAnt(); stopAapl();
  requestExtendedRefresh('ANT');
  expect(ant).toHaveBeenCalledTimes(1);
});

it('expires an 08:29 New York premarket headline at the open even with no new regular quote', async () => {
  const { extendedHeadlineUntil } = await import('../src/market-data/extendedHeadline');
  const pre = { mode:'pre' as const,price:100,asOf:unix('2026-12-04T13:29:00Z') };
  for (const store of [calendar,new MarketCalendarStore()]) {
    expect(extendedHeadlineUntil(pre,unix('2026-12-04T14:29:59Z'),store)).toBe(unix('2026-12-04T14:30:00Z'));
    expect(extendedHeadlineUntil(pre,unix('2026-12-04T14:30:00Z'),store)).toBeNull();
    expect(extendedHeadlineUntil(pre,unix('2026-12-04T18:10:00Z'),store)).toBeNull();
    expect(extendedHeadlineUntil(pre,unix('2026-12-07T13:30:00Z'),store)).toBeNull();
  }
});

it('retains genuine post-market trades across a confirmed holiday, not invented premarket prints', async () => {
  const { extendedHeadlineUntil } = await import('../src/market-data/extendedHeadline');
  const post = {mode:'post' as const,price:105,asOf:unix('2026-11-25T21:05:00Z')};
  const holidayPre = {mode:'pre' as const,price:120,asOf:unix('2026-11-26T13:30:00Z')};
  expect(extendedHeadlineUntil(holidayPre,holidayPre.asOf,calendar)).toBeNull();
  expect(extendedHeadlineUntil(post,holidayPre.asOf,calendar)).toBe(unix('2026-11-27T14:30:00Z'));
  expect(extendedHeadlineUntil(post,holidayPre.asOf,new MarketCalendarStore())).toBeNull();
  const early = {...post,asOf:unix('2026-11-27T18:01:00Z')};
  expect(extendedHeadlineUntil(early,early.asOf,calendar)).toBeGreaterThan(early.asOf);
  expect(extendedHeadlineUntil({...early,asOf:unix('2026-11-27T23:01:00Z')},unix('2026-11-27T23:02:00Z'),calendar)).toBeNull();
});

it.each([
  ['IONQ', 28.32, '2026-12-03T00:59:00Z'],
  ['JBL', 230.00, '2026-12-11T00:56:00Z'],
] as const)('uses the last daily candle even without a regular quote: %s', (symbol, price, asOf) => {
  const weekend = unix('2026-12-13T07:12:28Z');
  const recorded: ExtendedSnapshot = { ...snapshot, symbol, pre: { status: 'unavailable' }, post: { status: 'ok', price, asOf } };
  expect(selectExtendedQuote(symbol, undefined, recorded, weekend, { dailyDate: '2026-12-11' })).toBeUndefined();
  expect(selectExtendedQuote(symbol, undefined, recorded, weekend, { dailyDate: '2026-12-02' })).toMatchObject({ price });
  expect(selectExtendedQuote(symbol, undefined, { ...recorded, post: { ...recorded.post, asOf: '2026-12-12T00:59:00Z' } },
    weekend, { dailyDate: '2026-12-11' })).toMatchObject({ price });
});

it('expires the previous post at 04:00 ET, even on a failed poll or without a new daily bar', async () => {
  const { visibleExtendedUntil } = await import('../src/market-data/extendedHeadline');
  const post = { mode: 'post' as const, price: 117.76, asOf: unix('2026-12-16T00:59:00Z') };
  expect(visibleExtendedUntil(post, unix('2026-12-16T08:59:59Z'), calendar)).toBe(unix('2026-12-16T09:00:00Z'));
  expect(visibleExtendedUntil(post, unix('2026-12-16T09:00:00Z'), calendar)).toBeNull();
  expect(visibleExtendedUntil({ ...post, indicative: true }, unix('2026-12-16T01:00:00Z'), calendar)).toBeNull();
  vi.useFakeTimers(); vi.setSystemTime(Date.parse('2026-12-16T12:35:00Z'));
  const quote = { ...regularQuote('NVDA',119.22,unix('2026-12-15T21:00:00Z')), extended: { post } };
  const header = renderToStaticMarkup(<ExtendedQuoteLine symbol="NVDA" quote={quote} />);
  expect(header).toContain('盤前待更新');
  expect(header).not.toContain('117.76');
  expect(renderToStaticMarkup(<ExtendedQuoteLine symbol="NVDA" quote={quote} compact />)).toBe('');
});
