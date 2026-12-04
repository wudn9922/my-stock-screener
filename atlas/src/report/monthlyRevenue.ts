import { z } from 'zod';
import { reportUrl } from './loadReport';

const month = z.string().regex(/^\d{4}-(0[1-9]|1[0-2])$/);
const amount = z.number().refine(Number.isSafeInteger);
const percent = z.number().finite().nullable();
const row = z.object({
  month, revenue: amount, priorMonthRevenue: amount.nullable(), priorYearRevenue: amount.nullable(),
  reported: z.boolean(), mom: percent, yoy: percent, source: z.literal('MOPS').optional(),
});
const record = z.object({ rows: z.array(row).min(1).max(24), yoy3: percent, asOf: month.nullable().optional() });
const coverage = z.object({ month, reported: z.number().int().nonnegative(), expected: z.number().int().positive() });
const schema = z.object({
  version: z.literal(1), unit: z.literal('TWD'), asOf: month, generatedAt: z.string(),
  coverage: coverage.optional(), items: z.record(z.string(), z.unknown()),
});
export type MonthlyRevenueFile = Omit<z.infer<typeof schema>, 'items'> & { items: Record<string, z.infer<typeof record>> };
export function latestMonthlyRevenueReport(rows: readonly z.infer<typeof row>[]): string | null {
  return rows.reduce<string | null>((latest, item) => item.reported ? item.month : latest, null);
}

export function parseMonthlyRevenue(raw: unknown): MonthlyRevenueFile | null {
  const result = schema.safeParse(raw);
  if (!result.success) return null;
  const file = result.data;
  if (file.coverage && file.coverage.month !== file.asOf) return null;
  const items: MonthlyRevenueFile['items'] = {};
  for (const [symbol, value] of Object.entries(file.items)) {
    const parsed = record.safeParse(value);
    if (!parsed.success || !/^\d{4,6}[A-Z]?\.(TW|TWO)$/.test(symbol)) continue;
    const item = parsed.data;
    if (item.rows.some((r, i) => r.month > file.asOf || r.month < offsetMonth(file.asOf, -23) || (r.source && !r.reported) ||
        (i > 0 && r.month <= item.rows[i - 1]!.month))) continue;
    if (item.asOf !== undefined && item.asOf !== latestMonthlyRevenueReport(item.rows)) continue;
    items[symbol] = item;
  }
  // Preserve the unavailable result when every supplied record is corrupt.
  if (Object.keys(file.items).length && !Object.keys(items).length) return null;
  return { ...file, items };
}
export function monthlyRevenueCoverageNotice(file: MonthlyRevenueFile | null | undefined): string | null {
  const c = file?.coverage;
  return c && c.reported / c.expected < .85
    ? `${Number(c.month.slice(5))} 月營收公布中（${c.reported}/${c.expected} 家）` : null;
}
export function offsetMonth(month: string, delta: number): string {
  const [year, m] = month.split('-').map(Number);
  const n = year! * 12 + m! - 1 + delta;
  return `${Math.floor(n / 12)}-${String((n % 12) + 1).padStart(2, '0')}`;
}
export function monthlyYoYs(file: MonthlyRevenueFile | null | undefined, symbol: string, months: number): (number | null)[] {
  if (!file) return [];
  const rows = file.items[symbol]?.rows ?? [];
  return Array.from({ length: months }, (_, i) => rows.find(r => r.month === offsetMonth(file.asOf, -i))?.yoy ?? null);
}
let cached: Promise<MonthlyRevenueFile | null> | undefined;
export function loadMonthlyRevenue(): Promise<MonthlyRevenueFile | null> {
  return cached ??= fetch(new URL('tw-monthly-revenue.json', reportUrl()))
    .then(async response => response.ok ? parseMonthlyRevenue(await response.json()) : null)
    .catch(() => null)
    .then(result => { if (!result) cached = undefined; return result; });
}
