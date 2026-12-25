import { z } from 'zod';
import { reportUrl } from './loadReport';

/** 散戶正二買超（scripts/retail_leverage.py → report/retail-leverage.json）。 */
const count = z.number().int().nonnegative();
const schema = z.object({
  version: z.literal(1),
  asOf: z.iso.date(),
  params: z.object({
    sumDays: count, percentileWindow: count, hotPercentile: z.number().min(0).max(100),
    horizonDays: count, drawdown: z.number().positive().max(1),
  }),
  latest: z.object({
    date: z.iso.date(), netBuy: z.number().finite().nullable(),
    pct: z.number().min(0).max(100).nullable(), hot: z.boolean(), hotDays: count,
  }),
  stats: z.object({
    episodes: count, hits: count, baseHitRate: z.number().min(0).max(1).nullable(),
    list: z.array(z.object({ date: z.iso.date(), hit: z.boolean(), complete: z.boolean() })),
  }),
}).refine(({ asOf, latest, params, stats }) => latest.date === asOf && stats.hits <= stats.episodes &&
  latest.hot === (latest.pct !== null && latest.pct >= params.hotPercentile) && latest.hot === latest.hotDays > 0);
export type RetailLeverage = z.infer<typeof schema>;
export type RetailLeverageResult = { data: RetailLeverage; error?: never } | { data?: never; error: string };

export function parseRetailLeverage(raw: unknown): RetailLeverageResult {
  const result = schema.safeParse(raw);
  return result.success ? { data: result.data } : { error: '資料格式錯誤' };
}

export async function loadRetailLeverage(signal?: AbortSignal, fetcher: typeof fetch = fetch): Promise<RetailLeverageResult> {
  try {
    const response = await fetcher(new URL('retail-leverage.json', reportUrl()).href, { cache: 'no-cache', signal });
    if (!response.ok) return { error: '資料暫時無法取得' };
    return parseRetailLeverage(await response.json());
  } catch {
    return { error: '資料暫時無法取得' };
  }
}
