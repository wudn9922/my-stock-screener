import { growth, margin } from './FinancialCalculations';
import type { FinancialHistory, FinancialSeries, PeriodKind, RawField, StockDividendEvent } from './FinancialHistory';
import { DERIVED_Q4_REPORTED_NOTE, MIXED_Q4_REASON, RESTATED_EPS_HELP, adjustmentText, epsAdjustments, restatedEps, type EpsAdjustment, type EpsDisplayBasis } from './epsBasis';

/**
 * Derived statement metrics for the financials page. This is the only place the formulas live
 * (design B-3): every value carries its basis, the formula text and the inputs it was computed from,
 * so the UI can show exactly what was substituted. Percentages are in percent (12.3 = 12.3%), money in
 * the statement currency, multiples in times.
 */

export type MetricUnit = 'money' | 'eps' | 'pct' | 'times';
/**
 * reported: straight from the statements · derived: rebuilt from other lines (gross profit = revenue −
 * cost) · basic: basic EPS because diluted is missing · approx: an average had only one end point ·
 * statutory-tax: NOPAT used the statutory rate · ttm: sum of the latest four consecutive quarters.
 */
export type Basis = 'reported' | 'derived' | 'basic' | 'approx' | 'statutory-tax' | 'ttm' | 'restated';

export interface MetricInput {
  label: string;
  value: number | null;
  unit: MetricUnit;
}
interface EpsDisclosure {
  source: 'SEC 8-K EX-99.1';
  end: string | null;
}

export interface MetricResult {
  value: number | null;
  basis: Basis;
  /** Formula in words, e.g. 「毛利 ÷ 營收」. */
  formula: string;
  inputs: MetricInput[];
  /** Caveats in plain Chinese (approximation, statutory tax, abnormal rate…). */
  notes: string[];
  /** Why the value is null, when it is. */
  reason?: string;
  /** Why the source itself has no such figure (explainView); also inside `reason`. */
  why?: string;
  /** Effective tax rate below 0% or above 60%: shown as is but flagged. */
  abnormal?: boolean;
  /** Which operating income line an OI-based metric used. */
  oiField?: 'operatingIncomeReported' | 'operatingIncome';
  /** Comparison override for share adjustments and incompatible fiscal-year fields. */
  comparable?: number | null;
  /** EPS only, when `value` is the restated figure: the reported (公告) EPS behind it. */
  reported?: number | null;
  /** Source of the directly used diluted EPS (of the original input when this metric is adjusted). */
  epsDisclosure?: EpsDisclosure;
  /** EPS only: the year minus three quarters, and another calculation says something clearly different. */
  doubtful?: boolean;
}

export interface MetricContext {
  kind: PeriodKind;
  series: FinancialSeries;
  market: 'US' | 'TW';
  /** Bank / insurer statement format: no gross profit concept, so gross profit is not applicable. */
  financialSector: boolean;
  /** Taiwan 配股 events of the file; null when it has none recorded. */
  stockDividends?: readonly StockDividendEvent[] | null;
  /** Per period: what puts the EPS on today's share basis (epsBasis.ts); absent → EPS as reported only. */
  epsAdjustments?: readonly (EpsAdjustment | null)[];
  /** Which EPS `eps` shows: restated (default) or reported (公告). Year-over-year always compares restated values. */
  epsBasis?: EpsDisplayBasis;
}
/**
 * Financial-sector format, as the builder flags it: the recent periods have no gross profit (or revenue with
 * cost of revenue) line, or no operating income. Gross profit is then not applicable (banks, insurers).
 */
export function isFinancialSector(history: FinancialHistory): boolean {
  return history.quality.issues.includes('financial-sector-format');
}
export const contextOf = (history: FinancialHistory, kind: PeriodKind, epsBasis: EpsDisplayBasis = 'restated'): MetricContext => ({
  kind,
  series: history[kind],
  market: history.market,
  financialSector: isFinancialSector(history),
  stockDividends: history.market === 'TW' ? history.stockDividends : null,
  epsAdjustments: epsAdjustments(history, kind),
  epsBasis,
});

export const FIELD_LABELS: Record<RawField, string> = {
  revenue: '營收',
  costOfRevenue: '營業成本',
  grossProfit: '毛利',
  operatingIncome: '營業利益欄位',
  operatingIncomeReported: '列示營業利益欄位',
  pretaxIncome: '稅前淨利',
  taxProvision: '所得稅費用',
  netIncome: '淨利（歸屬普通股）',
  epsDiluted: '稀釋 EPS',
  epsBasic: '基本 EPS',
  dilutedShares: '稀釋加權股數',
  interestExpense: '利息費用',
  operatingCashFlow: '營業現金流',
  capex: '資本支出',
  fcfYahoo: 'Yahoo 自由現金流',
  equity: '股東權益',
  totalDebt: '有息負債',
  cash: '現金及短期投資',
  totalAssets: '總資產',
  dividendsPaid: '現金股利',
  buybacks: '買回庫藏股',
};

// ------------------------------------------------------------------ dates and fiscal labels

const DAY_MS = 86_400_000;
const dayNumber = (end: string) => Date.parse(`${end}T00:00:00Z`) / DAY_MS;
/** Whole days from `a` to `b` (positive when `b` is later). */
export const daysBetween = (a: string, b: string) => Math.round(dayNumber(b) - dayNumber(a));

const YOY_DAYS = 365;
const YOY_TOLERANCE_DAYS = 25;

/**
 * Index of the period that ended 365 ± 25 days before `ends[index]`, closest to 365 (ties keep the
 * earlier one) — the same rule as year_ago_index in build_fundamentals_us.py, used for annual and
 * quarterly periods alike.
 */
export function yearAgoIndex(ends: readonly string[], index: number): number | null {
  const ended = ends[index];
  if (ended === undefined) return null;
  let best: { distance: number; index: number } | null = null;
  for (let other = 0; other < index; other++) {
    const distance = Math.abs(daysBetween(ends[other]!, ended) - YOY_DAYS);
    if (distance <= YOY_TOLERANCE_DAYS && (best === null || distance < best.distance)) best = { distance, index: other };
  }
  return best?.index ?? null;
}

/**
 * 52/53-week calendars end on the first days of a month (2023-12-30, then 2025-01-04): an end on the
 * 1st–7th belongs to the previous month. For the fiscal year this is the design rule「期末日落1月1–7日
 * FY = 年 − 1」; applying it to every month also keeps fyEndMonth and quarter numbers stable.
 */
export function effectiveMonth(end: string): { year: number; month: number } {
  const [year, month, day] = end.split('-').map(Number) as [number, number, number];
  if (day <= 7) return month === 1 ? { year: year - 1, month: 12 } : { year, month: month - 1 };
  return { year, month };
}

/** Fiscal year-end month: the most frequent (effective) month of the annual period ends; ties → latest. */
export function inferFyEndMonth(annualEnds: readonly string[]): number | null {
  const counts = new Map<number, number>();
  for (const end of annualEnds) {
    const { month } = effectiveMonth(end);
    counts.set(month, (counts.get(month) ?? 0) + 1);
  }
  let best: number | null = null;
  let bestCount = 0;
  for (let index = annualEnds.length - 1; index >= 0; index--) {
    const month = effectiveMonth(annualEnds[index]!).month;
    const count = counts.get(month)!;
    if (count > bestCount) {
      best = month;
      bestCount = count;
    }
  }
  return best;
}

/** The file's fyEndMonth, else inferred from the annual ends, else December. */
export function fyEndMonthOf(history: FinancialHistory): number {
  return history.fyEndMonth ?? inferFyEndMonth(history.annual.end) ?? 12;
}

/**
 * Fiscal year of a period. Annual: the (effective) calendar year of the end date. Quarterly: the fiscal
 * year the quarter belongs to, i.e. the year of its fiscal year end (Apple's December quarter is FY+1 Q1).
 */
export function fiscalYearOf(end: string, fyEndMonth: number, kind: PeriodKind = 'annual'): number {
  const { year, month } = effectiveMonth(end);
  if (kind === 'annual') return year;
  // Same rule as fiscal_quarter() in build_financials.py: walk forward or back to the fiscal year end
  // whose distance best matches the quarter number (Q1 ends 9 months before it, Q4 at it).
  const target = (4 - fiscalQuarterOf(end, fyEndMonth)) * 3;
  const ahead = (((fyEndMonth - month) % 12) + 12) % 12;
  const toYearEnd = Math.abs(ahead - target) <= Math.abs(ahead - 12 - target) ? ahead : ahead - 12;
  return Math.floor((year * 12 + (month - 1) + toYearEnd) / 12);
}

/** m = (end month − fyEndMonth + 12) % 12; round(m / 3): 0 → Q4, 1 → Q1, 2 → Q2, 3 → Q3 (4 → Q4). */
export function fiscalQuarterOf(end: string, fyEndMonth: number): 1 | 2 | 3 | 4 {
  const m = (effectiveMonth(end).month - fyEndMonth + 12) % 12;
  const k = Math.round(m / 3);
  return k === 1 ? 1 : k === 2 ? 2 : k === 3 ? 3 : 4;
}

export interface PeriodLabel {
  end: string;
  fy: number;
  fq: 1 | 2 | 3 | 4 | null;
  /** Axis text: `2024` (annual) or `Q1` (quarterly). */
  short: string;
  /** `FY2024` or `FY2025 Q1`. */
  long: string;
}

/**
 * True when nothing tells the fiscal calendar: no annual periods and the builder left every fq null
 * (it then writes fyEndMonth 12 as a placeholder). Taiwan companies always close in December.
 */
export function calendarQuartersOnly(history: FinancialHistory): boolean {
  return history.market !== 'TW' && !history.annual.end.length && history.quarterly.fq.every((fq) => fq === null);
}

export function periodLabels(history: FinancialHistory, kind: PeriodKind): PeriodLabel[] {
  const calendar = kind === 'quarterly' && calendarQuartersOnly(history);
  const month = calendar ? 12 : fyEndMonthOf(history);
  const prefix = calendar ? 'CY' : 'FY';
  return history[kind].end.map((end) => {
    const fy = fiscalYearOf(end, month, kind);
    if (kind === 'annual') return { end, fy, fq: null, short: String(fy), long: `FY${fy}` };
    const fq = fiscalQuarterOf(end, month);
    return { end, fy, fq, short: `Q${fq}`, long: `${prefix}${fy} Q${fq}` };
  });
}

// ------------------------------------------------------------------ trailing twelve months

const QUARTER_GAP = { min: 75, max: 105 };

/** True when quarters `index − count + 1 … index` exist and follow each other without a gap. */
export function consecutiveQuarters(ends: readonly string[], index: number, count = 4): boolean {
  if (index - count + 1 < 0 || index >= ends.length) return false;
  for (let i = index - count + 2; i <= index; i++) {
    const gap = daysBetween(ends[i - 1]!, ends[i]!);
    if (gap < QUARTER_GAP.min || gap > QUARTER_GAP.max) return false;
  }
  return true;
}

/** Sum of four consecutive quarters ending at `index`; null when one is missing or not consecutive. */
export function ttm(
  ends: readonly string[],
  index: number,
  pick: (quarter: number) => number | null,
): { value: number; parts: number[] } | null {
  if (!consecutiveQuarters(ends, index, 4)) return null;
  const parts: number[] = [];
  for (let i = index - 3; i <= index; i++) {
    const value = pick(i);
    if (value === null) return null;
    parts.push(value);
  }
  return { value: parts.reduce((sum, value) => sum + value, 0), parts };
}

// ------------------------------------------------------------------ helpers

const at = (ctx: MetricContext, field: RawField, index: number): number | null => ctx.series.values[field][index] ?? null;
const input = (label: string, value: number | null, unit: MetricUnit = 'money'): MetricInput => ({ label, value, unit });
const fieldInput = (ctx: MetricContext, field: RawField, index: number, unit: MetricUnit = 'money') =>
  input(FIELD_LABELS[field], at(ctx, field, index), unit);
const pct = (value: number) => value * 100;

function result(
  value: number | null,
  formula: string,
  inputs: MetricInput[],
  extra: Partial<Omit<MetricResult, 'value' | 'formula' | 'inputs'>> = {},
): MetricResult {
  return {
    value: value !== null && Number.isFinite(value) ? value : null,
    basis: extra.basis ?? 'reported',
    formula,
    inputs,
    notes: extra.notes ?? [],
    ...(extra.reason ? { reason: extra.reason } : {}),
    ...(extra.abnormal ? { abnormal: true } : {}),
    ...(extra.doubtful ? { doubtful: true } : {}),
    ...(extra.oiField ? { oiField: extra.oiField } : {}),
    ...(extra.comparable !== undefined ? { comparable: extra.comparable } : {}),
    ...(extra.reported !== undefined ? { reported: extra.reported } : {}),
    ...(extra.epsDisclosure ? { epsDisclosure: extra.epsDisclosure } : {}),
  };
}
const missing = (formula: string, inputs: MetricInput[], reason: string, extra: Partial<MetricResult> = {}) =>
  result(null, formula, inputs, { ...extra, reason });

/** Operating income: the as-reported line first, Yahoo's normalized OperatingIncome otherwise. */
export function operatingIncomeAt(
  ctx: MetricContext,
  index: number,
): { value: number; field: 'operatingIncomeReported' | 'operatingIncome' } | null {
  const reported = at(ctx, 'operatingIncomeReported', index);
  if (reported !== null) return { value: reported, field: 'operatingIncomeReported' };
  const normalized = at(ctx, 'operatingIncome', index);
  return normalized !== null ? { value: normalized, field: 'operatingIncome' } : null;
}
const oiNotes = (field: 'operatingIncomeReported' | 'operatingIncome' | undefined) =>
  field === 'operatingIncome'
    ? ['列示營業利益欄缺漏，使用一般營業利益欄']
    : [];
const oiLabel = (field: 'operatingIncomeReported' | 'operatingIncome' | undefined) =>
  field === 'operatingIncome' ? FIELD_LABELS.operatingIncome : FIELD_LABELS.operatingIncomeReported;

/** Statutory corporate rate used when the effective rate is unusable: US 21%, Taiwan 20%. */
export const statutoryTaxRate = (market: 'US' | 'TW') => (market === 'TW' ? 0.2 : 0.21);
const TAX_CLAMP = { min: 0, max: 0.35 };
const ABNORMAL_TAX = { min: 0, max: 60 };

// ------------------------------------------------------------------ plain lines

export const raw = (field: RawField) => (ctx: MetricContext, index: number) => {
  const value = at(ctx, field, index);
  return value === null
    ? missing(FIELD_LABELS[field], [], `缺${FIELD_LABELS[field]}`)
    : result(value, `財報原始數字（${FIELD_LABELS[field]}）`, []);
};
/** revenueScope of Taiwan insurers' quarters under IFRS 17 (recent_tw_insurance.py). */
const INSURANCE_SCOPE = 'ifrs17-insurance';
const INSURANCE_NOTE = '2026 年起適用保險合約新準則（IFRS 17），這裡是「保險收入」，和以前的營收算法不同，不直接比較';
export const revenue = (ctx: MetricContext, index: number): MetricResult => {
  const value = raw('revenue')(ctx, index);
  return value.value !== null && ctx.series.yearBasis?.[index]?.revenueScope === INSURANCE_SCOPE
    ? { ...value, notes: [...value.notes, INSURANCE_NOTE] } : value;
};
export const netIncome = raw('netIncome');
export const operatingCashFlow = raw('operatingCashFlow');
export const cash = raw('cash');

/** Reasons a gross profit cannot be shown; the UI prints them under the dash. */
export const GROSS_NOT_APPLICABLE = '不適用（金融業不計毛利）';
export const GROSS_NOT_SEPARATE = '財報未單獨列示營業成本／毛利';

/**
 * Gross profit: the reported line first; without it, revenue − cost of revenue (both reported), the reverse
 * of the cost-of-revenue fallback. A derived value below zero is not adopted, like the cost fallback.
 */
export function grossProfit(ctx: MetricContext, index: number): MetricResult {
  if (ctx.series.grossNotApplicable) return missing(FIELD_LABELS.grossProfit, [], GROSS_NOT_APPLICABLE);
  if (ctx.series.grossReview?.[index] === 'unverified' ||
      (ctx.series.grossReview?.[index] === 'basis-unverified' && at(ctx, 'grossProfit', index) === null)) return missing(FIELD_LABELS.grossProfit, [], '無法證明營收與成本為同份、同口徑的申報');
  const reported = at(ctx, 'grossProfit', index);
  if (reported !== null) return result(reported, `財報原始數字（${FIELD_LABELS.grossProfit}）`, []);
  const sales = at(ctx, 'revenue', index);
  const cost = at(ctx, 'costOfRevenue', index);
  const formula = '營收 − 營業成本';
  const inputs = [input(FIELD_LABELS.revenue, sales), input(FIELD_LABELS.costOfRevenue, cost)];
  if (ctx.financialSector) return missing(FIELD_LABELS.grossProfit, inputs, GROSS_NOT_APPLICABLE);
  if (sales === null) return missing(FIELD_LABELS.grossProfit, inputs, '缺營收');
  if (cost === null) return missing(FIELD_LABELS.grossProfit, inputs, GROSS_NOT_SEPARATE);
  if (sales < 0) return missing(formula, inputs, '營收 < 0，不推算毛利');
  const estimate = sales - cost;
  if (estimate < 0) return missing(formula, inputs, '推算毛利小於 0，不採用');
  return result(estimate, formula, inputs, {
    basis: 'derived',
    notes: ['財報沒有毛利欄位，以營收減營業成本推算'],
  });
}

/** Cost of revenue stays raw in history; this display value may use a conservative same-period fallback. */
export function costOfRevenue(ctx: MetricContext, index: number): MetricResult {
  if (ctx.series.grossCostHeld?.[index]) return missing(FIELD_LABELS.costOfRevenue, [], '申報營運範圍或幣別待核對，不反推成本');
  const reported = at(ctx, 'costOfRevenue', index);
  if (reported !== null) return result(reported, `財報原始數字（${FIELD_LABELS.costOfRevenue}）`, []);
  const sales = at(ctx, 'revenue', index);
  const gross = at(ctx, 'grossProfit', index);
  const inputs = [input(FIELD_LABELS.revenue, sales), input(FIELD_LABELS.grossProfit, gross)];
  if (sales === null || gross === null)
    return missing(FIELD_LABELS.costOfRevenue, inputs, sales === null ? '缺營業成本與營收，無法推算' : '缺營業成本與毛利，無法推算');
  const estimate = sales - gross;
  if (sales < 0) return missing(FIELD_LABELS.costOfRevenue, inputs, '營收 < 0，不推算營業成本');
  if (estimate < 0) return missing(FIELD_LABELS.costOfRevenue, inputs, '推算營業成本小於 0，不採用');
  return result(estimate, '營收 − 毛利', inputs, {
    basis: 'derived',
    notes: ['營業成本缺漏，以同一期營收減毛利推算；可能含不同來源／重編口徑'],
  });
}

/** Operating income, preferring the separately listed line when available. */
export function operatingIncome(ctx: MetricContext, index: number): MetricResult {
  const found = operatingIncomeAt(ctx, index);
  if (!found) return missing(FIELD_LABELS.operatingIncome, [], '缺營業利益');
  return result(found.value, oiLabel(found.field), [input(oiLabel(found.field), found.value)], {
    oiField: found.field,
    notes: oiNotes(found.field),
  });
}

/**
 * EPS (diluted, else basic). By default on today's share basis (還原 EPS: reported ÷ the factor of the later 配股 and
 * splits, epsBasis.ts) with the reported figure in `reported`, the inputs and the notes; with epsBasis 'reported' the
 * 公告 EPS. `comparable` is always the restated value (year over year and CAGR). Without dividend data (Taiwan file
 * lacking the block) the reported EPS is shown and nothing is compared.
 */
export function eps(ctx: MetricContext, index: number): MetricResult {
  const reported = reportedEps(ctx, index);
  const adjustments = ctx.epsAdjustments;
  if (reported.value === null || adjustments === undefined) return reported;
  const adjustment = adjustments[index] ?? null;
  if (adjustment === null) return { ...reported, comparable: null, notes: [...reported.notes, '缺配股資料，EPS 未追溯調整，不計算年增率'] };
  const restated = restatedEps(reported.value, adjustment);
  if (adjustment.mixedQ4) {
    if (ctx.epsBasis === 'reported') return { ...reported, comparable: null, notes: [...reported.notes, MIXED_Q4_REASON] };
    return missing('公告 EPS ÷ 股數調整係數', [input('公告 EPS', reported.value, 'eps')], MIXED_Q4_REASON, { comparable: null, reported: reported.value });
  }
  const derived = adjustment.derivedQ4;
  if (derived) {
    const [year, ...quarters] = derived.parts;
    const formula = `還原全年 EPS ${year!.restated} − 還原前三季 (${quarters.map((part) => part.restated).join(' + ')}) = ${derived.restated}`;
    const detail = `公告第四季 EPS ${reported.value} 為全年 EPS ${year!.reported} 減前三季 ${quarters.map((part) => part.reported).join(' + ')} 推算，跨越股數變動${derived.events ? `（${derived.events}）` : ''}`;
    if (ctx.epsBasis === 'reported')
      return { ...reported, epsDisclosure: undefined, comparable: derived.restated, notes: [...reported.notes, DERIVED_Q4_REPORTED_NOTE, `還原 EPS ${derived.restated}：${formula}`] };
    return result(
      derived.restated,
      '還原全年 EPS − 還原前三季 EPS',
      derived.parts.map((part) => input(part.label === '全年' ? '還原全年 EPS' : `還原 ${part.label} EPS`, part.restated, 'eps')),
      {
        basis: 'restated',
        notes: [...reported.notes, `${detail}；改以各期換算成目前股數後推算：${formula}`, RESTATED_EPS_HELP],
        comparable: derived.restated,
        reported: reported.value,
      },
    );
  }
  if (adjustment.factor === 1) return { ...reported, comparable: restated };
  const detail = `係數 ${adjustment.factor}：${adjustmentText(adjustment)}`;
  if (ctx.epsBasis === 'reported')
    return { ...reported, comparable: restated, notes: [...reported.notes, `還原 EPS ${restated}（${detail}）；年增率與 CAGR 以還原 EPS 計算`] };
  return result(restated, `${reported.formula} ÷ 股數調整係數`, [input('公告 EPS', reported.value, 'eps'), input('調整係數', adjustment.factor, 'times')], {
    basis: 'restated',
    notes: [...reported.notes, `公告 EPS ${reported.value} ÷ ${detail}`, RESTATED_EPS_HELP],
    comparable: restated,
    reported: reported.value,
    epsDisclosure: reported.epsDisclosure,
    doubtful: reported.doubtful,
  });
}

/** The reported (公告) EPS, diluted else basic, whatever the display basis. */
export function epsReported(ctx: MetricContext, index: number): MetricResult {
  return reportedEps(ctx, index);
}

const DIFFERENCE_Q4_NOTE = '還沒取得公司公布的第四季 EPS，先用全年減前三季推算，可能差一兩美分';
const DOUBTFUL_Q4_NOTE = '這格可能不準：還沒取得公司公布的第四季 EPS，先用全年減前三季推算，但和「淨利 ÷ 股數」的結果差距偏大。會優先改用公司公布的數字';

function reportedEps(ctx: MetricContext, index: number): MetricResult {
  const diluted = at(ctx, 'epsDiluted', index);
  if (diluted !== null) {
    const quality = ctx.kind === 'quarterly' && ctx.market === 'US' ? ctx.series.epsQuality?.[index] : null;
    const epsDisclosure = quality?.epsDilutedSource
      ? { source: quality.epsDilutedSource, end: quality.epsDilutedEnd ?? null }
      : undefined;
    const difference = ctx.kind === 'quarterly' ? ctx.series.q4EpsDifference?.[index] : null;
    if (difference)
      return result(diluted, '全年稀釋 EPS − 前三季稀釋 EPS', [input(FIELD_LABELS.epsDiluted, diluted, 'eps')], {
        basis: 'derived',
        notes: [difference === 'doubtful' ? DOUBTFUL_Q4_NOTE : DIFFERENCE_Q4_NOTE],
        doubtful: difference === 'doubtful',
      });
    return result(diluted, '稀釋 EPS', [input(FIELD_LABELS.epsDiluted, diluted, 'eps')], { epsDisclosure });
  }
  const basic = at(ctx, 'epsBasic', index);
  if (basic !== null)
    return result(basic, '基本 EPS', [input(FIELD_LABELS.epsBasic, basic, 'eps')], {
      basis: 'basic',
      notes: ['沒有稀釋 EPS，改用基本 EPS'],
    });
  return missing('稀釋 EPS', [], '缺 EPS');
}

/**
 * 還原 EPS whatever the display basis (the statement table's second EPS row under 公告): reported EPS ÷ the factor
 * of the later 配股 and confirmed splits. Never overwrites the reported EPS; null (with the reason) when the dividend
 * data is missing.
 */
export function epsAdjusted(ctx: MetricContext, index: number): MetricResult {
  const reported = reportedEps(ctx, index);
  if (reported.value === null) return missing('公告 EPS ÷ 股數調整係數', [], '缺 EPS');
  if (!ctx.epsAdjustments?.[index])
    return missing('公告 EPS ÷ 股數調整係數', [input('公告 EPS', reported.value, 'eps')], '缺配股資料，不推算還原 EPS');
  return eps({ ...ctx, epsBasis: 'restated' }, index);
}

/** Values a year-over-year / CAGR comparison should use: restated where the metric has them. */
export const comparableValues = (results: readonly MetricResult[]): (number | null)[] =>
  results.map((item) => (item.comparable !== undefined ? item.comparable : item.value));

// ------------------------------------------------------------------ margins

/** Gross profit ÷ revenue; without gross profit, (revenue − cost of revenue) ÷ revenue. Revenue ≤ 0 → null. */
export function grossMargin(ctx: MetricContext, index: number): MetricResult {
  if (ctx.series.grossNotApplicable) return missing('毛利 ÷ 營收', [], GROSS_NOT_APPLICABLE);
  if (ctx.series.grossReview?.[index]) return missing('毛利 ÷ 營收', [], '同期間營收、成本或毛利仍待核對');
  const sales = at(ctx, 'revenue', index);
  const gross = at(ctx, 'grossProfit', index);
  const cost = at(ctx, 'costOfRevenue', index);
  const formula = '毛利 ÷ 營收';
  if (sales === null) return missing(formula, [], '缺營收');
  if (sales <= 0) return missing(formula, [input('營收', sales)], '營收 ≤ 0，不計算');
  if (gross !== null) return result(margin(gross, sales), formula, [input('毛利', gross), input('營收', sales)]);
  if (cost !== null)
    return result(margin(sales - cost, sales), '(營收 − 營業成本) ÷ 營收', [input('營收', sales), input('營業成本', cost)], {
      basis: 'derived',
      notes: ['財報沒有毛利欄位，以營收減營業成本推算'],
    });
  return missing(formula, [input('營收', sales)], '沒有毛利與營業成本（金融業格式常見）');
}

/** Operating income ÷ revenue, preferring the as-reported operating income (the result says which). */
export function operatingMargin(ctx: MetricContext, index: number): MetricResult {
  const sales = at(ctx, 'revenue', index);
  const oi = operatingIncomeAt(ctx, index);
  const formula = `${oiLabel(oi?.field)} ÷ 營收`;
  if (sales === null) return missing(formula, [], '缺營收');
  if (sales <= 0) return missing(formula, [input('營收', sales)], '營收 ≤ 0，不計算');
  if (!oi) return missing(formula, [input('營收', sales)], '沒有營業利益（金融業格式常見）');
  return result(margin(oi.value, sales), formula, [input(oiLabel(oi.field), oi.value), input('營收', sales)], {
    oiField: oi.field,
    notes: oiNotes(oi.field),
  });
}

export function netMargin(ctx: MetricContext, index: number): MetricResult {
  const sales = at(ctx, 'revenue', index);
  const profit = at(ctx, 'netIncome', index);
  const formula = '淨利 ÷ 營收';
  if (sales === null || profit === null) return missing(formula, [fieldInput(ctx, 'netIncome', index), fieldInput(ctx, 'revenue', index)], sales === null ? '缺營收' : '缺淨利');
  if (sales <= 0) return missing(formula, [input('營收', sales)], '營收 ≤ 0，不計算');
  return result(margin(profit, sales), formula, [input('淨利', profit), input('營收', sales)]);
}

// ------------------------------------------------------------------ non-operating items and tax

/** Pretax income − operating income (may be negative). */
export function nonOperatingIncome(ctx: MetricContext, index: number): MetricResult {
  const pretax = at(ctx, 'pretaxIncome', index);
  const oi = operatingIncomeAt(ctx, index);
  const formula = `稅前淨利 − ${oiLabel(oi?.field)}`;
  const inputs = [input('稅前淨利', pretax), input(oiLabel(oi?.field), oi?.value ?? null)];
  if (pretax === null) return missing(formula, inputs, '缺稅前淨利');
  if (!oi) return missing(formula, inputs, '沒有營業利益（金融業格式常見）');
  return result(pretax - oi.value, formula, inputs, {
    basis: 'derived',
    oiField: oi.field,
    notes: [...oiNotes(oi.field), '由稅前淨利減營業利益推算，代表業外損益淨額'],
  });
}

/** Non-operating income ÷ pretax income, only when pretax income > 0. */
export function nonOperatingShare(ctx: MetricContext, index: number): MetricResult {
  const base = nonOperatingIncome(ctx, index);
  const pretax = at(ctx, 'pretaxIncome', index);
  const formula = '業外損益 ÷ 稅前淨利';
  const inputs = [input('業外損益', base.value), input('稅前淨利', pretax)];
  if (base.value === null) return missing(formula, inputs, base.reason ?? '缺業外損益');
  if (pretax === null || pretax <= 0) return missing(formula, inputs, '稅前淨利 ≤ 0，不計算占比');
  return result(pct(base.value / pretax), formula, inputs, {
    basis: 'derived',
    oiField: base.oiField,
    notes: base.notes,
  });
}

/** Tax provision ÷ pretax income (pretax > 0). Below 0% or above 60% is shown but flagged. */
export function effectiveTaxRate(ctx: MetricContext, index: number): MetricResult {
  const pretax = at(ctx, 'pretaxIncome', index);
  const tax = at(ctx, 'taxProvision', index);
  const formula = '所得稅費用 ÷ 稅前淨利';
  const inputs = [input('所得稅費用', tax), input('稅前淨利', pretax)];
  if (pretax === null || tax === null) return missing(formula, inputs, pretax === null ? '缺稅前淨利' : '缺所得稅費用');
  if (pretax <= 0) return missing(formula, inputs, '稅前淨利 ≤ 0，有效稅率無意義');
  const rate = pct(tax / pretax);
  const abnormal = rate < ABNORMAL_TAX.min || rate > ABNORMAL_TAX.max;
  return result(rate, formula, inputs, abnormal ? { abnormal, notes: ['異常（一次性稅務項目）'] } : {});
}

// ------------------------------------------------------------------ cash flow

export const CAPEX_YTD_DECLINED = '累計數下降，單季無法拆分';
const reportedCapex = raw('capex');

/** A negative Taiwan YTD delta is useful for aggregate reconciliation, not standalone spending. */
export function capex(ctx: MetricContext, index: number): MetricResult {
  const value = at(ctx, 'capex', index);
  if (value !== null && value < 0) {
    const end = ctx.series.end[index]!;
    const source = ctx.series.fieldSrc?.[index]?.capex ?? ctx.series.src[index];
    const ytdDifference = ctx.market === 'TW' && ctx.kind === 'quarterly' &&
      (source === 'finmind' || source === 'mops') && (ctx.series.fq[index] ?? fiscalQuarterOf(end, 12)) > 1;
    const reason = ytdDifference ? CAPEX_YTD_DECLINED : '資本支出正負號未確認';
    return missing(FIELD_LABELS.capex, [], reason);
  }
  return reportedCapex(ctx, index);
}

/** Operating cash flow − interpretable standalone spending (quarter or full fiscal year). */
export function freeCashFlow(ctx: MetricContext, index: number): MetricResult {
  const ocf = at(ctx, 'operatingCashFlow', index);
  const capexResult = capex(ctx, index);
  const spend = capexResult.value;
  const yahoo = at(ctx, 'fcfYahoo', index);
  const formula = '營業現金流 − 資本支出';
  const inputs = [input('營業現金流', ocf), input('資本支出', spend)];
  if (spend === null && capexResult.reason && at(ctx, 'capex', index) !== null) return missing(formula, inputs, capexResult.reason);
  if (ocf === null || spend === null) return missing(formula, inputs, ocf === null ? '缺營業現金流' : '缺資本支出');
  const value = ocf - spend;
  const notes: string[] = [];
  if (yahoo !== null) {
    inputs.push(input(FIELD_LABELS.fcfYahoo, yahoo));
    const scale = Math.max(Math.abs(value), Math.abs(yahoo));
    if (scale > 0 && Math.abs(value - yahoo) / scale > 0.05) notes.push('與 Yahoo 自由現金流相差超過 5%（僅供交叉檢查）');
  }
  return result(value, formula, inputs, { notes });
}

export function fcfMargin(ctx: MetricContext, index: number): MetricResult {
  const fcf = freeCashFlow(ctx, index);
  const sales = at(ctx, 'revenue', index);
  const formula = '自由現金流 ÷ 營收';
  const inputs = [input('自由現金流', fcf.value), input('營收', sales)];
  if (fcf.value === null) return missing(formula, inputs, fcf.reason ?? '缺自由現金流');
  if (sales === null || sales <= 0) return missing(formula, inputs, sales === null ? '缺營收' : '營收 ≤ 0，不計算');
  return result(margin(fcf.value, sales), formula, inputs);
}

/** Free cash flow ÷ net income, only while net income > 0. */
export function fcfToNetIncome(ctx: MetricContext, index: number): MetricResult {
  const fcf = freeCashFlow(ctx, index);
  const profit = at(ctx, 'netIncome', index);
  const formula = '自由現金流 ÷ 淨利';
  const inputs = [input('自由現金流', fcf.value), input('淨利', profit)];
  if (fcf.value === null) return missing(formula, inputs, fcf.reason ?? '缺自由現金流');
  if (profit === null || profit <= 0) return missing(formula, inputs, profit === null ? '缺淨利' : '淨利 ≤ 0，不計算');
  return result(pct(fcf.value / profit), formula, inputs);
}

// ------------------------------------------------------------------ returns

const NEGATIVE_EQUITY = '股東權益 ≤ 0（負權益），不計算';

/**
 * Annual: net income ÷ average equity, average = (this end + previous year end) ÷ 2; without the previous
 * year only this end (approx). Quarterly: TTM net income (four consecutive quarters) ÷ (this quarter end
 * + the quarter a year earlier) ÷ 2. Any equity ≤ 0 → null.
 */
export function roe(ctx: MetricContext, index: number): MetricResult {
  const ends = ctx.series.end;
  const quarterly = ctx.kind === 'quarterly';
  const formula = quarterly ? '近 4 季淨利 ÷ 平均股東權益' : '淨利 ÷ 平均股東權益';
  let profit: number | null;
  const inputs: MetricInput[] = [];
  if (quarterly) {
    const sum = ttm(ends, index, (i) => ctx.series.yearBasis?.[i]?.netIncome ? null : at(ctx, 'netIncome', i));
    if (!sum) return missing(formula, [], '需要連續 4 季淨利（TTM）');
    profit = sum.value;
    inputs.push(input('近 4 季淨利', profit));
  } else {
    profit = at(ctx, 'netIncome', index);
    inputs.push(input('淨利', profit));
  }
  const equity = at(ctx, 'equity', index);
  const previousIndex = yearAgoIndex(ends, index);
  const previous = previousIndex === null ? null : at(ctx, 'equity', previousIndex);
  inputs.push(input('期末權益', equity), input(quarterly ? '一年前權益' : '上期末權益', previous));
  if (profit === null) return missing(formula, inputs, '缺淨利');
  if (equity === null) return missing(formula, inputs, '缺股東權益');
  if (equity <= 0 || (previous !== null && previous <= 0)) return missing(formula, inputs, NEGATIVE_EQUITY);
  const average = previous === null ? equity : (equity + previous) / 2;
  inputs.push(input('平均權益', average));
  const notes = quarterly ? ['淨利為近 4 季合計（TTM）'] : [];
  if (previous === null) notes.push('沒有一年前的權益，只用期末權益（近似）');
  return result(pct(profit / average), formula, inputs, {
    basis: previous === null ? 'approx' : quarterly ? 'ttm' : 'reported',
    notes,
  });
}

/** Invested capital = total debt + equity − cash. Missing debt or cash counts as 0 (approx). */
export function investedCapital(
  ctx: MetricContext,
  index: number,
): { value: number; approx: boolean; debt: number | null; equity: number; cash: number | null } | null {
  const equity = at(ctx, 'equity', index);
  if (equity === null) return null;
  const debt = at(ctx, 'totalDebt', index);
  const cashValue = at(ctx, 'cash', index);
  return { value: (debt ?? 0) + equity - (cashValue ?? 0), approx: debt === null || cashValue === null, debt, equity, cash: cashValue };
}

/**
 * NOPAT ÷ average invested capital. NOPAT = operating income × (1 − τ); τ = effective tax rate clamped to
 * [0, 35%], or the statutory rate (US 21%, TW 20%) when pretax ≤ 0 or tax is missing. Quarterly figures
 * use TTM operating income, tax and pretax. Invested capital ≤ 0 → null.
 */
export function roic(ctx: MetricContext, index: number): MetricResult {
  const ends = ctx.series.end;
  const quarterly = ctx.kind === 'quarterly';
  const formula = '營業利益 × (1 − 稅率) ÷ 平均投入資本';
  const notes: string[] = [];
  let oi: number;
  let field: 'operatingIncomeReported' | 'operatingIncome' | undefined;
  let pretax: number | null;
  let tax: number | null;
  if (quarterly) {
    const fields: ('operatingIncomeReported' | 'operatingIncome')[] = [];
    const sum = ttm(ends, index, (i) => {
      const found = operatingIncomeAt(ctx, i);
      if (found) fields.push(found.field);
      return found?.value ?? null;
    });
    if (!sum) return missing(formula, [], '需要連續 4 季營業利益（TTM）');
    oi = sum.value;
    field = fields.includes('operatingIncome') ? 'operatingIncome' : 'operatingIncomeReported';
    pretax = ttm(ends, index, (i) => at(ctx, 'pretaxIncome', i))?.value ?? null;
    tax = ttm(ends, index, (i) => at(ctx, 'taxProvision', i))?.value ?? null;
    notes.push('營業利益與稅率為近 4 季合計（TTM）');
  } else {
    const found = operatingIncomeAt(ctx, index);
    if (!found) return missing(formula, [], '沒有營業利益（金融業格式常見）');
    oi = found.value;
    field = found.field;
    pretax = at(ctx, 'pretaxIncome', index);
    tax = at(ctx, 'taxProvision', index);
  }
  notes.push(...oiNotes(field));
  let rate: number;
  let statutory = false;
  if (pretax !== null && pretax > 0 && tax !== null) {
    rate = Math.min(TAX_CLAMP.max, Math.max(TAX_CLAMP.min, tax / pretax));
    if (rate !== tax / pretax) notes.push('有效稅率超出 0–35%，已夾在範圍內');
  } else {
    rate = statutoryTaxRate(ctx.market);
    statutory = true;
    notes.push(`有效稅率不可用，改用法定稅率 ${Math.round(rate * 100)}%`);
  }
  const nopat = oi * (1 - rate);
  const current = investedCapital(ctx, index);
  const previousIndex = yearAgoIndex(ends, index);
  const previous = previousIndex === null ? null : investedCapital(ctx, previousIndex);
  const inputs = [
    input(quarterly ? '近 4 季營業利益' : oiLabel(field), oi),
    input('稅率', pct(rate), 'pct'),
    input('稅後營業利益 NOPAT', nopat),
    input('有息負債', current?.debt ?? null),
    input('股東權益', current?.equity ?? null),
    input('現金及短期投資', current?.cash ?? null),
    input('期末投入資本', current?.value ?? null),
    input('一年前投入資本', previous?.value ?? null),
  ];
  notes.push('有息負債取自 Yahoo TotalDebt，可能含租賃負債');
  if (!current) return missing(formula, inputs, '缺股東權益，無法計算投入資本', { notes });
  if (current.value <= 0 || (previous && previous.value <= 0))
    return missing(formula, inputs, '投入資本（有息負債＋權益−現金）≤ 0：現金比投入的資本還多，ROIC 無意義', { notes });
  if (current.approx || previous?.approx) notes.push('缺有息負債或現金，缺的項目以 0 計（近似）');
  const average = previous ? (current.value + previous.value) / 2 : current.value;
  if (!previous) notes.push('沒有一年前的投入資本，只用期末值（近似）');
  inputs.push(input('平均投入資本', average));
  const approx = !previous || current.approx || !!previous?.approx;
  return result(pct(nopat / average), formula, inputs, {
    basis: statutory ? 'statutory-tax' : approx ? 'approx' : quarterly ? 'ttm' : 'reported',
    oiField: field,
    notes,
  });
}

// ------------------------------------------------------------------ balance sheet strength

export function debtToEquity(ctx: MetricContext, index: number): MetricResult {
  const debt = at(ctx, 'totalDebt', index);
  const equity = at(ctx, 'equity', index);
  const formula = '有息負債 ÷ 股東權益';
  const inputs = [input('有息負債', debt), input('股東權益', equity)];
  const notes = ['有息負債取自 Yahoo TotalDebt，可能含租賃負債'];
  if (debt === null || equity === null) return missing(formula, inputs, debt === null ? '缺有息負債' : '缺股東權益', { notes });
  if (equity <= 0) return missing(formula, inputs, NEGATIVE_EQUITY, { notes });
  return result(debt / equity, formula, inputs, { notes });
}

/** Operating income ÷ interest expense, only when interest expense > 0. */
export function interestCoverage(ctx: MetricContext, index: number): MetricResult {
  const oi = operatingIncomeAt(ctx, index);
  const interest = at(ctx, 'interestExpense', index);
  const formula = `${oiLabel(oi?.field)} ÷ 利息費用`;
  const inputs = [input(oiLabel(oi?.field), oi?.value ?? null), input('利息費用', interest)];
  if (!oi) return missing(formula, inputs, '沒有營業利益（金融業格式常見）');
  if (interest === null || interest <= 0) return missing(formula, inputs, interest === null ? '缺利息費用' : '利息費用 ≤ 0，不計算');
  return result(oi.value / interest, formula, inputs, { oiField: oi.field, notes: oiNotes(oi.field) });
}

// ------------------------------------------------------------------ change over time

export interface ChangeResult {
  value: number | null;
  /** growth: percent change; diff: difference in the metric's own unit (pp for percentages). */
  mode: 'growth' | 'diff';
  /** Non-profit measures use neutral signs, not a claim of profitability. */
  label: '轉盈' | '轉虧' | '續虧' | '損益兩平' | '兩期皆零' | '轉正' | '轉負' | '兩期皆負' | '回到零' | null;
  baseIndex: number | null;
  reason?: string;
}

/** Ratios over revenue: they move with the way revenue is counted, not only with the business. */
const REVENUE_RATIOS = new Set(['grossMargin', 'operatingMargin', 'netMargin', 'fcfMargin']);
const SCOPE_REASON = '營收的計算方式改變，不能直接比較';
const sameRevenueScope = (series: FinancialSeries | undefined, a: number, b: number) =>
  series?.yearBasis?.[a]?.revenueScope === series?.yearBasis?.[b]?.revenueScope;

const PROFIT_LINES = new Set(['grossProfit', 'operatingIncome', 'nonOperatingIncome', 'pretaxIncome', 'netIncome', 'eps', 'epsAdjusted']);

function signLabel(current: number, base: number, profit: boolean): ChangeResult['label'] {
  if (base > 0) return profit && current < 0 ? '轉虧' : null;
  if (current === 0) return base === 0 ? '兩期皆零' : profit ? '損益兩平' : '回到零';
  if (current > 0) return profit ? '轉盈' : '轉正';
  if (profit) return base === 0 ? '轉虧' : '續虧';
  return base === 0 ? '轉負' : '兩期皆負';
}

/**
 * Year over year against the period that ended 365 ± 25 days earlier. Money and EPS change in percent
 * (base ≤ 0 → null with a sign label); percentages and multiples change by their difference.
 */
export function yoy(values: readonly (number | null)[], ends: readonly string[], index: number, unit: MetricUnit, line?: string, series?: FinancialSeries): ChangeResult {
  const mode = unit === 'pct' || unit === 'times' ? 'diff' : 'growth';
  const baseIndex = yearAgoIndex(ends, index);
  if (baseIndex === null) return { value: null, mode, label: null, baseIndex, reason: '沒有一年前的同期資料' };
  const current = values[index] ?? null;
  let base = values[baseIndex] ?? null;
  if (line === 'revenue' && series) {
    const proof = series.revenueComparison?.[index];
    const marks = series.yearBasis;
    if (marks?.[index]?.revenue || marks?.[baseIndex]?.revenue) base = null;
    else if (proof && proof.end === (series.secEnd?.[index] ?? ends[index])
      && proof.baseEnd === (series.secEnd?.[baseIndex] ?? ends[baseIndex])
      && current === proof.value && base === proof.stored) base = proof.comparable;
    else if (!sameRevenueScope(series, index, baseIndex)) return { value: null, mode, label: null, baseIndex, reason: SCOPE_REASON };
  } else if (REVENUE_RATIOS.has(line ?? '') && !sameRevenueScope(series, index, baseIndex))
    return { value: null, mode, label: null, baseIndex, reason: SCOPE_REASON };
  if (current === null || base === null) return { value: null, mode, label: null, baseIndex, reason: '本期或去年同期缺值' };
  if (mode === 'diff') return { value: current - base, mode, label: null, baseIndex };
  const label = signLabel(current, base, unit === 'eps' || PROFIT_LINES.has(line ?? ''));
  if (base <= 0) return { value: null, mode, label, baseIndex, reason: '去年同期 ≤ 0，成長率無意義' };
  return { value: growth(current, base), mode, label, baseIndex };
}

export interface CagrResult {
  value: number | null;
  /** Actual years between the two period ends (days ÷ 365.25). */
  years: number | null;
  from: string | null;
  to: string | null;
  reason?: string;
}

const MIN_CAGR_YEARS = 0.9;

/** (last ÷ first)^(1 ÷ years) − 1 with years = days between the ends ÷ 365.25; first or last ≤ 0 → null. */
export function cagr(first: { value: number | null; end: string }, last: { value: number | null; end: string }, line?: MetricId): CagrResult {
  const years = daysBetween(first.end, last.end) / 365.25;
  const base = { years, from: first.end, to: last.end };
  if (first.value === null || last.value === null) return { ...base, value: null, reason: '缺值' };
  if (years < MIN_CAGR_YEARS) return { ...base, value: null, reason: '期間不到一年' };
  if (first.value <= 0 || last.value <= 0) {
    const loss = PROFIT_LINES.has(line ?? '') && (first.value < 0 || last.value < 0);
    return { ...base, value: null, reason: loss ? '期間有虧損，無法計算' : '期初或期末非正值，無法計算' };
  }
  const value = (Math.pow(last.value / first.value, 1 / years) - 1) * 100;
  return { ...base, value: Number.isFinite(value) ? value : null };
}

/**
 * CAGR over a window of period indices (ascending): latest non-null value against the earliest non-null
 * one. With `quarters`, the start must be the same fiscal quarter as the end (no seasonal distortion).
 * Revenue starts at the earliest period counted the same way as the latest one.
 */
export function windowCagr(
  values: readonly (number | null)[],
  ends: readonly string[],
  indices: readonly number[],
  quarters?: readonly (number | null)[],
  line?: MetricId,
  series?: FinancialSeries,
): CagrResult {
  const present = indices.filter((index) => values[index] !== null && values[index] !== undefined);
  const lastIndex = present[present.length - 1];
  if (lastIndex === undefined) return { value: null, years: null, from: null, to: null, reason: '缺值' };
  const firstIndex = present.find((index) => (!quarters || quarters[index] === quarters[lastIndex])
    && (line !== 'revenue' || sameRevenueScope(series, index, lastIndex)));
  if (firstIndex === undefined || firstIndex === lastIndex)
    return { value: null, years: null, from: null, to: ends[lastIndex] ?? null, reason: '資料不足兩期' };
  return cagr({ value: values[firstIndex]!, end: ends[firstIndex]! }, { value: values[lastIndex]!, end: ends[lastIndex]! }, line);
}

/** Mean of the non-null values in the window (for percentages and multiples, where CAGR means nothing). */
export function windowAverage(values: readonly (number | null)[], indices: readonly number[]): { value: number | null; count: number } {
  const present = indices.map((index) => values[index]).filter((value): value is number => value !== null && value !== undefined);
  return { value: present.length ? present.reduce((sum, value) => sum + value, 0) / present.length : null, count: present.length };
}

// ------------------------------------------------------------------ registry for the page

export type MetricId =
  | 'revenue'
  | 'eps'
  | 'netIncome'
  | 'grossProfit'
  | 'costOfRevenue'
  | 'operatingIncome'
  | 'grossMargin'
  | 'operatingMargin'
  | 'netMargin'
  | 'nonOperatingIncome'
  | 'nonOperatingShare'
  | 'effectiveTaxRate'
  | 'operatingCashFlow'
  | 'capex'
  | 'freeCashFlow'
  | 'fcfMargin'
  | 'fcfToNetIncome'
  | 'roe'
  | 'roic'
  | 'debtToEquity'
  | 'cash'
  | 'interestCoverage';

export interface MetricDef {
  id: MetricId;
  label: string;
  unit: MetricUnit;
  compute: (ctx: MetricContext, index: number) => MetricResult;
}

export const METRICS: Record<MetricId, MetricDef> = {
  revenue: { id: 'revenue', label: '營收', unit: 'money', compute: revenue },
  eps: { id: 'eps', label: 'EPS', unit: 'eps', compute: eps },
  netIncome: { id: 'netIncome', label: '淨利', unit: 'money', compute: netIncome },
  grossProfit: { id: 'grossProfit', label: '毛利', unit: 'money', compute: grossProfit },
  costOfRevenue: { id: 'costOfRevenue', label: '營業成本', unit: 'money', compute: costOfRevenue },
  operatingIncome: { id: 'operatingIncome', label: '營業利益', unit: 'money', compute: operatingIncome },
  grossMargin: { id: 'grossMargin', label: '毛利率', unit: 'pct', compute: grossMargin },
  operatingMargin: { id: 'operatingMargin', label: '營業利益率', unit: 'pct', compute: operatingMargin },
  netMargin: { id: 'netMargin', label: '淨利率', unit: 'pct', compute: netMargin },
  nonOperatingIncome: { id: 'nonOperatingIncome', label: '業外損益', unit: 'money', compute: nonOperatingIncome },
  nonOperatingShare: { id: 'nonOperatingShare', label: '業外占稅前', unit: 'pct', compute: nonOperatingShare },
  effectiveTaxRate: { id: 'effectiveTaxRate', label: '有效稅率', unit: 'pct', compute: effectiveTaxRate },
  operatingCashFlow: { id: 'operatingCashFlow', label: '營業現金流', unit: 'money', compute: operatingCashFlow },
  capex: { id: 'capex', label: '資本支出', unit: 'money', compute: capex },
  freeCashFlow: { id: 'freeCashFlow', label: '自由現金流', unit: 'money', compute: freeCashFlow },
  fcfMargin: { id: 'fcfMargin', label: 'FCF 利潤率', unit: 'pct', compute: fcfMargin },
  fcfToNetIncome: { id: 'fcfToNetIncome', label: 'FCF ÷ 淨利', unit: 'pct', compute: fcfToNetIncome },
  roe: { id: 'roe', label: 'ROE', unit: 'pct', compute: roe },
  roic: { id: 'roic', label: 'ROIC', unit: 'pct', compute: roic },
  debtToEquity: { id: 'debtToEquity', label: '負債權益比', unit: 'times', compute: debtToEquity },
  cash: { id: 'cash', label: '現金', unit: 'money', compute: cash },
  interestCoverage: { id: 'interestCoverage', label: '利息保障倍數', unit: 'times', compute: interestCoverage },
};

export type MetricGroupId = 'growth' | 'profitability' | 'nonOperating' | 'cashFlow' | 'returns' | 'strength';
/**
 * Card order on the financials page. Growth leads with EPS, then revenue. Profitability lists the ratios
 * (margins) before the amounts they come from.
 */
export const METRIC_GROUPS: { id: MetricGroupId; title: string; metrics: MetricId[] }[] = [
  { id: 'growth', title: '成長', metrics: ['eps', 'revenue', 'netIncome'] },
  { id: 'profitability', title: '獲利能力', metrics: ['grossMargin', 'operatingMargin', 'netMargin', 'grossProfit', 'costOfRevenue', 'operatingIncome'] },
  { id: 'nonOperating', title: '業外與稅', metrics: ['nonOperatingIncome', 'nonOperatingShare', 'effectiveTaxRate'] },
  { id: 'cashFlow', title: '現金流', metrics: ['operatingCashFlow', 'capex', 'freeCashFlow', 'fcfMargin', 'fcfToNetIncome'] },
  { id: 'returns', title: '報酬率', metrics: ['roe', 'roic'] },
  { id: 'strength', title: '財務體質', metrics: ['debtToEquity', 'cash', 'interestCoverage'] },
];

/** Keep displayed amounts. Only suppress comparisons that actually depend on a marked field. */
export function comparisonResult(ctx: MetricContext, index: number, id: string, result: MetricResult): MetricResult {
  const mark = ctx.series.yearBasis?.[index];
  if (!mark) return result;
  const fromSales = result.basis === 'derived' && (id === 'grossProfit' || id === 'costOfRevenue');
  const blocked = (mark.revenue && (fromSales || ['revenue', 'grossMargin', 'operatingMargin', 'netMargin', 'fcfMargin'].includes(id)))
    || (mark.netIncome && ['netIncome', 'netMargin', 'fcfToNetIncome', 'roe'].includes(id))
    || (mark.epsDiluted && (id === 'eps' || id === 'epsAdjusted'));
  return blocked ? { ...result, comparable: null } : result;
}

/** One metric over every period of a block (index-aligned with `series.end`). */
export function metricSeries(ctx: MetricContext, id: MetricId): MetricResult[] {
  return ctx.series.end.map((_, index) => comparisonResult(ctx, index, id, METRICS[id].compute(ctx, index)));
}
