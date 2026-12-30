import { earlierSydneyDailyBars, foreignIndexDailyDate, provenSydneyDailyBars } from '../market-data/foreignIndex';
/**
 * The site's single integration point with the data layer (market data, symbol directory,
 * valuation). Pages and the chart workspace import from here only.
 */
import { createScreenerMarketProvider } from '../market-data/createScreenerMarketProvider';
import { loadSymbolDirectory, loadSymbolCatalog, searchChartSymbols, searchSymbols } from '../market-data/SymbolCatalog';
import { getStorageContextKey } from '../auth/storage';
import { DEFAULT_YAHOO_TTL_MS } from '../market-data/CachedMarketDataProvider';
import type { Bar, BarResult, MarketDataProvider } from '../market-data/MarketDataProvider';
import { isGlobalArchivedIndex, klineArchive } from '../market-data/KlineArchive';
import { worldAssetFor } from '../market-data/worldAssets';
import { marketCalendar } from '../market-data/MarketCalendar';
import { calendarDate, getMarketProfile, marketDateTime, sessionDate } from '../market-data/MarketProfile';
import { isCompleteResearchDay } from '../pages/researchClosingData';

export interface StockSearchEntry {
  symbol: string;
  name: string;
  exchange: string;
  market: 'TW' | 'US';
}

interface DailyRequest {
  request: Promise<BarResult>;
  // A pending read is shared even if its network request outlives the TTL.
  expiresAt: number;
}
const dailyRequests = new Map<string, DailyRequest>();
let dailyContext: string | undefined;
let nextSweep = 0;

function dailyKey(symbol: string): string {
  const context = getStorageContextKey();
  const now = Date.now();
  if (context !== dailyContext) {
    dailyRequests.clear();
    dailyContext = context;
  }
  if (now >= nextSweep) {
    for (const [key, entry] of dailyRequests) if (entry.expiresAt <= now) dailyRequests.delete(key);
    nextSweep = now + DEFAULT_YAHOO_TTL_MS;
  }
  // Validation belongs to the provider (and should still reject asynchronously). Keep exchange suffixes.
  return symbol.trim().toUpperCase();
}

function shareDaily(key: string, request: Promise<BarResult>): Promise<BarResult> {
  const entry = { request, expiresAt: Infinity };
  dailyRequests.set(key, entry);
  const forget = () => {
    if (dailyRequests.get(key) === entry) dailyRequests.delete(key);
  };
  void request.then(result => {
    if (dailyRequests.get(key) !== entry) return; // Superseded by a refresh or account switch.
    const now = Date.now();
    const observed = result.asOf === undefined ? now : Math.min(now, result.asOf * 1000);
    entry.expiresAt = observed + DEFAULT_YAHOO_TTL_MS;
    if (result.cacheStatus === 'stale' || !(entry.expiresAt > now)) forget();
  }, forget);
  return request;
}

let provider: MarketDataProvider | null = null;
/** Delayed market data for any Taiwan/US stock or index (shared by pages and the chart). */
export function marketProvider(): MarketDataProvider {
  if (!provider) {
    provider = createScreenerMarketProvider();
    const refresh = provider.refreshBars?.bind(provider);
    if (refresh) provider.refreshBars = (symbol, timeframe, signal) => {
      const key = dailyKey(symbol);
      dailyRequests.delete(key);
      const request = refresh(symbol, timeframe, signal);
      // Overview readers during a daily refresh must see the new request, not the old result.
      return timeframe === '1D' ? shareDaily(key, request) : request;
    };
  }
  return provider;
}

/** Share the exact result (including source metadata) while fresh, independently of IndexedDB eviction. */
export function getDailyBarResult(symbol: string): Promise<BarResult> {
  const key = dailyKey(symbol);
  const entry = dailyRequests.get(key);
  if (entry && entry.expiresAt > Date.now()) return entry.request;
  return shareDaily(key, marketProvider().getBars(key, '1D'));
}

/** Daily bars for overviews, sharing the same in-flight request as analysis. */
export function getDailyBars(symbol: string): Promise<Bar[]> {
  return getDailyBarResult(symbol).then((result) => result.bars);
}

const researchCloseReads = new Map<string, { attemptedAt: number; work: Promise<BarResult> }>();

/** Refresh a missing settled session only for a caller that needs closing research, sharing concurrent readers. */
export async function getCompletedResearchDailyResult(symbol: string, now = Date.now()): Promise<BarResult> {
  const base = await getDailyBarResult(symbol);
  const profile = getMarketProfile(symbol);
  await marketCalendar.ensure(now);
  const day = sessionDate(now / 1000, profile);
  const session = marketCalendar.sessionForDate(profile.market, day);
  const close = session?.close ?? marketDateTime(day, profile.sessionCloseMinutes, profile);
  const weekday = new Date(day).getUTCDay();
  const beforeToday = { ...base, bars: base.bars.filter(bar => calendarDate(bar.time, profile) < day) };
  if (session === null || weekday === 0 || weekday === 6 || now / 1000 < close)
    return beforeToday;
  if (isCompleteResearchDay(base, symbol, day, close)) return base;
  const last = beforeToday.bars.at(-1);
  if (!last || now / 1000 - last.time > 8 * 86400) return beforeToday;
  const knownPrior = marketCalendar.recentSessions(profile.market, day, 2, new Set()).filter(candidate => candidate < day).at(-1);
  if (knownPrior && calendarDate(last.time, profile) < knownPrior) return beforeToday;
  // Do not request an unverified view of today's forming bar repeatedly.
  const key = `${getStorageContextKey()}:${symbol}:${day}`;
  const pending = researchCloseReads.get(key);
  if (pending && now - pending.attemptedAt < DEFAULT_YAHOO_TTL_MS) return pending.work;
  const refresh = marketProvider().refreshBars?.(symbol, '1D');
  if (!refresh) return beforeToday;
  const work = refresh.then(result => isCompleteResearchDay(result, symbol, day, close) ? result : beforeToday, () => beforeToday);
  researchCloseReads.set(key, { attemptedAt: now, work });
  while (researchCloseReads.size > 160) researchCloseReads.delete(researchCloseReads.keys().next().value!);
  return work;
}

/** Public date-keyed history for the overseas index comparator, separate from workspace chart candles. */
export async function getWorldIndexHistory(symbol: string): Promise<{ bars: Bar[]; archiveDate?: string }> {
  const sydneyCalendar = symbol === '^AXJO' ? marketCalendar.ensure(Date.now()) : null;
  if (isGlobalArchivedIndex(symbol)) {
    const now = new Date();
    // The longest view is 1Y. One additional month preserves a reference close
    // across market holidays, with no need for the full permanent history.
    const from = Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - 13, 1) / 1000;
    const to = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()) / 1000;
    try {
      const result = await klineArchive().getGlobalIndexDaily(symbol, { from, to });
      if (result?.archive) {
        await sydneyCalendar;
        return { bars: result.bars, archiveDate: result.archive.lastDate };
      }
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') throw error;
    }
  }
  if (symbol !== '^AXJO') return { bars: await getDailyBars(symbol) };
  const [result] = await Promise.all([getDailyBarResult(symbol), sydneyCalendar]);
  return { bars: result.dataState !== 'simulated'
    ? earlierSydneyDailyBars(provenSydneyDailyBars(result.bars, result.indexObservation), Date.now() / 1000).filter(bar => {
      const day = foreignIndexDailyDate(symbol, bar.time);
      return day !== null && marketCalendar.sessionForDate('AU', day) !== null;
    }) : [] };
}

export function sixMonthRange(now = Date.now()) {
  const day = new Date(now), from = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth() - 6, 1));
  from.setUTCDate(Math.min(day.getUTCDate(), new Date(Date.UTC(from.getUTCFullYear(), from.getUTCMonth() + 1, 0)).getUTCDate()));
  return { from: from.getTime() / 1000 };
}
const watchlistDaily = new Map<string, Promise<BarResult>>();
let legacyDailyProvider: MarketDataProvider | undefined;
/** The original router is used only when the archive is absent, unreadable or on a different split basis. */
export function getLegacyDailyResult(symbol: string): Promise<BarResult> {
  legacyDailyProvider ??= createScreenerMarketProvider({ archive: false });
  return legacyDailyProvider.getBars(symbol, '1D');
}
/** Warrant moneyness only: a specific completed TW session in the existing public archive.
 * The archive verifies the exact symbol/exchange, index-to-CSV hash and trading-date rows.
 * Never query a private provider or promote the current forming candle for this fallback. */
export async function getWarrantArchivedClose(symbol: string, day: string, signal: AbortSignal): Promise<number | null> {
  const profile = getMarketProfile(symbol), now = Date.now();
  const session = marketCalendar.sessionForDate('TW', day);
  if (profile.market !== 'TW' || !session || session.close * 1000 > now) return null;
  // ^TWOII's archive uses UTC midnight; other TW rows use the exchange's opening timestamp.
  const from = Date.parse(day + 'T00:00:00Z') / 1000;
  const result = await klineArchive().getDaily(symbol, { from, to: from + 86_399 }, signal);
  const row = result?.bars.length === 1 ? result.bars[0] : undefined;
  return result?.archive?.status === 'archive' && !result.archive.incomplete && result.archive.lastDate === day
    && row && !row.noTrade && calendarDate(row.time, profile) === day && Number.isFinite(row.close) && row.close > 0 ? row.close : null;
}

/** Last completed close in the public archive, for a header without a live quote. Shares the chart's
 * archive files (at most two years) and never asks a private provider. */
export async function getArchivedClose(symbol: string, signal?: AbortSignal): Promise<{ day: string; close: number; changePercent: number | null } | null> {
  const result = await klineArchive().getDaily(symbol, sixMonthRange(), signal);
  // A flat no-trade row repeats an older price; it is not that day's close.
  const [last, previous] = (result?.bars ?? []).filter(bar => !bar.noTrade && bar.close > 0).slice(-2).reverse();
  return last ? { day: calendarDate(last.time, getMarketProfile(symbol)), close: last.close,
    changePercent: previous ? (last.close / previous.close - 1) * 100 : null } : null;
}

/** A current underlier print, not the quote derived from the permanent daily archive. */
export function getUnarchivedQuote(symbol: string, signal: AbortSignal) {
  legacyDailyProvider ??= createScreenerMarketProvider({ archive: false });
  return legacyDailyProvider.getQuote(symbol, signal);
}
/** Visible list histories: at most two archive year files, six months / about 126 sessions. */
export function getWatchlistDailyResult(symbol: string): Promise<BarResult> {
  const key = `${symbol}:${new Date().toISOString().slice(0, 10)}`;
  let request = watchlistDaily.get(key);
  if (!request) {
    request = (async () => {
      let archived: BarResult | null = null;
      try {
        if (!worldAssetFor(symbol)) archived = await klineArchive().getDaily(symbol, sixMonthRange());
      } catch (error) {
        // Leaving the page canceled the archive read. Keep it retryable on return.
        if (error instanceof Error && error.name === 'AbortError') throw error;
      }
      if (archived?.archive?.incomplete) archived = null;
      const result = archived ?? await getLegacyDailyResult(symbol);
      const bars = result.bars.slice(-126);
      return { ...result, bars, ...(archived ? { archive: { lastDate: new Date(bars.at(-1)!.time * 1000).toISOString().slice(0, 10), status: 'archive' as const } } : {}) };
    })();
    watchlistDaily.set(key, request);
    void request.catch(() => watchlistDaily.delete(key));
    while (watchlistDaily.size > 400) watchlistDaily.delete(watchlistDaily.keys().next().value!);
  }
  return request;
}
export function getWatchlistDailyBars(symbol: string): Promise<Bar[]> {
  return getWatchlistDailyResult(symbol).then(result => result.bars);
}

export async function searchStocks(
  query: string,
  limit = 20,
  { includeTaiwanFunds = false, onDirectory }: {
    includeTaiwanFunds?: boolean;
    onDirectory?: (entries: StockSearchEntry[]) => void;
  } = {},
): Promise<StockSearchEntry[]> {
  const mapEntry = ({ symbol, name, exchange, market }: StockSearchEntry) => ({ symbol, name, exchange, market });
  const entries = includeTaiwanFunds
    ? await searchChartSymbols(query, limit, onDirectory && (rows => onDirectory(rows.map(mapEntry))))
    : await loadSymbolDirectory().then(() => searchSymbols(query, limit));
  return entries.map(mapEntry);
}

/** US tickers in the full-market directory; empty when only the Taiwan fallback catalog loaded. */
export async function listedUsSymbols(): Promise<ReadonlySet<string>> {
  const directory = await loadSymbolDirectory();
  return new Set(directory.source === 'directory'
    ? directory.entries.filter((entry) => entry.market === 'US').map((entry) => entry.symbol.toUpperCase())
    : []);
}

/** Search pickers for financial statements must never supplement their stock-only catalog with funds. */
export async function recentSearchDirectory(includeTaiwanFunds: boolean) {
  return includeTaiwanFunds ? getHoldingsSymbolDirectory() : (await loadSymbolDirectory()).entries;
}

/** Public symbol metadata only; portfolio quantities/costs never enter the provider layer. */
export async function getHoldingsSymbolDirectory() {
  const [directory, catalog] = await Promise.all([loadSymbolDirectory().catch(() => null), loadSymbolCatalog().catch(() => [])]);
  const entries = new Map((directory?.entries ?? []).map(entry => [entry.symbol, { symbol: entry.symbol, name: entry.name, market: entry.market, etf: false }]));
  for (const entry of catalog) entries.set(entry.symbol, { symbol: entry.symbol, name: entry.name, market: 'TW', etf: entry.kind === 'etf' });
  return [...entries.values()];
}

/** Full symbols for bare Taiwan codes, ETFs included (the search directory lists common shares only). */
export async function resolveTaiwanCodes(codes: readonly string[]): Promise<Map<string, string>> {
  const directory = (await getHoldingsSymbolDirectory()).filter((entry) => entry.market === 'TW');
  if (!directory.length) throw new Error('股票名單暫時無法讀取，請加上 .TW 或 .TWO 再試。');
  return new Map(codes.map((code) => {
    const matches = directory.filter((entry) => entry.symbol.split('.')[0] === code);
    if (matches.length === 1) return [code, matches[0]!.symbol];
    throw new Error(matches.length
      ? `代號 ${code} 對應多個市場，請選擇 ${matches.map((entry) => entry.symbol).sort().join(' 或 ')}。`
      : `查無台股代號 ${code}，請加上 .TW 或 .TWO 後綴。`);
  }));
}

export { getPeFigures, getScreenerPeFigures, screenerPeValue, type PeFigures, type ScreenerPeFigures } from '../fundamentals/peFigures';
