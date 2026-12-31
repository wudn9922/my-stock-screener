import { reportUrl } from './loadReport';
import { loadNightlyMarketSlices, type NightlyMarketSlices } from './nightlyMarketSlices';
import { METRIC_MAS, parseCompactStockMetrics, toFinite, type GroupItem, type ReportGroup } from './schema';

/**
 * Full-market screener universe (`report/universe.json`, written by main.py next to latest.json).
 * Rows are column arrays named by `fields`; each becomes a report `GroupItem` (MA20/50/200 values
 * derived back from the distances) so rows, sorting and filters share one shape. Loaded only when
 * a 全市場篩選 group is opened. Like the report schema it is tolerant: unknown fields are ignored and
 * a bad row is dropped; a document without any usable market is "invalid".
 */
export type UniverseMarketKey = 'TW' | 'US';
export const UNIVERSE_MARKETS: readonly UniverseMarketKey[] = ['TW', 'US'];

/** Column order of the contract; used when a file omits `fields`. */
export const UNIVERSE_FIELDS = [
  'symbol',
  'name',
  'close',
  'changePct',
  'volume',
  'r5',
  'r21',
  'r63',
  'ma20',
  'ma50',
  'ma200',
  'ema20',
  'ma20Slope5',
  'trend',
  'hi52',
  'fromHi52',
  'hiBars',
  'rs21',
  'rs63',
  'rsRank',
  'volVsPrev',
  'turnover20',
  'asOf',
  'volumeAvg20',
] as const;
/**
 * Optional profile columns written by the full-market build (scripts/build_universe_full.py) after the
 * metric columns: `sector`, `industry` (text or null) and `marketCap` (market currency or null). Files
 * without them (the daily scan list written by main.py) parse exactly as before.
 */
export const UNIVERSE_PROFILE_FIELDS = ['sector', 'industry', 'marketCap'] as const;
/**
 * Optional metric columns appended by newer builds: `rsScore` (weighted 3／6／9／12-month relative return that
 * `rsRank` ranks), `atrPct` (Wilder ATR14 ÷ close × 100) and `range20` (20-bar high–low range ÷ low × 100, %).
 * Files without them parse exactly as before (null).
 */
export const UNIVERSE_EXTRA_METRIC_FIELDS = ['rsScore', 'atrPct', 'range20'] as const;

/** Route group keys of the two full-market lists (report group keys use underscores, never this form). */
export const UNIVERSE_GROUP_KEYS: Record<UniverseMarketKey, string> = { TW: 'universe-tw', US: 'universe-us' };
export const UNIVERSE_LABELS: Record<UniverseMarketKey, string> = { TW: '台股全市場篩選', US: '美股全市場篩選' };

export function universeMarketOf(groupKey: string | undefined): UniverseMarketKey | null {
  return groupKey === UNIVERSE_GROUP_KEYS.TW ? 'TW' : groupKey === UNIVERSE_GROUP_KEYS.US ? 'US' : null;
}

export interface UniverseMarket {
  market: UniverseMarketKey;
  benchmark: string;
  asOf: string | null;
  /** Human description of the list with its size, e.g. 「台股上市＋上櫃普通股（上市 1,052、上櫃 811 檔）」. */
  universe: string;
  /** `full` = every listed common stock of the market (build_universe_full.py); `liquid` = main.py's list. */
  scope: 'full' | 'liquid';
  /** What the list leaves out and where the profile columns come from (full lists only), or null. */
  note: string | null;
  /** Producer counts, before anomaly removal or the user's filters. Optional in historical snapshots. */
  rosterCounts?: { listed: number; rows: number; anomalies: number };
  items: GroupItem[];
}

export interface Universe {
  nightlyRs?: Pick<NightlyMarketSlices, 'asOf' | 'rs'>;
  generatedAt: string | null;
  reportDate: string | null;
  markets: Partial<Record<UniverseMarketKey, UniverseMarket>>;
}

export type UniverseLoadResult =
  | { status: 'ok'; universe: Universe; url: string }
  | { status: 'missing' | 'invalid' | 'error'; message: string; url: string };

const MISSING = '全市場篩選資料尚未產生（每日報告更新後提供）。';
const INVALID = '全市場篩選資料格式無法辨識。';

const textOrNull = (value: unknown) => (typeof value === 'string' && value.trim() ? value.trim() : null);
const observationDate = (value: unknown): string | null => {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const day = new Date(value + 'T00:00:00Z');
  return Number.isFinite(day.getTime()) && day.toISOString().slice(0, 10) === value ? value : null;
};
const SYMBOL = /^[A-Z0-9^][A-Z0-9.^=-]{0,31}$/;

/** `report/universe.json`, a sibling of latest.json. */
export function universeUrl(report = reportUrl()): string {
  return new URL('universe.json', report).href;
}

/** One column-array row → a GroupItem; null when the symbol is unusable. */
export function universeRowToItem(
  row: unknown,
  index: Readonly<Record<string, number>>,
  context: { benchmark: string; asOf: string | null; capReviews?: Record<string, unknown> },
): GroupItem | null {
  if (!Array.isArray(row)) return null;
  const get = (field: string) => (field in index ? row[index[field]!] : undefined);
  const symbolText = typeof get('symbol') === 'string' ? (get('symbol') as string).trim().toUpperCase() : '';
  if (!SYMBOL.test(symbolText)) return null;
  const metrics = parseCompactStockMetrics(get, context.benchmark);
  const numeric = (field: string) => toFinite(get(field));
  const close = numeric('close');
  const maValues: Record<string, number> = {};
  for (const period of METRIC_MAS) {
    const distance = metrics.ma[`${period}`];
    if (close !== null && close > 0 && distance !== null && distance > -100)
      maValues[String(period)] = close / (1 + distance / 100);
  }
  const name = typeof get('name') === 'string' ? (get('name') as string).trim() : '';
  const profileText = (field: string) => {
    const value = get(field);
    return typeof value === 'string' && value.trim() ? value.trim().slice(0, 80) : null;
  };
  const marketCap = numeric('marketCap');
  const asOf = 'asOf' in index ? observationDate(get('asOf')) : context.asOf;
  const rawReview = context.capReviews?.[symbolText];
  const review = rawReview && typeof rawReview === 'object' ? rawReview as Record<string, unknown> : null;
  const weight = review?.classCap;
  const classWeight = review?.status === 'issuer-total' && review.priceDate === asOf && asOf !== null &&
    review.close === close && review.marketCap === marketCap && marketCap !== null && typeof weight === 'number' &&
    Number.isFinite(weight) && weight > 0 && weight <= marketCap ? weight : null;
  const profile = {
    sector: profileText('sector'),
    industry: profileText('industry'),
    marketCap: marketCap !== null && marketCap > 0 ? marketCap : null,
    ...(classWeight !== null ? { classMarketCap: classWeight } : {}),
  };
  const hasProfile = profile.sector !== null || profile.industry !== null || profile.marketCap !== null;
  return {
    symbol: symbolText,
    name: name || symbolText,
    maList: [...METRIC_MAS],
    close,
    changePct: numeric('changePct'),
    maValues,
    note: null,
    volume: numeric('volume'),
    asOf: 'asOf' in index ? observationDate(get('asOf')) : context.asOf,
    metrics,
    ...(hasProfile ? { profile } : {}),
  };
}

/** Parses an already-fetched universe body. Never throws. */
export function parseUniverse(data: unknown, url = ''): UniverseLoadResult {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return { status: 'invalid', message: INVALID, url };
  const document = data as Record<string, unknown>;
  const fields =
    Array.isArray(document.fields) && document.fields.every((field) => typeof field === 'string')
      ? (document.fields as string[])
      : [...UNIVERSE_FIELDS];
  const index: Record<string, number> = {};
  fields.forEach((field, position) => {
    if (!(field in index)) index[field] = position;
  });
  if (!('symbol' in index)) return { status: 'invalid', message: INVALID, url };
  const marketsRaw =
    document.markets && typeof document.markets === 'object' && !Array.isArray(document.markets)
      ? (document.markets as Record<string, unknown>)
      : null;
  if (!marketsRaw) return { status: 'invalid', message: INVALID, url };
  const markets: Universe['markets'] = {};
  for (const market of UNIVERSE_MARKETS) {
    const raw = marketsRaw[market];
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) continue;
    const entry = raw as Record<string, unknown>;
    const benchmark = textOrNull(entry.benchmark) ?? (market === 'US' ? 'SPY' : '^TWII');
    const asOf = textOrNull(entry.asOf);
    const items: GroupItem[] = [];
    const seen = new Set<string>();
    const sourceRows = Array.isArray(entry.rows) ? entry.rows : [];
    const capReviews = market === 'US' && entry.marketCapReview && typeof entry.marketCapReview === 'object' && !Array.isArray(entry.marketCapReview)
      ? entry.marketCapReview as Record<string, unknown> : undefined;
    let marked = 0;
    for (const row of sourceRows) {
      // Marked source rows are retained for diagnostics, not for screeners,
      // rule watchlists, or rankings (including keep-missing filters).
      if (market === 'US' && Array.isArray(row) && 'dataAnomaly' in index && textOrNull(row[index.dataAnomaly!])) { marked++; continue; }
      const item = universeRowToItem(row, index, { benchmark, asOf, capReviews });
      if (item && !seen.has(item.symbol)) {
        seen.add(item.symbol);
        items.push(item);
      }
    }
    if (!items.length) continue;
    const counts = entry.counts as Record<string, unknown> | null | undefined;
    const rosterCounts = market === 'US' && entry.scope === 'full' && counts
      && typeof counts.listed === 'number' && Number.isSafeInteger(counts.listed) && counts.listed >= sourceRows.length
      && counts.rows === sourceRows.length && counts.anomalies === marked
      ? { listed: counts.listed, rows: sourceRows.length, anomalies: marked } : undefined;
    markets[market] = {
      ...(rosterCounts ? { rosterCounts } : {}),
      market,
      benchmark,
      asOf,
      universe: textOrNull(entry.universe) ?? (market === 'US' ? 'S&P 500' : '台股'),
      scope: entry.scope === 'full' ? 'full' : 'liquid',
      note: textOrNull(entry.note)?.slice(0, 400) ?? null,
      items,
    };
  }
  if (!Object.keys(markets).length) return { status: 'missing', message: MISSING, url };
  return {
    status: 'ok',
    universe: { generatedAt: textOrNull(document.generatedAt), reportDate: textOrNull(document.reportDate), markets },
    url,
  };
}

/** Fetches and validates the universe. Network, HTTP and JSON failures resolve to a friendly state. */
export async function fetchUniverse(
  url = universeUrl(),
  fetcher: typeof fetch = fetch,
  signal?: AbortSignal,
): Promise<UniverseLoadResult> {
  let response: Response;
  try {
    response = await fetcher(url, { cache: 'no-cache', signal });
  } catch {
    return { status: 'error', message: '無法連線取得全市場資料，請稍後再試。', url };
  }
  if (response.status === 404) return { status: 'missing', message: MISSING, url };
  if (!response.ok) return { status: 'error', message: `全市場資料暫時無法取得（HTTP ${response.status}）。`, url };
  let data: unknown;
  try {
    // An SPA fallback can answer with index.html; treat non-JSON as "not built yet".
    data = JSON.parse(await response.text());
  } catch {
    return { status: 'invalid', message: INVALID, url };
  }
  return parseUniverse(data, url);
}

let shared: Promise<UniverseLoadResult> | null = null;

/** One shared load per page session; a failed load is retried on the next call. */
export function loadUniverse(refresh = false): Promise<UniverseLoadResult> {
  if (!shared || refresh) {
    const promise = Promise.all([fetchUniverse(), loadNightlyMarketSlices(refresh)]).then(([base, slice]) => {
      if (!slice || base.status !== 'ok') return base;
      return { ...base, universe: { ...base.universe, nightlyRs: { asOf: slice.asOf, rs: slice.rs } } };
    });
    shared = promise;
    void promise.then((result) => {
      if (result.status !== 'ok' && shared === promise) shared = null;
    });
  }
  return shared;
}

/** A universe market as a screener group (same shape as the report's groups). */
export function universeGroup(market: UniverseMarket): ReportGroup {
  return {
    key: UNIVERSE_GROUP_KEYS[market.market],
    name: UNIVERSE_LABELS[market.market],
    market: market.market,
    kind: 'scan',
    maList: [...METRIC_MAS],
    items: market.items,
  };
}
