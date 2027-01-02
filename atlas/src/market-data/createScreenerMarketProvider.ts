import { getStorageContextKey } from '../auth/storage';
import { CachedMarketDataProvider, type CachedMarketDataOptions } from './CachedMarketDataProvider';
import { EdgeYahooProvider, VolumeAccessUnavailable, defaultMarketProxyUrl } from './EdgeYahooProvider';
import {
  normalizeSymbol,
  type BarResult,
  type CorporateEventsResult,
  type MarketDataProvider,
  type MarketRange,
  type Quote,
  type Timeframe,
} from './MarketDataProvider';
import { StaticSeriesProvider, defaultReportBase } from './StaticSeriesProvider';
import { supportsTwIndexRealtime } from './twRealtime';
import { usableBarResult } from './KlineIntegrity';
import { WorldAssetProvider } from './WorldAssetProvider';
import { worldAssetFor } from './worldAssets';
import { ArchiveFirstProvider } from './ArchiveFirstProvider';
import { KlineArchive, klineArchive, type ArchiveOptions } from './KlineArchive';
import type { MarketProxyAccess } from './marketProxyAccess';

export interface ScreenerMarketProviderOptions {
  archive?: false | ArchiveOptions;
  /** Supabase `market-chart` function URL; default `import.meta.env.VITE_MARKET_PROXY_URL`. */
  proxyUrl?: string;
  /** Report root holding `series/`; default `${BASE_URL}../report/` (→ /my-stock-screener/report/). */
  reportBase?: string;
  /**
   * Wrap the router in the existing IndexedDB `CachedMarketDataProvider` (60 s TTL, stale fallback when
   * the network is down). Default true; pass false in tests or options to tune it.
   */
  cache?: boolean | CachedMarketDataOptions;
  fetcher?: typeof fetch;
  now?: () => number;
  /** market-chart login/quota gate (sends `X-Atlas-Token`); default the site-wide `marketProxyAccess`. */
  access?: MarketProxyAccess;
}

/**
 * Routes symbols listed in the report's `series/index.json` (e.g. ^TWOII from TPEx) to
 * `StaticSeriesProvider`; every other symbol goes to the live `EdgeYahooProvider`.
 */
export class ScreenerMarketRouter implements MarketDataProvider {
  readonly id = 'screener';
  readonly cacheVersion = 'screener-v1';
  readonly supportedTimeframes = ['5m', '15m', '30m', '1H', '1D', '1W', '1M'] as const;
  readonly capabilities = { corporateEvents: 'available' } as const;

  constructor(
    readonly live: EdgeYahooProvider,
    readonly series: StaticSeriesProvider,
    readonly assets = new WorldAssetProvider(),
  ) {}

  /** The provider that serves this symbol. */
  async route(symbol: string, signal?: AbortSignal): Promise<MarketDataProvider> {
    const normalized = normalizeSymbol(symbol);
    if (worldAssetFor(normalized)) return this.assets;
    return (await this.series.hasSymbol(normalized, signal)) ? this.series : this.live;
  }

  async getBars(symbol: string, timeframe: Timeframe, range?: MarketRange, signal?: AbortSignal): Promise<BarResult> {
    return usableBarResult(await (await this.route(symbol, signal)).getBars(symbol, timeframe, range, signal), symbol, timeframe);
  }

  async getQuote(symbol: string, signal?: AbortSignal): Promise<Quote> {
    return (await this.route(symbol, signal)).getQuote(symbol, signal);
  }

  async refreshBars(symbol: string, timeframe: Timeframe, signal?: AbortSignal): Promise<BarResult> {
    const provider = await this.route(symbol, signal) as EdgeYahooProvider | StaticSeriesProvider | WorldAssetProvider;
    return usableBarResult(await provider.refreshBars(symbol, timeframe, signal), symbol, timeframe);
  }

  async getCorporateEvents(symbol: string, range?: MarketRange, signal?: AbortSignal): Promise<CorporateEventsResult> {
    const provider = await this.route(symbol, signal);
    return provider.getCorporateEvents
      ? provider.getCorporateEvents(symbol, range, signal)
      : { status: 'unavailable', events: [], source: `${provider.id} provider does not provide corporate events` };
  }

  /** Static official series offer 1D/1W/1M only, so the UI disables intraday buttons for them. */
  async getSymbolTimeframes(symbol: string, signal?: AbortSignal): Promise<readonly Timeframe[]> {
    const provider = await this.route(symbol, signal);
    return provider === this.series ? this.series.getSymbolTimeframes() : provider === this.assets ? this.assets.getSymbolTimeframes() : this.supportedTimeframes;
  }
}

/** Builds the screener's market provider: live Yahoo via Supabase + official static series, cached. */
export function createScreenerMarketProvider(options: ScreenerMarketProviderOptions = {}): MarketDataProvider {
  const shared = { ...(options.fetcher ? { fetcher: options.fetcher } : {}), ...(options.now ? { now: options.now } : {}) };
  const router = new ScreenerMarketRouter(
    new EdgeYahooProvider(options.proxyUrl ?? defaultMarketProxyUrl(), { ...shared, ...(options.access ? { access: options.access } : {}) }),
    new StaticSeriesProvider(options.reportBase ?? defaultReportBase(), shared),
    new WorldAssetProvider(options.reportBase, options.fetcher),
  );
  const provider = options.archive === false ? router : new ArchiveFirstProvider(router,
    options.archive || options.fetcher || options.now ? new KlineArchive({ ...shared, ...options.archive }) : klineArchive(), router.live);
  const publicProvider: MarketDataProvider = options.cache === false ? provider :
    new CachedMarketDataProvider(provider, options.cache === true || options.cache === undefined ? {} : options.cache);
  // Not a cache miss in the public namespace: the private capability never enters it, not even on fallback.
  const timeframes = publicProvider.getSymbolTimeframes?.bind(publicProvider);
  // The public static TPEx source remains daily-only. The private workspace also has native intraday reads.
  publicProvider.onTwIndexDenied = listener => router.live.onTwIndexDenied(listener);
  publicProvider.getSymbolTimeframes = async (symbol, signal) => {
    if (symbol === '^TWII') return router.supportedTimeframes;
    if (symbol !== '^TWOII') return timeframes?.(symbol,signal) ?? publicProvider.supportedTimeframes;
    try {
      await publicProvider.verifyTwVolumeAccess!(symbol,signal ?? new AbortController().signal);
      signal?.throwIfAborted();
      return router.supportedTimeframes;
    } catch (error) {
      signal?.throwIfAborted();
      // Only an answered refusal is a daily-only account; a dropped connection proves nothing.
      if (!(error instanceof VolumeAccessUnavailable && error.confirmed)) throw error;
      return router.series.getSymbolTimeframes();
    }
  };
  publicProvider.getTwChartBars = async (symbol, tf, signal) => {
    const context = getStorageContextKey();
    if (!supportsTwIndexRealtime(symbol,tf) && await router.route(symbol, signal) !== router.live) return publicProvider.getBars(symbol, tf, undefined, signal);
    const result = await router.live.getTwChartBars(symbol, tf, signal);
    if (context !== getStorageContextKey()) throw new DOMException('Account changed', 'AbortError');
    return usableBarResult(result, symbol, tf);
  };
  publicProvider.getTwVolumeEvidence = async (symbol, signal) => {
    const context = getStorageContextKey();
    const read = await router.live.getTwVolumeEvidence(symbol,signal);
    if (context !== getStorageContextKey()) throw new DOMException('Account changed','AbortError');
    return read;
  };
  publicProvider.verifyTwVolumeAccess = async (symbol, signal) => {
    const context = getStorageContextKey();
    await router.live.verifyTwVolumeAccess(symbol, signal);
    if (context !== getStorageContextKey()) throw new DOMException('Account changed', 'AbortError');
  };
  publicProvider.getUsVolumeHistory = async (symbol, signal) => {
    const context = getStorageContextKey();
    const read = await router.live.getUsVolumeHistory(symbol,signal);
    if (context !== getStorageContextKey()) throw new DOMException('Account changed','AbortError');
    return read;
  };
  publicProvider.getUsDailyVolume = async (symbol, signal) => {
    const context = getStorageContextKey();
    const read = await router.live.getBars(symbol,'1D',undefined,signal);
    if (context !== getStorageContextKey()) throw new DOMException('Account changed','AbortError');
    return read.nativeDailyVolumeReceipt;
  };
  return publicProvider;
}
