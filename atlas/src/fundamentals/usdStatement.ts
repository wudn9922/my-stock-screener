import { z } from 'zod';
import { reportUrl } from '../report/loadReport';
import { forgetOptionalArtifactMissing, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from '../report/optionalArtifact';
import type { FinancialHistory, FinancialSeries, PeriodKind, RawField } from './FinancialHistory';
import { yoy } from './financialMetrics';
import type { HalfReport, HalfRow } from './halfYears';

/**
 * Statements of a foreign issuer in US dollars, as brokers show them: amounts of a period (income, cash flow, EPS) at the
 * period's average rate, balance sheet amounts at the rate of its last day. Official monthly rates only
 * (`report/fx/usd-monthly.json`); a period without one stays blank. The file's own currency remains the filed figure.
 */
const byMonth = z.record(z.string().regex(/^\d{4}-\d{2}$/), z.number().positive());
const ratesSchema = z.object({
  version: z.literal(1),
  currencies: z.record(z.string().regex(/^[A-Z]{3}$/), z.object({
    source: z.string().min(1).max(200),
    /** quarterly: the source publishes quarter-end rates only, so there is no monthly average. */
    method: z.enum(['monthly', 'quarterly']),
    average: byMonth,
    end: byMonth,
  })),
});
export type UsdRates = z.infer<typeof ratesSchema>;
export const parseUsdRates = (raw: unknown): UsdRates | null => ratesSchema.safeParse(raw).data ?? null;

/** Economies under hyperinflation accounting (IAS 29) from this month on: every amount is translated at the closing rate (IAS 21.42). */
const HYPERINFLATION: Readonly<Record<string, string>> = { ARS: '2018-07', TRY: '2022-04' };
const MONTHS: Record<PeriodKind, number> = { annual: 12, quarterly: 3 };

/** The month a period ends in; a 52/53-week period that runs a few days over belongs to the month before. */
function endMonth(end: string): number {
  const month = Number(end.slice(0, 4)) * 12 + Number(end.slice(5, 7)) - 1;
  return Number(end.slice(8, 10)) <= 7 ? month - 1 : month;
}
const monthKey = (month: number) => `${Math.floor(month / 12)}-${String((month % 12) + 1).padStart(2, '0')}`;

interface Rate { closing: number | null; average: number | null }
type RateOf = (end: string, months: number) => Rate;

function rateOf(rates: UsdRates, currency: string): RateOf | null {
  const table = Object.hasOwn(rates.currencies, currency) ? rates.currencies[currency]! : null;
  if (!table) return null;
  const mean = (values: (number | undefined)[]) =>
    values.length && values.every((value) => value !== undefined) ? (values as number[]).reduce((a, b) => a + b, 0) / values.length : null;
  return (end, months) => {
    const last = endMonth(end), closing = table.end[monthKey(last)] ?? null;
    const from = HYPERINFLATION[currency];
    if (from && monthKey(last) >= from) return { closing, average: closing };
    return {
      closing,
      average: table.method === 'monthly'
        ? mean(Array.from({ length: months }, (_, i) => table.average[monthKey(last - i)]))
        : mean(Array.from({ length: months / 3 + 1 }, (_, i) => table.end[monthKey(last - i * 3)])),
    };
  };
}

const AT_CLOSING: ReadonlySet<RawField> = new Set(['equity', 'totalDebt', 'cash', 'totalAssets']);
const times = (value: number | null, rate: number | null) => (value === null || rate === null ? null : value * rate);

function seriesInUsd(series: FinancialSeries, kind: PeriodKind, rate: RateOf): FinancialSeries {
  const rates = series.end.map((end) => rate(end, MONTHS[kind]));
  const average = (values: readonly (number | null)[]) => values.map((value, i) => times(value, rates[i]!.average));
  const values = Object.fromEntries(Object.entries(series.values).map(([field, column]) => [field,
    field === 'dilutedShares' ? column
      : AT_CLOSING.has(field as RawField) ? column.map((value, i) => times(value, rates[i]!.closing))
        : average(column)])) as FinancialSeries['values'];
  return {
    ...series,
    values,
    ...(series.bdcOperations ? { bdcOperations: { investmentIncome: average(series.bdcOperations.investmentIncome), operatingChange: average(series.bdcOperations.operatingChange) } } : {}),
    ...(series.revenueComparison ? { revenueComparison: series.revenueComparison.map((proof, i) => {
      // The comparison holds only for the exact stored pair, so both sides take the rates of their own rows.
      const now = rates[i]!.average, base = rates[series.end.findIndex((end, at) => (series.secEnd?.[at] ?? end) === proof?.baseEnd)]?.average;
      return proof && now !== null && base ? { ...proof, value: proof.value * now, stored: proof.stored * base, comparable: proof.comparable * base } : null;
    }) } : {}),
    ...(series.firstReported ? { firstReported: series.firstReported.map((first, i) => {
      const now = rates[i]!.average;
      return first && now !== null ? {
        ...(first.revenue === undefined ? {} : { revenue: first.revenue * now }),
        ...(first.netIncome === undefined ? {} : { netIncome: first.netIncome * now }),
      } : null;
    }) } : {}),
  };
}

/** True when the reader can be offered dollars: another currency throughout the file, with a rate for its newest year. */
export function canShowUsd(history: FinancialHistory | null, rates: UsdRates | null): boolean {
  if (!history || !rates || history.market !== 'US' || history.currency === 'USD' || history.quality.issues.includes('currency-changed')) return false;
  const rate = rateOf(rates, history.currency), end = history.annual.end.at(-1) ?? history.quarterly.end.at(-1);
  if (!rate || !end) return false;
  const newest = rate(end, 12);
  return newest.average !== null && newest.closing !== null;
}

/** The same file in US dollars. Call only when `canShowUsd`; older years in a currency without rates keep their own. */
export function historyInUsd(history: FinancialHistory, rates: UsdRates): FinancialHistory {
  const rate = rateOf(rates, history.currency);
  if (history.currency === 'USD' || !rate) return history;
  return {
    ...history,
    currency: 'USD',
    translatedFrom: history.currency,
    annual: seriesInUsd(history.annual, 'annual', rate),
    quarterly: seriesInUsd(history.quarterly, 'quarterly', rate),
    ...(history.earlier ? { earlier: history.earlier.map((years) => ({ ...years, history: historyInUsd(years.history, rates) })) } : {}),
  };
}

/** Half-years are translated after the second half was worked out, so 「全年減上半年」 stays a difference of filed amounts. */
export function halvesInUsd(report: HalfReport, currency: string, rates: UsdRates): HalfReport {
  const rate = rateOf(rates, currency);
  if (!rate) return report;
  const ends = report.periods.map(({ end }) => end), at = ends.map((end) => rate(end, 6));
  const convert = (rows: HalfRow[], closing: boolean) => rows.map((row): HalfRow => {
    const values = row.values.map((value, i) => times(value, closing ? at[i]!.closing : at[i]!.average));
    return { ...row, values, changes: values.map((_, i) => yoy(values, ends, i, row.unit, row.id)) };
  });
  return { ...report, rows: { income: convert(report.rows.income, false), balance: convert(report.rows.balance, true), cashflow: convert(report.rows.cashflow, false) } };
}

/** How the dollars came about, in one line under the switch. */
export function usdNote(history: FinancialHistory, rates: UsdRates): string {
  const { currency } = history, rate = rateOf(rates, currency), table = rates.currencies[currency];
  if (!rate || !table) return '';
  const blank = history.annual.end.filter((end) => rate(end, 12).average === null).length;
  const how = HYPERINFLATION[currency]
    ? '高通膨會計期間一律用期末匯率換算'
    : `損益與現金流用當期平均匯率${table.method === 'quarterly' ? '（各季末平均）' : ''}、資產負債用期末匯率換算`;
  return `${how}，成長率含匯率變動；匯率：${table.source}${blank ? `；有 ${blank} 年沒有官方匯率，留白` : ''}`;
}

let loaded: Promise<UsdRates | null> | null = null;
/** Null whenever the file is absent, unreadable or unreachable: the page then offers the filed currency only. */
export function loadUsdRates(): Promise<UsdRates | null> {
  const url = new URL('fx/usd-monthly.json', reportUrl()).href;
  if (!loaded && wasOptionalArtifactMissing(url)) return Promise.resolve(null);
  return loaded ??= fetch(url, { cache: 'no-cache' }).then(async (response) => {
    if (response.status === 404) rememberOptionalArtifactMissing(url);
    const file = response.ok ? parseUsdRates(await response.json()) : null;
    if (file) forgetOptionalArtifactMissing(url);
    else loaded = null;
    return file;
  }).catch(() => { loaded = null; return null; });
}
