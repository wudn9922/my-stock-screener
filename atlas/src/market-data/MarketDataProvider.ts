import type { WorldAsset } from '../report/research';
import type { IndexObservation } from './foreignIndex';
import {
  CANONICAL_SYMBOL_REGEX,
  MAINLAND_UNSUPPORTED_MESSAGE,
  unsupportedMainlandSymbol,
  getMarketProfile,
  isCanonicalSymbol,
  calendarPeriodStart,
  marketProfileSchema,
  sessionDate,
  isSessionCloseObservation,
  SESSION_CLOSE_SOURCE_QUALIFIER,
  type MarketProfile,
} from './MarketProfile';

import type { Timeframe } from './Timeframes';
export { timeframes, intervalSeconds, type Timeframe } from './Timeframes';
export type { MarketProfile } from './MarketProfile';
export { CANONICAL_SYMBOL_REGEX, getMarketProfile, isCanonicalSymbol, calendarPeriodStart, marketProfileSchema, sessionDate, isSessionCloseObservation, SESSION_CLOSE_SOURCE_QUALIFIER };
/** Kept as a source-compatible alias for callers that used the former roadmap type. */
export type PlannedTimeframe = Timeframe;
export type DataState = 'simulated' | 'delayed' | 'live';
export type CacheStatus = 'fresh' | 'cached' | 'stale';
export interface MarketRange {
  from?: number;
  to?: number;
}
export interface Bar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  /** Archived TW stock session: an observed flat zero-share placeholder, not missing volume. */
  noTrade?: true;
  /** Display uses a zero sentinel; the underlying archive value was absent. */
  volumeUnknown?: true;
  /** Unchanged native volume; the only completed bucket that could explain a session discrepancy. */
  volumeSuspect?: true;
}
export interface Quote {
  /** Optional affirmative exchange/vendor state, not inferred from flat prices or touching a price limit.
   * Must be freshly observed in this same symbol's current session by the supplying adapter. */
  tradingPause?: { reason: 'TW_LIMIT_LOCKED' | 'US_LULD_HALTED'; observedAt: number };
  /** Validated daily research manifest; neither its calendar anchor nor fetchedAt is a trade time. */
  researchSession?: Pick<WorldAsset, 'asOf' | 'status' | 'pendingClose' | 'stalledThrough' | 'marketLateAt'>;
  indexObservation?: IndexObservation;
  symbol: string;
  price: number;
  change: number;
  changePercent: number;
  /** Timestamp of the latest bar represented by this quote. */
  asOf: number;
  /** Taiwan daily fallback: this is a bar timestamp, not a vendor-reported trade. */
  dailyBucketTime?: true;
  source?: string;
  dataState?: DataState;
  retrievedAt?: number;
  cacheStatus?: CacheStatus;
  market?: MarketProfile;
  /** Source-reported regular trade time, corroborated by the same day's daily close. */
  regularSessionPrint?: { price: number; asOf: number };
  extended?: Partial<Record<'pre' | 'post', { price: number; asOf: number }>>;
}
export interface BarNormalization {
  healedDailyClose?: {
    method: 'validated-regular-market-price';
    time: number;
    quoteAsOf: number;
  };
  /** The live session's forming daily row had high/low behind its own open/close; widened to them. */
  liveBarBounds?: {
    method: 'live-session-open-close';
    time: number;
    quoteAsOf: number;
  };
  currentPeriod?: {
    method: 'daily-ohlcv';
    timeframe: '1W' | '1M';
    periodStart: number;
    firstDailyTime: number;
    lastDailyTime: number;
    dailyCount: number;
    quoteAsOf: number;
    native?: Bar;
  };
}
/** Yahoo session total observed at a known time; never a reconstructed daily volume. */
export interface YahooVolumeBound {
  symbol: string;
  date: string;
  start: number;
  asOf: number;
  shares: number;
}
export interface BarResult {
  /** Latest exchange-date row of the public, identity-checked TPEx 1D series (never a live quote). */
  officialTpexCloseDay?: string;
  /** Native 5m provider sequence, not last trade/retrieval time. Older caches safely lack this receipt. */
  nativeVolumeReceipt?: import('./volumeForecastFeed').YahooVolumeReceipt;
  /** Native daily rows for US volume calibration, never synthesized chart bars. */
  nativeDailyVolumeReceipt?: import('./volumeForecastFeed').YahooDailyVolumeReceipt;
  yahooVolumeBounds?: YahooVolumeBound[];
  /** Yahoo's declared regular window for this 5m trading date, narrowed by any known exchange close. */
  yahooVolumeSession?: { date: string; start: number; end: number };
  /** A continuous regular 5m prefix matched the same Yahoo session total at an exact cutoff. */
  yahooVolumeReconciled?: YahooVolumeBound;
  /** Server-authorized provenance of the visible Taiwan intraday chart. Never persisted on disk. */
  realtime?: import('./twRealtimeStatus').RealtimeStatus;
  indexObservation?: IndexObservation;
  /** Derived market-wide closures excluded from this projection; raw CSV stays immutable. */
  closedSessions?: string[];
  /** Read-only permanent history provenance; live failures never discard these bars. */
  archive?: { lastDate: string; status: 'archive' | 'live' | 'unavailable' | 'split'; incomplete?: boolean };
  /** Unknown volume is distinct from an observed zero for intraday comparisons. */
  missingVolumeAt?: number[];
  /** Exchange-local dates that cannot be used on either side of a same-time volume ratio. */
  volumeConflictDates?: string[];
  bars: Bar[];
  source: string;
  session: 'regular' | 'extended';
  delayed: boolean;
  adjusted: boolean;
  priceBasis?: 'split-adjusted' | 'unadjusted' | 'unknown';
  quote?: Quote;
  normalization?: BarNormalization;
  /** Retrieval time in Unix seconds (for Demo, its fixed simulation as-of). */
  asOf?: number;
  /** Explicit timestamp of the last normalized bar. */
  latestBarAt?: number;
  dataState?: DataState;
  /** Published source marked this snapshot as carried forward, independent of our local cache. */
  sourceStale?: boolean;
  /** Set by CachedMarketDataProvider; stale results always carry `stale`. */
  cacheStatus?: CacheStatus;
  market?: MarketProfile;
  /** Actual Yahoo Taiwan 13:30 close-only rows; not regular interval OHLC bars. */
  sessionCloseObservations?: number[];
  /** Source identity explicitly verified for Yahoo US regular 5m stock/ETF data. */
  yahooRegular5mIdentity?: { symbol: string; currency: 'USD'; timezone: 'America/New_York' };
  /** A verified USD quote snapshot returned as a trailing row, not a native interval candle. */
  intradayQuoteObservation?: { time: number; price: number };
}
export interface MarketDataProvider {
  /** Normalization changes must not reuse an older incompatible cache. */
  readonly cacheVersion?: string;
  readonly id: string;
  readonly supportedTimeframes: readonly Timeframe[];
  readonly capabilities?: Partial<MarketDataCapabilities>;
  getBars(
    symbol: string,
    timeframe: Timeframe,
    range?: MarketRange,
    signal?: AbortSignal,
  ): Promise<BarResult>;
  getQuote(symbol: string, signal?: AbortSignal): Promise<Quote>;
  /** Discard displayed private capabilities immediately on an index grant refusal. */
  onTwIndexDenied?(listener: () => void): () => void;
  /** Volume-only, existing Fugle grant; never cached in shared chart storage or used for prices. */
  getTwVolumeEvidence?(symbol: string, signal: AbortSignal): Promise<import('./volumeForecastFeed').TwForecastPacket>;
  /** Entitlement check only, never a vendor volume/quote request. */
  verifyTwVolumeAccess?(symbol: string, signal: AbortSignal): Promise<void>;
  /** Once-per-view optional same-source historical extension. Never used as today's bars. */
  getUsVolumeHistory?(symbol: string, signal: AbortSignal): Promise<import('./VolumeEstimator').VolumeEvidence | null>;
  /** The existing native daily provider/cache, separate from archive price and quantity merges. */
  getUsDailyVolume?(symbol: string, signal: AbortSignal): Promise<import('./volumeForecastFeed').YahooDailyVolumeReceipt | undefined>;
  /** Optional private, non-persisted intraday read. Only called from the visible chart. */
  getTwChartBars?(symbol: string, timeframe: Timeframe, signal: AbortSignal): Promise<BarResult>;
  /** Optional background extension: keeps archive periods on screen while older data loads. */
  getOlderBars?(symbol: string, timeframe: Timeframe, current: BarResult, signal?: AbortSignal): Promise<BarResult>;
  /** Explicit single-symbol refresh; bypass caches and report failure instead of returning stale data. */
  refreshBars?(symbol: string, timeframe: Timeframe, signal?: AbortSignal): Promise<BarResult>;
  getCorporateEvents?(
    symbol: string,
    range?: MarketRange,
    signal?: AbortSignal,
  ): Promise<CorporateEventsResult>;
  /** Snapshot providers can advertise per-symbol interval coverage before loading chart data. */
  getSymbolTimeframes?(symbol: string, signal?: AbortSignal): Promise<readonly Timeframe[]>;
}
export interface MarketDataCapabilities {
  corporateEvents: 'available' | 'unavailable';
}
export interface CorporateEvent {
  symbol: string;
  type: 'dividend' | 'split';
  time: number;
  /** Dividend amount or split ratio (numerator / denominator), from provider data. */
  value: number;
  source: string;
  /** Present only when the source explicitly supplies a currency. */
  currency?: string;
  /** Raw split components retained for auditability. */
  numerator?: number;
  denominator?: number;
}
export type CorporateEventsResult =
  | {
      status: 'available';
      events: CorporateEvent[];
      source: string;
      asOf: number;
      cacheStatus?: CacheStatus;
    }
  | {
      status: 'unavailable';
      events: [];
      source: string;
      asOf?: number;
      cacheStatus?: CacheStatus;
    };

export function normalizeSymbol(value: string): string {
  const symbol = value.trim().toUpperCase();
  if (unsupportedMainlandSymbol(symbol)) throw new Error(MAINLAND_UNSUPPORTED_MESSAGE);
  if (!CANONICAL_SYMBOL_REGEX.test(symbol)) throw new Error('請輸入有效的股票或指數代號（例如 NVDA、BRK-B、2330.TW、6488.TWO、^TWII）');
  return symbol;
}

export function normalizeMarketRange(range?: MarketRange): MarketRange | undefined {
  if (range === undefined) return undefined;
  if (
    (range.from !== undefined && !Number.isFinite(range.from)) ||
    (range.to !== undefined && !Number.isFinite(range.to))
  ) {
    throw new Error('Market data range must contain finite timestamps');
  }
  if (range.from !== undefined && range.to !== undefined && range.from > range.to) {
    throw new Error('Market data range is reversed');
  }
  return {
    ...(range.from !== undefined ? { from: range.from } : {}),
    ...(range.to !== undefined ? { to: range.to } : {}),
  };
}

export function filterBarsByRange(bars: readonly Bar[], range?: MarketRange): Bar[] {
  const bounds = normalizeMarketRange(range);
  if (bounds === undefined) return [...bars];
  return bars.filter(
    (bar) =>
      (bounds.from === undefined || bar.time >= bounds.from) &&
      (bounds.to === undefined || bar.time <= bounds.to),
  );
}

export { closedBars } from './MarketTiming';
