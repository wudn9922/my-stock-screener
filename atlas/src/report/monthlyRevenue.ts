import { z } from 'zod';
import { reportUrl } from './loadReport';

const month = z.string().regex(/^\d{4}-(0[1-9]|1[0-2])$/);
const amount = z.number().finite().nonnegative();
const percent = z.number().finite().nullable();
const row = z.object({
  month, revenue: amount, priorMonthRevenue: amount.nullable(), priorYearRevenue: amount.nullable(),
  reported: z.boolean(), mom: percent, yoy: percent,
});
const record = z.object({ rows: z.array(row).min(1).max(24), yoy3: percent });
const schema = z.object({
  version: z.literal(1), unit: z.literal('TWD'), asOf: month, generatedAt: z.string(),
  items: z.record(z.string(), record),
}).superRefine((file, ctx) => {
  for (const [symbol, item] of Object.entries(file.items)) {
    if (!/^\d{4,6}[A-Z]?\.(TW|TWO)$/.test(symbol) ||
        item.rows.some((r, i) => r.month > file.asOf || r.month < offsetMonth(file.asOf, -23) ||
          (i > 0 && r.month <= item.rows[i - 1]!.month))) {
      ctx.addIssue({ code: 'custom', path: ['items', symbol], message: 'Invalid symbol or month sequence' });
    }
  }
});
export type MonthlyRevenueFile = z.infer<typeof schema>;
export function parseMonthlyRevenue(raw: unknown): MonthlyRevenueFile | null {
  const result = schema.safeParse(raw);
  return result.success ? result.data : null;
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
