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
const report = z.object({
  coverage: z.object({
    partialWindow: z.literal(true), from: date, through: date, targetDate: date,
    coveredTradingDays: z.number().int().positive(), expectedTradingDays: z.number().int().positive().max(30),
    coverageRatio: z.number().min(0).max(1),
  }).optional(),
  version: z.literal(1), source: z.literal('SEC Form 4'), asOf: date, incomplete: z.literal(true).optional(), stocks: z.record(symbol, purchases),
}).refine(file => Object.values(file.stocks).every(row => row.lastDate <= file.asOf) &&
  (!file.coverage || (file.incomplete && file.coverage.through === file.asOf &&
    file.coverage.from <= file.asOf && file.asOf <= file.coverage.targetDate &&
    file.coverage.coveredTradingDays <= file.coverage.expectedTradingDays)));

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
