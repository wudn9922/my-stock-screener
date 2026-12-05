/**
 * The site's single integration point with the data layer (market data, symbol directory,
 * valuation). Pages and the chart workspace import from here only.
 */
import { createScreenerMarketProvider } from '../market-data/createScreenerMarketProvider';
import { loadSymbolDirectory, loadSymbolCatalog, searchSymbols } from '../market-data/SymbolCatalog';
import type { Bar, BarResult, MarketDataProvider } from '../market-data/MarketDataProvider';
import { isGlobalArchivedIndex, klineArchive } from '../market-data/KlineArchive';
import { worldAssetFor } from '../market-data/worldAssets';

export interface StockSearchEntry {
  symbol: string;
  name: string;
  exchange: string;
  market: 'TW' | 'US';
}

let provider: MarketDataProvider | null = null;
/** Delayed market data for any Taiwan/US stock or index (shared by pages and the chart). */
export function marketProvider(): MarketDataProvider {
  provider ??= createScreenerMarketProvider();
  return provider;
}

const dailyRequests = new Map<string, Promise<BarResult>>();
/** Share pending overview/analysis reads; the market provider owns result freshness and retries. */
export function getDailyBarResult(symbol: string): Promise<BarResult> {
  const pending = dailyRequests.get(symbol);
  if (pending) return pending;
  const request = marketProvider().getBars(symbol, '1D');
  dailyRequests.set(symbol, request);
  const forget = () => {
    if (dailyRequests.get(symbol) === request) dailyRequests.delete(symbol);
  };
  // Discard both successes and failures here. Keeping even a successful
  // promise would pin an offline fallback or pre-close bar beyond the provider TTL.
  void request.then(forget, forget);
  return request;
}

/** Daily bars for overviews, sharing the same in-flight request as analysis. */
export function getDailyBars(symbol: string): Promise<Bar[]> {
  return getDailyBarResult(symbol).then((result) => result.bars);
}

/** Public date-keyed history for the overseas index comparator, separate from workspace chart candles. */
export async function getWorldIndexHistory(symbol: string): Promise<{ bars: Bar[]; archiveDate?: string }> {
  if (isGlobalArchivedIndex(symbol)) {
    const now = new Date();
    // The longest view is 1Y. One additional month preserves a reference close
    // across market holidays, with no need for the full permanent history.
    const from = Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - 13, 1) / 1000;
    const to = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()) / 1000;
    try {
      const result = await klineArchive().getGlobalIndexDaily(symbol, { from, to });
      if (result?.archive) return { bars: result.bars, archiveDate: result.archive.lastDate };
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') throw error;
    }
  }
  return { bars: await getDailyBars(symbol) };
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

export async function searchStocks(query: string, limit = 20): Promise<StockSearchEntry[]> {
  await loadSymbolDirectory();
  return searchSymbols(query, limit).map((entry) => ({
    symbol: entry.symbol,
    name: entry.name,
    exchange: entry.exchange,
    market: entry.market,
  }));
}

/** Warms the directory so the first keystroke has results. Failures are silent. */
export function preloadSymbolDirectory(): void {
  void Promise.resolve()
    .then(() => loadSymbolDirectory())
    .catch(() => undefined);
}

/** Public symbol metadata only; portfolio quantities/costs never enter the provider layer. */
export async function getHoldingsSymbolDirectory() {
  const [directory, catalog] = await Promise.all([loadSymbolDirectory().catch(() => null), loadSymbolCatalog().catch(() => [])]);
  const entries = new Map((directory?.entries ?? []).map(entry => [entry.symbol, { symbol: entry.symbol, name: entry.name, market: entry.market, etf: false }]));
  for (const entry of catalog) entries.set(entry.symbol, { symbol: entry.symbol, name: entry.name, market: 'TW', etf: entry.kind === 'etf' });
  return [...entries.values()];
}

export { getPeFigures, getScreenerPeFigures, screenerPeValue, type PeFigures, type ScreenerPeFigures } from '../fundamentals/peFigures';
