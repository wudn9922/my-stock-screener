import { z } from 'zod';
import { retainedUpdate } from './breadth';
import { indicatorLiquiditySchema, liquidityMatches } from './indicatorLiquidity';
import { reportUrl } from './loadReport';
import { loadNightlyMarketSlices, type NightlyMarketSlices } from './nightlyMarketSlices';

const date = z.iso.date();
const rowSchema = z.object({
  date,
  rate: z.number().min(0).max(1).nullable(),
  n: z.number().int().nonnegative(),
  pct: z.number().min(0).max(100).nullable(),
  low: z.boolean(),
});
const count = z.number().int().nonnegative();
const day = z.number().int().positive();
const probability = z.number().min(0).max(1).nullable();
const fromHigh = z.number().max(0).nullable();
const marginSchema = z.object({
  heatPct: z.number().min(0).max(100).nullable(),
  coldMdd: fromHigh,
  state: z.enum(['hot', 'neutral', 'cold']),
});
const contextPointSchema = z.object({
  fromHigh60: fromHigh.optional(),
  margin: marginSchema.nullable().optional(),
});
const contextSchema = contextPointSchema.extend({
  byMethod: z.partialRecord(z.enum(['swing', 'ema20']), contextPointSchema.nullable()).optional(),
});
const byDaySchema = z.object({
  day, n: count, hit7: count, retest: count, bearSwingAny: count, bearSwingDay40: count, bearTrend: count,
});
const baseSchema = z.object({
  n: count, hit7Rate: probability, retestRate: probability, bearSwingAnyRate: probability,
  bearSwingDay40Rate: probability, bearTrendRate: probability,
});
const byStartSchema = z.object({
  group: z.enum(['hot', 'neutral', 'cold', 'above-10', 'at-or-below-10']),
  n: count, hit7: count, retest: count, bearSwingDay40: count,
});
const longHistorySchema = z.object({
  fromHigh: z.enum(['between-15-and-10', 'at-or-below-15']),
  marginCold: z.boolean(), n: count, hit7: count, retest: count, bearSwingDay40: count,
});
const episodeSchema = z.object({
  date,
  rate: z.number().min(0).max(1),
  pct: z.number().min(0).max(100),
  // Lowest forward low relative to entry close can be positive after a gap up.
  drawdown: z.number().nullable(),
  hit: z.boolean().nullable(),
  retest: z.boolean().nullable().optional(),
  bearSwingAny: z.boolean().nullable().optional(),
  bearSwingDay40: z.boolean().nullable().optional(),
  bearTrend: z.boolean().nullable().optional(),
  fromHigh60: fromHigh.optional(),
  margin: marginSchema.nullable().optional(),
});
const methodSchema = z.object({
  label: z.string().min(1),
  rows: z.array(rowSchema).min(1),
  latest: rowSchema.extend({
    lowDays: count,
    episodeStart: date.nullable().optional(),
    episodeDay: day.nullable().optional(),
    active: z.boolean().optional(),
  }),
  stats: z.object({
    episodes: z.number().int().nonnegative(),
    hits: z.number().int().nonnegative(),
    avgDrawdown: z.number().nullable(),
    baseHitRate: z.number().min(0).max(1).nullable(),
    baseAvgDrawdown: z.number().nullable(),
    pending: z.number().int().nonnegative(),
    list: z.array(episodeSchema),
    byDay: z.array(byDaySchema).optional(),
    base: baseSchema.optional(),
    byStart: z.array(byStartSchema).optional(),
  }),
});
const marketSchema = z.object({
  asOf: date,
  index: z.object({ symbol: z.string(), name: z.string() }),
  stocks: z.number().int().nonnegative(),
  update: retainedUpdate,
  liquidity: indicatorLiquiditySchema.optional().catch(undefined),
  failedStocks: z.number().int().nonnegative(),
  note: z.string().nullable(),
  methods: z.partialRecord(z.enum(['swing', 'ema20']), methodSchema),
  closes: z.array(z.object({ date, close: z.number().positive().finite() })).min(1),
  context: contextSchema.nullable().optional(),
  longHistory: z.array(longHistorySchema).nullable().optional(),
});
const warningSchema = z.object({
  version: z.literal(1),
  generatedAt: z.string(),
  params: z.object({
    windowDays: z.number().int().positive(),
    observationDays: z.number().int().positive(),
    minSignals: z.number().int().positive(),
    percentileWindow: z.number().int().positive(),
    percentileMinValid: z.number().int().positive(),
    lowPercentile: z.number().positive(),
    horizonDays: z.number().int().positive(),
    drawdown: z.number().positive(),
    episodeGapDays: z.number().int().positive(),
    activeDays: z.object({ tw: day, us: day }).optional(),
  }).loose(),
  markets: z.object({ tw: marketSchema.optional(), us: marketSchema.optional() }),
});
export type BreakoutWarning = z.infer<typeof warningSchema>;
export type BreakoutWarningMarket = z.infer<typeof marketSchema>;
export type BreakoutWarningMethod = z.infer<typeof methodSchema>;
export type BreakoutWarningRow = z.infer<typeof rowSchema>;
export type BreakoutWarningMargin = z.infer<typeof marginSchema>;
export type BreakoutWarningContextPoint = z.infer<typeof contextPointSchema>;
export type BreakoutWarningResult = { data: BreakoutWarning; error?: never } | { data?: never; error: string };

const ascending = (rows: readonly { date: string }[]) => rows.every((row, i) => i === 0 || row.date > rows[i - 1]!.date);
// The producer uses the unrounded percentile for `low`, but exposes one decimal
// for `pct`. A displayed value exactly at the limit can represent either side.
const lowMatches = (row: BreakoutWarningRow, limit: number) =>
  row.pct === limit || row.low === (row.pct !== null && row.pct < limit);

export function parseBreakoutWarning(raw: unknown): BreakoutWarningResult {
  const result = warningSchema.safeParse(raw);
  if (!result.success) return { error: '突破達成率警示資料格式錯誤，保留其他指標顯示。' };
  const data = result.data, limit = data.params.lowPercentile;
  for (const key of ['tw', 'us'] as const) {
    const market = data.markets[key];
    if (!market) continue;
    // Warning series can still be readable if a cohort disclosure is not.
    // Only show a receipt that belongs to this market and its own data date.
    if (!liquidityMatches(market.liquidity, key, market.asOf, market.stocks)) delete market.liquidity;
    if (!ascending(market.closes)) return { error: '突破達成率警示的指數資料日期不一致。' };
    for (const method of Object.values(market.methods)) {
      if (!method) continue;
      const last = method.rows.at(-1)!;
      if (!ascending(method.rows) || last.date !== method.latest.date || last.date > market.asOf)
        return { error: '突破達成率警示歷史資料日期不一致。' };
      if (method.rows.some(row => !lowMatches(row, limit)) || !lowMatches(method.latest, limit) || method.latest.low !== last.low ||
        (method.latest.lowDays > 0) !== method.latest.low)
        return { error: '突破達成率警示狀態與門檻不一致。' };
    }
  }
  return { data };
}

async function fetchBreakoutWarning(signal?: AbortSignal, fetcher: typeof fetch = fetch): Promise<BreakoutWarningResult> {
  try {
    const response = await fetcher(new URL('breakout-warning.json', reportUrl()).href, { cache: 'no-cache', signal });
    if (response.status === 404) return { error: '突破達成率警示資料尚未產生，下次全市場更新後會出現。' };
    if (!response.ok) return { error: `突破達成率警示資料暫時無法取得（HTTP ${response.status}）。` };
    return parseBreakoutWarning(await response.json());
  } catch {
    return { error: '突破達成率警示資料載入失敗，請稍後重試。' };
  }
}

export function applyNightlyBreakoutWarning(current: BreakoutWarningResult, overlay: NightlyMarketSlices | null): BreakoutWarningResult {
  if (!overlay) return current;
  const slice = parseBreakoutWarning(overlay.breakoutWarning).data;
  const tw = slice?.markets.tw;
  if (!slice || !tw || tw.asOf !== overlay.asOf) return current;
  if (!current.data) return { data: { ...slice, markets: { tw } } };
  if ((current.data.markets.tw?.asOf ?? '') >= overlay.asOf) return current;
  // Keep the canonical US market and shared parameters. Do not combine
  // measurements produced under different rule sets.
  if (JSON.stringify(current.data.params) !== JSON.stringify(slice.params)) return current;
  return { data: { ...current.data, markets: { ...current.data.markets, tw } } };
}

export async function loadBreakoutWarning(signal?: AbortSignal, fetcher: typeof fetch = fetch): Promise<BreakoutWarningResult> {
  const [baseline, overlay] = await Promise.all([
    fetchBreakoutWarning(signal, fetcher),
    fetcher === fetch ? loadNightlyMarketSlices() : Promise.resolve(null),
  ]);
  return signal?.aborted ? baseline : applyNightlyBreakoutWarning(baseline, overlay);
}
