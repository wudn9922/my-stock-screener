import { z } from 'zod';
import { forgetOptionalArtifactMissing, recordOptionalArtifactError, recordOptionalArtifactSuccess, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from './optionalArtifact';
import { reportUrl } from './loadReport';

const date = z.iso.date();
const symbol = z.string().regex(/^[A-Z][A-Z0-9.-]{0,14}$/)
  .refine(value => !/\.(TW|TWO)$/.test(value));
const person = z.object({ name: z.string().min(1), title: z.string().min(1), amount: z.number().nonnegative(), lastDate: date });
const purchases = z.object({
  insiderCount: z.number().int().positive(), totalAmount: z.number().nonnegative(),
  lastDate: date, clusterBuy: z.boolean(), insiders: z.array(person).min(1),
}).refine(row => row.insiderCount === row.insiders.length &&
  row.lastDate === row.insiders.reduce((latest, owner) => owner.lastDate > latest ? owner.lastDate : latest, '') &&
  (!row.clusterBuy || row.insiderCount >= 3));
const count = z.number().int().nonnegative();
const filterCoverage = z.object({
  status: z.enum(['complete', 'limited', 'blocked']),
  reason: z.enum(['index-gap', 'filing-limit', 'pending-verification']).nullable(),
  expectedIndexDays: count.max(188), readIndexDays: count.max(188),
  missingIndexDates: z.array(date).max(188),
  indexedFilings: count, unavailableFilings: count, unattributedFilings: count,
  unconfirmedSymbols: z.array(symbol),
}).refine(coverage => {
  const { status, reason, expectedIndexDays, readIndexDays, missingIndexDates, indexedFilings,
    unavailableFilings, unattributedFilings, unconfirmedSymbols } = coverage;
  if (readIndexDays + missingIndexDates.length !== expectedIndexDays ||
      new Set(missingIndexDates).size !== missingIndexDates.length ||
      unattributedFilings > unavailableFilings || unavailableFilings > indexedFilings ||
      new Set(unconfirmedSymbols).size !== unconfirmedSymbols.length) return false;
  if (!expectedIndexDays || missingIndexDates.length)
    return status === 'blocked' && reason === 'index-gap';
  // Mirrors the producer's conservative limit, independent of ingestion policy.
  if (unattributedFilings > Math.min(5, Math.floor(0.01 * indexedFilings)))
    return status === 'blocked' && reason === 'filing-limit';
  if (status === 'blocked') return reason === 'pending-verification';
  const anyDefect = unavailableFilings > 0 || unconfirmedSymbols.length > 0;
  return reason === null && indexedFilings > 0 && status === (anyDefect ? 'limited' : 'complete');
});
const report = z.object({
  filterCoverage: filterCoverage.optional(),
  coverage: z.object({
    partialWindow: z.literal(true), from: date, through: date, targetDate: date,
    coveredTradingDays: z.number().int().positive(), expectedTradingDays: z.number().int().positive().max(30),
    coverageRatio: z.number().min(0).max(1),
  }).optional(),
  version: z.literal(1), source: z.literal('SEC Form 4'), asOf: date, incomplete: z.literal(true).optional(), stocks: z.record(symbol, purchases),
}).refine(file => Object.values(file.stocks).every(row => row.lastDate <= file.asOf) &&
  (!file.coverage || (file.incomplete && file.coverage.through === file.asOf &&
    file.coverage.from <= file.asOf && file.asOf <= file.coverage.targetDate &&
    file.coverage.coveredTradingDays <= file.coverage.expectedTradingDays)) &&
  !(file.filterCoverage && ((file.coverage && file.filterCoverage.status !== 'blocked') ||
    (file.incomplete && file.filterCoverage.status === 'complete'))));

export type InsiderBuys = z.infer<typeof report>;
export const INSIDER_CLUSTER_LABEL = '近 30 天內部人集體買進';

export function parseInsiderBuys(raw: unknown): InsiderBuys | null {
  const result = report.safeParse(raw);
  return result.success ? result.data : null;
}

export function insiderBuysFor(file: InsiderBuys | null | undefined, symbol: string) {
  const key = symbol.toUpperCase();
  const alternate = key.includes('.') ? key.replace('.', '-') : key.replace('-', '.');
  if (!file) return null;
  if (Object.hasOwn(file.stocks, key)) return file.stocks[key] ?? null;
  return Object.hasOwn(file.stocks, alternate) ? file.stocks[alternate] ?? null : null;
}

export function canFilterInsiderBuys(file: InsiderBuys | null | undefined): boolean {
  if (!file) return false;
  // v1 legacy snapshots carry no proof of complete index days. An old
  // incomplete report is still readable, but remains unavailable for filtering.
  return file.filterCoverage ? file.filterCoverage.status !== 'blocked' : !file.incomplete;
}

export function insiderBuysUnconfirmed(file: InsiderBuys, ticker: string): boolean {
  const key = ticker.toUpperCase().replaceAll('-', '.');
  return file.filterCoverage?.unconfirmedSymbols.some(symbol => symbol.replaceAll('-', '.') === key) ?? false;
}

/** null: this company's own filings are in doubt. A handful of filings that name no known company
 *  put no single stock in doubt, so they never turn every other answer into "unknown". */
export function insiderClusterStatus(file: InsiderBuys | null | undefined, ticker: string): boolean | null {
  if (!file || !canFilterInsiderBuys(file) || insiderBuysUnconfirmed(file, ticker)) return null;
  return insiderBuysFor(file, ticker)?.clusterBuy === true;
}

export function insiderCoverageNotice(file: InsiderBuys | null | undefined): string | null {
  if (!file) return null;
  const label = `SEC 資料截至 ${file.asOf}`;
  return file.filterCoverage?.status === 'limited'
    ? `${label}；少數申報未確認，僅列已確認達標股票。`
    : label;
}

let pending: Promise<InsiderBuys | null> | null = null;
export function loadInsiderBuys(refresh = false): Promise<InsiderBuys | null> {
  const url = new URL('insider-buys-us.json', reportUrl()).href;
  if (!refresh && wasOptionalArtifactMissing(url)) return Promise.resolve(null);
  const label = '美股內部人買進';
  return pending ??= fetch(url, { cache: 'no-cache' }).then(async response => {
    if (response.status === 404) { rememberOptionalArtifactMissing(url); return null; }
    if (!response.ok) { recordOptionalArtifactError(label, response.status); return null; }
    const file = parseInsiderBuys(await response.json().catch(() => null));
    if (file) { forgetOptionalArtifactMissing(url); recordOptionalArtifactSuccess(label, file.asOf); }
    else recordOptionalArtifactError(label, 'invalid');
    return file;
  }).catch(() => { recordOptionalArtifactError(label, 'network'); return null; })
    .finally(() => { pending = null; });
}
