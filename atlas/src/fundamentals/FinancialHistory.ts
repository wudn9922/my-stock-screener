import { z } from 'zod';
import { reportUrl } from '../report/loadReport';
import { INDEX_SYMBOL_REGEX, TAIWAN_SYMBOL_REGEX } from '../market-data/MarketProfile';
import { onAdsBasis } from './usAds';

/**
 * Per-symbol statement history (`report/financials/<KEY>.json`, written by atlas/scripts/build_financials.py
 * from Yahoo fundamentals-timeseries, optionally seeded with SEC EDGAR companyfacts history, and for Taiwan
 * stocks with FinMind statements (build_financials_tw_finmind.py, data from 公開資訊觀測站)).
 *
 * Tolerant like report/breadth.ts: unknown fields are ignored, numbers may arrive as strings, a period
 * with a bad end date is dropped (with its values in every parallel array), periods are re-sorted by end
 * date, and a missing `src` array means every period came from Yahoo. Derived figures (margins, ROE,
 * YoY…) are not in the file: financialMetrics.ts computes them in one place.
 */

/** Canonical raw fields (amounts in statement currency; EPS per share).
 * CapEx outflows are positive at the source; Taiwan single-quarter YTD differences can be negative.
 */
export const RAW_FIELDS = [
  'revenue',
  'costOfRevenue',
  'grossProfit',
  'operatingIncome',
  'operatingIncomeReported',
  'pretaxIncome',
  'taxProvision',
  'netIncome',
  'epsDiluted',
  'epsBasic',
  'dilutedShares',
  'interestExpense',
  'operatingCashFlow',
  'capex',
  'fcfYahoo',
  'equity',
  'totalDebt',
  'cash',
  'totalAssets',
  'dividendsPaid',
  'buybacks',
] as const;
export type RawField = (typeof RAW_FIELDS)[number];

/** One 配股 resolution: ex-rights date and stock dividend NT$ per share (par 10). */
export interface StockDividendEvent {
  exDate: string;
  perShare: number;
}

/**
 * One capital reduction (減資) from FinMind TaiwanStockCapitalReductionReferencePrice, as stored by
 * atlas/scripts/tw_capital_reductions.py. `ratio` = new shares ÷ old shares (null when it could not be derived);
 * `kind` 'loss' (減資彌補虧損: shares cancelled, no cash returned) is the only kind that restates EPS (like a reverse
 * split); 'cash' (現金減資／退還股款), 'mixed' and 'other' are kept for provenance and never applied (IAS 33).
 */
export interface CapitalReductionEvent {
  /** Trading resumption date (恢復買賣日): the share basis changes here. */
  date: string;
  ratio: number | null;
  kind: 'loss' | 'cash' | 'mixed' | 'other';
  reason: string;
}

/**
 * One Taiwan split / reverse split / par-value change (股票分割／反分割／面額變更) from FinMind TaiwanStockSplitPrice or
 * TaiwanStockParValueChange, as stored by atlas/scripts/tw_splits.py (file block `twSplits`). `ratio` = new shares ÷
 * old shares (a par change 10 → 1: 10); `applied` false (contradictory type, unusable ratio) → never restated.
 */
export interface TwSplitEvent {
  /** Split date / trading resumption date (恢復買賣日): the share basis changes here. */
  date: string;
  ratio: number;
  kind: 'split' | 'reverse' | 'par';
  applied: boolean;
}

export type PeriodKind = 'annual' | 'quarterly';
export type PeriodSource = 'sec' | 'finmind' | 'mops' | 'yahoo' | 'issuer' | 'estimated';
export type QualityLevel = 'good' | 'partial' | 'limited';

/** Retention limits of the builder (SEC-seeded files keep the longest history). */
export const MAX_PERIODS: Record<PeriodKind, number> = { annual: 20, quarterly: 60 };

/** Grade and filing date of a period's EPS (A/B/C/D/Y, see build_growth.py); null when the file has none. */
export interface EpsQuality {
  epsDiluted?: string;
  epsBasic?: string;
  epsDilutedFiled?: string;
  epsDilutedFiledAt?: string;
  epsBasicFiledAt?: string;
  epsDilutedEnd?: string;
  epsDilutedSource?: 'SEC 8-K EX-99.1';
  epsBasicFiled?: string;
  /** Verified historical SEC fill of a previously empty Q4, not an ordinary late filing. */
  historicalBlankQ4?: true;
  /** Both EPS cells were blank until a verified second 10-Q or 10-K corroborated them. */
  historicalBlankStatement?: true;
  /** Reviewed filing date has no time of day; chart consumers wait until the US filing day ends. */
  reviewedDateOnly?: true;
}

/** Same accession verified the Yahoo-sized diluted EPS as part of a single current-quarter 10-Q. */
export interface SecIncomeFiling {
  cik: string;
  accession: string;
  filed: string;
  filedAt?: string;
}

/** doubtful: net income over the quarter's own shares says something else. */
export type Q4EpsDifference = 'plain' | 'doubtful';

export interface FinancialSeries {
  /** Distinct BDC statement, not commercial revenue or parent net income. */
  bdcOperations?: { investmentIncome: (number | null)[]; operatingChange: (number | null)[] };
  /** Period end dates, ascending (YYYY-MM-DD). */
  end: string[];
  /** Actual SEC period end; `end` keeps the existing alignment and fiscal labels. */
  secEnd?: (string | null)[];
  secIncomeFiling?: (SecIncomeFiling | null)[];
  /** Filing date of the SEC 10-K/10-Q that reported the period's EPS (`epsFiling` receipt of this exact period end). */
  epsFiled?: (string | null)[];
  /** Field overrides to the row source (e.g. an annual Yahoo null fill in an SEC row). */
  fieldSrc?: Partial<Record<RawField, PeriodSource>>[];
  /** The period's revenue is a bank's net interest + noninterest income (atlas/scripts/sec_bank_revenue.py); it tags no total. */
  bankRevenue?: boolean[];
  /** Filed gross cannot be reconstructed from mixed/unverified lines; keep a blank blank. */
  grossReview?: ('unverified' | 'revenue-unverified' | 'basis-unverified' | null)[];
  grossNotApplicable?: boolean;
  grossCostHeld?: boolean[];
  /** The period's EPS is its continuing + discontinued EPS (atlas/scripts/sec_line_totals.py); the filing tags no total. */
  addedEps?: boolean[];
  /** Fiscal year as written by the builder (labels are recomputed by financialMetrics.ts). */
  fy: (number | null)[];
  /** Fiscal quarter as written by the builder; all null for annual periods. */
  fq: (number | null)[];
  /** This row was supplemented from a directly matched SEC 10-Q, not a complete import. */
  secQuarterSupplement?: boolean[];
  /** Where each period came from. Older files without a source default to Yahoo. */
  src: PeriodSource[];
  /** Per-period EPS grade and filing dates; absent in files written before grading. */
  epsQuality?: (EpsQuality | null)[];
  /** SEC filed listed-unit receipt for this exact period and numeric field. */
  filedListedEps?: Array<Partial<Record<'epsBasic' | 'epsDiluted', boolean>>>;
  /** Co-filed comparison for a single pair of revenue cells. */
  revenueComparison?: ({ end: string; baseEnd: string; value: number; stored: number; comparable: number } | null)[];
  /** Field holds and the revenue presentation of earlier periods. */
  yearBasis?: (Partial<Record<'revenue' | 'revenueScope' | 'netIncome' | 'epsDiluted', string>> | null)[];
  /** Annual only: what the year was first filed as, where a later report restated it. */
  firstReported?: ({ revenue?: number; netIncome?: number } | null)[];
  /** The fourth quarter's EPS is the year minus the first three quarters, not a figure of the company (markQ4Difference). */
  q4EpsDifference?: (Q4EpsDifference | null)[];
  values: Record<RawField, (number | null)[]>;
}

// An independent filing frequency. Never add halfYear to PeriodKind or the
// quarter-based TTM / growth reducers; its EPS is per share as filed.
const cadence = z.enum(['quarterly', 'half-year', 'annual']);
const halfYears = z.object({
  end: z.array(z.iso.date()), fy: z.array(z.number().int()),
  half: z.array(z.union([z.literal(1), z.literal(2)])),
  src: z.array(z.string()).optional(),
  values: z.record(z.string(), z.array(z.number().finite().nullable())),
  secPeriodReceipt: z.array(z.unknown()).optional(),
  balanceSource: z.array(z.unknown()).optional(), legacyPeriodReceipt: z.array(z.unknown()).optional(),
}).refine(s => new Set(s.end).size === s.end.length &&
  [s.fy, s.half, ...Object.values(s.values), s.src, s.secPeriodReceipt, s.balanceSource, s.legacyPeriodReceipt]
    .every(v => !v || v.length === s.end.length));

export interface FinancialHistory {
  halfYear?: z.infer<typeof halfYears>;
  reportingCadence?: z.infer<typeof cadence>;
  reportingCadenceByYear?: Record<string, z.infer<typeof cadence>>;
  statementBasis?: 'bdc-investment-operations';
  version: 1;
  symbol: string;
  market: 'US' | 'TW';
  currency: string;
  /** Currency of the filing when the amounts were translated into `currency` for display (usdStatement.ts). */
  translatedFrom?: string;
  /** Files annual reports as a foreign private issuer (ADR): EPS is per ordinary share unless adrRatio says otherwise. */
  foreignReporter: boolean;
  /** EPS basis of a foreign reporter whose SEC EPS were put on the ADR basis (see AdrRatio); null otherwise. */
  adrRatio: AdrRatio | null;
  generatedAt: string | null;
  /** Last day the builder changed this file's data (it does not rewrite unchanged files): 「資料更新日」. */
  checkedAt: string | null;
  source: string | null;
  /** Fiscal year-end month 1–12 from the file; null when absent or invalid. */
  fyEndMonth: number | null;
  annual: FinancialSeries;
  quarterly: FinancialSeries;
  /** carried: every period is already on the share basis after the splits through this day (split_follow.py). */
  split: { adjusted: boolean; events: { date: string; ratio: number }[]; carried?: string };
  /** Taiwan stock dividend (配股) events; null when the file has no such block (adjusted EPS stays unavailable). */
  stockDividends: StockDividendEvent[] | null;
  /** Taiwan capital reductions (減資); null when the file has no such block (nothing is restated for them). */
  capitalReductions: CapitalReductionEvent[] | null;
  /** Taiwan splits / par-value changes from FinMind (block `twSplits`); absent or null when not fetched yet. */
  twSplits?: TwSplitEvent[] | null;
  quality: {
    level: QualityLevel | null;
    annualYears: number | null;
    quarters: number | null;
    issues: string[];
    /** Values the builder saw change (restated) or kept from SEC over a differing Yahoo value; newest last. */
    revisions: Revision[];
  };
  /** Older annual years under another accounting standard or currency, newest section first; absent without any. */
  earlier?: EarlierYears[];
}

/**
 * One block of `earlier` (atlas/scripts/foreign_breaks.py): years that must never be compared with the ones after them.
 * They are a history of their own, in the currency they were filed in, so nothing that reads `annual` sees them.
 */
export interface EarlierYears {
  /** What differs from the years right after this block. */
  changed: ('standard' | 'currency')[];
  standard: 'ifrs' | 'us-gaap';
  history: FinancialHistory;
}

/** 1 ADR = `epsFactor` ordinary shares: the EPS in this file is per ADR (SEC per-share EPS × epsFactor). */
export interface AdrRatio {
  epsFactor: number;
  underlying?: 'ordinary' | 'direct' | 'cpo';
  periodScoped?: boolean;
  /** Day the factor was derived (YYYY-MM-DD), if given. */
  derivedAt: string | null;
  /** Number of same-period EPS comparisons the factor was derived from, if given. */
  pairs: number | null;
}

export interface Revision {
  kind: 'restated' | 'yahoo-differs';
  period: PeriodKind;
  end: string;
  field: RawField;
  old: number | null;
  new: number | null;
  /** When the builder saw the change (YYYY-MM-DD), if given. */
  seen: string | null;
}

const MAX_REVISIONS = 50;
function parseRevisions(value: unknown): Revision[] {
  return arrayOf(value)
    .flatMap((item): Revision[] => {
      const raw = recordOf(item);
      const end = validDate(raw.end);
      const kind = raw.kind === 'restated' || raw.kind === 'yahoo-differs' ? raw.kind : null;
      const period = raw.period === 'annual' || raw.period === 'quarterly' ? raw.period : null;
      const field = (RAW_FIELDS as readonly unknown[]).includes(raw.field) ? (raw.field as RawField) : null;
      if (!end || !kind || !period || !field) return [];
      return [{ kind, period, end, field, old: finiteOrNull(raw.old), new: finiteOrNull(raw.new), seen: validDate(raw.seen) }];
    })
    .slice(-MAX_REVISIONS);
}

/** The builder's adrRatio; anything without a positive epsFactor is ignored (no ADR basis note). */
function parseAdrRatio(value: unknown): AdrRatio | null {
  const raw = recordOf(value);
  const epsFactor = finiteOrNull(raw.epsFactor);
  if (epsFactor === null || epsFactor <= 0) return null;
  const pairs = finiteOrNull(raw.pairs);
  return {
    epsFactor,
    ...(['ordinary','direct','cpo'].includes(String(raw.underlying)) ? { underlying: raw.underlying as AdrRatio['underlying'] } : {}),
    ...(raw.periodScoped === true ? {periodScoped: true} : {}),
    derivedAt: validDate(raw.derivedAt),
    pairs: pairs === null ? null : Math.max(0, Math.floor(pairs)),
  };
}

type FinancialsResponse =
  | { status: 'ok'; data: FinancialHistory; url: string }
  | { status: 'missing' | 'invalid' | 'error'; message: string; url: string };

export type FinancialsLoadResult =
  | FinancialsResponse
  | { status: 'stale'; data: FinancialHistory; loadedAt: number; message: string; url: string };

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const ISSUE = /^[a-z0-9-]{1,40}$/;

const finiteOrNull = (value: unknown): number | null => {
  const number = typeof value === 'string' && value.trim() !== '' ? Number(value) : value;
  return typeof number === 'number' && Number.isFinite(number) ? number : null;
};
const validDate = (value: unknown): string | null => {
  if (typeof value !== 'string') return null;
  const day = value.trim().slice(0, 10);
  if (!DATE.test(day)) return null;
  const time = Date.parse(`${day}T00:00:00Z`);
  return Number.isNaN(time) || new Date(time).toISOString().slice(0, 10) !== day ? null : day;
};
const validDateOnly = (value: unknown): string | null =>
  typeof value === 'string' && value.length === 10 && DATE.test(value) ? validDate(value) : null;

// Keep the vendor's fiscal alignment key for identity and indexing, not for display or filing deadlines.
export function actualFiscalEnd(series: FinancialSeries, index: number): string {
  const end = series.secEnd?.[index];
  return end && validDateOnly(end) === end ? end : series.end[index]!;
}

function filingTimestamp(value: unknown): string | undefined {
  return typeof value === 'string'
    && value === value.trim()
    && /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,3})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.test(value)
    && validDateOnly(value.slice(0, 10)) && Number.isFinite(Date.parse(value)) ? value : undefined;
}

const optionalText = z
  .unknown()
  .optional()
  .transform((value) => (typeof value === 'string' && value.trim() ? value.trim() : null));
function parseStockDividends(value: unknown): StockDividendEvent[] | null {
  const block = recordOf(value);
  if (!Array.isArray(block.events)) return null;
  return block.events.flatMap((item) => {
    const raw = recordOf(item);
    const exDate = validDate(raw.exDate);
    const perShare = finiteOrNull(raw.perShare);
    return exDate && perShare !== null && perShare > 0 ? [{ exDate, perShare }] : [];
  });
}

const REDUCTION_KINDS = ['loss', 'cash', 'mixed', 'other'] as const;
function parseCapitalReductions(value: unknown): CapitalReductionEvent[] | null {
  const block = recordOf(value);
  if (!Array.isArray(block.events)) return null;
  return block.events.flatMap((item) => {
    const raw = recordOf(item);
    const date = validDate(raw.date);
    if (!date) return [];
    const ratio = finiteOrNull(raw.ratio);
    const kind = (REDUCTION_KINDS as readonly unknown[]).includes(raw.kind) ? (raw.kind as CapitalReductionEvent['kind']) : 'other';
    return [{ date, ratio: ratio !== null && ratio > 0 ? ratio : null, kind, reason: typeof raw.reason === 'string' ? raw.reason : '' }];
  });
}

const SPLIT_KINDS = ['split', 'reverse', 'par'] as const;
function parseTwSplits(value: unknown): TwSplitEvent[] | null {
  const block = recordOf(value);
  if (!Array.isArray(block.events)) return null;
  return block.events.flatMap((item) => {
    const raw = recordOf(item);
    const date = validDate(raw.date);
    const ratio = finiteOrNull(raw.ratio);
    if (!date || ratio === null || ratio <= 0) return [];
    const kind = (SPLIT_KINDS as readonly unknown[]).includes(raw.kind) ? (raw.kind as TwSplitEvent['kind']) : ratio >= 1 ? 'split' : 'reverse';
    return [{ date, ratio, kind, applied: raw.applied === true }];
  });
}

/** `revenueConcept` of a computed bank revenue. */
const BANK_REVENUE = 'InterestIncomeExpenseNet+NoninterestIncome';

const arrayOf = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const recordOf = (value: unknown): Record<string, unknown> =>
  value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {};

export function emptySeries(): FinancialSeries {
  const values = {} as Record<RawField, (number | null)[]>;
  for (const field of RAW_FIELDS) values[field] = [];
  return { end: [], fy: [], fq: [], src: [], values };
}

/** Rebuilds one period block: valid ends only, ascending, one period per end date, newest `limit` kept. */
function parseQuality(value: unknown): EpsQuality | null {
  const record = recordOf(value);
  const out: EpsQuality = {};
  for (const key of ['epsDiluted', 'epsBasic'] as const) {
    if (record[key] === 'A' || record[key] === 'B' || record[key] === 'C' || record[key] === 'D' || record[key] === 'Y') out[key] = record[key];
  }
  for (const key of ['epsDilutedFiled', 'epsBasicFiled', 'epsDilutedEnd'] as const) {
    const date = validDateOnly(record[key]);
    if (date) out[key] = date;
  }
  for (const key of ['epsDilutedFiledAt', 'epsBasicFiledAt'] as const) {
    const stamp = filingTimestamp(record[key]);
    if (stamp) out[key] = stamp;
  }
  if (record.epsDilutedSource === 'SEC 8-K EX-99.1') out.epsDilutedSource = record.epsDilutedSource;
  return Object.keys(out).length > 0 ? out : null;
}

export function parseSeries(raw: unknown, kind: PeriodKind, noGross = false, bdc = false): FinancialSeries {
  const block = recordOf(raw);
  const ends = arrayOf(block.end);
  const fy = arrayOf(block.fy);
  const fq = arrayOf(block.fq);
  const src = arrayOf(block.src);
  const qualities = arrayOf(block.epsQuality);
  const secEnds = Array.isArray(block.secEnd) ? block.secEnd : null;
  const incomeReceipts = Array.isArray(block.secIncomeFiling) && block.secIncomeFiling.length === ends.length
    ? block.secIncomeFiling : null;
  const epsFilings = Array.isArray(block.epsFiling) && block.epsFiling.length === ends.length ? block.epsFiling : null;
  const fieldSources = Array.isArray(block.fieldSrc) ? block.fieldSrc : null;
  const incomeFilings = kind === 'quarterly' && Array.isArray(block.secIncomeFiling) && block.secIncomeFiling.length === ends.length
    ? block.secIncomeFiling : null;
  const revenueConcepts = Array.isArray(block.revenueConcept) ? block.revenueConcept : null;
  const lineTotals = Array.isArray(block.lineTotals) ? block.lineTotals : null;
  const rawValues = recordOf(block.values);
  const columns = RAW_FIELDS.map((field) => arrayOf(rawValues[field]));
  const byEnd = new Map<string, number>();
  ends.forEach((value, index) => {
    const end = validDate(value);
    // A repeated end keeps the later entry (the builder appends newer data).
    if (end) byEnd.set(end, index);
  });
  const order = [...byEnd.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1)).slice(-MAX_PERIODS[kind]);
  const out = emptySeries();
  if (bdc) {
    const col = (name: string) => {
      const values = arrayOf(rawValues[name]);
      return order.map(([, i]) => values.length === ends.length ? finiteOrNull(values[i]) : null);
    };
    out.bdcOperations = { investmentIncome: col('bdcInvestmentIncome'), operatingChange: col('bdcNetAssetsFromOperations') };
  }
  if (noGross) out.grossNotApplicable = true;
  for (const [end, index] of order) {
    out.end.push(end);
    if (secEnds) (out.secEnd ??= []).push(validDateOnly(secEnds[index]));
    if (fieldSources) {
      const rawSources = recordOf(fieldSources[index]);
      const sources: Partial<Record<RawField, PeriodSource>> = {};
      for (const field of RAW_FIELDS) {
        const source = rawSources[field];
        if (source === 'sec' || source === 'finmind' || source === 'mops' || source === 'yahoo' ||
            ((source === 'issuer' || (source === 'estimated' && field === 'epsDiluted')) && (field === 'epsBasic' || field === 'epsDiluted'))) sources[field] = source;
      }
      (out.fieldSrc ??= []).push(sources);
    }
    if (Array.isArray(block.filedEps) && block.filedEps.length === ends.length) {
      const stamps = recordOf(block.filedEps[index]);
      const filed: Partial<Record<'epsBasic' | 'epsDiluted', boolean>> = {};
      for (const key of ['epsBasic', 'epsDiluted'] as const) {
        const stamp = recordOf(stamps[key]), value = finiteOrNull(stamp.value);
        if (value !== null && value === arrayOf(rawValues[key])[index] && typeof stamp.accn === 'string' &&
            typeof stamp.url === 'string' && stamp.url.startsWith('https://www.sec.gov/Archives/edgar/data/')) filed[key] = true;
      }
      (out.filedListedEps ??= []).push(filed);
    }
    if (Array.isArray(block.grossReview)) {
      const review = recordOf(block.grossReview[index]);
      const category = review.category;
      (out.grossReview ??= []).push(category === 'unverified' || category === 'revenue-unverified' || category === 'basis-unverified' ? category : null);
      (out.grossCostHeld ??= []).push(category === 'basis-unverified' && arrayOf(review.held).includes('costOfRevenue'));
    }
    if (revenueConcepts) (out.bankRevenue ??= []).push(revenueConcepts[index] === BANK_REVENUE);
    if (lineTotals) {
      const added = recordOf(lineTotals[index]);
      (out.addedEps ??= []).push([added.epsBasic, added.epsDiluted].some((tags) => typeof tags === 'string' && tags.includes('+')));
    }
    if (Array.isArray(block.revenueComparison) && block.revenueComparison.length === ends.length) {
      const proof = recordOf(block.revenueComparison[index]);
      const current = validDateOnly(proof.end), baseEnd = validDateOnly(proof.baseEnd);
      const value = finiteOrNull(proof.value), stored = finiteOrNull(proof.stored), comparable = finiteOrNull(proof.comparable);
      (out.revenueComparison ??= []).push(current && baseEnd && value !== null && stored !== null && comparable !== null && comparable > 0
        ? { end: current, baseEnd, value, stored, comparable } : null);
    }
    if (kind === 'annual' && Array.isArray(block.firstReported) && block.firstReported.length === ends.length) {
      const first = recordOf(block.firstReported[index]);
      const found: { revenue?: number; netIncome?: number } = {};
      for (const field of ['revenue', 'netIncome'] as const) {
        const value = finiteOrNull(first[field]), now = finiteOrNull(arrayOf(rawValues[field])[index]);
        if (value !== null && now !== null && value !== now) found[field] = value;
      }
      (out.firstReported ??= []).push(found.revenue === undefined && found.netIncome === undefined ? null : found);
    }
    if (Array.isArray(block.yearBasis) && block.yearBasis.length === ends.length) {
      const mark = recordOf(block.yearBasis[index]);
      const fields: Partial<Record<'revenue' | 'revenueScope' | 'netIncome' | 'epsDiluted', string>> = {};
      for (const key of ['revenue', 'revenueScope', 'netIncome', 'epsDiluted'] as const) {
        const reason = mark[key];
        if (typeof reason === 'string' && reason) fields[key] = reason;
      }
      (out.yearBasis ??= []).push(fields.revenue || fields.revenueScope || fields.netIncome || fields.epsDiluted ? fields : null);
    }
    const year = finiteOrNull(fy[index]);
    out.fy.push(year !== null && Number.isInteger(year) ? year : null);
    const quarter = finiteOrNull(fq[index]);
    out.fq.push(kind === 'quarterly' && quarter !== null && [1, 2, 3, 4].includes(quarter) ? quarter : null);
    const source = src[index];
    if (incomeFilings) {
      const receipt = recordOf(incomeFilings[index]);
      const filed = validDate(receipt.filed), fiscalEnd = validDate(secEnds?.[index]);
      (out.secQuarterSupplement ??= []).push(source === 'sec' && receipt.form === '10-Q' &&
        typeof receipt.cik === 'string' && /^\d{10}$/.test(receipt.cik) &&
        typeof receipt.accession === 'string' && /^\d{10}-\d{2}-\d{6}$/.test(receipt.accession) &&
        Boolean(fiscalEnd && filed && fiscalEnd <= filed));
    }
    out.src.push(source === 'sec' || source === 'finmind' || source === 'mops' ? source : 'yahoo');
    (out.epsQuality ??= []).push(parseQuality(qualities[index]));
    if (epsFilings) {
      const receipt = recordOf(epsFilings[index]);
      const filed = validDateOnly(receipt.filed), actual = actualFiscalEnd(out, out.end.length - 1);
      (out.epsFiled ??= []).push(filed && filed >= actual && receipt.end === actual &&
        // A year later it is the comparative column of the next report, not this period's own filing.
        Date.parse(filed) - Date.parse(actual) < 300 * 86_400_000 &&
        typeof receipt.form === 'string' && /^10-[KQ]/.test(receipt.form) &&
        typeof receipt.accession === 'string' && /^\d{10}-\d{2}-\d{6}$/.test(receipt.accession) ? filed : null);
    }
    if (incomeReceipts) {
      const raw = recordOf(incomeReceipts[index]);
      const actual = out.secEnd?.at(-1);
      const filed = validDateOnly(raw.filed);
      const filedAt = filingTimestamp(raw.filedAt);
      const cik = typeof raw.cik === 'string' && /^\d{10}$/.test(raw.cik) && Number(raw.cik) > 0 ? raw.cik : null;
      const accession = typeof raw.accession === 'string' && /^\d{10}-\d{2}-\d{6}$/.test(raw.accession)
        ? raw.accession : null;
      const verified = kind === 'quarterly' && source === 'sec' && (quarter === 1 || quarter === 2 || quarter === 3)
        && raw.form === '10-Q' && actual && filed && filed === raw.filed && filed >= actual && cik && accession;
      (out.secIncomeFiling ??= []).push(verified ? { cik, accession, filed, filedAt } : null);
    }
    // Preserve signed cash-flow differences for aggregation. Period metrics decide applicability.
    RAW_FIELDS.forEach((field, column) => out.values[field].push(finiteOrNull(columns[column]![index])));
  }
  return out;
}

const marketOf = (value: unknown, symbol: string): 'US' | 'TW' =>
  value === 'TW' || value === 'US' ? value : /\.TWO?$/.test(symbol) ? 'TW' : 'US';

function matchesFiling(row: Record<string, unknown>, cik: string): boolean {
  const { accession, url } = row;
  if (typeof accession !== 'string' || !/^\d{10}-\d{2}-\d{6}$/.test(accession) || typeof url !== 'string') return false;
  const prefix = `https://www.sec.gov/Archives/edgar/data/${Number(cik)}/${accession.replaceAll('-', '')}/`;
  return url.startsWith(prefix) && /^[\w-]+\.htm$/.test(url.slice(prefix.length));
}

// Only the two-filing historical process guarantees both EPS fields and their
// filing dates used to be absent. Never infer a blank from a late date alone.
function markHistoricalQ4(history: FinancialHistory, sources: unknown): void {
  const { quarterly: series, symbol } = history;
  const receipts = recordOf(sources);
  series.end.forEach((end, i) => {
    const q = series.epsQuality?.[i];
    if (series.fq[i] !== 4 || series.src[i] !== 'sec' || q?.epsDilutedSource !== 'SEC 8-K EX-99.1' ||
        q.epsDilutedEnd !== end || q.epsDiluted !== 'A' || q.epsBasic !== 'A') return;
    const receipt = recordOf(receipts[end]);
    const { cik, filingDate, reportedEnd } = receipt;
    const confirmation = recordOf(receipt.confirmedBy);
    const reported = recordOf(receipt.reported);
    if (receipt.scope !== 'historical-sec-q4' || receipt.method !== '8-K EX-99.1' || receipt.grade !== 'A' ||
        receipt.currency !== 'USD' || !symbol || receipt.symbol !== symbol || reportedEnd !== end ||
        typeof cik !== 'string' || !/^\d{10}$/.test(cik) || !Number(cik) ||
        !matchesFiling(receipt, cik) || !matchesFiling(confirmation, cik) || receipt.accession === confirmation.accession) return;
    const original = validDate(filingDate);
    const filed = validDate(confirmation.filingDate);
    if (!original || original !== filingDate || !filed || filed !== confirmation.filingDate || original <= end || filed <= original ||
        q.epsBasicFiled !== filed || q.epsDilutedFiled !== filed) return;
    const fields = ['revenue', 'netIncome', 'epsBasic', 'epsDiluted'] as const;
    if (fields.every((field) => typeof reported[field] === 'number' && reported[field] === series.values[field][i])) {
      q.historicalBlankQ4 = true;
      if (receipt.dateOnlyPublicationGuard === true) q.reviewedDateOnly = true;
    }
  });
}


function markHistoricalStatement(history: FinancialHistory, raw: unknown, kind: PeriodKind): void {
  const block = recordOf(raw);
  const storedEnds = arrayOf(block.end);
  const filings = arrayOf(block.epsFiling);
  if (filings.length !== storedEnds.length || new Set(storedEnds).size !== storedEnds.length) return;
  const storedIndex = new Map(storedEnds.map((end, i) => [end, i]));
  const series = history[kind];
  const quarterly = kind === 'quarterly';

  series.end.forEach((end, i) => {
    const q = series.epsQuality?.[i];
    const fq = series.fq[i];
    const note = quarterly && fq === 4;
    if (series.src[i] !== 'sec' || q?.epsBasic !== 'A' || q.epsDiluted !== 'A' ||
        (quarterly && !note && fq !== 1 && fq !== 2 && fq !== 3)) return;
    const originalIndex = storedIndex.get(end);
    if (originalIndex === undefined) return;
    const receipt = recordOf(filings[originalIndex]);
    const confirmation = recordOf(receipt.confirmedBy);
    const reported = recordOf(receipt.reported);
    const cik = receipt.cik;
    if (note) {
      // The reviewed quarter columns include weighted shares. Keep the original
      // blank share cell intact and use only the reviewed Q4 filing pairs.
      if (receipt.scope !== 'historical-sec-quarter-note' || confirmation.method !== '10-K' ||
          (receipt.method !== '10-K' && receipt.method !== '8-K Item 2.02 EX-99.1') ||
          series.values.dilutedShares[i] !== null || typeof reported.basicShares !== 'number' ||
          typeof reported.dilutedShares !== 'number' || !(reported.basicShares > 0) ||
          !(reported.dilutedShares >= reported.basicShares)) return;
    } else if (receipt.scope !== 'historical-sec-statement' || receipt.method !== (quarterly ? '10-Q' : '10-K')) return;
    if (receipt.grade !== 'A' ||
        receipt.market !== 'US' || receipt.currency !== 'USD' || receipt.symbol !== history.symbol || receipt.reportedEnd !== end ||
        typeof cik !== 'string' || !/^\d{10}$/.test(cik) || !Number(cik) ||
        !matchesFiling(receipt, cik) || !matchesFiling(confirmation, cik) || receipt.accession === confirmation.accession) return;
    const source = validDate(receipt.filingDate), filed = validDate(confirmation.filingDate), start = validDate(receipt.start);
    if (!source || source !== receipt.filingDate || !filed || filed !== confirmation.filingDate ||
        !start || start !== receipt.start || source <= end || filed <= source || filed !== q.epsBasicFiled || filed !== q.epsDilutedFiled) return;
    const duration = (Date.parse(end) - Date.parse(start)) / 86400000 + 1;
    const [min, max] = quarterly ? [80, 100] : [350, 380];
    if (duration < min || duration > max) return;
    const fields = ['revenue', 'netIncome', 'epsBasic', 'epsDiluted'] as const;
    if (!note && (typeof reported.dilutedShares !== 'number' || reported.dilutedShares !== series.values.dilutedShares[i])) return;
    if (fields.every(field => typeof reported[field] === 'number' && reported[field] === series.values[field][i])) {
      q.historicalBlankStatement = true;
      q.reviewedDateOnly = true;
    }
  });
}

/**
 * US fourth quarters whose diluted EPS is the year minus the first three quarters and nothing else. Same rules and
 * limits as derived_eps() and doubtful() in atlas/scripts/fill_us_q4_eps.py, which replaces them by the filed values.
 */
function markQ4Difference(history: FinancialHistory, file: { quarterly: unknown; quality: unknown; q4EpsSources: unknown; secQ4EpsFacts: unknown }): void {
  const block = recordOf(file.quarterly);
  const { quarterly, annual } = history;
  const stored = new Map(arrayOf(block.end).map((end, index) => [end, index]));
  const corrected = new Set(arrayOf(recordOf(file.quality).revisions).map(recordOf)
    .flatMap((item) => (item.period === 'quarterly' && item.field === 'epsDiluted' ? [item.end] : [])));
  const marks = quarterly.end.map((end, index): Q4EpsDifference | null => {
    const at = stored.get(end), eps = quarterly.values.epsDiluted[index] ?? null, fiscal = quarterly.fy[index] ?? null;
    if (quarterly.yearBasis?.[index]?.epsDiluted || at === undefined || eps === null || fiscal === null || quarterly.fq[index] !== 4) return null;
    const noted = (name: string) => arrayOf(block[name])[at];
    if (noted('derived') !== 1 || recordOf(noted('epsQuality')).epsDiluted !== 'Y' || corrected.has(end) ||
        ['epsFiling', 'epsClass', 'fieldSrc'].some((name) => Object.keys(recordOf(noted(name))).length > 0) ||
        recordOf(file.q4EpsSources)[end] !== undefined || recordOf(recordOf(file.secQ4EpsFacts)[end]).epsDiluted !== undefined) return null;
    const year = annual.fy.indexOf(fiscal);
    const quarters = [1, 2, 3].map((fq) => quarterly.fy.findIndex((value, i) => value === fiscal && quarterly.fq[i] === fq));
    if (year < 0 || annual.fy.lastIndexOf(fiscal) !== year || quarters.includes(-1)) return null;
    if (annual.yearBasis?.[year]?.epsDiluted || quarters.some(i => quarterly.yearBasis?.[i]?.epsDiluted)) return null;
    const rest = (field: 'epsDiluted' | 'dilutedShares', times: number) => {
      const values = [annual.values[field][year] ?? null, ...quarters.map((i) => quarterly.values[field][i] ?? null)];
      return values.reduce((sum, value, i) => (sum === null || value === null ? null : i ? sum - value : value * times), 0);
    };
    const difference = rest('epsDiluted', 1);
    if (difference === null || Math.abs(difference - eps) >= 0.0006) return null;
    const shares = rest('dilutedShares', 4), income = quarterly.values.netIncome[index] ?? null;
    return shares !== null && shares > 0 && income !== null && Math.abs(income / shares - eps) > Math.max(0.02, 0.05 * Math.abs(eps))
      ? 'doubtful' : 'plain';
  });
  if (marks.some(Boolean)) quarterly.q4EpsDifference = marks;
}

function parseEarlier(value: unknown, file: FinancialHistory): EarlierYears[] {
  let next = file.annual.end[0], currency = file.currency;
  return arrayOf(value).flatMap((item): EarlierYears[] => {
    const raw = recordOf(item);
    const changed = (['standard', 'currency'] as const).filter((what) => arrayOf(raw.changed).includes(what));
    const standard = raw.standard === 'ifrs' || raw.standard === 'us-gaap' ? raw.standard : null;
    const annual = parseSeries(raw.annual, 'annual', file.annual.grossNotApplicable === true || raw.grossProfitNotApplicable === true);
    const own = typeof raw.currency === 'string' && /^[A-Z]{3}$/.test(raw.currency) ? raw.currency : null;
    // A block that a rebuild of the file has overtaken says nothing true any more
    if (!standard || !own || !changed.length || !next || !annual.end.length || annual.end.at(-1)! >= next ||
        changed.includes('currency') === (own === currency)) return [];
    next = annual.end[0]!;
    currency = own;
    return [{ changed, standard, history: {
      ...file, currency: own, annual, quarterly: parseSeries(null, 'quarterly'),
      split: { adjusted: true, events: [] },      // EPS is on today's share basis or blank
      quality: { level: null, annualYears: annual.end.length, quarters: 0, issues: [], revisions: [] },
    } }];
  });
}

const historySchema = z
  .object({
    version: z.unknown().optional(),
    symbol: optionalText,
    market: z.unknown().optional(),
    currency: optionalText,
    foreignReporter: z.unknown().optional(),
    grossProfitNotApplicable: z.unknown().optional(),
    statementBasis: z.unknown().optional(),
    adrRatio: z.unknown().optional(),
    generatedAt: optionalText,
    checkedAt: optionalText,
    source: optionalText,
    fyEndMonth: z.unknown().optional(),
    annual: z.unknown().optional(),
    quarterly: z.unknown().optional(),
    halfYear: z.unknown().optional(),
    reportingCadence: z.unknown().optional(),
    reportingCadenceByYear: z.unknown().optional(),
    q4EpsSources: z.unknown().optional(),
    secQ4EpsFacts: z.unknown().optional(),
    split: z.unknown().optional(),
    stockDividends: z.unknown().optional(),
    capitalReductions: z.unknown().optional(),
    twSplits: z.unknown().optional(),
    quality: z.unknown().optional(),
    earlier: z.unknown().optional(),
  })
  .transform((raw) => {
    const symbol = (raw.symbol ?? '').toUpperCase();
    const market = marketOf(raw.market, symbol);
    const month = finiteOrNull(raw.fyEndMonth);
    const split = recordOf(raw.split);
    const quality = recordOf(raw.quality);
    const issues = [...new Set(arrayOf(quality.issues).filter((issue): issue is string => typeof issue === 'string' && ISSUE.test(issue)))];
    const level = quality.level === 'good' && issues.some(issue => issue === 'foreign-gaap' || issue === 'eps-yahoo-only')
      ? 'partial' : quality.level;
    const count = (value: unknown) => {
      const number = finiteOrNull(value);
      return number === null ? null : Math.max(0, Math.floor(number));
    };
    const isBdc = market === 'US' && raw.statementBasis === 'bdc-investment-operations';
    const halfData = halfYears.safeParse(raw.halfYear);
    const frequency = cadence.safeParse(raw.reportingCadence);
    const frequencies = z.record(z.string().regex(/^\d{4}$/), cadence).safeParse(raw.reportingCadenceByYear);
    const history: FinancialHistory = {
      ...(halfData.success ? {halfYear: halfData.data} : {}),
      ...(frequency.success ? {reportingCadence: frequency.data} : {}),
      ...(frequencies.success ? {reportingCadenceByYear: frequencies.data} : {}),
      ...(isBdc ? { statementBasis: 'bdc-investment-operations' as const } : {}),
      version: 1,
      symbol,
      market,
      currency: (raw.currency ?? (market === 'TW' ? 'TWD' : 'USD')).toUpperCase(),
      foreignReporter: raw.foreignReporter === true,
      adrRatio: parseAdrRatio(raw.adrRatio),
      generatedAt: raw.generatedAt,
      checkedAt: validDate(raw.checkedAt),
      source: raw.source,
      fyEndMonth: month !== null && Number.isInteger(month) && month >= 1 && month <= 12 ? month : null,
      annual: parseSeries(raw.annual, 'annual', raw.grossProfitNotApplicable === true, isBdc),
      quarterly: parseSeries(raw.quarterly, 'quarterly', raw.grossProfitNotApplicable === true, isBdc),
      split: {
        adjusted: split.adjusted === true,
        events: arrayOf(split.events).flatMap((event) => {
          const pair = arrayOf(event);
          const date = validDate(pair[0]);
          const ratio = finiteOrNull(pair[1]);
          return date && ratio !== null && ratio > 0 ? [{ date, ratio }] : [];
        }),
        ...(split.adjusted === true && validDate(split.carried) ? { carried: validDate(split.carried)! } : {}),
      },
      stockDividends: parseStockDividends(raw.stockDividends),
      capitalReductions: parseCapitalReductions(raw.capitalReductions),
      twSplits: parseTwSplits(raw.twSplits),
      quality: {
        level: level === 'good' || level === 'partial' || level === 'limited' ? level : null,
        annualYears: count(quality.annualYears),
        quarters: count(quality.quarters),
        issues,
        revisions: parseRevisions(quality.revisions),
      },
    };
    const earlier = raw.earlier && history.foreignReporter ? parseEarlier(raw.earlier, history) : [];
    if (earlier.length) history.earlier = earlier;
    if (market === 'US' && history.currency === 'USD' && !history.foreignReporter) {
      if (raw.q4EpsSources) markHistoricalQ4(history, raw.q4EpsSources);
      if (!history.split.adjusted && !history.split.events.length) {
        markHistoricalStatement(history, raw.quarterly, 'quarterly');
        markHistoricalStatement(history, raw.annual, 'annual');
      }
    }
    if (market === 'US') markQ4Difference(history, raw as Parameters<typeof markQ4Difference>[1]);
    return onAdsBasis(history);
  });

/**
 * File key: Taiwan `2330.TW` / `6488.TWO` as is; US upper-case with `.` → `-` (`BRK.B` → `BRK-B`, same
 * as growthKey). Null for indices and anything that cannot name a stock file.
 */
export function financialsKey(symbol: string | null | undefined): string | null {
  const value = (symbol ?? '').trim().toUpperCase();
  if (!value || INDEX_SYMBOL_REGEX.test(value) || value.startsWith('^')) return null;
  if (TAIWAN_SYMBOL_REGEX.test(value)) return value;
  if (/\.(TW|TWO|SS|SZ)$/.test(value)) return null;
  const key = value.replace(/\./g, '-');
  return /^[A-Z][A-Z0-9-]{0,14}$/.test(key) ? key : null;
}

/** `financials/<KEY>.json` next to `latest.json` (or next to `VITE_REPORT_URL`). */
export function financialsUrl(
  key: string,
  base: string = import.meta.env?.BASE_URL ?? '/',
  override: string | undefined = import.meta.env?.VITE_REPORT_URL,
  origin: string = typeof location === 'undefined' ? 'http://localhost' : location.origin,
): string {
  return new URL(`financials/${encodeURIComponent(key)}.json`, reportUrl(base, override, origin)).href;
}

const INVALID = '財報資料格式無法辨識。';
const MISSING = '這檔股票的財報資料尚未產生。';

/** Parses an already-fetched body. Never throws. */
export function parseFinancials(data: unknown, url = ''): FinancialsResponse {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return { status: 'invalid', message: INVALID, url };
  const version = (data as Record<string, unknown>).version;
  if (version !== undefined && finiteOrNull(version) !== 1) return { status: 'invalid', message: INVALID, url };
  const parsed = historySchema.safeParse(data);
  if (!parsed.success) return { status: 'invalid', message: INVALID, url };
  if (!parsed.data.annual.end.length && !parsed.data.quarterly.end.length)
    return { status: 'missing', message: '這檔股票目前沒有可用的財報期別。', url };
  return { status: 'ok', data: parsed.data, url };
}

/** Fetches and validates one file. Network, HTTP and JSON failures resolve to a friendly state. */
export async function fetchFinancials(url: string, fetcher: typeof fetch = fetch, signal?: AbortSignal): Promise<FinancialsResponse> {
  let response: Response;
  try {
    response = await fetcher(url, { cache: 'no-cache', signal });
  } catch {
    return { status: 'error', message: '無法連線取得財報資料，請稍後再試。', url };
  }
  if (response.status === 404) return { status: 'missing', message: MISSING, url };
  if (!response.ok) return { status: 'error', message: `財報資料暫時無法取得（HTTP ${response.status}）。`, url };
  let body: string;
  try {
    body = await response.text();
  } catch {
    return { status: 'error', message: '財報資料傳輸中斷，請稍後再試。', url };
  }
  let data: unknown;
  try {
    // An SPA fallback can answer with index.html; treat non-JSON as an unreadable file.
    data = JSON.parse(body);
  } catch {
    return { status: 'invalid', message: INVALID, url };
  }
  return parseFinancials(data, url);
}

function matchesKey(key: string, data: FinancialHistory): boolean {
  return typeof data.symbol === 'string' && financialsKey(data.symbol) === key;
}

const RELOAD_AFTER_MS = 30 * 60_000;

export interface FinancialsProviderOptions {
  fetcher?: typeof fetch;
  now?: () => number;
  urlOf?: (key: string) => string;
}

/**
 * Per-symbol cache: a result is reused for 30 minutes; a network/HTTP error is never pinned, and when an
 * earlier load of the same file succeeded that copy is returned instead of the error.
 */
export class FinancialsProvider {
  private readonly fetcher: typeof fetch;
  private readonly now: () => number;
  private readonly urlOf: (key: string) => string;
  private readonly entries = new Map<string, { at: number; promise: Promise<FinancialsLoadResult> }>();
  private readonly lastGood = new Map<string, { data: FinancialHistory; loadedAt: number }>();

  constructor(options: FinancialsProviderOptions = {}) {
    this.fetcher = options.fetcher ?? ((input, init) => fetch(input, init));
    this.now = options.now ?? Date.now;
    this.urlOf = options.urlOf ?? ((key) => financialsUrl(key));
  }

  load(symbol: string, refresh = false): Promise<FinancialsLoadResult> {
    const key = financialsKey(symbol);
    if (!key)
      return Promise.resolve({ status: 'missing', message: '指數或這種代號沒有個股財報。', url: '' });
    const cached = this.entries.get(key);
    // Check both fresh responses and older in-memory entries before exposing any figures.
    const validate = (result: FinancialsLoadResult, promise: Promise<FinancialsLoadResult>): FinancialsLoadResult => {
      if ('data' in result && !matchesKey(key, result.data)) {
        if (this.entries.get(key)?.promise === promise) this.entries.delete(key);
        return { status: 'invalid', message: '財報代號與查詢代號不符，已停止顯示。', url: result.url };
      }
      return result;
    };
    if (!refresh && cached && this.now() - cached.at < RELOAD_AFTER_MS)
      return cached.promise.then((result) => validate(result, cached.promise));

    const promise: Promise<FinancialsLoadResult> = fetchFinancials(this.urlOf(key), this.fetcher).then((response) => {
      const result = validate(response, promise);
      if (result.status === 'ok' && this.entries.get(key)?.promise === promise) {
        this.lastGood.set(key, { data: result.data, loadedAt: this.now() });
      } else if (result.status === 'error') {
        // Never pin a failed refresh or advance the original successful read time.
        if (this.entries.get(key)?.promise === promise) this.entries.delete(key);
        const previous = this.lastGood.get(key);
        if (previous && matchesKey(key, previous.data)) return { ...result, ...previous, status: 'stale' as const };
        this.lastGood.delete(key);
      }
      return result;
    });
    this.entries.set(key, { at: this.now(), promise });
    return promise;
  }
}

let defaultProvider: FinancialsProvider | null = null;

/** Shared loader for the financials page (cached per symbol for 30 minutes). */
export function loadFinancials(symbol: string, refresh = false): Promise<FinancialsLoadResult> {
  defaultProvider ??= new FinancialsProvider();
  return defaultProvider.load(symbol, refresh);
}

/** Where the periods of one block came from, for the provenance note. */
export interface ProvenanceSpan {
  source: PeriodSource;
  from: string;
  to: string;
  count: number;
}
/** When fiscal period numbers are available, do not bridge a missing fiscal year or quarter. */
export function provenance(series: FinancialSeries, periodNumbers?: readonly number[]): ProvenanceSpan[] {
  const spans: ProvenanceSpan[] = [];
  series.end.forEach((end, index) => {
    const source = series.src[index] ?? 'yahoo';
    const last = spans[spans.length - 1];
    if (last && last.source === source && (!periodNumbers || periodNumbers[index] === periodNumbers[index - 1]! + 1)) {
      last.to = end;
      last.count += 1;
    } else spans.push({ source, from: end, to: end, count: 1 });
  });
  return spans;
}

export const hasSecHistory = (history: FinancialHistory) =>
  history.annual.src.includes('sec') || history.quarterly.src.includes('sec');

export const hasFinmindHistory = (history: FinancialHistory) =>
  history.annual.src.includes('finmind') || history.quarterly.src.includes('finmind');
