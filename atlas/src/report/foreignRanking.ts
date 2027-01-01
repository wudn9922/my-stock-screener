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
    /** [percentage points over 13 weeks, that gain ÷ the sum of all weekly moves, percentage points over the latest 4 weeks]; null without 13 weeks of figures. */
    buying: z.tuple([z.number(), z.number().min(-1).max(1), z.number()]).nullable().optional(),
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
/**
 * The rule was chosen on 2021–2026 and checked once on 2018–2020. It finds stocks foreign investors have been buying,
 * earlier than a straight-line fit did because buying that speeds up counts too. It does not tell whether they go on
 * buying or whether the price rises, so no wording may promise either.
 */
export const FOREIGN_STEADY_LABEL = '外資 13 週持續買進';
/** Smallest gain in percentage points a reader can ask for; 3 keeps fewer stocks, bought more heavily. */
export const FOREIGN_MIN_POINTS = [1.5, 3] as const;
export type ForeignMinPoints = typeof FOREIGN_MIN_POINTS[number];
export const foreignBuyingLabel = (points: ForeignMinPoints) => points === 1.5 ? FOREIGN_STEADY_LABEL : `${FOREIGN_STEADY_LABEL} ≥${points} 點`;
/** Falls took back at most a quarter of the rises. */
const STEADY_MIN_PURITY = 0.6;
/** Still buying: the latest 4 of the 13 weeks hold at least this part of the gain. */
const STEADY_MIN_RECENT = 0.15;

const foreignStock = (file: ForeignRankingFile | null | undefined, symbol: string) =>
  file && Object.hasOwn(file.stocks, symbol) ? file.stocks[symbol]! : null;

/** null: this stock has no 13 weeks of holdings to judge. */
export function foreignSteadyStatus(file: ForeignRankingFile | null | undefined, item: GroupItem, minPoints: ForeignMinPoints = 1.5): boolean | null {
  const buying = foreignStock(file, item.symbol)?.buying;
  if (!buying) return null;
  const [points, purity, recent] = buying;
  return points >= minPoints && purity >= STEADY_MIN_PURITY && recent >= points * STEADY_MIN_RECENT && (item.metrics?.turnover20 ?? 0) >= MIN_TURNOVER_TW;
}

export const canFilterForeignSteady = (file: ForeignRankingFile) => Object.values(file.stocks).some(({ buying }) => buying);

export function foreignSteadyNotice(file: ForeignRankingFile | null | undefined): string | null {
  if (!file || !canFilterForeignSteady(file)) return null;
  const unknown = Object.values(file.stocks).filter(({ buying }) => !buying).length;
  return `外資持股到 ${file.days.twse.asOf}${unknown ? `；${unknown} 檔未滿 13 週，不列入。` : ''}`;
}

export function foreignSteadyPill(file: ForeignRankingFile | null | undefined, symbol: string) {
  const stock = foreignStock(file, symbol);
  if (!stock?.buying) return null;
  const [change, recent] = [stock.buying[0], stock.buying[2]].map(value => `${value > 0 ? '+' : ''}${value.toFixed(2)}`);
  return { text: `外資 ${change} 點`, title: `外資持股比率近 13 週 ${change} 個百分點（近 4 週 ${recent}），現在 ${stock.pct.toFixed(2)}%`, tone: 'flat' as const };
}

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
