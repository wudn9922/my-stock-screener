import type { FinancialHistory } from './FinancialHistory';
/** Shared valuation math, usable by browser pages and the Node watchlist collector. */
import { describePe, describeUsPe, getValuation, reconciledUsTtm, TTM_SIGN_CONFLICT, valuationProvider, type Valuation, type ValuationProvider, type ProfitQuality } from './ValuationProvider';
import { getMarketProfile } from '../market-data/MarketProfile';

export function profitQualityText(quality: ProfitQuality) {
  const label = quality.nonOp ? '含業外／一次性收益？' : '淨利率異常偏高';
  const info = [
    quality.nonOp && `近四季業外淨收益占稅前淨利 ${quality.nonOp.percent.toFixed(1)}%，其中 ${quality.nonOp.period} 業外淨收益最高。`,
    quality.margin && `${quality.margin.period} 淨利率 ${quality.margin.percent.toFixed(1)}%，相較 ${quality.margin.baseYear} 全年 ${quality.margin.basePercent.toFixed(1)}% 達三倍以上。`,
    '尚未證明是一次性收益，本益比未調整。',
  ].filter(Boolean).join('');
  return { label, info };
}

export interface PeFigures {
  profitQuality?: ProfitQuality;
  annualFiledStatus?: boolean;
  annualEstimated?: boolean;
  annualShareReview?: boolean;
  ttmShareReview?: boolean;
  /** Price / annual EPS. */
  pe: number | null;
  /** Price / TTM EPS (Taiwan: calculated financial EPS takes priority when supplied). */
  peTtm: number | null;
  /** True when annual EPS is zero or negative (P/E not meaningful: show 「虧損」). */
  peLoss: boolean;
  /** True when TTM EPS is zero or negative. */
  peTtmLoss: boolean;
  /** Taiwan TTM EPS is unknown, or US sources disagree: do not fall back to annual EPS for screening. */
  peTtmMissing: boolean;
  /** Why a figure is missing, for the tooltip. */
  reason: string | null;
  fiscalYear: number | null;
  /** EPS used for the displayed completed-year P/E, not an annualized partial year. */
  annualEpsUsed?: number | null;
  source: string | null;
  asOf: string | null;
  /** Explanation of the build-time EPS calculation, for the help text. */
  epsNote?: string | null;
  ttmExplanation?: string;
  annualExplanation?: string;
}

export async function getPeFigures(symbol: string, price: number | null | undefined, source = getValuation,
  stock?: { priceDay: string; history: FinancialHistory | null }): Promise<PeFigures> {
  const empty = (reason: string): PeFigures => ({
    pe: null,
    peTtm: null,
    peLoss: false,
    peTtmLoss: false,
    peTtmMissing: false,
    reason,
    fiscalYear: null,
    source: null,
    asOf: null,
  });
  if (symbol.startsWith('^')) return empty('指數不適用本益比');
  // Not memoized here: the provider caches (and periodically reloads) its market files itself.
  const valuation: Valuation | null = await source(symbol).catch(() => null);
  if (!valuation) return empty('暫無 EPS 資料');
  const taiwan = getMarketProfile(symbol).market === 'TW';
  const observed = stock?.history?.symbol === symbol
    ? (await import('./stockPeEvidence')).verifiedStockPeEps(stock.history, stock.priceDay, valuation.annualPeriodEnd)
    : null;
  // A local detail-file arriving before/after the market file must not change which EPS the
  // site's other pages use. It can supply provenance for the published denominator. Old
  // snapshots may also reprice yesterday's multiple when four filed EPS match its implied EPS.
  const published = taiwan ? valuation.epsTtmCalculated : undefined;
  const corroborates = observed != null && (published !== undefined
    ? Math.abs(observed.eps - published) < .00005
    : valuation.twTtmBasis !== 'published-v1' && valuation.epsTtm != null && valuation.asOf != null &&
      stock != null && valuation.asOf < stock.priceDay &&
      Math.sign(observed.eps) === Math.sign(valuation.epsTtm) && Math.abs(observed.eps - valuation.epsTtm) <= .005);
  const evidence = !taiwan || corroborates ? observed : null;
  const assessment = !taiwan ? valuation.annualAssessment : undefined;
  const annualEvidence = assessment ? null : evidence;
  const annualPeriodEnd = annualEvidence?.annualPeriodEnd ?? valuation.annualPeriodEnd;
  const annualEps = annualEvidence?.annualEps ?? (taiwan ? valuation.epsAnnualRestated ?? valuation.epsAnnual : valuation.epsAnnual);
  const describe = taiwan ? describePe : describeUsPe;
  const annual = taiwan ? describe(price, annualEps) : describeUsPe(price, annualEps, assessment);
  const annualReview = annual.reason === 'share-basis';
  const exchangeTtm =
    taiwan && typeof valuation.exchangePeTtm === 'number' && valuation.exchangePeTtm > 0
      ? valuation.exchangePeTtm
      : null;
  const calculated = published ?? evidence?.eps;
  const reconciled = reconciledUsTtm(valuation, price);
  const ttm = reconciled ?? (calculated !== undefined ? describe(price, calculated)
    : exchangeTtm !== null ? { pe: exchangeTtm, negativeEarnings: false } : describe(price, valuation.epsTtm));
  const ttmConflict = reconciled?.reason === 'missing-eps';
  const ttmReview = ttm.reason === 'share-basis';
  const ttmMissing = ttmConflict || ttmReview || (taiwan && calculated === undefined && exchangeTtm === null && valuation.epsTtm == null);
  const reasonOf = (result: { pe: number | null; negativeEarnings: boolean; reason?: string }) =>
    result.pe !== null ? null : result.negativeEarnings ? '虧損，本益比不適用' : result.reason === 'missing-price' ? '暫無股價' : '暫無 EPS 資料';
  return {
    pe: annual.pe,
    ...(assessment ? { annualFiledStatus: true } : {}),
    ...(assessment?.status === 'estimated' ? { annualEstimated: true } : {}),
    ...(annualReview ? { annualShareReview: true } : {}),
    ...(ttmReview ? { ttmShareReview: true } : {}),
    peTtm: ttm.pe,
    ...(ttm.pe !== null && valuation.profitQuality ? { profitQuality: valuation.profitQuality } : {}),
    peLoss: annual.negativeEarnings,
    peTtmLoss: ttm.negativeEarnings,
    peTtmMissing: ttmMissing,
    reason: ttmConflict ? TTM_SIGN_CONFLICT : annualReview || ttmReview ? '股數待核對' : ttmMissing ? '近四季 EPS 資料不足' : annual.negativeEarnings || ttm.negativeEarnings ? '虧損，本益比不適用' : reasonOf(annual) ?? reasonOf(ttm),
    ...(taiwan && valuation.epsNote ? { epsNote: valuation.epsNote } : {}),
    ...(annualReview ? { annualExplanation: assessment?.reason === 'share-basis'
      ? '股數待核對：申報與報價的每股盈餘無法核對到同一股數口徑。'
      : '股數待核對：本益比低於 0.5 倍，或每股盈餘絕對值超過股價 100 倍。' }
      : assessment?.status === 'loss' ? { annualExplanation: '最新完整年報為淨損，未推算每股盈餘。' }
      : assessment?.status === 'missing' ? { annualExplanation: '最新完整年報缺少可核對的稀釋每股盈餘或加權股數，不沿用舊年度。' }
      : assessment?.status === 'estimated' ? { annualExplanation: `EPS ${annualEps?.toFixed(2)} · 依淨利和股數推算（同年度加權平均稀釋股數），非公司披露的 EPS。` }
      : stock && annualEps != null ? { annualExplanation: `EPS ${annualEps.toFixed(2)} · ${annualEvidence?.annualEps != null ? 'SEC 年報' : valuation.annualSource ?? valuation.source}${annualPeriodEnd ? ` · 年度期末 ${annualPeriodEnd}` : ''} · 股價資料日 ${stock.priceDay}${evidence?.annualNote ? ` · ${evidence.annualNote}` : ''}` } : {}),
    ...(ttmReview ? { ttmExplanation: '股數待核對：近四季本益比低於 0.5 倍或每股盈餘絕對值超過股價 100 倍。' } : stock ? { ttmExplanation: ttmConflict ? TTM_SIGN_CONFLICT
      : reconciled && valuation.ttmSign
      ? `${valuation.epsTtm == null ? '財報近四季皆未獲利，未換算幣別或股數' : `EPS ${valuation.epsTtm.toFixed(2)} · 財報近四季稀釋 EPS`} · 期末 ${valuation.ttmSign.periodEnd} · 股價資料日 ${stock.priceDay}`
      : evidence
      ? `EPS ${evidence.eps.toFixed(2)} · ${evidence.basis} · ${evidence.range} · 股價資料日 ${stock.priceDay}`
      : calculated !== undefined ? `EPS ${calculated.toFixed(2)} · 股價資料日 ${stock.priceDay} · 財報區間未提供`
      : exchangeTtm !== null ? `沿用 ${valuation.source} ${valuation.asOf ?? '資料日不明'} 公布的比值，未用當日股價重算（無可核對的四季 EPS）。`
      : valuation.epsTtm != null ? `EPS ${valuation.epsTtm.toFixed(2)} · ${valuation.source} · 股價資料日 ${stock.priceDay} · 來源未證明四季期間或 EPS 口徑與年度相同。`
      : undefined } : {}),
    fiscalYear: valuation.fiscalYear,
    annualEpsUsed: annualEps,
    source: valuation.source,
    asOf: valuation.asOf,
  };
}

/** Stock header can use per-symbol evidence where the shared US snapshot has no sign decision. */
export async function getStockPeFigures(symbol: string, price: number | null, priceDay: string | null): Promise<PeFigures> {
  if (!priceDay || price === null || symbol.startsWith('^')) return getPeFigures(symbol, price);
  const valuation = await getValuation(symbol).catch(() => null);
  if (!valuation) return getPeFigures(symbol, price, async () => null);
  // The producer retained the exchange multiple (or no P/E); loading a newer quarterly
  // file cannot overrule that choice and would add a needless request.
  if (valuation.market === 'TW' && valuation.twTtmBasis === 'published-v1' && valuation.epsTtmCalculated === undefined)
    return getPeFigures(symbol, price, async () => valuation, { priceDay, history: null });
  const history = await import('./FinancialHistory').then(module => module.loadFinancials(symbol)).catch(() => null);
  const matched = history?.status === 'ok' || history?.status === 'stale' ? history.data : null;
  return getPeFigures(symbol, price, async () => valuation, { priceDay, history: matched });
}

export type ScreenerPeFigures = Readonly<Record<string, PeFigures>>;

/** Same TTM-first, annual-fallback figure shown in the screener; losses never pass a numeric range. */
export function screenerPeValue(figures: PeFigures | undefined): number | null {
  if (!figures || figures.peTtmLoss || figures.peTtmMissing) return null;
  const value = figures.peTtm ?? figures.pe;
  return value !== null && Number.isFinite(value) && value > 0 ? value : null;
}

/** One cached market file, evaluated for every source row (including rows outside the viewport). */
export async function getScreenerPeFigures(
  items: readonly { symbol: string; close: number | null }[],
  market: 'TW' | 'US',
  provider: ValuationProvider = valuationProvider(),
  retryFailed = false,
): Promise<ScreenerPeFigures | null> {
  if (!await provider.loadFile(market, retryFailed)) return null;
  const source = provider.getValuation.bind(provider);
  return Object.fromEntries(await Promise.all(items.map(async item => [item.symbol, await getPeFigures(item.symbol, item.close, source)])));
}
