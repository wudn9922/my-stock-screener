import type { FinancialHistory, PeriodKind } from './FinancialHistory';
import { epsAdjustments, reportedEpsAt, restatedEps } from './epsBasis';
import type { BarResult } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile } from '../market-data/MarketProfile';
import { barEndTime } from '../market-data/MarketTiming';

export interface EpsObservation {
  end: string;
  period: number | null;
  eps: number | null;
}
/**
 * Either rule qualifies. `longTerm`: the last 10–15 years are all positive with ≥70% growth years or all within
 * mean ±20%. `fiveYearGrowth`: the last 5 years are all positive and increase every year. When only the five-year
 * rule passes, years/growthShare/mean describe those 5 years and stableGrowth/stableRange stay false.
 */
export type Eligibility =
  | { applicable: true; years: number; growthShare: number; stableGrowth: boolean; stableRange: boolean; mean: number;
    longTerm: boolean; fiveYearGrowth: boolean; longTermReason: string | null }
  | { applicable: false; reason: string; fiveYearReason: string };
export interface Inertia {
  rates: [number, number, number];
  velocity: number;
  acceleration: number;
  nextGrowth: number;
  excessive: boolean;
}
export type Forecast =
  | { applicable: false; reason: string; inertia?: Inertia; inputs?: EpsObservation[] }
  | { applicable: true; inertia: Inertia; inputs: EpsObservation[]; base: EpsObservation; projectedEps: number; denominator: number; pe: number | null };

const consecutive = (rows: EpsObservation[]) =>
  rows.every((row, i) => row.period !== null && (i === 0 || row.period === rows[i - 1]!.period! + 1));
const valid = (row: EpsObservation): row is EpsObservation & { eps: number } =>
  row.eps !== null && Number.isFinite(row.eps);
const samePeriod = (current: EpsObservation, base: EpsObservation) => {
  const days = (Date.parse(current.end) - Date.parse(base.end)) / 86_400_000;
  return days >= 335 && days <= 395;
};

export function conservativePePriceIssue(history: FinancialHistory): string | null {
  const currency = getMarketProfile(history.symbol).currency;
  if (history.currency !== currency) return `財報幣別（${history.currency}）與股價幣別（${currency}）不同`;
  if (history.quality.issues.includes('currency-changed')) return '財報幣別曾變更，EPS 口徑需確認';
  const foreignReporter = history.foreignReporter || history.quality.issues.includes('foreign-filer');
  if (foreignReporter && !history.adrRatio) return 'ADR 價格與 EPS 股數基準不明';
  return null;
}

export function conservativePeClose(symbol: string, result: BarResult, now = Date.now() / 1000) {
  if (result.dataState === 'simulated' || result.priceBasis !== 'split-adjusted') return null;
  const market = result.market ?? getMarketProfile(symbol);
  // A cached snapshot taken during trading still contains a partial bar after the session ends.
  const observedAt = Math.min(now, result.asOf ?? now);
  // YahooNormalizer appends the Taiwan MIS overlay to the history source for that session only.
  const historySource = result.source.split(/ · 今日(?:來源|開高低／量)：/, 1)[0]!;
  const overlayQuote = historySource !== result.source ? result.quote : undefined;
  const overlayDate = overlayQuote && calendarDate(overlayQuote.asOf, market);
  for (let i = result.bars.length - 1; i >= 0; i--) {
    const bar = result.bars[i]!;
    if (!Number.isFinite(bar.time) || !Number.isFinite(bar.close) || bar.close <= 0) continue;
    const closesAt = barEndTime(bar.time, '1D', market);
    if (!(closesAt <= observedAt)) continue;
    const date = calendarDate(bar.time, market);
    const quote = date === overlayDate ? overlayQuote : undefined;
    if (quote && quote.asOf < closesAt) continue;
    const misClose = quote?.dataState === 'live' && quote.price === bar.close;
    return {
      value: bar.close,
      date,
      currency: market.currency,
      source: (misClose ? quote.source?.replace('證交所即時', '證交所 MIS') : null) ?? historySource,
      stale: result.cacheStatus === 'stale',
    };
  }
  return null;
}

/** Same default grading policy as build_growth.py eps_usable (Q4_EPS_STRICT off). */
export function epsGradeUsable(grade: string | undefined, q4: boolean): boolean {
  if (grade === 'B' || grade === 'C' || grade === 'D') return false;
  return !q4 || grade === undefined || grade === 'A' || grade === 'Y';
}

/** Preserve missing and low-confidence slots, never bridge gaps or substitute another quarter. */
export function conservativeEps(history: FinancialHistory, kind: PeriodKind): EpsObservation[] {
  const series = history[kind];
  const adjustment = history.market === 'TW' ? epsAdjustments(history, kind) : null;
  return series.end.map((end, i) => {
    const fy = series.fy[i], fq = series.fq[i];
    const period = fy == null || (kind === 'quarterly' && fq == null) ? null : kind === 'annual' ? fy : fy * 4 + fq! - 1;
    const grade = series.epsQuality?.[i];
    const q4 = kind === 'quarterly' && fq === 4;
    let eps = history.market === 'TW'
      ? restatedEps(reportedEpsAt(series, i), adjustment?.[i])
      : (epsGradeUsable(grade?.epsDiluted, q4) ? series.values.epsDiluted[i] ?? null : null)
        ?? (epsGradeUsable(grade?.epsBasic, q4) ? series.values.epsBasic[i] ?? null : null);
    if (kind === 'quarterly' && history.quality.issues.includes('quarterly-ytd-suspected')) eps = null;
    if (kind === 'annual' && history.market === 'US' && history.quality.issues.includes('eps-annual-summed')) eps = null;
    return { end, period, eps };
  });
}

type RuleResult = { applicable: true; values: number[] } | { applicable: false; reason: string };

/** Shared validity checks: consecutive fiscal years about a year apart, each EPS usable and positive. */
function positiveAnnualEps(rows: EpsObservation[]): RuleResult {
  if (!consecutive(rows) || rows.slice(1).some((row, i) => !samePeriod(row, rows[i]!)))
    return { applicable: false, reason: '年度財報期別不連續或不明' };
  for (const row of rows) {
    if (!valid(row)) return { applicable: false, reason: `${row.end} EPS 缺值、低信心或無法還原` };
    if (row.eps <= 0) return { applicable: false, reason: `${row.end} EPS 非正值（${row.eps.toFixed(2)}）` };
  }
  return { applicable: true, values: rows.map(row => row.eps!) };
}

function assessFiveYearGrowth(annual: EpsObservation[]): RuleResult {
  const rows = annual.slice(-5);
  if (rows.length < 5) return { applicable: false, reason: `年度 EPS 年數不足（${rows.length} 年，至少 5 年）` };
  const checked = positiveAnnualEps(rows);
  if (!checked.applicable) return checked;
  const flat = rows.findIndex((row, i) => i > 0 && row.eps! <= rows[i - 1]!.eps!);
  return flat < 0 ? checked
    : { applicable: false, reason: `${rows[flat]!.end} EPS 未高於前一年（${rows[flat - 1]!.eps!.toFixed(2)} → ${rows[flat]!.eps!.toFixed(2)}）` };
}

const growthShareOf = (values: number[]) => values.slice(1).filter((v, i) => v > values[i]!).length / (values.length - 1);
const meanOf = (values: number[]) => values.reduce((a, b) => a + b, 0) / values.length;

export function assessEligibility(annual: EpsObservation[]): Eligibility {
  const five = assessFiveYearGrowth(annual);
  const rows = annual.slice(-15);
  let longTermReason: string;
  if (rows.length < 10) longTermReason = `年度 EPS 年數不足（${rows.length} 年，至少 10 年）`;
  else {
    const checked = positiveAnnualEps(rows);
    if (!checked.applicable) longTermReason = checked.reason;
    else {
      const values = checked.values;
      const mean = meanOf(values);
      const growthShare = growthShareOf(values);
      const stableGrowth = growthShare >= 0.7;
      const stableRange = values.every(v => v >= mean * 0.8 && v <= mean * 1.2);
      if (stableGrowth || stableRange)
        return { applicable: true, years: values.length, growthShare, stableGrowth, stableRange, mean,
          longTerm: true, fiveYearGrowth: five.applicable, longTermReason: null };
      longTermReason = `僅 ${(growthShare * 100).toFixed(1)}% 的年份成長，且年度 EPS 超出平均值 ±20%`;
    }
  }
  if (!five.applicable) return { applicable: false, reason: longTermReason, fiveYearReason: five.reason };
  return { applicable: true, years: five.values.length, growthShare: growthShareOf(five.values), stableGrowth: false,
    stableRange: false, mean: meanOf(five.values), longTerm: false, fiveYearGrowth: true, longTermReason };
}

/** Inputs and outputs are percentage points, not decimal fractions. */
export function extrapolateGrowth(rates: [number, number, number]): Inertia {
  const [g1, g2, g3] = rates;
  const velocity = g3 - g2;
  const acceleration = velocity - (g2 - g1);
  const nextGrowth = g3 + velocity + acceleration;
  return { rates, velocity, acceleration, nextGrowth, excessive: Math.abs(nextGrowth) > 100 };
}

export function forecastInertia(observations: EpsObservation[], kind: PeriodKind, price: number | null): Forecast {
  const quarterly = kind === 'quarterly';
  const rows = observations.slice(quarterly ? -7 : -4);
  const bad = (reason: string, inertia?: Inertia): Forecast => ({ applicable: false, reason, inertia, inputs: rows });
  if (rows.length < (quarterly ? 7 : 4)) return bad(quarterly ? '需要最近 7 季 EPS' : '需要最近 4 年 EPS');
  if (!consecutive(rows)) return bad('財報期別不連續或不明');
  const missing = rows.find(row => !valid(row));
  if (missing) return bad(`${missing.end} EPS 缺值、低信心或無法還原`);
  const step = quarterly ? 4 : 1;
  const rates: number[] = [];
  for (let i = 0; i < 3; i++) {
    const base = rows[i]!, current = rows[i + step]!;
    if (!samePeriod(current, base)) return bad('年增率比較期別非相隔一年');
    if (base.eps! <= 0) return bad(`${base.end} 基期 EPS ≤ 0`);
    rates.push((current.eps! / base.eps! - 1) * 100);
  }
  const inertia = extrapolateGrowth([rates[0]!, rates[1]!, rates[2]!]);
  const base = rows[3]!;
  if (base.eps! <= 0) return bad(`${base.end} 預估基期 EPS ≤ 0`, inertia);
  const projectedEps = base.eps! * (1 + inertia.nextGrowth / 100);
  const denominator = quarterly ? projectedEps + rows.slice(-3).reduce((sum, row) => sum + row.eps!, 0) : projectedEps;
  if (!Number.isFinite(projectedEps) || !Number.isFinite(denominator) || projectedEps <= 0 || denominator <= 0)
    return bad('預估 EPS ≤ 0 或數值無效', inertia);
  const pe = price !== null && price > 0 ? price / denominator : null;
  return { applicable: true, inertia, inputs: rows, base, projectedEps, denominator, pe: Number.isFinite(pe) ? pe : null };
}
