import { z } from 'zod';
import { marketCalendar } from '../market-data/MarketCalendar';
import { reportUrl } from './loadReport';
import { defaultMarketProxyUrl } from '../market-data/EdgeYahooProvider';
import { marketProxyAccess } from '../market-data/marketProxyAccess';
import { getMarketProfile, marketDateTime, sessionDate } from '../market-data/MarketProfile';

export const WARRANT_BATCH = 20;
// Use the existing ten-batch refresh budget for a complete ranking. A larger
// list stays navigable, but only one stable code-ordered page is ever quoted.
export const WARRANT_GROUP_MAX = WARRANT_BATCH * 10;
// W4 serializes upstream batches with a 1 s gap. A 4 s client gap leaves room under
// the ordinary user's shared 200 requests per ten minutes, including after a filter change.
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

/** Count official sessions inclusively from the Taipei date through the last trading date. */
export function warrantTradingDays(lastTradingDate: string, today: string, calendar = marketCalendar): number | null {
  const last = calendarDateMs(lastTradingDate);
  const first = calendarDateMs(today);
  if (last === null || first === null || last < first || calendar.sessionForDate('TW', today) === undefined
    || calendar.sessionForDate('TW', lastTradingDate) === undefined) return null;
  return calendar.recentSessions('TW', lastTradingDate, (last - first) / 86_400_000 + 1, new Set())
    .filter(day => day >= today).length;
}

/** A provider's release date is not the fetch time or proof of current listing coverage. */
export function warrantMasterNeedsUpdate(asOf: { TWSE: string; TPEx: string }, now: number, calendar = marketCalendar): boolean {
  const today = warrantDate(now);
  const cutoff = calendar.recentSessions('TW', today, 2, new Set()).filter(day => {
    const session = calendar.sessionForDate('TW', day);
    return session && now >= session.close * 1000;
  }).at(-1);
  return cutoff != null && (asOf.TWSE < cutoff || asOf.TPEx < cutoff);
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
}).and(levels);
export const warrantQuotesSchema = z.object({
  asOf: timestamp, source: z.literal('twse-mis'), session: z.enum(['regular', 'closed']),
  results: z.record(z.string(), quote),
});
export type WarrantQuote = z.infer<typeof quote>;
export type WarrantQuotes = z.infer<typeof warrantQuotesSchema>;
export type WarrantQuoteSample = { book: WarrantQuote; session: WarrantQuotes['session']; asOf: number };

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
  const response = await marketProxyAccess.fetch(fetch, url.href, { signal, cache: 'no-store', headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error(`報價載入失敗（HTTP ${response.status}）`);
  const result = warrantQuotesSchema.parse(await response.json());
  // An unsolicited result cannot change the rows being compared.
  return { ...result, results: Object.fromEntries(symbols.flatMap(symbol => result.results[symbol] ? [[symbol, result.results[symbol]!]] : [])) };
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

export function spreadPercent(value: WarrantQuote | undefined): number | null {
  if (value?.status !== 'available' || value.bid === null || value.ask === null || value.bid <= 0 || value.ask < value.bid) return null;
  const mid = (value.ask + value.bid) / 2;
  return mid > 0 ? (value.ask - value.bid) / mid * 100 : null;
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
export function sortWarrants(rows: Warrant[], quotes: Record<string, WarrantQuote>): Warrant[] {
  const quality = (book: WarrantQuote | undefined): [number, number] => {
    const spread = spreadPercent(book);
    if (warrantSpreadIsAbnormal(book)) return [2, spread ?? Infinity];
    if (spread !== null) return [0, spread];
    return [1, 0];
  };
  return [...rows].sort((a,b) => {
    const [qualityA, spreadA] = quality(quotes[a.symbol]);
    const [qualityB, spreadB] = quality(quotes[b.symbol]);
    return qualityA - qualityB || spreadA - spreadB || a.symbol.localeCompare(b.symbol);
  });
}

export function warrantQuoteScope(filtered: Warrant[], offset: number) {
  const pages = Math.ceil(filtered.length / WARRANT_BATCH);
  const page = Math.max(0, Math.min(offset, pages - 1));
  const pageOnly = filtered.length > WARRANT_GROUP_MAX;
  // Membership is decided without quotes: quote arrival, expiry or reordering
  // within a large page can never pull in another page or trigger more requests.
  const targets = pageOnly
    ? [...filtered].sort((a, b) => a.symbol.localeCompare(b.symbol)).slice(page * WARRANT_BATCH, (page + 1) * WARRANT_BATCH)
    : filtered;
  return { page, pages, pageOnly, targets };
}
