import { actualFiscalEnd, type CapitalReductionEvent, type FinancialHistory, type FinancialSeries, type StockDividendEvent } from './FinancialHistory';
import { adjustEps } from './stockDividendAdjust';
import { epsAdjustments } from './epsBasis';
import { getMarketProfile } from '../market-data/MarketProfile';
import { peObservationTime, type PeSessionCalendar } from '../market-data/peSessionTiming';

/**
 * P/E river (本益比河流圖): price against EPS(TTM) × a set of P/E multiples taken from the stock's own
 * history. Everything here is pure (no I/O, no clock) so the rules can be unit-tested:
 *
 *  1. EPS(TTM) of a date = sum of the latest four *published* single-quarter EPS that are consecutive
 *     fiscal quarters; if that is impossible the latest *published* annual EPS is used instead
 *     (basis 'annual'); if neither exists the date has no P/E.
 *  2. No look-ahead: use a verified SEC release time or the conservative fiscal end + delay.
 *  3. Splits: prices from the provider are split-adjusted, so EPS must be on the same share basis
 *     (`split.adjusted`). Unadjusted files drop the periods that end before their last split; any period still on a
 *     pre-split basis by its implied share count is divided by that split ratio (epsBasis.ts, e.g. Taiwan par-value
 *     changes in FinMind files).
 *  4. EPS ≤ 0 → no P/E (the river breaks there and the point is left out of the statistics).
 *  5. Multiples are the P10/P30/P50/P70/P90 of the stock's own valid P/E series; the current P/E gets a
 *     percent-rank and a premium/discount against the median.
 *
 * It deliberately does not read valuation/{us,tw}.json: those hold only the latest EPS. The header P/E on
 * the chart page uses that latest figure (US: Yahoo TTM; TW: the exchange's own P/E, recomputed from the
 * restated EPS after a 配股 or split, restatedPe.ts), so it can differ slightly from the current P/E here,
 * which is rebuilt from the financial statements file.
 */

export const DAY_SECONDS = 86_400;

/**
 * Days after a period's end before its EPS may be used. Quarterly 45 days is the 10-Q / Taiwan Q1 & Q3
 * deadline. For reviewed historical US Q4/annual fills, 60 days stays the floor; a missing
 * filing date uses 90 days to cover smaller filers. Taiwan's annual report is due after 90 days and its
 * semi-annual (Q2) report after 60 days. These delays are intentionally conservative to avoid look-ahead.
 */
export const PUBLISH_DELAY_DAYS = {
  US: { quarter: 45, yearEnd: 60 },
  TW: { quarter: 45, secondQuarter: 60, yearEnd: 90 },
} as const;
/** US year-end reports without a recorded filing date may come from filers with a 90-day deadline. */
const US_UNFILED_YEAR_END_FALLBACK_DAYS = 90;

/** Legacy Taiwan weekly observation offset; US uses the verified final session close. */
export const BAR_OBSERVATION_OFFSET_DAYS = 4;
/** Consecutive fiscal quarters end 3 months apart (52/53-week calendars: ~91 days). */
export const QUARTER_GAP_DAYS = { min: 60, max: 130 } as const;
/** Newest quarter in a TTM sum may be at most this old (one quarter + the longest delay + slack). */
export const MAX_TTM_AGE_DAYS = 220;
/** Annual fallback: a year plus the longest delay plus slack; older means the file stopped updating. */
export const MAX_ANNUAL_AGE_DAYS = 550;
/** P/E above this (EPS close to zero) is treated as meaningless and kept out of the statistics. */
export const PE_MAX = 200;
/** Fewer valid weekly P/E points than this: no river. */
export const MIN_VALID_POINTS = 8;
/**
 * Fewer distinct EPS figures than this: no river either. With one or two EPS values the "history" of the
 * P/E is just the price path divided by a constant, which says nothing about the stock's own valuation range.
 */
export const MIN_EPS_PERIODS = 3;
/** Below these the river is drawn with a "short history" warning. */
export const SHORT_COVERAGE_YEARS = 3;
export const SHORT_EPS_PERIODS = 8;
export const RIVER_PERCENTILES = [10, 30, 50, 70, 90] as const;
export type RiverPercentile = (typeof RIVER_PERCENTILES)[number];

export type EpsBasis = 'ttm' | 'annual';

export interface EpsPeriod {
  end: string;
  endSec: number;
  /** First instant the figure may be used (end + publish delay). */
  availSec: number;
  /** A historical fill must not hide the previously observable empty quarter. */
  blankFromSec?: number;
  /** Diluted EPS, else basic; null when the file has neither. */
  eps: number | null;
  /** True when this period only had basic EPS. */
  basic: boolean;
  /** Why `eps` is null: a rejected grade, an unknown share basis, or no EPS in the file. */
  blocked?: 'quality' | 'basis' | 'missing';
  /** Reported period end when the EPS evidence names one (AAPL: 2026-09-26 for the vendor's 2026-09-30). */
  reportedEnd?: string;
  /** False while `availSec` is only the assumed publish delay. */
  dated: boolean;
}

export interface EpsPeriods {
  quarters: EpsPeriod[];
  annuals: EpsPeriod[];
  notes: string[];
  /**
   * Taiwan 配股 events (null: none recorded). With them every EPS in `epsAt` is put on the share basis of the
   * observation day (reported EPS ÷ the stock dividends with ex-rights between its report and that day), the basis
   * of the unadjusted price, so a TTM that crosses an ex-rights date adds like with like.
   */
  stockDividends?: readonly StockDividendEvent[] | null;
  /** Taiwan loss-offset capital reductions (減資彌補虧損), applied like the 配股 on the observation day's basis. */
  capitalReductions?: readonly CapitalReductionEvent[] | null;
}

export interface EpsPoint {
  eps: number;
  basis: EpsBasis;
  /** End date of the newest period in the figure. */
  periodEnd: string;
  /** True when any summed period only had basic EPS. */
  usedBasic: boolean;
}

export const dateToSec = (day: string): number => Date.parse(`${day}T00:00:00Z`) / 1000;
const newYorkFilingDate = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit',
});
const afterUsFilingDay = (daySec: number): number => daySec + DAY_SECONDS + 5 * 3600;

function actualUsPublication(end: string, day: string | undefined, filedAt: string | undefined): number {
  const daySec = day && day >= end ? dateToSec(day) : NaN;
  const instant = filedAt ? Date.parse(filedAt) / 1000 : NaN;
  if (Number.isFinite(instant)) {
    const parts = newYorkFilingDate.formatToParts(instant * 1000);
    const part = (kind: 'year' | 'month' | 'day') => parts.find(item => item.type === kind)?.value;
    const date = [part('year'), part('month'), part('day')].join('-');
    if (date >= end && (day === undefined || Number.isFinite(daySec) && date === day)) return instant;
  }
  // A date-only SEC report first becomes eligible after the full filing day in New York.
  // 05:00 UTC is after NY midnight in both EST and EDT, before the next regular session.
  return afterUsFilingDay(daySec);
}

/** Publish delay (days) of a period of this market; `yearEnd` for fiscal Q4 and annual figures. */
export function publishDelayDays(market: 'US' | 'TW', kind: 'quarter' | 'annual', fq: number | null, yearEnd = false): number {
  if (kind === 'annual' || fq === 4 || yearEnd) return PUBLISH_DELAY_DAYS[market].yearEnd;
  if (market === 'TW' && fq === 2) return PUBLISH_DELAY_DAYS.TW.secondQuarter;
  return PUBLISH_DELAY_DAYS[market].quarter;
}

/**
 * Same policy as build_growth.py: US C, D and B grades never count; a US Q4 counts when graded A, Y or ungraded
 * (strict mode, STRICT_Q4_EPS, accepts only A). Other markets are not gated.
 */
const STRICT_Q4_EPS = false;

function gradeUsable(grade: string | undefined, isQ4: boolean): boolean {
  if (grade === 'B' || grade === 'C' || grade === 'D') return false;
  if (!isQ4) return true;
  return STRICT_Q4_EPS ? grade === 'A' : grade === undefined || grade === 'A' || grade === 'Y';
}

/** Per period: the split factor to divide the file's EPS by, or the EPS to use instead (a recomputed derived Q4). */
type PeriodBasis = number | { eps: number };

/**
 * Split basis per period of a block: split-adjusted prices need EPS on the latest split basis, so a period the file
 * left on a pre-split basis (confirmed by its implied share count, epsBasis.ts) is divided by that split ratio. A
 * derived Q4 across a share-basis change uses its recomputed value (restated annual − restated Q1..Q3, epsBasis.ts)
 * brought back to its report's 配股／減資 basis (× shareFactor), since epsAt applies those up to the observation day;
 * one that cannot be recomputed has no usable EPS (NaN).
 */
function splitBasis(history: FinancialHistory, kind: 'annual' | 'quarterly'): PeriodBasis[] {
  return epsAdjustments(history, kind).map((adjustment) => {
    if (adjustment === null) return 1;
    if (adjustment.mixedQ4) return NaN;
    if (adjustment.derivedQ4) return { eps: Math.round(adjustment.derivedQ4.restated * adjustment.shareFactor * 1e4) / 1e4 + 0 };
    return adjustment.splitFactor;
  });
}

function periodsOf(series: FinancialSeries, kind: 'quarter' | 'annual', market: 'US' | 'TW', annualEnds: ReadonlyMap<string, string | null>, cutoff: string | null, basis?: readonly PeriodBasis[]): EpsPeriod[] {
  const out: EpsPeriod[] = [];
  series.end.forEach((keyEnd, index) => {
    if (cutoff !== null && keyEnd < cutoff) return;
    const end = actualFiscalEnd(series, index);
    const periodBasis = basis?.[index] ?? 1;
    const splitFactor = typeof periodBasis === 'number' ? periodBasis : 1;
    const evidence = series.epsQuality?.[index];
    const isQ4 = market === 'US' && kind === 'quarter' && series.fq[index] === 4;
    const gated = market === 'US';
    const diluted = gated && !gradeUsable(evidence?.epsDiluted, isQ4) ? null : (series.values.epsDiluted[index] ?? null);
    const basicValue = gated && !gradeUsable(evidence?.epsBasic, isQ4) ? null : (series.values.epsBasic[index] ?? null);
    const raw = kind === 'quarter' && series.yearBasis?.[index]?.epsDiluted ? null : diluted ?? basicValue;
    const eps =
      raw === null || Number.isNaN(splitFactor) ? null : typeof periodBasis !== 'number' ? periodBasis.eps : splitFactor === 1 ? raw : raw / splitFactor;
    const filed = diluted !== null ? evidence?.epsDilutedFiled : evidence?.epsBasicFiled;
    const filedAt = diluted !== null ? evidence?.epsDilutedFiledAt : evidence?.epsBasicFiledAt;
    const reviewed = evidence?.historicalBlankQ4 || evidence?.historicalBlankStatement || evidence?.reviewedDateOnly;
    // A receipt for a supplemental income statement verified diluted, not basic, Yahoo EPS.
    const supplement = market === 'US' && !reviewed && diluted !== null && series.fieldSrc?.[index]?.epsDiluted === 'yahoo'
      ? series.secIncomeFiling?.[index] : null;
    // The 10-K that reported the year also made the Q4 derived from it known.
    const receipt = (series.fieldSrc?.[index]?.[diluted !== null ? 'epsDiluted' : 'epsBasic'] ?? series.src[index]) === 'sec'
      ? series.epsFiled?.[index] ?? (isQ4 ? annualEnds.get(keyEnd) : null) : null;
    const publication = market === 'US' && !reviewed && raw !== null
      ? actualUsPublication(end, filed ?? supplement?.filed ?? receipt ?? undefined, filed || filedAt ? filedAt : supplement?.filedAt)
      : NaN;
    const isYearEnd = kind === 'annual' || series.fq[index] === 4 || annualEnds.has(keyEnd);
    const delay = publishDelayDays(market, kind, kind === 'quarter' ? (series.fq[index] ?? null) : null, annualEnds.has(keyEnd));
    const endSec = dateToSec(end);
    const dateSec = filed && filed >= end ? dateToSec(filed) : NaN;
    // Preserve separate, stricter confirmation behavior for reviewed historical fills and prior TW policy.
    const keptFilingSec = reviewed && evidence?.reviewedDateOnly ? afterUsFilingDay(dateSec)
      : market === 'TW' || reviewed ? dateSec : NaN;
    const missing = !Number.isFinite(publication) && !Number.isFinite(keptFilingSec);
    const defaultDelay = market === 'US' && isYearEnd && missing ? US_UNFILED_YEAR_END_FALLBACK_DAYS : delay;
    const defaultAvailableSec = endSec + defaultDelay * DAY_SECONDS;
    const availSec = Number.isFinite(publication) ? publication
      : Number.isFinite(keptFilingSec) ? Math.max(defaultAvailableSec, keptFilingSec) : defaultAvailableSec;
    const period: EpsPeriod = { end, endSec, availSec, eps, basic: diluted === null && basicValue !== null, dated: !missing };
    if (eps === null) period.blocked = Number.isNaN(splitFactor) ? 'basis'
      : (series.values.epsDiluted[index] ?? series.values.epsBasic[index] ?? null) !== null ? 'quality' : 'missing';
    if (evidence?.epsDilutedEnd) period.reportedEnd = evidence.epsDilutedEnd;
    if ((isQ4 && evidence?.historicalBlankQ4) || evidence?.historicalBlankStatement) {
      const blankFromSec = endSec + (isYearEnd ? US_UNFILED_YEAR_END_FALLBACK_DAYS : delay) * DAY_SECONDS;
      if (blankFromSec < availSec) period.blankFromSec = blankFromSec;
    }
    out.push(period);
  });
  return out.sort((a, b) => a.endSec - b.endSec);
}

/**
 * EPS periods of a financials file, ready for `epsAt`. Unadjusted files that list a split keep only the
 * periods ending on or after the last split (earlier EPS is on the pre-split share basis, the prices are
 * not); a file flagged as cumulative quarters contributes annual figures only.
 */
export function buildEpsPeriods(history: FinancialHistory): EpsPeriods {
  const notes: string[] = [];
  const events = history.split.events;
  let cutoff: string | null = null;
  if (!history.split.adjusted && events.length > 0) {
    const last = events.reduce((max, event) => (event.date > max ? event.date : max), events[0]!.date);
    const earliest = [history.annual.end[0], history.quarterly.end[0]].filter((end): end is string => !!end).sort()[0];
    if (earliest !== undefined && last > earliest) {
      cutoff = last;
      notes.push(`財報檔未還原股票分割（${last}），${last} 之前的期別 EPS 已略過。`);
    }
  }
  const annualEnds = new Map(history.annual.end.map((end, i) => [end, history.annual.epsFiled?.[i] ?? null]));
  const annuals = periodsOf(history.annual, 'annual', history.market, annualEnds, cutoff, splitBasis(history, 'annual'));
  let quarters = periodsOf(history.quarterly, 'quarter', history.market, annualEnds, cutoff, splitBasis(history, 'quarterly'));
  if (history.quality.issues.includes('quarterly-ytd-suspected')) {
    quarters = [];
    notes.push('季度 EPS 疑似為年初累計值，改用年度 EPS。');
  }
  const taiwan = history.market === 'TW';
  return { quarters, annuals, notes, stockDividends: taiwan ? history.stockDividends : null, capitalReductions: taiwan ? history.capitalReductions : null };
}

const daysBetween = (a: number, b: number) => (b - a) / DAY_SECONDS;

/** EPS(TTM) as known at `obsSec`, or null when neither four published quarters nor a recent annual exist. */
export function epsAt(
  obsSec: number,
  periods: Pick<EpsPeriods, 'quarters' | 'annuals'> & Pick<EpsPeriods, 'stockDividends' | 'capitalReductions'>,
): EpsPoint | null {
  const events = periods.stockDividends ?? null;
  const reductions = periods.capitalReductions ?? null;
  const obsDay = new Date(obsSec * 1000).toISOString().slice(0, 10);
  const basisEps = (period: EpsPeriod): number | null =>
    events === null || period.eps === null ? period.eps : adjustEps(period.eps, period.end, events, obsDay, false, reductions);
  // Preserve the former blank slot for window selection, never its future EPS.
  const last4 = periods.quarters.filter((period) => (period.blankFromSec ?? period.availSec) <= obsSec).slice(-4);
  if (last4.length === 4 && last4.every((period) => period.availSec <= obsSec && basisEps(period) !== null)) {
    const consecutive = last4.every((period, i) => {
      if (i === 0) return true;
      const gap = daysBetween(last4[i - 1]!.endSec, period.endSec);
      return gap >= QUARTER_GAP_DAYS.min && gap <= QUARTER_GAP_DAYS.max;
    });
    const newest = last4[3]!;
    if (consecutive && daysBetween(newest.endSec, obsSec) <= MAX_TTM_AGE_DAYS) {
      return {
        eps: last4.reduce((sum, period) => sum + basisEps(period)!, 0),
        basis: 'ttm',
        periodEnd: newest.end,
        usedBasic: last4.some((period) => period.basic),
      };
    }
  }
  const annual = periods.annuals.filter((period) => (period.blankFromSec ?? period.availSec) <= obsSec).at(-1);
  if (annual && annual.availSec <= obsSec && basisEps(annual) !== null && daysBetween(annual.endSec, obsSec) <= MAX_ANNUAL_AGE_DAYS) {
    return { eps: basisEps(annual)!, basis: 'annual', periodEnd: annual.end, usedBasic: annual.basic };
  }
  return null;
}

/** Linear-interpolation percentile (numpy "linear") of an ascending array; p in 0..100. */
export function percentile(sorted: readonly number[], p: number): number {
  if (sorted.length === 0) return NaN;
  if (sorted.length === 1) return sorted[0]!;
  const position = (Math.min(100, Math.max(0, p)) / 100) * (sorted.length - 1);
  const lower = Math.floor(position);
  const upper = Math.ceil(position);
  return sorted[lower]! + (sorted[upper]! - sorted[lower]!) * (position - lower);
}

/** Mid-rank percent rank (0..100) of `value` in an ascending array: ties count half. */
export function percentRank(sorted: readonly number[], value: number): number {
  if (sorted.length === 0) return NaN;
  let below = 0;
  let equal = 0;
  for (const item of sorted) {
    if (item < value) below++;
    else if (item === value) equal++;
  }
  return ((below + equal / 2) / sorted.length) * 100;
}

export type ExcludedReason = 'no-eps' | 'loss' | 'outlier';

export interface PePoint {
  /** Bar start (Unix seconds), as the provider returns it. */
  time: number;
  close: number;
  eps: number | null;
  basis: EpsBasis | null;
  /** End date of the newest period behind `eps`. */
  periodEnd: string | null;
  pe: number | null;
  excluded: ExcludedReason | null;
}

export interface RiverLevel {
  p: RiverPercentile;
  multiple: number;
}

export interface CurrentPe {
  pe: number;
  /** Percent rank 0..100 within the valid history (the current point included). */
  percentile: number;
  /** (current ÷ median − 1) × 100. */
  premiumPct: number;
  median: number;
  eps: number;
  basis: EpsBasis;
  epsPeriodEnd: string;
  close: number;
  time: number;
}

/** The newest reported quarter while the river's latest EPS does not include it yet, and why. */
export interface PendingQuarter {
  end: string;
  reason: 'quality' | 'basis' | 'missing' | 'undated' | 'after-close' | 'incomplete';
}

export interface PeRiverModel {
  points: PePoint[];
  pendingQuarter: PendingQuarter | null;
  validCount: number;
  levels: RiverLevel[];
  current: CurrentPe | null;
  /** Why there is no current P/E although the river exists (latest EPS ≤ 0 or missing). */
  currentReason: string | null;
  /** Years from the first valid point to the last bar. */
  coverageYears: number;
  /** Years covered by the price bars. */
  priceYears: number;
  basisCounts: Record<EpsBasis, number>;
  /** Distinct EPS figures behind the valid points (the true number of independent observations). */
  epsPeriodCount: number;
  excluded: Record<ExcludedReason, number>;
  usedBasic: boolean;
  short: boolean;
  notes: string[];
  lastTime: number;
}

export type PeRiverUnavailableReason = 'no-bars' | 'price-basis' | 'foreign' | 'currency' | 'no-eps' | 'insufficient';

export type PeRiverResult =
  | { status: 'ok'; model: PeRiverModel }
  | {
      status: 'unavailable';
      reason: PeRiverUnavailableReason;
      message: string;
      /** Present for 'insufficient': what there was. */
      validCount?: number;
      epsPeriodCount?: number;
      coverageYears?: number;
      priceYears?: number;
      notes: string[];
    };

export interface PriceBar {
  time: number;
  close: number;
  /** Verified/conservative weekly publication cutoff calculated with the price snapshot. */
  observedAt?: number;
}

export interface PeRiverOptions {
  /** Data date in Unix seconds (the retrieval time); caps the observation date of the newest bar. */
  asOfSec: number;
  /** `BarResult.priceBasis`; anything but 'split-adjusted' makes the river unavailable. */
  priceBasis: string | undefined;
  calendar?: PeSessionCalendar;
}

export const INSUFFICIENT_MESSAGE = '歷史資料不足，無法畫出本益比河流';

const unavailable = (reason: PeRiverUnavailableReason, message: string, extra: Partial<Extract<PeRiverResult, { status: 'unavailable' }>> = {}): PeRiverResult => ({
  status: 'unavailable',
  reason,
  message,
  notes: [],
  ...extra,
});

const YEAR_SECONDS = 365.25 * DAY_SECONDS;

/** Price-basis, issuer and currency checks shared by the river and the chart's P/E pane. */
export function peInputUnavailable(history: FinancialHistory, priceBasis: string | undefined): PeRiverResult | null {
  if (priceBasis !== 'split-adjusted')
    return unavailable('price-basis', '股價資料未確認已還原股票分割，與 EPS 口徑可能不一致，不畫本益比河流。');
  if (history.foreignReporter || history.quality.issues.includes('foreign-filer')) {
    const message = history.adrRatio
      ? '此外國發行人的 EPS 已按每 ADR 換算；本站尚未支援此類財報的本益比河流。'
      : '外國發行人的 EPS 為每普通股，股價為每 ADR，口徑不同，不畫本益比河流。';
    return unavailable('foreign', message);
  }
  const priceCurrency = history.market === 'TW' ? 'TWD' : 'USD';
  if (history.currency !== priceCurrency || history.quality.issues.includes('foreign-currency') || history.quality.issues.includes('currency-changed'))
    return unavailable('currency', `財報幣別（${history.currency}）與股價幣別（${priceCurrency}）不一致，不畫本益比河流。`);
  return null;
}

/** A chart close and the moment it became known (the bar's close, capped at the data date). */
export interface ObservedPrice {
  time: number;
  close: number;
  observedAt: number;
}

export type PeSeriesResult =
  | { status: 'ok'; points: { time: number; pe: number | null }[] }
  | { status: 'unavailable'; message: string };

/**
 * P/E for every chart close: the close divided by the EPS (TTM, else annual) already
 * published when that close was observed. Loss, missing EPS or a P/E above PE_MAX is null.
 */
export function peAtPrices(history: FinancialHistory, prices: readonly ObservedPrice[], priceBasis: string | undefined): PeSeriesResult {
  const guard = peInputUnavailable(history, priceBasis);
  if (guard?.status === 'unavailable') return { status: 'unavailable', message: guard.message };
  const periods = buildEpsPeriods(history);
  if (!periods.quarters.some((p) => p.eps !== null) && !periods.annuals.some((p) => p.eps !== null))
    return { status: 'unavailable', message: '沒有可用的 EPS 資料，無法畫出本益比河流。' };
  const points = prices
    .filter((price) => Number.isFinite(price.time) && Number.isFinite(price.close) && price.close > 0 && Number.isFinite(price.observedAt))
    .sort((a, b) => a.time - b.time)
    .map((price) => {
      const eps = epsAt(price.observedAt, periods)?.eps;
      const pe = eps !== undefined && eps > 0 ? price.close / eps : null;
      return { time: price.time, pe: pe !== null && pe <= PE_MAX ? pe : null };
    });
  return { status: 'ok', points };
}


function pendingQuarter(periods: EpsPeriods, usedEnd: string | null, observedAt: number): PendingQuarter | null {
  const newest = periods.quarters.at(-1);
  if (!newest || (usedEnd !== null && usedEnd >= newest.end)) return null;
  const reason = newest.blocked ?? (newest.availSec <= observedAt ? 'incomplete' : newest.dated ? 'after-close' : 'undated');
  return { end: newest.reportedEnd ?? newest.end, reason };
}

/** Builds the P/E river model for one stock from its financials file and weekly (or monthly) bars. */
export function buildPeRiver(history: FinancialHistory, bars: readonly PriceBar[], options: PeRiverOptions): PeRiverResult {
  const sorted = bars.filter((bar) => Number.isFinite(bar.time) && Number.isFinite(bar.close) && bar.close > 0).sort((a, b) => a.time - b.time);
  if (sorted.length === 0) return unavailable('no-bars', '沒有股價資料，無法畫出本益比河流。');
  const guard = peInputUnavailable(history, options.priceBasis);
  if (guard) return guard;

  const periods = buildEpsPeriods(history);
  if (!periods.quarters.some((p) => p.eps !== null) && !periods.annuals.some((p) => p.eps !== null))
    return unavailable('no-eps', '沒有可用的 EPS 資料，無法畫出本益比河流。', { notes: periods.notes });

  const points: PePoint[] = [];
  const excluded: Record<ExcludedReason, number> = { 'no-eps': 0, loss: 0, outlier: 0 };
  let lossWeeks = 0;
  const basisCounts: Record<EpsBasis, number> = { ttm: 0, annual: 0 };
  const epsKeys = new Set<string>();
  const valid: number[] = [];
  let usedBasic = false;
  let firstValid: number | null = null;
  let lastObservation = NaN;
  const profile = getMarketProfile(history.symbol);
  for (const bar of sorted) {
    const observation = history.market === 'US'
      ? Math.min(bar.observedAt ?? peObservationTime(bar.time, '1W', profile, options.asOfSec, options.calendar), options.asOfSec)
      : Math.min(bar.time + BAR_OBSERVATION_OFFSET_DAYS * DAY_SECONDS, options.asOfSec);
    lastObservation = observation;
    const point = Number.isFinite(observation) ? epsAt(observation, periods) : null;
    if (!point) {
      excluded['no-eps']++;
      points.push({ time: bar.time, close: bar.close, eps: null, basis: null, periodEnd: null, pe: null, excluded: 'no-eps' });
      continue;
    }
    if (!(point.eps > 0)) {
      excluded.loss++;
      if (point.eps < 0) lossWeeks++;
      points.push({ time: bar.time, close: bar.close, eps: point.eps, basis: point.basis, periodEnd: point.periodEnd, pe: null, excluded: 'loss' });
      continue;
    }
    const pe = bar.close / point.eps;
    if (!(pe <= PE_MAX)) {
      excluded.outlier++;
      points.push({ time: bar.time, close: bar.close, eps: point.eps, basis: point.basis, periodEnd: point.periodEnd, pe: null, excluded: 'outlier' });
      continue;
    }
    basisCounts[point.basis]++;
    epsKeys.add(`${point.basis}|${point.periodEnd}`);
    valid.push(pe);
    usedBasic ||= point.usedBasic;
    firstValid ??= bar.time;
    points.push({ time: bar.time, close: bar.close, eps: point.eps, basis: point.basis, periodEnd: point.periodEnd, pe, excluded: null });
  }

  const lastBar = sorted[sorted.length - 1]!;
  const priceYears = (lastBar.time - sorted[0]!.time) / YEAR_SECONDS;
  const coverageYears = firstValid === null ? 0 : (lastBar.time - firstValid) / YEAR_SECONDS;
  if (valid.length < MIN_VALID_POINTS || epsKeys.size < MIN_EPS_PERIODS)
    return unavailable('insufficient',
      lossWeeks > sorted.length / 2 ? '多數期間虧損，無法畫出本益比河流' : INSUFFICIENT_MESSAGE, {
      validCount: valid.length,
      epsPeriodCount: epsKeys.size,
      coverageYears,
      priceYears,
      notes: periods.notes,
    });

  const ascending = [...valid].sort((a, b) => a - b);
  const levels: RiverLevel[] = RIVER_PERCENTILES.map((p) => ({ p, multiple: percentile(ascending, p) }));
  const median = percentile(ascending, 50);
  const lastPoint = points[points.length - 1]!;
  let current: CurrentPe | null = null;
  let currentReason: string | null = null;
  if (lastPoint.pe !== null && lastPoint.basis !== null && lastPoint.eps !== null && lastPoint.periodEnd !== null) {
    current = {
      pe: lastPoint.pe,
      percentile: percentRank(ascending, lastPoint.pe),
      premiumPct: (lastPoint.pe / median - 1) * 100,
      median,
      eps: lastPoint.eps,
      basis: lastPoint.basis,
      epsPeriodEnd: lastPoint.periodEnd,
      close: lastPoint.close,
      time: lastPoint.time,
    };
  } else {
    currentReason =
      lastPoint.excluded === 'loss'
        ? '最近的 EPS 為負值（虧損），目前本益比不適用。'
        : lastPoint.excluded === 'outlier'
          ? `目前本益比高於 ${PE_MAX} 倍（EPS 趨近零），視為無意義。`
          : '最新一期沒有可用的 EPS，無法計算目前本益比。';
  }
  const notes = [...periods.notes];
  return {
    status: 'ok',
    model: {
      points,
      pendingQuarter: pendingQuarter(periods, lastPoint.periodEnd, lastObservation),
      validCount: valid.length,
      levels,
      current,
      currentReason,
      coverageYears,
      priceYears,
      basisCounts,
      epsPeriodCount: epsKeys.size,
      excluded,
      usedBasic,
      short: coverageYears < SHORT_COVERAGE_YEARS || epsKeys.size < SHORT_EPS_PERIODS,
      notes,
      lastTime: lastBar.time,
    },
  };
}

/** Price of one river line at every bar: EPS × multiple where the P/E is valid, otherwise null (gap). */
export function riverLine(model: PeRiverModel, level: RiverLevel): (number | null)[] {
  return model.points.map((point) => (point.pe !== null && point.eps !== null ? point.eps * level.multiple : null));
}

export type PeZone = 'very-low' | 'low' | 'middle' | 'high' | 'very-high';

/** Where a percent rank sits against the P10 / P30 / P70 / P90 lines. */
export function zoneOf(percentRankValue: number): PeZone {
  if (percentRankValue < 10) return 'very-low';
  if (percentRankValue < 30) return 'low';
  if (percentRankValue < 70) return 'middle';
  if (percentRankValue < 90) return 'high';
  return 'very-high';
}

export const ZONE_TEXT: Record<PeZone, string> = {
  'very-low': '低於歷史 P10，落在自己歷史最便宜的一成',
  low: '介於 P10–P30，相對自己的歷史偏低',
  middle: '介於 P30–P70，落在自己歷史的中間區',
  high: '介於 P70–P90，相對自己的歷史偏高',
  'very-high': '高於歷史 P90，落在自己歷史最貴的一成',
};

/** 12.34 → 「12.3x」. */
export const formatMultiple = (value: number): string => `${value.toFixed(1)}x`;
