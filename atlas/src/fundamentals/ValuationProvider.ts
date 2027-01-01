import { z } from 'zod';
import { getMarketProfile, isIndexSymbol } from '../market-data/MarketProfile';
import { normalizeSymbol } from '../market-data/MarketDataProvider';

/**
 * EPS for P/E and P/E TTM, from the small per-market files built in GitHub Actions:
 * `${BASE_URL}valuation/us.json` (scripts/build_valuation_us.py, Yahoo Finance) and
 * `${BASE_URL}valuation/tw.json` (scripts/build-valuation.mjs, TWSE / TPEx official daily P/E).
 */
const period = z.string().regex(/^\d{4}Q[1-4]$/);
const percent = z.number().finite().nonnegative();
const profitQualitySchema = z.object({
  nonOp: z.object({ period, percent }).optional(),
  margin: z.object({ period, percent, baseYear: z.number().int(), basePercent: percent }).optional(),
}).refine(q => !!q.nonOp || !!q.margin);
export type ProfitQuality = z.infer<typeof profitQualitySchema>;

const annualAssessmentSchema = z.object({
  status: z.enum(['loss', 'filed', 'estimated', 'missing', 'review']),
  reason: z.enum(['filed-loss', 'reported', 'income-shares', 'missing-eps', 'split-adjusted', 'share-basis', 'range']),
});
export type AnnualAssessment = z.infer<typeof annualAssessmentSchema>;
export interface Valuation {
  annualAssessment?: AnnualAssessment;
  ttmRangeEps?: number;
  profitQuality?: ProfitQuality;
  /** Present only in new Taiwan files: use the producer's TTM decision, even when it kept the exchange multiple. */
  twTtmBasis?: 'published-v1';
  symbol: string;
  market: 'US' | 'TW';
  /** Trailing-twelve-month EPS (US: latest four quarters; TW: close / exchange P/E). */
  epsTtm: number | null;
  /** US only: strip the vendor fallback when the published, recent four-quarter evidence disagrees. */
  ttmSign?: UsTtmSignEvidence;
  /** Latest full fiscal-year EPS. */
  epsAnnual: number | null;
  /** Taiwan only: TTM from four financial-report quarters, on current share basis when available. */
  epsTtmCalculated?: number;
  epsTtmCalculation?: 'restated' | 'reported';
  epsAnnualRestated?: number;
  epsNote?: string;
  fiscalYear: number | null;
  /** Source of the complete-year EPS when it differs from the exchange's daily valuation source. */
  annualSource?: string;
  annualPeriodEnd?: string | null;
  /** Taiwan only: the exchange's own P/E on `asOf` (TTM basis). */
  exchangePeTtm: number | null;
  /** YYYY-MM-DD: end of the EPS period (US, SEC) or the data date (US Yahoo, TW). */
  asOf: string | null;
  source: 'SEC frames' | 'Yahoo Finance' | 'TWSE' | 'TPEx';
  /** `basic` when diluted EPS was not reported. */
  basis: 'diluted' | 'basic';
}

export interface PeResult {
  /** Price / EPS, rounded to 2 decimals; null when not meaningful. */
  pe: number | null;
  /** True when EPS ≤ 0: P/E is not meaningful for losses (show e.g. 「虧損」). */
  negativeEarnings: boolean;
  /** Why `pe` is null: missing price/EPS, or negative/zero earnings. */
  reason?: 'missing-price' | 'missing-eps' | 'negative-earnings' | 'share-basis';
}

/** P/E = price / EPS. Null when EPS is missing, zero or negative, or the price is not a positive number. */
export function computePe(price: number | null | undefined, eps: number | null | undefined): number | null {
  return describePe(price, eps).pe;
}

export function describePe(price: number | null | undefined, eps: number | null | undefined): PeResult {
  if (eps === null || eps === undefined || !Number.isFinite(eps)) return { pe: null, negativeEarnings: false, reason: 'missing-eps' };
  if (eps <= 0) return { pe: null, negativeEarnings: true, reason: 'negative-earnings' };
  if (price === null || price === undefined || !Number.isFinite(price) || price <= 0) {
    return { pe: null, negativeEarnings: false, reason: 'missing-price' };
  }
  return { pe: Math.round((price / eps) * 100) / 100, negativeEarnings: false };
}

/** US-only: evaluate on unrounded figures at the displayed trade price, not yesterday's rounded multiple. */
export function describeUsPe(price: number | null | undefined, eps: number | null | undefined, assessment?: AnnualAssessment): PeResult {
  if (assessment?.status === 'review' || (price != null && price > 0 && eps != null &&
      (Math.abs(eps) > 100 * price || (eps > 0 && price / eps < .5)))) {
    return { pe: null, negativeEarnings: false, reason: 'share-basis' };
  }
  if (assessment?.status === 'loss') return { pe: null, negativeEarnings: true, reason: 'negative-earnings' };
  return describePe(price, assessment?.status === 'missing' ? null : eps);
}

const usTtmSignSchema = z.object({
  status: z.enum(['verified', 'verified-loss', 'unavailable']),
  periodEnd: z.iso.date(),
  reason: z.enum(['opposite-sign', 'older-window', 'split-basis', 'share-basis', 'currency-basis', 'source-quality']),
  yahooEps: z.number().finite(),
});
export type UsTtmSignEvidence = z.infer<typeof usTtmSignSchema>;
export const TTM_SIGN_CONFLICT = '近四季 EPS 來源不一致';

/** All market-file consumers use the producer's decision; a blocked figure cannot fall back to a vendor or a year. */
export function reconciledUsTtm(valuation: Valuation | null, price: number | null | undefined): PeResult | null {
  if (valuation?.market !== 'US') return null;
  if (valuation.ttmRangeEps != null) return { pe: null, negativeEarnings: false, reason: 'share-basis' };
  if (!valuation.ttmSign) return null;
  const eps = valuation.epsTtm;
  if (valuation.ttmSign.status === 'verified-loss' && valuation.ttmSign.yahooEps > 0 && eps === null) {
    return { pe: null, negativeEarnings: true, reason: 'negative-earnings' };
  }
  return describeUsPe(price, valuation.ttmSign.status === 'verified' && eps !== null &&
    eps * valuation.ttmSign.yahooEps < 0 ? eps : null);
}

export interface ValuationSummary {
  valuation: Valuation;
  peTtm: PeResult;
  peAnnual: PeResult;
}

/** P/E TTM and annual P/E for a price (e.g. the chart's latest close or live quote). */
export function summarizeValuation(valuation: Valuation, price: number | null | undefined): ValuationSummary {
  return {
    valuation,
    peTtm: reconciledUsTtm(valuation, price) ?? (valuation.market === 'US' ? describeUsPe : describePe)(price, valuation.epsTtm),
    peAnnual: valuation.market === 'US' ? describeUsPe(price, valuation.epsAnnual, valuation.annualAssessment) : describePe(price, valuation.epsAnnual),
  };
}

const nullableNumber = z.number().finite().nullable().optional();
const recordSchema = z.object({
  annualAssessment: annualAssessmentSchema.optional(),
  ttmRangeEps: z.number().finite().optional(),
  profitQuality: profitQualitySchema.optional().catch(undefined),
  epsTtm: nullableNumber,
  ttmSign: usTtmSignSchema.optional(),
  epsAnnual: nullableNumber,
  epsTtmCalculated: z.number().finite().optional(),
  epsTtmCalculation: z.enum(['restated', 'reported']).optional(),
  epsAnnualRestated: z.number().finite().optional(),
  epsNote: z.string().optional(),
  fiscalYear: z.number().int().nullable().optional(),
  annualSource: z.string().trim().min(1).optional().catch(undefined),
  annualPeriodEnd: z.iso.date().nullable().optional(),
  exchangePeTtm: nullableNumber,
  asOf: z.string().nullable().optional(),
  source: z.enum(['SEC frames', 'Yahoo Finance', 'TWSE', 'TPEx']),
  basis: z.enum(['diluted', 'basic']).optional(),
});
const documentSchema = z.object({
  version: z.literal(1),
  twTtmBasis: z.literal('published-v1').optional().catch(undefined),
  market: z.enum(['US', 'TW']),
  generatedAt: z.string().optional(),
  items: z.record(z.string(), z.unknown()),
});

export interface ValuationFile {
  market: 'US' | 'TW';
  twTtmBasis?: 'published-v1';
  generatedAt?: string;
  items: Readonly<Record<string, unknown>>;
}

export interface ValuationProviderOptions {
  fetcher?: typeof fetch;
  now?: () => number;
}

const RETRY_AFTER_FAILURE_MS = 60_000;
/**
 * A loaded file is reused for this long, then fetched again: the files are rebuilt several times a
 * day, and a tab (e.g. LINE's in-app browser) can stay open across rebuilds.
 */
const RELOAD_AFTER_MS = 30 * 60_000;

interface FileEntry {
  at: number;
  failed: boolean;
  promise: Promise<ValuationFile | null>;
}

export class ValuationProvider {
  readonly base: string;
  private readonly fetcher: typeof fetch;
  private readonly now: () => number;
  private readonly files = new Map<'US' | 'TW', FileEntry>();
  /** Last successfully loaded file per market, served while a reload fails. */
  private readonly lastGood = new Map<'US' | 'TW', ValuationFile>();

  constructor(base = `${import.meta.env?.BASE_URL ?? '/'}valuation/`, options: ValuationProviderOptions = {}) {
    this.base = base.endsWith('/') ? base : `${base}/`;
    this.fetcher = options.fetcher ?? ((input, init) => fetch(input, init));
    this.now = options.now ?? Date.now;
  }

  /**
   * Valuation for a US or Taiwan stock, or null (index, unknown symbol, file missing). Each market file is
   * loaded once and reused for 30 minutes; a failed load is retried after a minute.
   */
  async getValuation(symbolInput: string, signal?: AbortSignal): Promise<Valuation | null> {
    signal?.throwIfAborted();
    let symbol: string;
    try {
      symbol = normalizeSymbol(symbolInput);
    } catch {
      return null;
    }
    if (isIndexSymbol(symbol)) return null;
    const market = getMarketProfile(symbol).market;
    const file = await this.loadFile(market);
    signal?.throwIfAborted();
    if (!file || !Object.hasOwn(file.items, symbol)) return null;
    const parsed = recordSchema.safeParse(file.items[symbol]);
    if (!parsed.success) return null;
    const record = parsed.data;
    return {
      symbol,
      market,
      ...(market === 'TW' && file.twTtmBasis ? { twTtmBasis: file.twTtmBasis } : {}),
      ...(record.profitQuality ? { profitQuality: record.profitQuality } : {}),
      epsTtm: record.epsTtm ?? null,
      ...(market === 'US' && record.annualAssessment ? { annualAssessment: record.annualAssessment } : {}),
      ...(market === 'US' && record.ttmRangeEps != null ? { ttmRangeEps: record.ttmRangeEps } : {}),
      ...(market === 'US' && record.ttmSign ? { ttmSign: record.ttmSign } : {}),
      epsAnnual: record.epsAnnual ?? null,
      ...(record.epsTtmCalculated === undefined ? {} : { epsTtmCalculated: record.epsTtmCalculated }),
      ...(record.epsTtmCalculation === undefined ? {} : { epsTtmCalculation: record.epsTtmCalculation }),
      ...(record.epsAnnualRestated === undefined ? {} : { epsAnnualRestated: record.epsAnnualRestated }),
      ...(record.epsNote === undefined ? {} : { epsNote: record.epsNote }),
      fiscalYear: record.fiscalYear ?? null,
      ...(record.annualSource ? { annualSource: record.annualSource } : {}),
      ...(record.annualPeriodEnd ? { annualPeriodEnd: record.annualPeriodEnd } : {}),
      exchangePeTtm: record.exchangePeTtm ?? null,
      asOf: record.asOf ?? null,
      source: record.source,
      basis: record.basis ?? 'diluted',
    };
  }

  /** The raw market file (for diagnostics such as its `generatedAt`). */
  loadFile(market: 'US' | 'TW', retryFailed = false): Promise<ValuationFile | null> {
    const cached = this.files.get(market);
    // An explicit screener retry bypasses only a failed entry's cooldown, not an in-flight or valid file.
    if (cached && !(retryFailed && cached.failed) && this.now() - cached.at < (cached.failed ? RETRY_AFTER_FAILURE_MS : RELOAD_AFTER_MS)) return cached.promise;
    const entry: FileEntry = { at: this.now(), failed: false, promise: Promise.resolve(null) };
    entry.promise = (async (): Promise<ValuationFile | null> => {
      try {
        const response = await this.fetcher(`${this.base}${market === 'US' ? 'us' : 'tw'}.json`, { cache: 'no-cache' });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const document = documentSchema.parse(await response.json());
        if (document.market !== market) throw new Error('Valuation market mismatch');
        const file: ValuationFile = {
          market, ...(market === 'TW' && document.twTtmBasis ? { twTtmBasis: document.twTtmBasis } : {}),
          ...(document.generatedAt ? { generatedAt: document.generatedAt } : {}), items: document.items,
        };
        this.lastGood.set(market, file);
        return file;
      } catch {
        // Not built yet, offline or invalid: keep the last good copy (if any) and retry after a minute.
        entry.failed = true;
        entry.at = this.now();
        return this.lastGood.get(market) ?? null;
      }
    })();
    this.files.set(market, entry);
    return entry.promise;
  }
}

let defaultProvider: ValuationProvider | null = null;

/** Shared market-file cache for individual figures and whole-universe screening. */
export function valuationProvider(): ValuationProvider {
  return defaultProvider ??= new ValuationProvider();
}

/** Shared default instance reading `${BASE_URL}valuation/`. */
export function getValuation(symbol: string, signal?: AbortSignal): Promise<Valuation | null> {
  return valuationProvider().getValuation(symbol, signal);
}
