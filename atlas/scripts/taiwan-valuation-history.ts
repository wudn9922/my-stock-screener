/** Build-time Taiwan EPS enrichment. Financial history is optional, never a market-wide dependency. */
import { readFile } from 'node:fs/promises';
import { publishVerifiedTtm, type MopsQuarters } from './valuation-tw-verified-ttm';
import { join } from 'node:path';
import { parseFinancials, RAW_FIELDS, type FinancialHistory, type FinancialSeries } from '../src/fundamentals/FinancialHistory';
import { latestDueQuarter, reportedTtmEps, restatedAnnualEps, restatedTtmEps, type RestatedEpsFigure } from '../src/fundamentals/restatedPe';
import { restatedEpsLabel } from '../src/fundamentals/epsBasis';
import { FINMIND_ANNUAL_SUM, round, type TaiwanAnnualSource, type ValuationRecord } from './valuation';

export function taipeiBuildDate(ms: number): string {
  return new Date(ms + 8 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

/** Ignore future periods, known future filing dates, and not-yet-due periods without filing evidence. */
function availableSeries(series: FinancialSeries, today: string): FinancialSeries {
  const due = latestDueQuarter(today);
  const indices = series.end.flatMap((end, i) => {
    const quality = series.epsQuality?.[i];
    const dates = [quality?.epsBasicFiled, quality?.epsDilutedFiled].filter((date): date is string => !!date);
    return end <= today && dates.every(date => date <= today) && (end <= due || dates.length > 0) ? [i] : [];
  });
  const select = <T>(values: T[]): T[] => indices.map(i => values[i]!);
  return {
    end: select(series.end), fy: select(series.fy), fq: select(series.fq), src: select(series.src),
    values: Object.fromEntries(RAW_FIELDS.map(field => [field, select(series.values[field])])) as FinancialSeries['values'],
    ...(series.secEnd ? { secEnd: select(series.secEnd) } : {}),
    ...(series.fieldSrc ? { fieldSrc: select(series.fieldSrc) } : {}),
    ...(series.epsQuality ? { epsQuality: select(series.epsQuality) } : {}),
    ...(series.yearBasis ? { yearBasis: select(series.yearBasis) } : {}),
  };
}

function availableHistory(history: FinancialHistory, today: string): FinancialHistory {
  return {
    ...history,
    annual: availableSeries(history.annual, today),
    quarterly: availableSeries(history.quarterly, today),
    stockDividends: history.stockDividends?.filter(event => event.exDate <= today) ?? null,
    capitalReductions: history.capitalReductions?.filter(event => event.date <= today) ?? null,
    twSplits: history.twSplits?.filter(event => event.date <= today) ?? null,
    split: { ...history.split, events: history.split.events.filter(event => event.date <= today) },
  };
}

type MopsAnnualEps = ReadonlyMap<string, ReadonlyMap<number, number>>;

/** The site's existing MOPS store contains year-to-date EPS: only the Q4 column proves a full year. */
export function parseMopsAnnualEps(raw: unknown): MopsAnnualEps {
  const result = new Map<string, Map<number, number>>();
  if (!raw || typeof raw !== 'object') return result;
  const { version, fields, seasons, data } = raw as Record<string, unknown>;
  if (version !== 1 || !Array.isArray(fields) || fields[1] !== 'eps' || !Array.isArray(seasons) ||
      !data || typeof data !== 'object' || Array.isArray(data)) return result;
  const annualColumns = seasons.flatMap((season: unknown, i) =>
    typeof season === 'string' && /^\d{4}Q4$/.test(season) ? [{ year: Number(season.slice(0, 4)), i }] : []);
  for (const [code, rows] of Object.entries(data)) {
    if (!/^\d{4}$/.test(code) || !Array.isArray(rows)) continue;
    const years = new Map<number, number>();
    for (const { year, i } of annualColumns) {
      const row: unknown = rows[i];
      if (Array.isArray(row) && (row.length === 3 || row.length === 4) && typeof row[1] === 'number' && Number.isFinite(row[1])) years.set(year, row[1]);
    }
    if (years.size) result.set(code, years);
  }
  return result;
}

const QUARTER_ENDS = ['03-31', '06-30', '09-30', '12-31'] as const;
const financialSource = (series: FinancialSeries, index: number, field: 'epsBasic' | 'epsDiluted') =>
  series.fieldSrc?.[index]?.[field] ?? series.src[index];

function quarterRows(series: FinancialSeries, year: number): number[] {
  return QUARTER_ENDS.map((end, q) => series.end.findIndex((date, i) =>
    date === `${year}-${end}` && (series.fy[i] ?? year) === year && (series.fq[i] ?? q + 1) === q + 1));
}

function stableFinMindShares(series: FinancialSeries, indices: number[]): boolean {
  // Same FinMind rule as stable_share_count: Q1–Q3 implied shares agree within 2%,
  // and a cent-rounded |EPS| < 0.10 is too small to be share-basis evidence.
  const shares = indices.slice(0, 3).map(i => {
    const eps = series.values.epsBasic[i], ni = series.values.netIncome[i];
    return eps != null && Math.abs(eps) >= 0.1 && ni != null && ni * eps > 0 ? ni / eps : NaN;
  });
  return shares.every(Number.isFinite) && Math.max(...shares) / Math.min(...shares) - 1 < 0.02;
}

function latestFinancialAnnual(history: FinancialHistory, afterYear: number, mops?: ReadonlyMap<number, number>):
  { eps: number; fiscalYear: number; annualSource: TaiwanAnnualSource } | undefined {
  if (history.market !== 'TW' || history.currency !== 'TWD') return undefined;
  const { annual, quarterly } = history;
  for (let i = annual.end.length - 1; i >= 0; i--) {
    const end = annual.end[i]!;
    const year = Number(end.slice(0, 4));
    if (year <= afterYear) break;
    if (end.slice(5) !== '12-31' || (annual.fy[i] ?? year) !== year) continue;
    // MOPS publishes basic EPS. Compare to the same basis when independently verified;
    // otherwise keep the financial report's existing diluted-first convention.
    const officialBasic = mops?.get(year);
    const field = annual.values.epsDiluted[i] == null || (officialBasic !== undefined && annual.values.epsBasic[i] != null)
      ? 'epsBasic' : 'epsDiluted';
    const eps = annual.values[field][i];
    if (eps == null) continue;
    const source = financialSource(annual, i, field);
    const annualSource: TaiwanAnnualSource | null = source === 'mops' ? '公開資訊觀測站（財報）' : source === 'finmind' ? 'FinMind（財報）' :
      source === 'issuer' ? '公司年報（財報）' : source === 'yahoo' ? 'Yahoo Finance（財報）' : null;
    if (!annualSource) continue;
    const fullYear = { eps, fiscalYear: year, annualSource };
    const official = field === 'epsBasic' ? officialBasic : undefined;
    if (official !== undefined && round(official) === round(eps)) return fullYear;
    if (official !== undefined && Math.abs(official - eps) > 0.01 + 1e-9) continue;
    const indices = quarterRows(quarterly, year);
    const q4 = indices[3]!;
    // The flag is for the whole file. Confirm the four actual quarterly values and
    // the original share-basis gate for this year, not just the presence of the flag.
    if (source === 'finmind' && field === 'epsBasic' && history.quality.issues.includes('eps-annual-summed')) {
      const epsQ = indices.map(j => financialSource(quarterly, j, 'epsBasic') === 'finmind' ? quarterly.values.epsBasic[j] : null);
      if (epsQ.every((value): value is number => value != null) && round(epsQ.reduce((sum, value) => sum + value, 0)) === round(eps)) {
        if (stableFinMindShares(quarterly, indices)) return { ...fullYear, annualSource: FINMIND_ANNUAL_SUM };
        continue;
      }
    }
    // A year-end label or a balance-sheet-only Q4 row is not a full-year income statement.
    // If the official EPS disagrees and the sum rule did not prove the value, keep the existing EPS.
    if (official !== undefined) continue;
    const filed = field === 'epsBasic' ? annual.epsQuality?.[i]?.epsBasicFiled : annual.epsQuality?.[i]?.epsDilutedFiled;
    const hasQ4Income = q4 >= 0 && (quarterly.values.epsBasic[q4] != null ||
      quarterly.values.epsDiluted[q4] != null || quarterly.values.netIncome[q4] != null);
    if (source === 'mops' || (filed && filed >= end) || hasQ4Income) return fullYear;
  }
}

function annualShareBasis(history: FinancialHistory, record: ValuationRecord): FinancialHistory {
  if (record.fiscalYear === null || record.epsAnnual === null || !record.annualSource || record.annualSource === 'Yahoo Finance')
    return history;
  const { annual } = history;
  const index = annual.end.indexOf(`${record.fiscalYear}-12-31`);
  const basic = annual.values.epsBasic[index], diluted = annual.values.epsDiluted[index];
  if (basic == null || diluted == null || round(record.epsAnnual) !== round(basic) || round(basic) === round(diluted)) return history;
  // Use basic EPS throughout the annual comparison when that's the selected figure.
  // The TTM calculation and the financial report itself keep their own EPS convention.
  return {
    ...history, annual: { ...annual, values: { ...annual.values,
      epsDiluted: annual.values.epsDiluted.map((value, i) => annual.values.epsBasic[i] == null ? value : null) } },
  };
}

function summedAnnualNote(record: ValuationRecord): string | null {
  return record.annualSource === FINMIND_ANNUAL_SUM && record.fiscalYear !== null
    ? `${record.fiscalYear} 年度 EPS 由四季 EPS 加總，可能與公司年報略有差異` : null;
}

export interface TaiwanEpsMismatch {
  symbol: string;
  period: 'ttm' | 'annual';
  market: number;
  reported: number;
  restated: number;
}

type MismatchReporter = (mismatch: TaiwanEpsMismatch) => void;

/** Market EPS can already be on the current share basis (especially Yahoo annual EPS).
 * Allow max(NT$0.05, 3% of |market EPS|) for exchange P/E rounding and its implied EPS.
 * Prefer the reported match, then the restated match; never override an unexplained discrepancy.
 */
function marketBasis(market: number | null, figure: RestatedEpsFigure, symbol: string,
  period: TaiwanEpsMismatch['period'], onMismatch?: MismatchReporter): 'reported' | 'restated' | 'unknown' {
  if (market === null || !Number.isFinite(market)) return 'unknown';
  const tolerance = Math.max(0.05, 0.03 * Math.abs(market));
  if (Math.abs(figure.reported - market) <= tolerance) return 'reported';
  if (Math.abs(figure.restated - market) <= tolerance) return 'restated';
  onMismatch?.({ symbol, period, market, reported: figure.reported, restated: figure.restated });
  return 'unknown';
}

/** A Q4 EPS in the existing MOPS store is independent year-to-date evidence, even
 * without a per-symbol file. Don't use an archive-only fallback to hide conflicting
 * per-symbol EPS (the verification rules above still decide those years). */
function newerArchivedAnnual(afterYear: number, today: string, mops?: ReadonlyMap<number, number>,
  available?: FinancialHistory | null) {
  if (!mops?.size) return;
  const due = latestDueQuarter(today);
  for (const [year, eps] of [...mops].sort(([a], [b]) => b - a)) {
    if (year <= afterYear) break;
    const end = `${year}-12-31`;
    if (end > due) continue; // This store has no filing timestamp.
    const a = available?.annual, i = a?.end.indexOf(end) ?? -1;
    if (a && i >= 0 && (a.values.epsBasic[i] != null || a.values.epsDiluted[i] != null)) continue;
    return { eps, fiscalYear: year, annualSource: '公開資訊觀測站（財報）' as const };
  }
}

/** Older published rows store both TTM and annual explanations in a single string.
 * Preserve the TTM clauses verbatim when replacing the previous year's disclosures. */
function retainedNotes(record: ValuationRecord): string[] {
  return (record.epsNote ?? '').split('；').filter(note => note &&
    !note.includes(`${record.fiscalYear} 年 EPS 公告 `) && !note.includes(`${record.fiscalYear} 年度 EPS 由四季 EPS 加總`));
}

export function applyTaiwanFinancials(record: ValuationRecord, history: FinancialHistory | null, today: string,
  onMismatch?: MismatchReporter, mops?: ReadonlyMap<number, number>, mode: 'fresh' | 'retained' = 'fresh'): ValuationRecord {
  const available = history && history.market === 'TW' && history.currency === 'TWD' ? availableHistory(history, today) : null;
  const afterYear = record.fiscalYear ?? 0;
  const financialAnnual = available ? latestFinancialAnnual(available, afterYear, mops) : undefined;
  const upgrade = newerArchivedAnnual(financialAnnual?.fiscalYear ?? afterYear, today, mops, available) ?? financialAnnual;
  const annualOnly = mode === 'retained' || !available;
  if (annualOnly && !upgrade) {
    const note = summedAnnualNote(record);
    return mode === 'fresh' && note && !record.epsNote ? { ...record, epsNote: note } : record;
  }
  const next = { ...record };
  if (upgrade) {
    Object.assign(next, { epsAnnual: upgrade.eps, fiscalYear: upgrade.fiscalYear, annualSource: upgrade.annualSource });
    delete next.epsAnnualRestated;
    delete next.epsNote;
  }
  const annual = !available || next.fiscalYear === null ? null : restatedAnnualEps(annualShareBasis(available, next), next.fiscalYear);
  const annualBasis = annual && available ? marketBasis(next.epsAnnual, annual, available.symbol, 'annual', onMismatch) : null;
  let annualAdjustment: string | undefined;
  if (annual && annualBasis === 'reported' && Math.abs(annual.restated - annual.reported) >= 0.005) {
    next.epsAnnualRestated = annual.restated;
    annualAdjustment = `${next.fiscalYear} 年 EPS 公告 ${annual.reported.toFixed(2)} → 還原 ${annual.restated.toFixed(2)}`;
  }
  const notes = annualOnly ? retainedNotes(record) : [];
  const note = summedAnnualNote(next);
  if (note) notes.push(note);
  if (annualOnly || !available) {
    if (annualAdjustment && available) notes.push(`本益比以目前股數的${restatedEpsLabel(available)}計算：${annualAdjustment}`);
    if (notes.length) next.epsNote = notes.join('；');
    return next;
  }
  const ttm = restatedTtmEps(available, today);
  const adjustedNotes: string[] = [];
  const exchangeMissing = record.exchangePeTtm == null || record.exchangePeTtm <= 0;
  const ttmBasis = ttm && !exchangeMissing ? marketBasis(record.epsTtm, ttm, available.symbol, 'ttm', onMismatch) : null;
  if (ttm && (exchangeMissing || (ttmBasis === 'reported' && Math.abs(ttm.restated - ttm.reported) >= 0.005))) {
    next.epsTtmCalculated = ttm.restated;
    next.epsTtmCalculation = 'restated';
    if (exchangeMissing) notes.push('近四季 EPS 由財報計算');
    if (Math.abs(ttm.restated - ttm.reported) >= 0.005) adjustedNotes.push(`近四季 EPS 公告 ${ttm.reported.toFixed(2)} → 還原 ${ttm.restated.toFixed(2)}`);
  } else if (!ttm && exchangeMissing && available.stockDividends === null
      && !available.split.events.length && !available.twSplits?.length && !available.capitalReductions?.length) {
    // Four reported quarters still provide evidence of earnings; explicitly disclose that share-basis coverage is unavailable.
    const reported = reportedTtmEps(available, today);
    if (reported !== null) {
      next.epsTtmCalculated = reported;
      next.epsTtmCalculation = 'reported';
      notes.push('近四季 EPS 由財報公告值計算（配股資料不足，未還原）');
    }
  }
  if (annualAdjustment) adjustedNotes.push(annualAdjustment);
  if (adjustedNotes.length) notes.push(`本益比以目前股數的${restatedEpsLabel(available)}計算：${adjustedNotes.join('；')}`);
  if (notes.length) next.epsNote = notes.join('；');
  return next;
}

export async function enrichTaiwanValuation(items: Record<string, ValuationRecord>, directory: string, today: string,
  onMismatch?: MismatchReporter, mops?: MopsAnnualEps, mode: 'fresh' | 'retained' = 'fresh',
  statements?: MopsQuarters): Promise<Record<string, ValuationRecord>> {
  const output: Record<string, ValuationRecord> = {};
  for (const [symbol, record] of Object.entries(items)) {
    const archived = mops?.get(symbol.split('.')[0]!);
    try {
      const raw: unknown = JSON.parse(await readFile(join(directory, `${symbol}.json`), 'utf8'));
      const parsed = parseFinancials(raw);
      if (parsed.status === 'ok' && parsed.data.market === 'TW' && parsed.data.symbol === symbol) {
        const next = applyTaiwanFinancials(record, parsed.data, today, onMismatch, archived, mode);
        // A retained market date cannot borrow a newer quarter or a later corporate action.
        const day = record.asOf && record.asOf < today ? record.asOf : today;
        output[symbol] = publishVerifiedTtm(next, availableHistory(parsed.data, day), day, statements?.get(symbol.split('.')[0]!));
        continue;
      }
    } catch {
      // A missing or malformed per-symbol file cannot invalidate independent MOPS Q4 evidence.
    }
    output[symbol] = applyTaiwanFinancials(record, null, today, onMismatch, archived, mode);
  }
  return output;
}
