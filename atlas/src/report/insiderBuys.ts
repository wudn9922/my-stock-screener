import { z } from 'zod';
import { forgetOptionalArtifactMissing, recordOptionalArtifactError, recordOptionalArtifactSuccess, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from './optionalArtifact';
import { reportUrl } from './loadReport';
import type { GroupItem } from './schema';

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
export type InsiderPurchases = InsiderBuys['stocks'][string];
export const INSIDER_CLUSTER_LABEL = '近 30 天內部人集體買進';
export const INSIDER_BUY_LABEL = '近 90 天董事或主管買進';
/** Smaller purchases are mostly staff share plans, not a decision worth following. */
export const INSIDER_MIN_AMOUNT = 25_000;
/** US$2 billion: from 2011 to 2026 only smaller companies went on to beat similar stocks after their insiders bought. */
export const INSIDER_SMALL_CAP = 2_000_000_000;
/** Percent over 126 sessions: buying into a rising price was the use that held up both before and after 2019. */
export const INSIDER_RISING = 10;
/** `cluster`: the producer's three independent groups in 30 days; `buy`: one director or officer in the 90-day file;
 *  `small`: `buy` at a company worth at most INSIDER_SMALL_CAP whose stock rose at least INSIDER_RISING. */
export type InsiderCondition = 'cluster' | 'buy' | 'small';
export const INSIDER_CONDITION_LABELS: Record<InsiderCondition, string> = {
  buy: INSIDER_BUY_LABEL, small: '上漲中的小公司，董事或主管買進', cluster: INSIDER_CLUSTER_LABEL };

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

const HOLDER_TITLES = ['持股逾一成股東', '其他內部人'];
const FIRM = /\b(INC|CORP|LLC|L\.L\.C|LP|L\.P|LTD|FUND|CAPITAL|ADVISORS|MANAGEMENT|PARTNERS|HOLDINGS|A\/S|S\.A)\b/i;
/** A joint filing lists every related person and firm. */
export const insiderFirm = (names: string): string | undefined => names.split(' / ').find(part => FIRM.test(part));

/** Directors and officers buying for themselves. One who is at most a director but owns more than 10%, or files
 *  together with a firm, is a fund investing its clients' money. */
export function isInsiderManager({ name, title }: Pick<InsiderPurchases['insiders'][number], 'name' | 'title'>): boolean {
  const titles = title.split(' / ');
  const holder = titles.includes('持股逾一成股東') || insiderFirm(name) !== undefined;
  return titles.some(part => part === '董事' ? !holder : !HOLDER_TITLES.includes(part) && !(holder && /^see remarks/i.test(part)));
}

export const managerPurchases = (stock: InsiderPurchases) =>
  stock.insiders.filter(person => person.amount >= INSIDER_MIN_AMOUNT && isInsiderManager(person));

/** null: the filings are in doubt, or `small` meets a purchase at a company whose market value or half-year return is unknown. */
export function insiderConditionStatus(file: InsiderBuys | null | undefined, { symbol: ticker, profile, metrics }: Pick<GroupItem, 'symbol' | 'profile' | 'metrics'>, condition: InsiderCondition): boolean | null {
  const cluster = insiderClusterStatus(file, ticker);
  if (cluster === null || condition === 'cluster') return cluster;
  const stock = insiderBuysFor(file, ticker);
  const bought = !!stock && managerPurchases(stock).length > 0;
  if (!bought || condition === 'buy') return bought;
  const marketCap = profile?.marketCap ?? null, rise = metrics?.r126 ?? null;
  if ((marketCap !== null && marketCap > INSIDER_SMALL_CAP) || (rise !== null && rise < INSIDER_RISING)) return false;
  return marketCap === null || rise === null ? null : true;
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
