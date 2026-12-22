import { z } from 'zod';
import { marketCalendar } from '../market-data/MarketCalendar';
import { reportUrl } from './loadReport';
import { defaultMarketProxyUrl } from '../market-data/EdgeYahooProvider';
import { marketProxyAccess } from '../market-data/marketProxyAccess';
import { getMarketProfile, marketDateTime, sessionDate } from '../market-data/MarketProfile';

// Stay within the existing Edge limit (40), below MIS's 50-symbol ceiling.
export const WARRANT_BATCH = 40;
export const WARRANT_PAGE_SIZE = 20;
export const WARRANT_GROUP_MAX = 300;
export const WARRANT_QUOTE_CACHE_MS = 60_000;
// Preserve the existing shared-client request budget and the server's queue.
const REQUEST_GAP_MS = 4_000;
const QUOTE_MAX_AGE = 60;
const taiwanProfile = getMarketProfile('^TWII');
let nextRequestAt = 0;

export const warrantDate = (now: number) => sessionDate(now / 1000, taiwanProfile);
const isoDatePattern = /^\d{4}-\d{2}-\d{2}$/;
function calendarDateMs(value: string): number | null {
  if (!isoDatePattern.test(value)) return null;
  const time = Date.parse(value);
  return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value ? time : null;
}

const date = z.string().regex(isoDatePattern).refine(value => calendarDateMs(value) !== null);

/** Count sessions from the Taipei date through a verified last trading day. */
export function warrantTradingDays(lastTradingDate: string, today: string, calendar = marketCalendar, includeToday = true): number | null {
  if (!calendar.sessionForDate('TW', lastTradingDate)) return null;
  return warrantDaysThrough(lastTradingDate, today, calendar, includeToday);
}

function warrantDaysThrough(end: string, today: string, calendar: typeof marketCalendar, includeToday: boolean): number | null {
  const last = calendarDateMs(end), first = calendarDateMs(today);
  if (last === null || first === null || last < first || calendar.sessionForDate('TW', today) === undefined) return null;
  return calendar.recentSessions('TW', end, (last - first) / 86_400_000 + 1, new Set())
    .filter(day => includeToday ? day >= today : day > today).length;
}

/** The latest actually completed exchange session; holidays and unknown calendars aren't weekdays. */
export function warrantCompletedDay(now: number, calendar = marketCalendar): string | null {
  return calendar.recentSessions('TW', warrantDate(now), 2, new Set()).filter(day => {
    const session = calendar.sessionForDate('TW', day);
    return session && now >= session.close * 1000;
  }).at(-1) ?? null;
}

/** A provider's release date is not the fetch time or proof of current listing coverage. */
export function warrantMasterNeedsUpdate(asOf: { TWSE: string; TPEx: string }, now: number, calendar = marketCalendar): boolean {
  const today = warrantDate(now);
  // The weekday 20:24 Taipei job normally sees the *previous calendar date*
  // (including Sunday). Give the job its 45-minute build window before expecting it.
  const endOfCheck = 20 * 60 + 24 + 45;
  const eligible = calendar.recentSessions('TW', today, 4, new Set()).filter(day => {
    const weekday = new Date(day).getUTCDay();
    return weekday >= 1 && weekday <= 5 && (day < today || now >= marketDateTime(day, endOfCheck, taiwanProfile) * 1000);
  }).at(-1);
  if (!eligible) return false; // Don't invent a publication obligation outside the calendar.
  const expected = new Date(Date.parse(eligible) - 86_400_000).toISOString().slice(0, 10);
  return asOf.TWSE < expected || asOf.TPEx < expected;
}

export function warrantIssuerName(name: string | null): string {
  if (!name) return '—';
  // Leave the issuer's registered core name intact; only simplify legal and broker tails.
  return name.replace(/(?:綜合)?證券股份有限公司$/u, '證券').replace(/股份有限公司$/u, '');
}
const positive = z.number().finite().positive().nullable();
export const underlyingPattern = /^(?:[0-9]{4,6}[A-Z]?\.TWO?|\^[A-Z0-9]{1,12}|IX[0-9]{4})$/;
const warrant = z.object({
  code: z.string().regex(/^\d{5}[0-9A-Z]$/), symbol: z.string().regex(/^\d{5}[0-9A-Z]\.TWO?$/),
  name: z.string(), type: z.enum(['call', 'put']), strikePrice: positive, exerciseRatio: positive,
  expiryDate: date, lastTradingDate: date, issuer: z.string().nullable(), market: z.enum(['TWSE', 'TPEx']),
}).refine(row => row.symbol === row.code + (row.market === 'TWSE' ? '.TW' : '.TWO') && row.lastTradingDate <= row.expiryDate);
export const warrantFileSchema = z.object({
  version: z.literal(1), underlying: z.string().regex(underlyingPattern), asOf: z.object({ TWSE: date, TPEx: date }),
  warrants: z.array(warrant),
}).refine(file => new Set(file.warrants.map(row => row.symbol)).size === file.warrants.length);
export type Warrant = z.infer<typeof warrant>;
export type WarrantFile = z.infer<typeof warrantFileSchema>;
const timestamp = z.number().int().positive().max(253_402_300_799);
const bookPrice = z.number().nonnegative().nullable().transform(value => value || null);
const levels = z.object({
  bid: bookPrice, ask: bookPrice,
  bidSize: z.number().finite().nonnegative().nullable(), askSize: z.number().finite().nonnegative().nullable(),
}).transform(book => ({ ...book, bidSize: book.bid === null ? null : book.bidSize, askSize: book.ask === null ? null : book.askSize }));
const quote = z.object({
  status: z.enum(['available', 'no_book', 'no_quote', 'stale', 'source_unavailable']),
  quoteTime: timestamp.nullable(),
  closeCandidate: levels.optional(),
  // Older proxies omit the reason; a new reason must not discard the rest of a batch.
  reason: z.enum(['timeout', 'http_error', 'parse_error', 'queue_timeout', 'network_error']).optional().catch(undefined),
  errorScope: z.literal('row').optional().catch(undefined),
}).and(levels);
export const warrantQuotesSchema = z.object({
  asOf: timestamp, source: z.literal('twse-mis'), session: z.enum(['regular', 'closed']),
  results: z.record(z.string(), quote),
});
export type WarrantQuote = z.infer<typeof quote>;
export type WarrantQuotes = z.infer<typeof warrantQuotesSchema>;
export type WarrantQuoteSample = { book: WarrantQuote; session: WarrantQuotes['session']; asOf: number };

const warrantQuoteEnvelope = warrantQuotesSchema.extend({ results: z.record(z.string(), z.unknown()) });

/** Validate independently: an unexpected source row must not erase the verified books in its batch. */
export function decodeWarrantQuoteBatch(payload: unknown, symbols: readonly string[]): WarrantQuotes {
  const envelope = warrantQuoteEnvelope.parse(payload);
  const results: Record<string, WarrantQuote> = Object.fromEntries(symbols.flatMap(symbol => {
    if (!Object.hasOwn(envelope.results, symbol)) return [];
    const raw = envelope.results[symbol];
    const parsed = quote.safeParse(raw);
    // A producer-declared outage stays hard even if its book was malformed.
    const declaredUnavailable = raw !== null && typeof raw === 'object' && 'status' in raw && raw.status === 'source_unavailable';
    const book: WarrantQuote = parsed.success ? parsed.data : {
      status: 'source_unavailable', reason: 'parse_error',
      ...(!declaredUnavailable ? { errorScope: 'row' as const } : {}),
      quoteTime: null, bid: null, bidSize: null, ask: null, askSize: null,
    };
    return [[symbol, book]];
  }));
  return { ...envelope, results };
}

export function waitForWarrantRefresh(delay: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return Promise.reject(signal.reason);
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', abort);
      resolve();
    }, delay);
    signal.addEventListener('abort', abort, { once: true });
  });
}
export async function loadWarrants(symbol: string, signal: AbortSignal): Promise<WarrantFile | null> {
  if (!underlyingPattern.test(symbol)) throw new Error('請選擇台灣標的代號');
  const response = await fetch(new URL(`warrants/${encodeURIComponent(symbol)}.json`, reportUrl()), { cache: 'no-cache', signal });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`權證清單載入失敗（HTTP ${response.status}）`);
  const file = warrantFileSchema.parse(await response.json());
  if (file.underlying !== symbol) throw new Error('權證清單標的不符');
  return file;
}
export async function loadWarrantQuotes(symbols: string[], signal: AbortSignal): Promise<WarrantQuotes> {
  const proxy = defaultMarketProxyUrl();
  if (!proxy) throw new Error('行情代理尚未設定');
  if (!symbols.length || symbols.length > WARRANT_BATCH) throw new Error('無效的權證批次');
  while (nextRequestAt > Date.now()) await waitForWarrantRefresh(nextRequestAt - Date.now(), signal);
  if (signal.aborted) throw signal.reason;
  nextRequestAt = Date.now() + REQUEST_GAP_MS;
  const url = new URL(proxy, location.href);
  url.searchParams.set('warrantQuotes', symbols.join(','));
  url.searchParams.set('limit', String(WARRANT_BATCH));
  const response = await marketProxyAccess.fetch(fetch, url.href, { signal, cache: 'no-store', headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error(`報價載入失敗（HTTP ${response.status}）`);
  return decodeWarrantQuoteBatch(await response.json(), symbols);
}

// Never guess Friday or a holiday from a weekday alone. Without a
// calendar retain the original same-day-only rule.
function latestWarrantClose(now: number, today: string, calendar: typeof marketCalendar) {
  const current = calendar.session(taiwanProfile, now);
  if (current === undefined) return marketDateTime(today, taiwanProfile.sessionCloseMinutes, taiwanProfile);
  if (current && now >= current.open * 1000) return now >= current.close * 1000 ? current.close : null;
  const previous = calendar.recentSessions('TW', today, 2, new Set()).filter(day => day < today).at(-1);
  return previous ? calendar.sessionForDate('TW', previous)?.close : null;
}

/** A large scan can outlast a book's MIS freshness window before the last batch finishes. */
export function currentWarrantQuotes(samples: Record<string, WarrantQuoteSample>, now: number, calendar = marketCalendar): Record<string, WarrantQuote & { snapshot?: boolean }> {
  const today = warrantDate(now);
  const midnight = marketDateTime(today, 0, taiwanProfile);
  const close = latestWarrantClose(now, today, calendar);
  return Object.fromEntries(Object.entries(samples).map(([symbol, { book, session, asOf }]) => {
    const time = book.quoteTime;
    // Holiday weekdays can look regular to the proxy. The calendar, not
    // the proxy's weekday heuristic, decides when a prior close expires.
    if (book.status === 'stale' && book.closeCandidate && time !== null && time === close && time <= asOf && time < midnight
      && (book.closeCandidate.bid !== null || book.closeCandidate.ask !== null)) {
      return [symbol, { ...book.closeCandidate, quoteTime: time, status: 'available', snapshot: true }];
    }
    let status = book.status;
    if (status === 'available') {
      if (time === null || time > asOf || (book.bid === null && book.ask === null)) status = 'no_quote';
      else if (session === 'closed' && time !== close) status = 'stale';
      else if (session === 'regular' && (time < midnight || time >= midnight + 86_400 || now / 1000 - time > QUOTE_MAX_AGE)) status = 'stale';
    }
    if (status === 'available') return [symbol, session === 'closed' ? { ...book, snapshot: true } : book];
    return [symbol, { status, ...(status === 'source_unavailable' && book.reason ? { reason: book.reason } : {}), quoteTime: time, bid: null, ask: null, bidSize: null, askSize: null }];
  }));
}

export function spreadAmount(value: WarrantQuote | undefined): number | null {
  if (value?.status !== 'available' || value.bid === null || value.ask === null
    || !Number.isFinite(value.bid) || !Number.isFinite(value.ask) || value.bid <= 0 || value.ask < value.bid) return null;
  return value.ask - value.bid;
}

export function spreadPercent(value: WarrantQuote | undefined): number | null {
  const amount = spreadAmount(value);
  return amount === null || value?.bid == null || value.ask === null ? null : amount / ((value.ask + value.bid) / 2) * 100;
}
// A spread above 20% of the midpoint is shown, but not ranked as normally comparable.
export const WARRANT_WIDE_SPREAD_PERCENT = 20;
export function warrantBookKind(value: WarrantQuote | undefined): 'two-sided' | 'one-sided' | 'none' {
  if (value?.status !== 'available') return 'none';
  const sides = Number((value.bid ?? 0) > 0) + Number((value.ask ?? 0) > 0);
  return sides === 2 ? 'two-sided' : sides === 1 ? 'one-sided' : 'none';
}

export function warrantSpreadIsAbnormal(book: WarrantQuote | undefined) {
  if (warrantBookKind(book) !== 'two-sided') return false;
  const spread = spreadPercent(book);
  // Quote decimals can translate to 20.000000000000007 for an exact 20% spread.
  return spread === null || spread - WARRANT_WIDE_SPREAD_PERCENT > 1e-9;
}

export function warrantBookSummary(books: readonly WarrantQuote[]) {
  const result = { twoSided: 0, oneSided: 0, abnormal: 0, comparable: 0 };
  for (const book of books) {
    const kind = warrantBookKind(book);
    if (kind === 'one-sided') result.oneSided++;
    if (kind !== 'two-sided') continue;
    result.twoSided++;
    if (warrantSpreadIsAbnormal(book)) result.abnormal++;
    else result.comparable++;
  }
  return result;
}

export function filterWarrants(rows: Warrant[], type: '' | 'call' | 'put', from: string, to: string, today: string): Warrant[] {
  return rows.filter(row => row.lastTradingDate >= today && (!type || row.type === type)
    && (!from || row.expiryDate >= from) && (!to || row.expiryDate <= to));
}
export type WarrantSort = 'spread-percent' | 'spread-amount' | 'trading-end-asc' | 'trading-end-desc' | 'symbol';

export function sortWarrants(rows: Warrant[], quotes: Record<string, WarrantQuote>, sort: WarrantSort = 'spread-percent'): Warrant[] {
  const quality = (book: WarrantQuote | undefined) => {
    const spread = sort === 'spread-amount' ? spreadAmount(book) : spreadPercent(book);
    if (warrantSpreadIsAbnormal(book)) return [1, spread ?? Infinity] as const;
    if (spread !== null) return [0, spread] as const;
    return [warrantBookKind(book) === 'one-sided' ? 2 : 3, Infinity] as const;
  };
  return [...rows].sort((a, b) => {
    const tie = a.symbol.localeCompare(b.symbol);
    if (sort === 'symbol') return tie;
    if (sort === 'trading-end-asc') return a.lastTradingDate.localeCompare(b.lastTradingDate) || tie;
    if (sort === 'trading-end-desc') return b.lastTradingDate.localeCompare(a.lastTradingDate) || tie;
    const [qa, sa] = quality(quotes[a.symbol]), [qb, sb] = quality(quotes[b.symbol]);
    return qa - qb || sa - sb || tie;
  });
}

/** A quote-based filter only matches confirmed comparable books; it never requests new quotes. */
export function filterWarrantSpreads(rows: Warrant[], quotes: Record<string, WarrantQuote>, ceiling: number | null): Warrant[] {
  if (ceiling === null) return rows;
  return rows.filter(row => {
    const book = quotes[row.symbol];
    const spread = spreadPercent(book);
    return spread !== null && !warrantSpreadIsAbnormal(book) && spread - ceiling <= 1e-9;
  });
}

export function warrantMoneyness(underlyingPrice: number | null, strike: number | null, type: Warrant['type']): number | null {
  if (underlyingPrice === null || strike === null || !Number.isFinite(underlyingPrice) || !Number.isFinite(strike)
    || underlyingPrice <= 0 || strike <= 0) return null;
  return (type === 'call' ? 1 : -1) * (underlyingPrice - strike) / strike * 100;
}

export function warrantCandidates(rows: readonly Warrant[], options: {
  price: number | null; maxDistance: number | null; minimum: number | null; today: string; includeToday?: boolean;
}, calendar = marketCalendar) {
  const days = new Map<string, number | null>();
  const included: Warrant[] = [];
  const confirmedMinimum = new Map<string, number>();
  const includeToday = options.includeToday ?? true;
  const validTo = calendar.validThrough;
  const throughValidTo = validTo && warrantDaysThrough(validTo, options.today, calendar, includeToday);
  let unknownDays = 0, unknownStrike = 0;
  for (const row of rows) {
    if (!days.has(row.lastTradingDate)) days.set(row.lastTradingDate, warrantTradingDays(row.lastTradingDate, options.today, calendar, includeToday));
    const remaining = days.get(row.lastTradingDate) ?? null;
    const lowerBound = remaining === null && validTo && row.lastTradingDate > validTo
      && calendarDateMs(row.lastTradingDate) !== null && typeof throughValidTo === 'number' && throughValidTo > 0 ? throughValidTo : null;
    if (lowerBound !== null) confirmedMinimum.set(row.lastTradingDate, lowerBound);
    if (options.minimum && remaining === null && (lowerBound === null || lowerBound < options.minimum)) { unknownDays++; continue; }
    if (options.minimum && remaining !== null && remaining < options.minimum) continue;
    const distance = warrantMoneyness(options.price, row.strikePrice, row.type);
    if (options.price !== null && options.maxDistance !== null) {
      if (distance === null) { unknownStrike++; continue; }
      if (Math.abs(distance) - options.maxDistance > 1e-9) continue;
    }
    included.push(row);
  }
  const nearest = (row: Warrant) => Math.abs(warrantMoneyness(options.price, row.strikePrice, row.type) ?? Infinity);
  const counted = (date: string) => days.get(date) ?? confirmedMinimum.get(date) ?? -1;
  const targets = [...included].sort((a, b) => nearest(a) - nearest(b)
    || counted(b.lastTradingDate) - counted(a.lastTradingDate) || a.symbol.localeCompare(b.symbol)).slice(0, WARRANT_GROUP_MAX);
  return { included, targets, days, confirmedMinimum, unknownDays, unknownStrike };
}

export function warrantQuoteScope(filtered: Warrant[], offset: number) {
  const pages = Math.ceil(filtered.length / WARRANT_PAGE_SIZE);
  const page = Math.max(0, Math.min(offset, pages - 1));
  return { page, pages };
}
