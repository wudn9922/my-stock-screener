import { z } from 'zod';
import { reportUrl } from './loadReport';
import { recordOptionalArtifactError, recordOptionalArtifactSuccess } from './optionalArtifact';
import type { GroupItem } from './schema';

/** Written by scripts/rankings.py from tw-chips.json when the site is assembled. */
export const FOREIGN_HORIZONS = [5, 21, 63] as const;
export type ForeignHorizon = (typeof FOREIGN_HORIZONS)[number];
const date = z.iso.date();
/** [percentage points, sessions that rose, sessions that fell]; null when the stock has no figure at the start of the window. */
const change = z.tuple([z.number(), z.number().int().nonnegative(), z.number().int().nonnegative()]).nullable();
const exchange = z.object({ asOf: date, from: z.array(date.nullable()).length(FOREIGN_HORIZONS.length) });
const schema = z.object({
  version: z.literal(1),
  horizons: z.tuple([z.literal(5), z.literal(21), z.literal(63)]),
  days: z.object({ twse: exchange, tpex: exchange }),
  stocks: z.record(z.string().regex(/^[0-9]{4,6}[A-Z]?\.TWO?$/), z.object({
    pct: z.number().min(0).max(100),
    changes: z.array(change).length(FOREIGN_HORIZONS.length),
    trend: z.array(z.number().nullable()),
  })),
});
export type ForeignRankingFile = z.infer<typeof schema>;

export function parseForeignRanking(raw: unknown): ForeignRankingFile | null {
  const result = schema.safeParse(raw);
  return result.success ? result.data : null;
}

export type ForeignRankingResult = { status: 'ok'; file: ForeignRankingFile } | { status: 'missing' | 'error' };

export async function loadForeignRanking(fetcher: typeof fetch = fetch): Promise<ForeignRankingResult> {
  const label = '台股外資排行';
  try {
    const response = await fetcher(new URL('tw-foreign-ranking.json', reportUrl()).href, { cache: 'no-cache' });
    if (response.status === 404) return { status: 'missing' };
    if (!response.ok) { recordOptionalArtifactError(label, response.status); return { status: 'error' }; }
    const file = parseForeignRanking(await response.json().catch(() => null));
    if (!file) { recordOptionalArtifactError(label, 'invalid'); return { status: 'error' }; }
    recordOptionalArtifactSuccess(label, file.days.twse.asOf);
    return { status: 'ok', file };
  } catch {
    recordOptionalArtifactError(label, 'network');
    return { status: 'error' };
  }
}

/** NT$20 million a day: below it a small order already moves the ratio, and the stock is hard to trade. */
export const MIN_TURNOVER_TW = 20_000_000;
export type ForeignDirection = 'buy' | 'sell';
export type ForeignUnit = 'points' | 'value';
export interface ForeignRow {
  symbol: string;
  name: string;
  /** Foreign ownership now, percent. */
  pct: number;
  points: number;
  /** Sessions of the window that moved the ranked way. */
  sessions: number;
  /** The change at today's market value (NT$): an estimate, not what was paid. Null without a market value. */
  value: number | null;
  priceChange: number | null;
  trend: readonly (number | null)[];
}

export function rankForeign(file: ForeignRankingFile, items: readonly GroupItem[], options: {
  direction: ForeignDirection; horizon: ForeignHorizon; unit: ForeignUnit;
}): ForeignRow[] {
  const at = FOREIGN_HORIZONS.indexOf(options.horizon);
  const side = options.direction === 'buy' ? 1 : -1;
  const rows: ForeignRow[] = [];
  for (const item of items) {
    const stock = Object.hasOwn(file.stocks, item.symbol) ? file.stocks[item.symbol] : undefined;
    const moved = stock?.changes[at];
    if (!stock || !moved || moved[0] * side <= 0 || (item.metrics?.turnover20 ?? 0) < MIN_TURNOVER_TW) continue;
    const marketCap = item.profile?.marketCap ?? null;
    const value = marketCap === null ? null : moved[0] / 100 * marketCap;
    if (options.unit === 'value' && value === null) continue;
    rows.push({ symbol: item.symbol, name: item.name, pct: stock.pct, points: moved[0], sessions: moved[side > 0 ? 1 : 2], value,
      priceChange: item.metrics?.[`r${options.horizon}`] ?? null, trend: stock.trend });
  }
  const key = (row: ForeignRow) => side * (options.unit === 'value' ? row.value! : row.points);
  return rows.sort((a, b) => key(b) - key(a) || a.symbol.localeCompare(b.symbol));
}
