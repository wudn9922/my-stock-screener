import { rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from './optionalArtifact';
import { z } from 'zod';
import { reportUrl } from './loadReport';
import { maOddsSchema } from './maBreakoutOdds';
import { worldAssetFor } from '../market-data/worldAssets';
import { isIndexSymbol } from '../market-data/MarketProfile';

/**
 * Recommended moving averages (`report/ma-selector/<symbol>.json`), intended to refresh per stock every three months through the my-stock-screener
 * workflow `ma-recommendations.yml`, which runs ma-selector's `scripts/build_recommendations.py`. The selection rules
 * live in the ma-selector repository (production SMA selector); Atlas only reads and displays the result.
 */

/** Indices and commodities ma-selector also covers (its INSTRUMENTS list); their files use ma-selector's ticker. */
const INDEX_TICKERS: ReadonlySet<string> = new Set(['^TWII', '^TWOII', '^DJI', '^GSPC', '^IXIC', '^NDX', '^SOX', '^RUT', '^N225', '^KS11', '^HSI',
  '000001.SS', '^GDAXI', '^FTSE', '^FCHI']);
const ASSET_TICKERS: Readonly<Record<string, string>> = { gold: 'GC=F', silver: 'SI=F', copper: 'HG=F', wti: 'CL=F', brent: 'BZ=F', gas: 'NG=F', btcusdt: 'BTC-USD' };

/** ma-selector's ticker for a chart symbol; null for an index, currency or asset it does not cover. */
export function maSelectorTicker(symbol: string): string | null {
  const asset = worldAssetFor(symbol);
  if (asset) return ASSET_TICKERS[asset.id] ?? null;
  const upper = symbol.toUpperCase();
  return INDEX_TICKERS.has(upper) ? upper : isIndexSymbol(symbol) ? null : symbol;
}
/** What a non-stock symbol is called on the card; null for stocks. */
export function maInstrumentKind(symbol: string): '指數' | '商品' | '加密貨幣' | null {
  const asset = worldAssetFor(symbol);
  return asset ? (asset.id === 'btcusdt' ? '加密貨幣' : '商品') : INDEX_TICKERS.has(symbol.toUpperCase()) || isIndexSymbol(symbol) ? '指數' : null;
}

/** The Streamlit app with the full candidate tables, charts and backtests. */
export const MA_SELECTOR_URL: string = import.meta.env?.VITE_MA_SELECTOR_URL || 'https://ma-selector-hfz29vjvvcgnnvatmo5ac3.streamlit.app/';
export const maSelectorLink = (symbol: string, base = MA_SELECTOR_URL): string => {
  const url = new URL(base);
  url.searchParams.set('ticker', maSelectorTicker(symbol) ?? symbol);
  return url.href;
};

export const MA_RANGE_KEYS = ['short', 'medium', 'long'] as const;
export type MaRangeKey = (typeof MA_RANGE_KEYS)[number];
export const MA_RANGE_LABELS: Record<MaRangeKey, string> = { short: '短期', medium: '中期', long: '長期' };

const finiteOrNull = (value: unknown): number | null => (typeof value === 'number' && Number.isFinite(value) ? value : null);
const period = z.number().int().min(1).max(1000);
const oddsOrNull = (value: unknown) => {
  const parsed = maOddsSchema.safeParse(value);
  return parsed.success ? parsed.data : null;
};
const candidateSchema = z.object({
  period,
  score: z.unknown().optional().transform(finiteOrNull),
  sarReturn: z.unknown().optional().transform(finiteOrNull),
  sarDrawdown: z.unknown().optional().transform(finiteOrNull),
  sarWinRate: z.unknown().optional().transform(finiteOrNull),
  sarTrades: z.unknown().optional().transform(finiteOrNull),
  /** 近2年分數(參考): the short-term formula over two years (short/medium candidates only). */
  score2y: z.unknown().optional().transform(finiteOrNull),
  /** VERSION 5: 突破後機率 of this MA (absent/invalid: null). */
  odds: z.unknown().optional().transform(oddsOrNull),
});
const rankSchema = z.object({ pct: z.number().min(0).max(100), n: z.number().int().positive() });
/** Optional display-only extras: a broken one is dropped instead of invalidating the recommendation. */
const optional = <T extends z.ZodType>(schema: T) => z.unknown().optional().transform((value) => {
  const parsed = schema.safeParse(value);
  return parsed.success ? (parsed.data as z.output<T>) : null;
});
const periodOrNull = (value: unknown): number | null => {
  const parsed = period.safeParse(value);
  return parsed.success ? parsed.data : null;
};
const rangeSchema = z
  .object({
    key: z.enum(MA_RANGE_KEYS),
    min: period,
    max: period,
    windowYears: z.unknown().optional().transform(finiteOrNull),
    final: period,
    candidates: z.array(candidateSchema).catch([]),
    /** Stock-level ranking: this stock's range best beats `pct`% of the reference stocks' range bests. */
    rank: optional(rankSchema.extend({ best: z.number() })),
    /** VERSION 3: even the best candidate's stop-and-reverse return in this range is <= 0 (absent/invalid: false). */
    unsuitable: z.unknown().optional().transform((value) => value === true),
    /** VERSION 3: `final` was kept from the previous run because the new best was not clearly better (absent/invalid: false). */
    held: z.unknown().optional().transform((value) => value === true),
    /** VERSION 3: the previous run's final for this range (absent/invalid: null). */
    previousFinal: z.unknown().optional().transform(periodOrNull),
    /** VERSION 3: the pick without hysteresis; absent/invalid defaults to `final` below. */
    computedFinal: z.unknown().optional().transform(periodOrNull),
    /** VERSION 5: the same odds pooled over ma-selector's comparison symbols (absent/invalid: null). */
    oddsAll: z.unknown().optional().transform(oddsOrNull),
  })
  .transform((range) => ({ ...range, computedFinal: range.computedFinal ?? range.final }));
const marketOrNull = (value: unknown): 'TW' | 'US' | null => (value === 'TW' || value === 'US' ? value : null);
const v2CandidateSchema = z.object({
  period,
  score2y: z.unknown().optional().transform(finiteOrNull),
  score1y: z.unknown().optional().transform(finiteOrNull),
  score3y: z.unknown().optional().transform(finiteOrNull),
  sarReturn: z.unknown().optional().transform(finiteOrNull),
  sarReturn1y: z.unknown().optional().transform(finiteOrNull),
});
/** Experimental selector v2 (ma-selector core/select_v2.py; not validated, display only). */
const v2Schema = z.object({
  short: z.object({
    min: period,
    max: period,
    final1: period,
    final2: period.nullable(),
    secondSource: z.enum(['cands', 'relaxed']).nullable().catch(null),
    candidates: z.array(v2CandidateSchema).catch([]),
    relaxed: z.array(v2CandidateSchema).catch([]),
  }),
  medium: z.object({ min: period, max: period, final: period, candidates: z.array(v2CandidateSchema).catch([]) }),
  long: z.object({ final: period }),
  suitability: z.object({
    short2y: z.unknown().transform(finiteOrNull),
    short1y: z.unknown().transform(finiteOrNull),
    mid3y: z.unknown().transform(finiteOrNull),
  }),
  rank: z.object({ short2y: rankSchema, short1y: rankSchema, mid3y: rankSchema }).nullable().catch(null).optional(),
});
export const maRecommendationSchema = z.object({
  ticker: z.string(),
  kind: z.literal('SMA'),
  asof: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  bars: z.unknown().optional().transform(finiteOrNull),
  limited: z.unknown().optional().transform((value) => value === true),
  referenceAsof: z.unknown().optional().transform((value) => (typeof value === 'string' ? value : null)),
  /** VERSION 3: market whose settings were used (absent/invalid: null). */
  market: z.unknown().optional().transform(marketOrNull),
  /** VERSION 3: round-trip trading cost in percent used by the stop-and-reverse backtest (absent/invalid/negative: null). */
  costPct: z.unknown().optional().transform((value) => {
    const cost = finiteOrNull(value);
    return cost !== null && cost >= 0 ? cost : null;
  }),
  /** VERSION 3: reference pool the scores were ranked against (absent/invalid: null). */
  referencePool: z.unknown().optional().transform(marketOrNull),
  /** VERSION 3: prices were dividend-adjusted (absent/invalid: false). */
  adjusted: z.unknown().optional().transform((value) => value === true),
  /** Additive accounting mode; absent or unknown modes remain readable as legacy data. */
  windowMode: z.unknown().optional().transform((value) => (typeof value === 'string' ? value : null)),
  /** VERSION 3: scoring mode identifier (absent/invalid: null). */
  scoring: z.unknown().optional().transform((value) => (typeof value === 'string' ? value : null)),
  /** VERSION 4: short-range rule identifier (noise/tangle weighted more, older line kept); absent on files built before it. */
  shortRule: z.unknown().optional().transform((value) => (typeof value === 'string' ? value : null)),
  suitability: z
    .unknown()
    .optional()
    .transform((value) => {
      const record = value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
      return { short: finiteOrNull(record.short), long: finiteOrNull(record.long) };
    }),
  ranges: z
    .array(rangeSchema)
    .refine((ranges) => MA_RANGE_KEYS.every((key) => ranges.some((range) => range.key === key)), '短中長期都要有'),
  v2: optional(v2Schema),
});
export type MaRecommendation = z.infer<typeof maRecommendationSchema>;
export type MaRecommendationRange = MaRecommendation['ranges'][number];
export type MaRecommendationV2 = NonNullable<MaRecommendation['v2']>;

export type MaRecommendationLoadResult =
  | { status: 'ok'; data: MaRecommendation; url: string }
  | { status: 'missing' | 'invalid' | 'error'; message: string; url: string };

/** `ma-selector/<symbol>.json` sits next to `latest.json` (or next to `VITE_REPORT_URL`). */
export function maRecommendationUrl(
  symbol: string,
  base: string = import.meta.env?.BASE_URL ?? '/',
  override: string | undefined = import.meta.env?.VITE_REPORT_URL,
  origin: string = typeof location === 'undefined' ? 'http://localhost' : location.origin,
): string {
  return new URL(`ma-selector/${encodeURIComponent(maSelectorTicker(symbol) ?? symbol)}.json`, reportUrl(base, override, origin)).href;
}

const POOL_LABELS = { TW: '台股', US: '美股' } as const;

/** Short meta parts built only from VERSION 3 fields that are present (empty for a VERSION 1/2 file). */
export function maMetaParts(data: Pick<MaRecommendation, 'costPct' | 'referencePool' | 'adjusted'>): string[] {
  const parts: string[] = [];
  if (data.costPct !== null) parts.push(`回測成本 來回 ${Number(data.costPct.toFixed(3))}%`);
  if (data.referencePool !== null) parts.push(`基準池：${POOL_LABELS[data.referencePool]}`);
  if (data.adjusted) parts.push('已還原股利');
  return parts;
}

/** Only corrected period+range windows support comparable drawdown and trade metrics. */
export const hasComparableMaWindow = (data: Pick<MaRecommendation, 'windowMode' | 'scoring'>): boolean =>
  data.windowMode === 'mark_to_market' && data.scoring === 'period+range+mark_to_market';

/** Never substitute an old hardcoded pool size when the batch did not supply it. */
export function maReferenceDescription(data: Pick<MaRecommendation, 'ranges' | 'referencePool'>): string {
  const sizes = [...new Set(data.ranges.flatMap((range) => range.rank ? [range.rank.n] : []))];
  const pool = data.referencePool ? `${POOL_LABELS[data.referencePool]}基準股票` : '基準股票';
  return sizes.length === 1 ? `${sizes[0]} 檔${pool}`
    : sizes.length > 1 ? `${pool}（檔數依各區間排名標示）` : `${pool}（檔數未提供）`;
}

const MISSING = '這檔股票還沒有建議均線（每檔每 3 個月更新一次；涵蓋台美股全市場，新股票分批補算）。';
const missingMessage = (symbol: string) => { const kind = maInstrumentKind(symbol); return kind ? `這個${kind}還沒有建議均線（每月更新一次）。` : MISSING; };

/** Parses an already-fetched body. Never throws. */
export function parseMaRecommendation(data: unknown, symbol: string, url = ''): MaRecommendationLoadResult {
  const parsed = maRecommendationSchema.safeParse(data);
  if (!parsed.success) return { status: 'invalid', message: '建議均線資料格式無法辨識。', url };
  if (parsed.data.ticker.toUpperCase() !== (maSelectorTicker(symbol) ?? symbol).toUpperCase()) return { status: 'invalid', message: '建議均線資料與代號不符。', url };
  return { status: 'ok', data: parsed.data, url };
}

/** Fetches and validates one symbol's file. Network, HTTP and JSON failures resolve to a friendly state. */
export async function fetchMaRecommendation(
  symbol: string,
  url = maRecommendationUrl(symbol),
  fetcher: typeof fetch = fetch,
  signal?: AbortSignal,
): Promise<MaRecommendationLoadResult> {
  const actual = fetcher === fetch;
  if (actual && wasOptionalArtifactMissing(url)) return { status: 'missing', message: missingMessage(symbol), url };
  let response: Response;
  try {
    response = await fetcher(url, { cache: 'no-cache', signal });
  } catch {
    return { status: 'error', message: '無法連線取得建議均線，請稍後再試。', url };
  }
  if (response.status === 404) {
    if (actual && !signal?.aborted) rememberOptionalArtifactMissing(url);
    return { status: 'missing', message: missingMessage(symbol), url };
  }
  if (!response.ok) return { status: 'error', message: `建議均線暫時無法取得（HTTP ${response.status}）。`, url };
  let data: unknown;
  try {
    // An SPA fallback can answer with index.html; a non-JSON body means the file does not exist here.
    data = JSON.parse(await response.text());
  } catch {
    return { status: 'missing', message: missingMessage(symbol), url };
  }
  return parseMaRecommendation(data, symbol, url);
}

/** Final pick of each range, short → long (always three entries for a valid file). */
export const recommendedPeriods = (data: MaRecommendation): number[] =>
  MA_RANGE_KEYS.map((key) => data.ranges.find((range) => range.key === key)!.final);

/** Selector v2 picks: short first/second line, medium, long (duplicates and a missing second line removed). */
export const v2Periods = (v2: MaRecommendationV2): number[] =>
  [...new Set([v2.short.final1, v2.short.final2, v2.medium.final, v2.long.final].filter((p): p is number => p !== null))];
