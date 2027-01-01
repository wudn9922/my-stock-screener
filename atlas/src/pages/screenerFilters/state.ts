import { LT_VOLUME } from '../screenerLabels';
import ambushV2 from '../../../../config/ambush-v2.json' with { type: 'json' };
import type { ChartPatterns, PatternFilter } from '../../report/chartPatterns';
import type { ForeignMinPoints, ForeignRankingFile } from '../../report/foreignRanking';
import type { InsiderBuys, InsiderCondition } from '../../report/insiderBuys';
import type { MonthlyRevenueFile } from '../../report/monthlyRevenue';
import type { GroupItem } from '../../report/schema';
import type { GrowthFile, GrowthRecord } from '../../fundamentals/GrowthProvider';
import type { ScreenerPeFigures } from '../../fundamentals/peFigures';
import type { PeRiverFile } from '../../fundamentals/peRiverRank';

export interface FilterRange {
  min: number | null;
  max: number | null;
}
export interface GrowthGate {
  /** Latest N quarters (1–12) are judged. */
  quarters: number;
  /** Threshold X: a quarter with YoY ≥ X % is growth, below it a decline. */
  min: number;
  /** 成長佔比 P (1–100, default 100): growth periods ÷ periods with data must be ≥ P %. */
  share: number;
}
export interface YearGate {
  /** Latest N fiscal years (1–10) are judged. */
  years: number;
  /** Threshold X: a year with YoY ≥ X % is growth, below it a decline. */
  min: number;
  /** 成長佔比 P (1–100, default 100). */
  share: number;
}
export type FundamentalKind = 'eps' | 'rev' | 'epsY' | 'revY';
/** Additional instances of a fundamental gate. Primary fields keep existing saved strategies compatible. */
export type ExtraGrowthGate =
  | { kind: 'eps' | 'rev'; gate: GrowthGate }
  | { kind: 'epsY' | 'revY'; gate: YearGate };
export type AccelPeriod = 'quarterly' | 'annual';
/** The newest quarters judged by a quarterly gate (growth.json QUARTER_SLOTS). */
export const MAX_GATE_QUARTERS = 12;
/** Annual YoY values in growth.json (build_growth.py YEAR_SLOTS): the longest annual window. */
export const MAX_GATE_YEARS = 10;
/** Quarter counts offered as quick choices by the filter sheet (any 1–12 can be typed). */
export const QUARTER_PRESETS: readonly number[] = [1, 2, 4, 8, 12];
/** Year counts offered as quick choices by the filter sheet (any 1–10 can be typed). */
export const YEAR_PRESETS: readonly number[] = [1, 2, 3, 5, 10];
/** Longest EPS growth streak that can be counted (the stored annual horizon). */
export const MAX_STREAK_YEARS = MAX_GATE_YEARS;
/** Growth thresholds offered by the filter sheet (a link may carry any other number). */
export const GROWTH_PRESETS: readonly number[] = [0, 10, 20, 30, 50];
/** An applied threshold that is not one of the presets (an old or hand-made link): shown as 「目前條件」. */
export const isCustomGrowthMin = (value: number | null | undefined): value is number =>
  value !== null && value !== undefined && !GROWTH_PRESETS.includes(value);
/** 成長佔比 P: 100 = every judged period must grow (the old rule). The sheet offers the presets; any 1–100 can be typed. */
export const SHARE_DEFAULT = 100;
export const SHARE_PRESETS: readonly number[] = [50, 75, 100];
/** Periods with data a gate needs before it judges a stock: ceil(N ÷ 2). Fewer is 「資料不足」 (see keepMissing). */
export const enoughPeriods = (periods: number): number => Math.ceil(periods / 2);

export const TREND_FLAGS = ['a20', 'a50', 'a200', 'slope', 'stack', 'nobear', 'near20'] as const;
export type TrendFlag = (typeof TREND_FLAGS)[number];
export const TREND_LABELS: Record<TrendFlag, string> = {
  a20: '站上MA20',
  a50: '站上MA50',
  a200: '站上MA200',
  slope: 'MA20上彎',
  stack: '多頭排列',
  nobear: '排除空頭',
  near20: '貼近MA20（−2%～+1%）',
};
/** `near20`: the close's distance from the 20-day SMA, in %, inclusive on both ends. */
export const NEAR20_RANGE = Object.freeze({ min: -2, max: 1 });

export interface FilterState {
  /** Retired condition; ignored when parsing, serializing and filtering. */
  chg: FilterRange | null;
  ema20: FilterRange | null;
  tr: TrendFlag[];
  hi: number | null;
  rs: number | null;
  rs3: number | null;
  /** 1-month relative return vs the benchmark index > N%. */
  rs1: number | null;
  vr: number | null;
  /** Minimum 20-session average volume in shares; null means no volume threshold. */
  vol: number | null;
  /** Minimum shares in the latest settled daily K, not average liquidity. */
  dayVol?: number | null;
  amt?: number | null;
  /** Minimum company value in the market's currency; null/absent means unrestricted. */
  cap?: number | null;
  insider?: InsiderCondition | null;
  /** Taiwan: foreign investors kept buying for 13 weeks, by at least this many percentage points (see foreignRanking.ts). */
  fbuy?: false | ForeignMinPoints;
  /** K 線型態 of the last close; null/absent means unrestricted. */
  kp?: PatternFilter | null;
  fq?: 'partial' | 'good' | null;
  fqeps?: boolean;
  /** ATR% ≤ N (metrics.atrPct); optional for saved conditions, null/absent means unrestricted. */
  atr?: number | null;
  /** 20-day range width ≤ N% (metrics.range20); optional for saved conditions, null/absent means unrestricted. */
  rng?: number | null;
  /** Optional for compatibility with existing saved conditions; null/absent means unrestricted. */
  pe?: FilterRange | null;
  excludeHighNonOp?: boolean;
  /** P/E river percentile bounds (0–100); optional for saved conditions, null/absent means unrestricted. */
  per?: FilterRange | null;
  eps: GrowthGate | null;
  rev: GrowthGate | null;
  /** Taiwan monthly YoY and trailing three-month cumulative YoY. */
  mrev?: { months: number; min: number } | null;
  mrev3?: number | null;
  /** Annual EPS / revenue YoY. */
  epsY: YearGate | null;
  revY: YearGate | null;
  /** EPS grew for at least N fiscal years in a row (see `epsStreak`). */
  epss: number | null;
  /** EPS growth accelerates: the latest quarter's YoY is above the previous quarter's. */
  accel: boolean;
  /** Annual acceleration can be applied independently, or together with quarterly acceleration. */
  accelY?: boolean;
  /** Repeated fundamental conditions, all combined with AND. */
  extraGates?: ExtraGrowthGate[];
  /** Loss-to-profit turnarounds count as growth (in any period of the window). */
  turn: boolean;
  /** Keep stocks with missing fundamentals instead of excluding them. */
  keepMissing: boolean;
}

/** Simple upper-bound filters share URL keys, report fields and editor copy, in canonical order. */
export const VOLATILITY_FILTERS = [
  { key: 'atr', metric: 'atrPct', title: 'ATR%', choiceLabel: 'ATR% 上限', chipSuffix: '', presets: [2, 3, 5] },
  { key: 'rng', metric: 'range20', title: '20 日區間寬度', choiceLabel: '20 日區間寬度上限', chipSuffix: '%', presets: [10, 15, 20] },
] as const satisfies readonly {
  key: keyof FilterState;
  metric: keyof NonNullable<GroupItem['metrics']>;
  title: string;
  choiceLabel: string;
  chipSuffix: string;
  presets: readonly number[];
}[];

type VolatilityFilter = (typeof VOLATILITY_FILTERS)[number];
export type VolatilityKey = VolatilityFilter['key'];
export const volatilityFilterByKey = new Map<string, VolatilityFilter>(VOLATILITY_FILTERS.map(filter => [filter.key, filter] as const));
export const volatilityValue = (item: GroupItem, filter: VolatilityFilter): number | null | undefined => item.metrics?.[filter.metric];
// Text entry keeps its smaller editor range. Legacy links accept any finite positive bound.
export const VOLATILITY_EDITOR_BOUNDS = { min: 0.01, max: 1000 } as const;

export const EMPTY_FILTERS: FilterState = Object.freeze({
  chg: null,
  ema20: null,
  tr: [],
  hi: null,
  rs: null,
  rs3: null,
  rs1: null,
  vr: null,
  vol: null,
  eps: null,
  rev: null,
  epsY: null,
  revY: null,
  epss: null,
  accel: false,
  turn: true,
  keepMissing: false,
}) as FilterState;

/** Volume-vs-previous-day thresholds offered by the filter sheet (a link may carry any other positive number). */
export const VOLUME_PRESETS: readonly number[] = [1.1, 1.2, 1.5];
export const SHARE_VOLUME_PRESETS: readonly number[] = [100_000, 500_000, 1_000_000, 5_000_000, 10_000_000];
export const AMOUNT_PRESETS: readonly number[] = [1_000_000, 5_000_000, 10_000_000, 50_000_000, 100_000_000];
export const CAP_PRESETS = { TW: [5e9, 1e10, 2e10, 5e10, 1e11], US: [2e9, 1e10, 5e10, 2e11] } as const;
export const formatCap = (value: number | null | undefined, market: 'TW' | 'US'): string =>
  value == null || !Number.isFinite(value) ? '未提供' : `${(value / 1e8).toLocaleString('zh-TW', { maximumFractionDigits: 2 })} ${market === 'TW' ? '億元' : '億美元'}`;
export const amountUnit = (market: 'TW' | 'US') => market === 'TW' ? '百萬元' : '百萬美元';
export function amountThresholdOf(text: string): number | null | undefined {
  const input = text.trim();
  if (!input) return null;
  if (!/^\d+(?:\.\d{1,6})?$/.test(input)) return undefined;
  const [whole, decimal = ''] = input.split('.');
  const amount = Number(whole + decimal.padEnd(6, '0'));
  return Number.isSafeInteger(amount) ? amount || null : undefined;
}
export function formatAmount(value: number | null | undefined, market: 'TW' | 'US'): string {
  return value == null || !Number.isFinite(value) ? '未提供' : `${(value / 1_000_000).toLocaleString('zh-TW', { maximumFractionDigits: 6 })} ${amountUnit(market)}`;
}
export const qualityLabel = (quality: GrowthRecord['quality'] | undefined): string =>
  quality === 'good' ? '良好' : quality === 'partial' ? '部分缺漏' : quality === 'limited' ? '有限' : '未知（保留）';
export const recentExcludedEps = (record: GrowthRecord | null | undefined): number =>
  (record?.reportedExcludedEpsQ ?? record?.excludedEpsQ ?? 0) & 0b1111;
/** Parse display units without floating-point multiplication (e.g. 1.001 lots = exactly 1,001 shares). */
export function volumeThresholdOf(text: string, market: 'TW' | 'US'): number | null | undefined {
  const input = text.trim();
  if (!input) return null;
  if (!(market === 'TW' ? /^\d+(?:\.\d{1,3})?$/ : /^\d+$/).test(input)) return undefined;
  const [whole, decimal = ''] = input.split('.');
  const shares = Number(market === 'TW' ? `${whole}${decimal.padEnd(3, '0')}` : whole);
  return Number.isSafeInteger(shares) ? shares || null : undefined;
}
export const formatShares = (shares: number): string =>
  shares >= 10_000 && shares % 10_000 === 0 ? `${(shares / 10_000).toLocaleString('en-US')} 萬股` : `${shares.toLocaleString('en-US')} 股`;
/** Tapping the applied preset again clears it. */
export const toggleVolume = (current: number | null, next: number | null): number | null => (next === current ? null : next);
/** An applied threshold that is not one of the presets (an old link): shown as 「目前條件」, no preset lit. */
export const isCustomVolume = (value: number | null): value is number => value !== null && !VOLUME_PRESETS.includes(value);

/**
 * One-tap preset 「潛伏」: unlike the daily LINE 台股 list (latest volume), uses average liquidity — close within −2%…+1% of the
 * MA20 (`near20`), MA20 rising (`slope`), a 20-session average liquidity floor (shares in Taiwan, USD turnover in the US) — sorted by RS 百分位 from strong to weak. Only ordinary filter / sort state: each condition can be
 * removed on its own afterwards, and the result is shared through the usual `f` link.
 */
export const AMBUSH_PRESET_LABEL = '潛伏';
export const AMBUSH_MIN_VOLUME_TW = ambushV2.twMinAverageShares;
export const AMBUSH_MIN_TURNOVER_US = ambushV2.usMinAverageTurnoverUsd;
export function ambushPreset(market: 'TW' | 'US'): { filters: FilterState; sort: 'rs' } {
  return {
    filters: { ...EMPTY_FILTERS, tr: TREND_FLAGS.filter((flag) => flag === 'near20' || flag === 'slope'), ...(market === 'TW' ? { vol: AMBUSH_MIN_VOLUME_TW } : { amt: AMBUSH_MIN_TURNOVER_US }) },
    sort: 'rs',
  };
}

/** The daily public scan's rule; never alters archived ambush-v2 definitions or saved avg-volume links. */
export function dailyLatentPreset(market: 'TW' | 'US'): { filters: FilterState; sort: 'rs' } {
  return { filters: { ...EMPTY_FILTERS, tr: ['slope', 'near20'], dayVol: LT_VOLUME[market] }, sort: 'rs' };
}

/** Never silently remove a preset's liquidity floor when a whole market is missing volume or turnover. */
export function ambushLiquidityUnavailable(state: FilterState, market: 'TW' | 'US', availability: FilterAvailability): string | null {
  if (state.dayVol != null) {
    return availability.dayVol ?? (state.tr.includes('near20') ? availability.ma20 : null)
      ?? (state.tr.includes('slope') ? availability.tr : null);
  }
  if (!state.tr.includes('near20') || !state.tr.includes('slope')) return null;
  if (market === 'TW') return state.vol === AMBUSH_MIN_VOLUME_TW ? availability.vol : null;
  return state.amt === AMBUSH_MIN_TURNOVER_US ? availability.amt : null;
}

/** Fixed per-stock parameters override EMA20, independently of the report group's MAs. */
export interface FixedScreenerMa {
  period: number;
  distance: number | null;
}
export type FixedScreenerMas = Readonly<Record<string, FixedScreenerMa>>;

export type FilterKey = VolatilityKey | 'chg' | 'ema20' | 'tr' | 'hi' | 'rs' | 'rs3' | 'rs1' | 'vr' | 'vol' | 'dayVol' | 'amt' | 'cap' | 'fq' | 'fqeps' | 'pe' | 'per' | 'eps' | 'rev' | 'epsY' | 'revY' | 'epss' | 'accel' | 'accelY' | 'mrev' | 'mrev3' | 'insider' | 'fbuy' | 'kp';
export const FILTER_KEYS: readonly FilterKey[] = ['chg', 'ema20', 'tr', 'hi', 'rs', 'rs3', 'rs1', 'vr', 'vol', 'dayVol', 'amt', 'cap', 'fq', 'fqeps', ...VOLATILITY_FILTERS.map(({ key }) => key), 'pe', 'per', 'eps', 'rev', 'epsY', 'revY', 'epss', 'accel', 'accelY', 'mrev', 'mrev3', 'insider', 'fbuy', 'kp'];
/** SMA distances are no longer a filter, but the trend flags still need them; their availability is tracked too. */
export type TrendMaKey = 'ma20' | 'ma50' | 'ma200';

export interface FilterContext {
  market: 'TW' | 'US';
  /** Universe's modal observation date; absent for legacy report groups. */
  asOf?: string | null;
  /** Dated daily report can confirm one session even when no modal universe is loaded. */
  dailyAsOf?: string | null;
  /** Growth data of the market (see `loadMarketGrowth`): undefined = not loaded (yet), null = unavailable. */
  growth?: GrowthFile | null;
  monthlyRevenue?: MonthlyRevenueFile | null;
  insiderBuys?: InsiderBuys | null;
  /** Undefined while loading; null when unavailable. */
  foreignRanking?: ForeignRankingFile | null;
  /** Undefined while loading; null when unavailable. */
  chartPatterns?: ChartPatterns | null;
  /** True while the growth data is being fetched. */
  growthLoading?: boolean;
  /** Undefined while loading; null when the valuation market file could not be read. */
  pe?: ScreenerPeFigures | null;
  /** P/E river percentiles of the market: undefined while loading, null when the file is unavailable. */
  peRiver?: PeRiverFile | null;
  fixedMAs?: FixedScreenerMas;
  /** A loading/error state must not silently replace a saved fixed MA with EMA20. */
  maReferenceReason?: string | null;
}

/** Why each filter cannot run on these rows (null = usable). Unusable filters are skipped, not applied. */
export type FilterAvailability = Record<FilterKey | TrendMaKey, string | null>;

export function needsMonthlyRevenue(state: FilterState): boolean { return !!state.mrev || state.mrev3 != null; }

/** True when the state needs the growth data. */
export function needsGrowth(state: FilterState): boolean {
  return !!(state.eps || state.rev || state.epsY || state.revY || state.epss !== null || state.accel || state.accelY || state.extraGates?.length || state.fq || state.fqeps);
}

export function hasEpsCondition(state: FilterState): boolean {
  return !!(state.eps || state.epsY || state.epss !== null || state.accel || state.accelY || state.extraGates?.some(({ kind }) => kind.startsWith('eps')));
}

export const formatNumber = (value: number) => String(Number(value.toFixed(2)));
