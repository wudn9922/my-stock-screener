import { describe, expect, it, vi } from 'vitest';
import calendarFixture from './fixtures/market-calendar.json';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import { TwseMisClient } from '../../supabase/functions/market-chart/twse-mis';
import { currentWarrantList, nextWarrantListAttempt } from '../src/pages/warrantListState';
import { currentWarrantQuotes, filterWarrants, loadWarrants, sortWarrants, warrantQuoteScope, spreadPercent, warrantDate, warrantTradingDays, warrantMasterNeedsUpdate, warrantIssuerName, warrantBookSummary, warrantFileSchema, warrantQuotesSchema, type Warrant, type WarrantQuote } from '../src/report/warrants';
const row = (code: string, type: 'call' | 'put' = 'call'): Warrant => ({ code, symbol: code + '.TW', name: code, type, strikePrice: 100, exerciseRatio: 0.01, expiryDate: '2027-01-10', lastTradingDate: '2027-01-08', issuer: 'Test', market: 'TWSE' });
const quote = (bid: number | null, ask: number | null, status: WarrantQuote['status'] = 'available'): WarrantQuote => ({ status, bid, ask, quoteTime: 1, bidSize: 1, askSize: 1 });
describe('Taipei warrant trading sessions and exchange catalogue dates', () => {
  it('counts confirmed Taiwan trading sessions, not days to expiration', async () => {
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const t = Date.parse('2026-12-15T13:30:00+08:00');
    await calendar.ensure(t);
    expect(warrantDate(Date.parse('2026-12-14T15:59:59.999Z'))).toBe('2026-12-14');
    expect(warrantDate(Date.parse('2026-12-14T16:00:00Z'))).toBe('2026-12-15');
    expect(warrantTradingDays('2026-12-17', '2026-12-15', calendar)).toBe(3);
    expect(warrantTradingDays('2026-12-15', '2026-12-11', calendar)).toBe(3);
    expect(warrantTradingDays('2026-12-14', '2026-12-12', calendar)).toBe(1);
    expect(warrantTradingDays('2026-12-14', '2026-12-15', calendar)).toBeNull();
    expect(warrantTradingDays('2026-12-17', '2026-12-15', new MarketCalendarStore())).toBeNull();
    expect(warrantTradingDays('2026-02-29', '2026-02-28', calendar)).toBeNull();
    expect(warrantTradingDays('2026-3-01', '2026-02-28', calendar)).toBeNull();
    expect(warrantTradingDays('2026-12-17', '', calendar)).toBeNull();
  });
  it('compares issue dates with the latest official closed session and does not invent missing releases', async () => {
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const t = Date.parse('2026-12-15T13:30:00+08:00');
    await calendar.ensure(t);
    expect(warrantMasterNeedsUpdate({ TWSE: '2026-12-13', TPEx: '2026-12-13' }, t, calendar)).toBe(true);
    expect(warrantMasterNeedsUpdate({ TWSE: '2026-12-15', TPEx: '2026-12-14' }, t, calendar)).toBe(true);
    expect(warrantMasterNeedsUpdate({ TWSE: '2026-12-14', TPEx: '2026-12-14' }, t-1, calendar)).toBe(false);
    expect(warrantMasterNeedsUpdate({ TWSE: '2026-12-13', TPEx: '2026-12-13' }, t, new MarketCalendarStore())).toBe(false);
    expect(warrantIssuerName('統一綜合證券股份有限公司')).toBe('統一證券');
    expect(warrantIssuerName('元大證券')).toBe('元大證券');
    expect(warrantIssuerName(null)).toBe('—');
  });
});

describe('warrant report and spread', () => {
  it('validates official per-underlying files and preserves leading zeros', () => {
    const file = { version: 1, underlying: '2330.TW', asOf: { TWSE: '2026-11-26', TPEx: '2026-11-26' }, warrants: [row('066186')] };
    expect(warrantFileSchema.parse(file).warrants[0]?.code).toBe('066186');
    expect(warrantFileSchema.safeParse({ ...file, warrants: [row('066186'), row('066186')] }).success).toBe(false);
    expect(warrantFileSchema.parse({ ...file, underlying: 'IX0007' }).underlying).toBe('IX0007');
    expect(warrantFileSchema.safeParse({ ...file, warrants: [{ ...row('066186'), symbol: '066186.TWO' }] }).success).toBe(false);
  });
  it('admits only a calendar-confirmed closing book overnight and expires it at the next open', async () => {
    const weekend = Date.parse('2026-12-12T20:00:00+08:00');
    const friday = Date.parse('2026-12-11T13:30:00+08:00');
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    await calendar.ensure(weekend);
    const row = { c: '03011T', rch: '2330', ex: 'tse', d: '20261211', t: '13:30:00',
      '%': '14:30:00', tlong: String(friday + 3_600_000), b: '1.37_', a: '1.40_', f: '1_', g: '100_' };
    const mis = new TwseMisClient({ now: () => weekend, fetcher: async () => Response.json({ msgArray: [
      row, { ...row, c: '030156', '%': '13:30:00' }, { ...row, c: '030157', tlong: String(friday + 3_601_000) },
      { ...row, c: '030158', tlong: String(friday), '%': '13:30:00', b: '-' },
      { ...row, c: '030159', d: '20261210', tlong: String(friday - 86_400_000) },
      { ...row, c: '030225', t: '13:29:59', tlong: String(friday - 1000) },
      { ...row, c: '030226', a: '-', b: '-', z: '1.4' },
    ] }) });
    const result = warrantQuotesSchema.parse(await mis.getWarrantQuotes([
      '03011T.TW', '030156.TW', '030157.TW', '030158.TW', '030159.TW', '030225.TW', '030226.TW',
    ]));
    const samples = Object.fromEntries(Object.entries(result.results).map(([symbol, book]) =>
      [symbol, { book, session: result.session, asOf: result.asOf }]));
    const symbol = '03011T.TW';
    expect(result.results[symbol]).toMatchObject({ status: 'stale', bid: null, ask: null, quoteTime: friday / 1000 });
    expect(currentWarrantQuotes(samples, weekend, new MarketCalendarStore())[symbol]?.status).toBe('stale');
    const books = currentWarrantQuotes(samples, weekend, calendar);
    expect(books[symbol]).toMatchObject({ status: 'available', bid: 1.37, ask: 1.4, snapshot: true, quoteTime: friday / 1000 });
    expect(books['030158.TW']).toMatchObject({ status: 'available', bid: null, ask: 1.4, snapshot: true });
    expect(Object.values(books).filter(q => q.status === 'available')).toHaveLength(2);
    expect(Object.values(books).filter(q => spreadPercent(q) !== null)).toHaveLength(1);
    const open = Date.parse('2026-12-14T09:00:00+08:00');
    expect(currentWarrantQuotes(samples, open - 1, calendar)[symbol]?.status).toBe('available');
    expect(currentWarrantQuotes(samples, open, calendar)[symbol]?.status).toBe('stale');
    expect(currentWarrantQuotes(samples, open + 18_000_000, calendar)[symbol]?.status).toBe('stale');
    const beforeUpdate = new TwseMisClient({ now: () => friday + 10_000, fetcher: async () => Response.json({ msgArray: [row] }) });
    expect((await beforeUpdate.getWarrantQuotes([symbol])).results[symbol]?.status).toBe('no_quote');
  });
  it('sorts normal midpoint spreads first, then missing quotes, and excludes wide or crossed spreads from normal comparisons', () => {
    const rows = [row('000001'), row('000002'), row('000003'), row('000004')];
    expect(spreadPercent(quote(0.68, 0.69))).toBeCloseTo(1.45985);
    expect(spreadPercent(quote(1, null))).toBeNull();
    expect(spreadPercent(quote(null, 1))).toBeNull();
    expect(spreadPercent(quote(0, 1))).toBeNull();
    expect(spreadPercent(quote(2, 1))).toBeNull();
    expect(spreadPercent(quote(1, 1.1, 'stale'))).toBeNull();
    expect(sortWarrants(rows, { '000001.TW': quote(1,null), '000002.TW': quote(0.45,0.7), '000003.TW': quote(0.68,0.69) }).map(row => row.code)).toEqual(['000003','000001','000004','000002']);
    const books = [quote(1, 1.1), quote(0.45, 0.70), quote(1, null), quote(null, 1), quote(2, 1), quote(1, 1, 'stale')];
    expect(warrantBookSummary([quote(0.90, 1.10)]).comparable).toBe(1);
    expect(warrantBookSummary(books)).toEqual({ twoSided: 3, oneSided: 2, abnormal: 2, comparable: 1 });
  });
  it('keeps every type and date discoverable across 69 fixed pages, without changing smaller rankings', () => {
    const all = Array.from({ length: 1_365 }, (_, i) => row(String(10_000 + i).padStart(6, '0'), i % 2 ? 'put' : 'call'));
    const shuffled = [...all].reverse();
    const ids = (rows: Warrant[]) => rows.map(item => item.symbol);
    const seen = Array.from({ length: 69 }, (_, n) => warrantQuoteScope(shuffled, n).targets).flat();
    expect(ids(seen)).toEqual(ids(all));
    expect(warrantQuoteScope(shuffled, 69)).toMatchObject({ pageOnly: true, page: 68, pages: 69 });
    expect(warrantQuoteScope(shuffled, 68).targets).toHaveLength(5);
    expect(warrantQuoteScope(shuffled.slice(0, 200), 1).targets).toHaveLength(200);
    expect(warrantQuoteScope(shuffled.slice(0, 201), 1).targets).toHaveLength(20);
  });
  it('filters by expiry, type and last trading date', () => {
    const rows = [row('000001'), row('000002','put'), { ...row('000003'), lastTradingDate: '2026-11-26' }];
    expect(filterWarrants(rows, 'call','2027-01-01','2027-01-31','2026-11-27').map(row => row.code)).toEqual(['000001']);
  });
  it('reads the W4 response with real Unix seconds, market state and missing books', () => {
    const response = warrantQuotesSchema.parse({
      asOf: 1795751062, source: 'twse-mis', session: 'regular',
      results: {
        '73285U.TWO': { status: 'available', bid: 1.31, bidSize: 499, ask: 1.39, askSize: 299, quoteTime: 1795751061 },
        '04917T.TW': { status: 'stale', bid: null, bidSize: null, ask: null, askSize: null, quoteTime: 1795748964 },
        '066186.TW': { status: 'available', bid: 0, bidSize: 8, ask: 0.64, askSize: 10, quoteTime: 1795751002 },
      },
    });
    expect(response.results['066186.TW']).toMatchObject({ bid: null, bidSize: null, ask: 0.64 });
    expect(spreadPercent(response.results['73285U.TWO'])).toBeCloseTo(5.9259);
    expect(spreadPercent(response.results['04917T.TW'])).toBeNull();
  });
  it('retires a previously available book after 60 seconds or after its local trading date', () => {
    const session = 'regular' as const;
    const time = Date.parse('2026-11-27T11:44:21+08:00') / 1000;
    const q = { ...quote(1.31, 1.39), quoteTime: time };
    const samples = { '73285U.TWO': { book: q, session, asOf: time + 1 } };
    expect(currentWarrantQuotes(samples, (time + 60) * 1000)['73285U.TWO']).toEqual(q);
    expect(currentWarrantQuotes(samples, (time + 61) * 1000)['73285U.TWO']).toMatchObject({ status: 'stale', bid: null, ask: null, quoteTime: time });
    const close = Date.parse('2026-11-27T13:30:00+08:00') / 1000;
    const closed = { '73285U.TWO': { book: { ...q, quoteTime: close }, session: 'closed' as const, asOf: close + 60 } };
    expect(currentWarrantQuotes(closed, (close + 7_200) * 1000)['73285U.TWO']?.status).toBe('available');
    expect(currentWarrantQuotes(closed, (close + 43_200) * 1000)['73285U.TWO']?.status).toBe('stale');
    closed['73285U.TWO'].book.quoteTime -= 60;
    expect(currentWarrantQuotes(closed, (close + 60) * 1000)['73285U.TWO']?.status).toBe('stale');
  });
  it('excludes impossible timestamps or completely absent sides from ranking', () => {
    const time = Date.parse('2026-11-27T11:44:21+08:00') / 1000;
    const samples = {
      '066186.TW': { book: { ...quote(0.68, 0.69), quoteTime: time + 10 }, session: 'regular' as const, asOf: time },
      '066187.TW': { book: { ...quote(0.68, 0.69), quoteTime: null }, session: 'regular' as const, asOf: time },
      '066188.TW': { book: { ...quote(null, null), quoteTime: time }, session: 'regular' as const, asOf: time },
    };
    expect(Object.values(currentWarrantQuotes(samples, time * 1000)).map(value => value.status)).toEqual(['no_quote', 'no_quote', 'no_quote']);
    const unavailable = { '066186.TW': { book: { ...quote(1, 1.2, 'source_unavailable'), quoteTime: null }, session: 'regular' as const, asOf: time } };
    expect(currentWarrantQuotes(unavailable, time * 1000)['066186.TW']).toMatchObject({ status: 'source_unavailable', bid: null, bidSize: null, ask: null, askSize: null });
  });
});

describe('warrant list retry identity', () => {
  const symbol = '2330.TW';
  const error = { symbol, attempt: 0, file: null, error: '權證清單載入失敗（HTTP 503）' };
  const empty = { version: 1 as const, underlying: symbol, asOf: { TWSE: '2026-11-26', TPEx: '2026-11-26' }, warrants: [] };
  it('immediately hides a failed attempt, and coalesces multiple clicks from that attempt', () => {
    expect(currentWarrantList(error, symbol, 0)).toBe(error);
    const attempt = nextWarrantListAttempt(0, 0);
    expect(attempt).toBe(1);
    expect(currentWarrantList(error, symbol, attempt)).toBeNull();
    expect(nextWarrantListAttempt(attempt, 0)).toBe(attempt);
    const failedAgain = { ...error, attempt };
    expect(currentWarrantList(failedAgain, symbol, attempt)).toBe(failedAgain);
    expect(nextWarrantListAttempt(attempt, attempt)).toBe(2);
  });
  it('distinguishes pending, wrong symbol, old attempt, valid zero and missing file', () => {
    const ready = { symbol, attempt: 1, file: empty };
    expect(currentWarrantList(null, symbol, 1)).toBeNull();
    expect(currentWarrantList(ready, '6488.TWO', 1)).toBeNull();
    expect(currentWarrantList(ready, symbol, 2)).toBeNull();
    expect(currentWarrantList(ready, symbol, 1)?.file?.warrants).toEqual([]);
    expect(currentWarrantList({ ...ready, file: null }, symbol, 1)).not.toBeNull();
  });
  it('uses the real list loader for 503, a delayed valid empty response, 404 and wrong-symbol rejection', async () => {
    const controller = new AbortController();
    const fetcher = vi.fn();
    vi.stubGlobal('fetch', fetcher);
    try {
      fetcher.mockResolvedValueOnce(new Response('unavailable', { status: 503 }));
      await expect(loadWarrants(symbol, controller.signal)).rejects.toThrow('HTTP 503');
      let release!: (response: Response) => void;
      fetcher.mockImplementationOnce(() => new Promise<Response>(resolve => { release = resolve; }));
      const retry = loadWarrants(symbol, controller.signal);
      expect(fetcher).toHaveBeenCalledTimes(2);
      expect(fetcher.mock.calls[1]?.[1]).toMatchObject({ cache: 'no-cache', signal: controller.signal });
      release(Response.json(empty));
      await expect(retry).resolves.toEqual(empty);
      fetcher.mockResolvedValueOnce(new Response(null, { status: 404 }));
      await expect(loadWarrants(symbol, controller.signal)).resolves.toBeNull();
      fetcher.mockResolvedValueOnce(Response.json({ ...empty, underlying: '6488.TWO' }));
      await expect(loadWarrants(symbol, controller.signal)).rejects.toThrow('權證清單標的不符');
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
