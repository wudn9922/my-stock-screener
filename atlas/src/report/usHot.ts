import { z } from 'zod';
import { industryName } from '../pages/industryNames';
import { reportUrl } from './loadReport';
import { METRIC_MAS, type ReportGroup } from './schema';
import type { UniverseMarket } from './universe';

/** 美股熱門 (`report/us-hot.json`, written by scripts/build_us_hot.py). */
export const US_HOT_GROUP_KEY = 'us-hot';
/** The LINE 熱門 group this list replaced; old links and saved keys open 美股熱門. */
export const LEGACY_TRENDING_GROUP_KEY = 'line-trending-us';
export const US_HOT_MISSING = '美股熱門名單尚未產生，下次資料更新後提供。';
export const US_HOT_DISCLAIMER = '這是資金與強勢集中的名單，不是買進訊號。';

const number = z.number().finite();
const hotRow = z.object({
  rank: z.number().int().positive(),
  symbol: z.string().regex(/^[A-Z0-9][A-Z0-9.^=-]{0,31}$/),
  name: z.string().min(1),
  close: number.positive(),
  changePct: number.nullable(),
  theme: z.string().nullable(),
  industry: z.string().nullable(),
  reasons: z.array(z.string()),
  trending: z.boolean(),
  state: z.enum(['剛突破', '已漲太多', '趨勢中']),
});
export const usHotSchema = z.object({
  version: z.literal(1),
  market: z.literal('US'),
  asOf: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  rows: z.array(hotRow).min(1).max(20)
    .refine(rows => new Set(rows.map(row => row.symbol)).size === rows.length),
});
export type UsHot = z.infer<typeof usHotSchema>;
export type UsHotResult = { status: 'ok'; data: UsHot } | { status: 'missing' | 'error'; message: string };

/** The extra line under a 美股熱門 row. */
export interface HotNote { state: UsHot['rows'][number]['state']; text: string; trending: boolean }

export function usHotNotes(data: UsHot | undefined): ReadonlyMap<string, HotNote> {
  return new Map((data?.rows ?? []).map(row => {
    const group = row.theme ?? (row.industry ? industryName(row.industry, 'US') : null);
    // A theme reason already names its group.
    const extra = group && !row.reasons[0]?.startsWith(group) ? group : null;
    return [row.symbol, { state: row.state, trending: row.trending, text: [row.reasons[0], extra].filter(Boolean).join(' · ') }];
  }));
}

/** Rows keep the published rank. Universe metrics are used only when they describe the list's own date. */
export function usHotGroup(data?: UsHot, universe?: UniverseMarket | null): ReportGroup {
  const sameDay = universe?.asOf === data?.asOf;
  const bySymbol = new Map((sameDay ? universe?.items : undefined)?.map(item => [item.symbol, item]));
  return {
    key: US_HOT_GROUP_KEY, name: '美股熱門', market: 'US', kind: 'fixed', maList: [...METRIC_MAS],
    items: (data?.rows ?? []).map(row => bySymbol.get(row.symbol) ?? {
      symbol: row.symbol, name: row.name, maList: [...METRIC_MAS], close: row.close, changePct: row.changePct,
      maValues: {}, volume: null, asOf: data!.asOf, metrics: null, note: null,
    }),
  };
}

export async function fetchUsHot(signal?: AbortSignal, fetcher: typeof fetch = fetch): Promise<UsHotResult> {
  try {
    const response = await fetcher(new URL('us-hot.json', reportUrl()).href, { cache: 'no-cache', signal });
    if (response.status === 404) return { status: 'missing', message: US_HOT_MISSING };
    if (!response.ok) return { status: 'error', message: `美股熱門名單回應 HTTP ${response.status}，請稍後重試。` };
    const parsed = usHotSchema.safeParse(await response.json().catch(() => null));
    if (!parsed.success) return { status: 'error', message: '美股熱門名單格式無效，請稍後重試。' };
    return { status: 'ok', data: parsed.data };
  } catch {
    return { status: 'error', message: '無法讀取美股熱門名單，請檢查網路後重試。' };
  }
}
