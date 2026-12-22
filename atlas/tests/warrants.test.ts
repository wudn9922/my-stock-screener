import { describe, expect, it, vi } from 'vitest';
import calendarFixture from './fixtures/market-calendar.json';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import { validateWarrantQuotesRequest } from '../../supabase/functions/market-chart/validate';
import { TwseMisClient } from '../../supabase/functions/market-chart/twse-mis';
import { scanWarrants, type WarrantScan } from '../src/pages/useWarrantQuotes';
import { currentWarrantList, nextWarrantListAttempt } from '../src/pages/warrantListState';
import { currentWarrantQuotes, decodeWarrantQuoteBatch, filterWarrants, filterWarrantSpreads, loadWarrants, sortWarrants, spreadAmount, warrantQuoteScope, warrantCandidates, warrantMoneyness, warrantTradingDays, warrantSpreadIsAbnormal, warrantBookSummary, WARRANT_BATCH, WARRANT_GROUP_MAX, spreadPercent, warrantDate, warrantCompletedDay, warrantMasterNeedsUpdate, warrantIssuerName, warrantFileSchema, warrantQuotesSchema, type Warrant, type WarrantQuote } from '../src/report/warrants';
import { warrantObservedPrice, warrantReportClose } from '../src/report/warrantUnderlying';
import { reportSchema } from '../src/report/schema';
import type { Quote } from '../src/market-data/MarketDataProvider';
import { TWSE_MIS_SOURCE } from '../src/market-data/YahooNormalizer';

describe('warrant underlying price evidence', () => {
  const cutoff = '2026-12-21', today = '2026-12-22';
  const now = Date.parse(today + 'T13:00:00+08:00'), close = Date.parse(cutoff + 'T13:30:00+08:00');
  const row = { symbol: '2330.TW', asOf: cutoff, close: 110 };
  const calendar = () => new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
  const report = (rows: object[], generatedAt = new Date(close).toISOString(), market = 'TW') => reportSchema.parse({
    reportDate: today, generatedAt, groups: [{ key: 'g', market, items: rows }],
  });
  it('picks the last completed TW session on an open day, a holiday and a weekend; never guesses an uncovered day', async () => {
    const c = calendar(); await c.ensure(now);
    const last = (time: string) => warrantCompletedDay(Date.parse(time + '+08:00'), c);
    expect(last('2026-12-22T13:29:59')).toBe(cutoff);
    expect(last('2026-12-22T13:30:00')).toBe(today);
    expect(last('2026-12-25T15:00:00')).toBe('2026-12-24');
    expect(last('2026-12-26T15:00:00')).toBe('2026-12-24');
    expect(warrantCompletedDay(now, new MarketCalendarStore())).toBeNull();
  });
  it('requires identical stock/date/exchange and an already published post-close report, not its header', async () => {
    const c = calendar(); await c.ensure(now);
    const select = (r: ReturnType<typeof report>) => warrantReportClose(r, row.symbol, cutoff, now, c);
    expect(select(report([{ ...row, status: 'unmatched' }, row]))).toEqual({ price: 110, day: cutoff, basis: 'report-close' });
    for (const bad of [{ symbol: '2330.TWO' }, { symbol: '2330' }, { asOf: today }, { asOf: '2026-12-18' },
      { asOf: null }, { status: 'failed' }, { close: 0 }, { close: null }])
      expect(select(report([{ ...row, ...bad }]))).toBeNull();
    expect(select(report([row], undefined, 'US'))).toBeNull();
    expect(select(report([row, { ...row, close: 115 }]))).toBeNull();
    expect(select(report([row], new Date(close - 1).toISOString()))).toBeNull();
    expect(select(report([row], new Date(now + 1).toISOString()))).toBeNull();
    expect(select(report([row], cutoff + 'T17:00:00'))).toBeNull();
  });
  it('requires an observed print, and never promotes an old, simulated, pre-close or partial daily quote', async () => {
    const c = calendar(); await c.ensure(now);
    const q = (asOf: number): Quote => ({ symbol: row.symbol, price: 115, change: 5, changePercent: 4.55,
      dataState: 'delayed', asOf, retrievedAt: now / 1000, regularSessionPrint: { price: 115, asOf } });
    const pick = (value: Quote) => warrantObservedPrice(row.symbol, value, now, cutoff, c);
    expect(pick(q(now / 1000 - 60))?.basis).toBe('quote');
    expect(pick(q(close / 1000))?.basis).toBe('closing-print');
    const mis = { ...q(now / 1000), dataState: 'live' as const, source: TWSE_MIS_SOURCE, regularSessionPrint: undefined };
    expect(pick(mis)?.basis).toBe('quote');
    expect(pick({ ...mis, source: 'unverified' })).toBeNull();
    const end = Date.parse(today + 'T13:30:00+08:00');
    expect(warrantObservedPrice(row.symbol, { ...q(end / 1000 - 60), retrievedAt: end / 1000 }, end + 1, today, c)).toBeNull();
    const index = (minute: number) => warrantObservedPrice('^TWII', { ...mis, symbol: '^TWII', asOf: end / 1000 + minute * 60,
      retrievedAt: end / 1000 + 3600 }, end + 3_600_000, today, c);
    expect(index(3)).toEqual({ price: 115, day: today, basis: 'closing-print' });
    expect(index(16)).toBeNull();
    for (const value of [q(close / 1000 - 1), q(now / 1000 + 1), q(now / 1000 - 3600),
      { ...q(now / 1000), cacheStatus: 'stale' as const }, { ...q(now / 1000), dataState: 'simulated' as const },
      { ...q(now / 1000), symbol: '2330.TWO' }, { ...q(now / 1000), regularSessionPrint: undefined }])
      expect(pick(value)).toBeNull();
  });
});

const row = (code: string, type: 'call' | 'put' = 'call'): Warrant => ({ code, symbol: code + '.TW', name: code, type, strikePrice: 100, exerciseRatio: 0.01, expiryDate: '2027-01-10', lastTradingDate: '2027-01-08', issuer: 'Test', market: 'TWSE' });
const quote = (bid: number | null, ask: number | null, status: WarrantQuote['status'] = 'available'): WarrantQuote => ({ status, bid, ask, quoteTime: 1, bidSize: 1, askSize: 1 });
const bookFor = (symbol: string, book: WarrantQuote) => ({ [symbol]: book });

describe('manual warrant scan', () => {
  const symbols = Array.from({ length: 502 }, (_, n) => row(String(n).padStart(6, '0')).symbol);
  const makeReply = (ids: readonly string[], unavailable = false) => ({
    asOf: 1795751062, source: 'twse-mis' as const, session: 'regular' as const,
    results: Object.fromEntries(ids.map((id, n) => [id, unavailable && n === 0 ? quote(null,null,'source_unavailable') : quote(null,null,'no_book')])),
  });
  it('uses the existing explicit Edge warrant limit without changing shared ceilings', () => {
    const params = (size: number, limit?: number) => new URLSearchParams({
      warrantQuotes: symbols.slice(0, size).join(','), ...(limit == null ? {} : { limit: String(limit) }),
    });
    expect(validateWarrantQuotesRequest(params(WARRANT_BATCH, WARRANT_BATCH))).toEqual({ ok: true, symbols: symbols.slice(0, WARRANT_BATCH) });
    expect(validateWarrantQuotesRequest(params(WARRANT_BATCH + 1, WARRANT_BATCH))).toMatchObject({ ok: false, code: 'too_many_symbols' });
    expect(validateWarrantQuotesRequest(params(WARRANT_BATCH))).toMatchObject({ ok: false, code: 'too_many_symbols' });
  });
  it('checks at most 300 distinct symbols in batches <= 50 and accepts genuine no-book results', async () => {
    const load = vi.fn(async (ids: readonly string[]) => makeReply(ids));
    const seen: WarrantScan[] = [];
    await scanWarrants('a', [symbols[0]!, ...symbols], new AbortController().signal, scan => seen.push(scan), load);
    expect(load.mock.calls.flatMap(([ids]) => ids)).toEqual(symbols.slice(0, 300));
    expect(load.mock.calls.map(([ids]) => ids.length)).toEqual([40, 40, 40, 40, 40, 40, 40, 20]);
    expect(Math.max(...load.mock.calls.map(([ids]) => ids.length))).toBe(WARRANT_BATCH);
    expect(seen.at(-1)).toMatchObject({ status: 'complete', attempted: 300, received: 300 });
  });
  it.each(['source row','HTTP 429','HTTP 503'] as const)('stops on %s, keeps the previous batch and never retries', async kind => {
    const load = vi.fn(async (ids: readonly string[]) => makeReply(ids));
    load.mockImplementationOnce(async ids => makeReply(ids))
      .mockImplementationOnce(async ids => {
        if (kind !== 'source row') throw new Error(kind);
        return makeReply(ids, true);
      });
    const seen: WarrantScan[] = [];
    await scanWarrants('a', symbols, new AbortController().signal, scan => seen.push(scan), load);
    expect(load).toHaveBeenCalledTimes(2);
    expect(seen.at(-1)?.status).toBe('busy');
    expect(seen.at(-1)?.samples[symbols[0]!]?.book.status).toBe('no_book');
  });
  const misDay = Date.parse('2026-11-27T11:20:00+08:00');
  const misRow = (symbol: string) => ({
    c: symbol.split('.')[0], ex: 'tse', rch: '2330', d: '20261127', t: '11:20:00', b: '1.00_', a: '1.01_',
  });
  const misSymbols = (input: RequestInfo | URL) =>
    new URL(String(input)).searchParams.get('ex_ch')!.split('|').map(channel => channel.slice(4, -3) + '.TW');

  it('continues after one identified MIS book cannot parse and counts genuine empty books separately from prices', async () => {
    const batchSymbols = symbols.slice(0, 44);
    const bad = batchSymbols[2]!;
    const empty = batchSymbols[3]!;
    let now = misDay;
    const fetcher = vi.fn(async (input: RequestInfo | URL) => Response.json({
      rtcode: '0000',
      msgArray: misSymbols(input).map(symbol => ({
        ...misRow(symbol), ...(symbol === bad ? { b: 'broken-price_' } : symbol === empty ? { b: '-_', a: '-_' } : {}),
      })),
    }));
    const mis = new TwseMisClient({ now: () => now, sleep: async ms => { now += ms; }, fetcher });
    const load = async (ids: readonly string[]) => decodeWarrantQuoteBatch(await mis.getWarrantQuotes(ids), ids);
    const seen: WarrantScan[] = [];
    await scanWarrants('mixed', batchSymbols, new AbortController().signal, result => seen.push(result), load);
    expect(fetcher.mock.calls.map(([input]) => misSymbols(input).length)).toEqual([20, 20, 4]);
    expect(seen.map(({ status, attempted, received }) => [status, attempted, received])).toEqual([
      ['loading', 0, 0], ['loading', 40, 39], ['complete', 44, 43],
    ]);
    const books = seen.at(-1)!.samples;
    expect(books[bad]?.book).toMatchObject({
      status: 'source_unavailable', reason: 'parse_error', errorScope: 'row', bid: null, ask: null, quoteTime: null,
    });
    expect(books[empty]?.book).toMatchObject({ status: 'no_book', bid: null, ask: null });
    expect(Object.values(books).filter(({ book }) => spreadPercent(book) !== null)).toHaveLength(42);
    expect(books[batchSymbols[43]!]?.book).toMatchObject({ status: 'available', bid: 1, ask: 1.01 });
  });

  it('stops on a whole MIS parse failure even if the same HTTP 200 contains cached valid books', async () => {
    const batchSymbols = symbols.slice(0, 44);
    let now = misDay;
    const fetcher = vi.fn(async (_input: RequestInfo | URL) => Response.json({ msgArray: {} }));
    fetcher.mockResolvedValueOnce(Response.json({ msgArray: [misRow(batchSymbols[0]!)] }));
    const mis = new TwseMisClient({ now: () => now, sleep: async ms => { now += ms; }, fetcher });
    await mis.getWarrantQuotes(batchSymbols.slice(0, 1)); // warm one verified subset
    const load = async (ids: readonly string[]) => decodeWarrantQuoteBatch(await mis.getWarrantQuotes(ids), ids);
    const seen: WarrantScan[] = [];
    await scanWarrants('batch-failed', batchSymbols, new AbortController().signal, result => seen.push(result), load);
    expect(fetcher.mock.calls.map(([input]) => misSymbols(input).length)).toEqual([1, 20]);
    expect(seen.at(-1)).toMatchObject({ status: 'busy', attempted: 40, received: 1 });
    const books = seen.at(-1)!.samples;
    expect(books[batchSymbols[0]!]?.book).toMatchObject({ status: 'available', bid: 1, ask: 1.01 });
    expect(books[batchSymbols[1]!]?.book).toMatchObject({ status: 'source_unavailable', reason: 'parse_error', bid: null, ask: null });
    expect(books[batchSymbols[1]!]?.book.errorScope).toBeUndefined();
    expect(books[batchSymbols[39]!]?.book).toMatchObject({ status: 'source_unavailable', reason: 'parse_error', bid: null, ask: null });
    expect(books[batchSymbols[40]!]).toBeUndefined();
  });

  it('completes when the only malformed book is the final one-symbol batch', async () => {
    const load = vi.fn(async (ids: readonly string[]) => {
      const response = makeReply(ids);
      if (ids.length === 1) return decodeWarrantQuoteBatch({ ...response, results: {
        [ids[0]!]: { ...quote(null, null, 'source_unavailable'), quoteTime: null, reason: 'parse_error', errorScope: 'row' },
      } }, ids);
      return response;
    });
    const seen: WarrantScan[] = [];
    await scanWarrants('singleton', symbols.slice(0, 41), new AbortController().signal, result => seen.push(result), load);
    expect(load.mock.calls.map(([ids]) => ids.length)).toEqual([40, 1]);
    expect(seen.at(-1)).toMatchObject({ status: 'complete', attempted: 41, received: 40 });
    expect(seen.at(-1)?.samples[symbols[40]!]?.book).toMatchObject({ reason: 'parse_error', errorScope: 'row' });
  });

  it('stops conservatively if every wire row failed to parse', async () => {
    const load = vi.fn(async (ids: readonly string[]) => decodeWarrantQuoteBatch({
      asOf: misDay / 1000, session: 'regular', source: 'twse-mis',
      results: Object.fromEntries(ids.map(symbol => [symbol, { status: 'available', bid: 'malformed' }])),
    }, ids));
    const seen: WarrantScan[] = [];
    await scanWarrants('undecodable', symbols.slice(0, 44), new AbortController().signal, result => seen.push(result), load);
    expect(load).toHaveBeenCalledTimes(1);
    expect(seen.at(-1)).toMatchObject({ status: 'busy', attempted: 40, received: 0 });
  });

  it('cannot publish a late batch after cancellation', async () => {
    const cancel = new AbortController();
    const publish = vi.fn();
    const load = vi.fn(async (ids: readonly string[]) => { cancel.abort(); return makeReply(ids); });
    await scanWarrants('x', symbols, cancel.signal, publish, load);
    expect(load).toHaveBeenCalledTimes(1);
    expect(publish).toHaveBeenCalledTimes(1);
    expect(publish.mock.calls[0]?.[0]).toMatchObject({ scopeId: 'x', attempted: 0 });
  });
});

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
    expect(warrantDate(Date.parse('2026-12-31T15:59:59.999Z'))).toBe('2026-12-31');
    expect(warrantDate(Date.parse('2026-12-31T16:00:00.000Z'))).toBe('2027-01-01');
    expect(warrantDate(Date.parse('2027-01-01T15:59:59.999Z'))).toBe('2027-01-01');
    expect(warrantDate(Date.parse('2027-01-01T16:00:00.000Z'))).toBe('2027-01-02');
  });
  it('expects the previous calendar date only after the evening catalogue check, not at the closing bell', async () => {
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const check = (a: string, b: string, time: string) => warrantMasterNeedsUpdate(
      { TWSE: a, TPEx: b }, Date.parse(time + '+08:00'), calendar);
    await calendar.ensure(Date.parse('2026-12-23T01:20:00+08:00'));
    expect(check('2026-12-21', '2026-12-21', '2026-12-23T01:20:00')).toBe(false);
    expect(check('2026-12-21', '2026-12-20', '2026-12-23T01:20:00')).toBe(true);
    // Monday's expected edition is Sunday, not the previous trading day (Friday).
    expect(check('2026-12-17', '2026-12-17', '2026-12-21T20:24:00')).toBe(false);
    expect(check('2026-12-17', '2026-12-20', '2026-12-21T21:09:00')).toBe(true);
    expect(check('2026-12-20', '2026-12-20', '2026-12-21T21:09:00')).toBe(false);
    expect(check('2026-12-17', '2026-12-17', '2026-12-20T23:01:00')).toBe(false);
    expect(check('2026-12-23', '2026-12-23', '2026-12-25T22:00:00')).toBe(false); // market holiday
  });
  it('compares issue dates with the last eligible catalogue check and does not invent missing releases', async () => {
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const t = Date.parse('2026-12-15T21:09:00+08:00');
    await calendar.ensure(t);
    expect(warrantMasterNeedsUpdate({ TWSE: '2026-12-13', TPEx: '2026-12-13' }, t, calendar)).toBe(true);
    expect(warrantMasterNeedsUpdate({ TWSE: '2026-12-14', TPEx: '2026-12-13' }, t, calendar)).toBe(true);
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
  it('sorts normal midpoint spreads first, then wide or crossed spreads before missing books; excludes abnormal spreads from normal totals', () => {
    const rows = [row('000001'), row('000002'), row('000003'), row('000004')];
    expect(spreadPercent(quote(0.68, 0.69))).toBeCloseTo(1.45985);
    expect(spreadPercent(quote(1, null))).toBeNull();
    expect(spreadPercent(quote(null, 1))).toBeNull();
    expect(spreadPercent(quote(0, 1))).toBeNull();
    expect(spreadPercent(quote(2, 1))).toBeNull();
    expect(spreadPercent(quote(1, 1.1, 'stale'))).toBeNull();
    expect(sortWarrants(rows, { '000001.TW': quote(1,null), '000002.TW': quote(0.45,0.7), '000003.TW': quote(0.68,0.69) }).map(row => row.code)).toEqual(['000003','000002','000001','000004']);
    const books = [quote(1, 1.1), quote(0.45, 0.70), quote(1, null), quote(null, 1), quote(2, 1), quote(1, 1, 'stale')];
    expect(warrantBookSummary([quote(0.90, 1.10)]).comparable).toBe(1);
    expect(warrantBookSummary(books)).toEqual({ twoSided: 3, oneSided: 2, abnormal: 2, comparable: 1 });
  });
  it('keeps all filtered terms paginable while quoting no more than 300 selected globally', async () => {
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const today = '2026-12-14';
    await calendar.ensure(Date.parse(today));
    const all = Array.from({ length: 1_365 }, (_, i) => ({ ...row(String(1e4 + i).padStart(6, '0'), i % 2 ? 'put' : 'call'),
      strikePrice: i === 1_364 ? 100 : 110, lastTradingDate: '2027-02-12', expiryDate: '2027-02-12' }));
    const plan = warrantCandidates([...all].reverse(), { price: 100, maxDistance: 20, minimum: 30, today }, calendar);
    expect(plan.included).toHaveLength(1_365);
    expect(plan.targets).toHaveLength(WARRANT_GROUP_MAX);
    expect(plan.targets[0]).toBe(all[1_364]);
    expect(plan.targets[1]).toBe(all[0]);
    expect(warrantQuoteScope(plan.included, 69)).toEqual({ page: 68, pages: 69 });
    const narrow = bookFor(plan.targets[35]!.symbol, quote(0.7, 0.71));
    const ranking = sortWarrants(plan.included, { ...bookFor(plan.targets[1]!.symbol, quote(0.65, 0.7)), ...narrow });
    expect(ranking[0]).toBe(plan.targets[35]);
    expect(ranking.slice(68 * 20)).toHaveLength(5);
  });
  it('uses signed strike-relative moneyness and Taiwan sessions, excluding unverified boundaries', async () => {
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const today = '2026-12-14';
    await calendar.ensure(Date.parse(today));
    expect(warrantMoneyness(120, 100, 'call')).toBe(20);
    expect(warrantMoneyness(120, 100, 'put')).toBe(-20);
    expect(warrantMoneyness(80, 100, 'put')).toBe(20);
    expect(warrantMoneyness(null, 100, 'put')).toBeNull();
    expect(warrantMoneyness(100, 0, 'put')).toBeNull();
    expect(warrantTradingDays('2026-12-17', '2026-12-15', calendar)).toBe(3);
    expect(warrantTradingDays('2026-12-18', '2026-12-13', calendar)).toBe(5);
    expect(warrantTradingDays('2026-12-19', today, calendar)).toBeNull();
    const base = { ...row('000001'), lastTradingDate: '2027-02-12', expiryDate: '2027-02-12' };
    const rows = [base, { ...base, strikePrice: 79 }, { ...base, strikePrice: null }, { ...base, lastTradingDate: '2027-01-08' }];
    const strict = warrantCandidates(rows, { price: 100, maxDistance: 20, minimum: 30, today }, calendar);
    expect(strict.included).toEqual([base]);
    expect(strict.unknownStrike).toBe(1);
    expect(warrantCandidates(rows, { price: null, maxDistance: 20, minimum: 30, today }, calendar).included).toHaveLength(3);
  });
  it('proves a lower bound after validTo and rejects unknown or known closed last-trading dates', async () => {
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const today = '2026-12-15';
    await calendar.ensure(Date.parse(today));
    const long = { ...row('000001'), lastTradingDate: '2028-04-12', expiryDate: '2028-04-12' };
    const weekend = { ...row('000002'), lastTradingDate: '2026-12-19', expiryDate: '2026-12-19' };
    const options = { today, price: null, maxDistance: null, minimum: 90 };
    const before = warrantCandidates([long, weekend], options, calendar);
    expect(before.included).toEqual([long]);
    expect(before.unknownDays).toBe(1);
    const lower = before.confirmedMinimum.get(long.lastTradingDate)!;
    expect(lower).toBeGreaterThanOrEqual(90);
    expect(warrantCandidates([long], { ...options, minimum: lower + 1 }, calendar).unknownDays).toBe(1);
    expect(warrantCandidates([long], { ...options, includeToday: false }, calendar).confirmedMinimum.get(long.lastTradingDate)).toBe(lower - 1);
    expect(warrantTradingDays('2026-12-17', today, calendar, false)).toBe(2);
    expect(warrantCandidates([long], options, new MarketCalendarStore()).included).toEqual([]);
  });
  it('keeps the 20% boundary normal and places wide/crossed books behind normal, ahead of one-sided/absent', () => {
    const rows = ['000001','000002','000003','000004','000005'].map(code => row(code));
    const books = [quote(null,1.1),quote(2,1),quote(0.9,1.1),quote(null,null,'no_book'),quote(1,1.5)];
    const quotes = Object.fromEntries(rows.map((value,i) => [value.symbol, books[i]!]));
    expect(warrantSpreadIsAbnormal(books[2])).toBe(false);
    expect(warrantSpreadIsAbnormal(books[1])).toBe(true);
    expect(warrantBookSummary(books)).toEqual({ twoSided: 3, oneSided: 1, comparable: 1, abnormal: 2 });
    expect(sortWarrants(rows, quotes).map(value => value.code)).toEqual(['000003','000005','000002','000001','000004']);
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


describe('explicit warrant ranking and verified spread filter', () => {
  it('admits a distant expiry only when enough sessions are already published, without inventing an exact count', async () => {
    const calendar = new MarketCalendarStore({ fetcher: async () => Response.json(calendarFixture) });
    const today = '2026-11-27';
    await calendar.ensure(Date.parse(today));
    const far = { ...row('066001'), expiryDate: '2028-04-15', lastTradingDate: '2028-04-12' };
    const days = Object.keys(calendarFixture.markets.TW.sessions).filter(day => day >= today).length;
    const options = { price: null, maxDistance: null, today };
    const confirmed = warrantCandidates([far], { ...options, minimum: 180 }, calendar);
    expect(confirmed.included).toEqual([far]);
    expect(confirmed.days.get(far.lastTradingDate)).toBeNull();
    expect(confirmed.confirmedMinimum.get(far.lastTradingDate)).toBe(days);
    expect(warrantCandidates([far], { ...options, minimum: days + 1 }, calendar)).toMatchObject({ included: [], unknownDays: 1 });
  });
  it('sorts price difference or midpoint percentage on the complete list and groups unusable books at the end', () => {
    const rows = ['066001', '066002', '066003', '066004', '066005', '066006'].map(code => row(code));
    rows[0]!.lastTradingDate = '2027-02-08';
    const quotes = {
      '066001.TW': quote(20, 20.20), '066002.TW': quote(1, 1.04),
      '066003.TW': quote(0.20, 0.30), '066004.TW': quote(1, null),
      '066005.TW': quote(1, 1.10, 'stale'), '066006.TW': quote(1, 0.9),
    };
    const codes = (value: Warrant[]) => value.map(warrant => warrant.code);
    expect(spreadAmount(quotes['066001.TW'])).toBeCloseTo(0.20);
    expect(spreadAmount(quotes['066005.TW'])).toBeNull();
    expect(spreadAmount(quotes['066006.TW'])).toBeNull();
    expect(codes(sortWarrants(rows, quotes))).toEqual(['066001', '066002', '066003', '066006', '066004', '066005']);
    expect(codes(sortWarrants(rows, quotes, 'spread-amount'))).toEqual(['066002', '066001', '066003', '066006', '066004', '066005']);
    expect(codes(sortWarrants(rows, quotes, 'trading-end-asc'))[0]).toBe('066002');
    expect(codes(sortWarrants(rows, quotes, 'trading-end-desc'))[0]).toBe('066001');
    expect(codes(sortWarrants([...rows].reverse(), quotes, 'symbol'))[0]).toBe('066001');
    expect(codes(filterWarrantSpreads(rows, quotes, 2))).toEqual(['066001']);
    expect(codes(filterWarrantSpreads(rows, quotes, 5))).toEqual(['066001','066002']);
    expect(filterWarrantSpreads(rows, quotes, null)).toBe(rows);
  });

  it('preserves a valid bid/ask alongside a malformed row, with no invented book or unsolicited symbol', () => {
    const valid = quote(1.1, 1.2);
    const response = decodeWarrantQuoteBatch({ asOf: 15, source: 'twse-mis', session: 'regular', results: {
      '066001.TW': valid, '066002.TW': { ...valid, bid: 'invalid-price' }, '066042.TW': valid,
    } }, ['066001.TW', '066002.TW', '066003.TW']);
    expect(response.results).toEqual({
      '066001.TW': valid,
      '066002.TW': { bid: null, ask: null, bidSize: null, askSize: null, quoteTime: null, status: 'source_unavailable', reason: 'parse_error', errorScope: 'row' },
    });
    expect(decodeWarrantQuoteBatch({ ...response, results: {
      '066001.TW': { ...valid, bid: 'invalid-price', status: 'source_unavailable', reason: 'http_error' },
    } }, ['066001.TW']).results['066001.TW']).toMatchObject({ status: 'source_unavailable', reason: 'parse_error' });
    expect(decodeWarrantQuoteBatch({ ...response, results: {
      '066001.TW': { ...valid, bid: 'invalid-price', status: 'source_unavailable' },
    } }, ['066001.TW']).results['066001.TW']?.errorScope).toBeUndefined();
    expect(() => decodeWarrantQuoteBatch({ ...response, source: 'unknown' }, ['066001.TW'])).toThrow();
  });
});
