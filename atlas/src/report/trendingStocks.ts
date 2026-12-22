import { z } from 'zod';
import { reportUrl } from './loadReport';

export const LINE_TRENDING_MISSING = 'LINE 熱門美股清單尚未產生';

export const trendingStocksSchema = z.object({
  version: z.literal(1),
  source: z.string().min(1),
  fetchedAt: z.string().datetime({ offset: true }),
  sentAt: z.string().datetime({ offset: true }),
  symbols: z.array(z.string().regex(/^[A-Z][A-Z0-9.-]{0,14}$/)).min(1).max(5)
    .refine(symbols => new Set(symbols).size === symbols.length),
});
export type TrendingStocks = z.infer<typeof trendingStocksSchema>;
export type TrendingStocksResult =
  | { status: 'ok'; data: TrendingStocks }
  | { status: 'error'; message: string };

export async function fetchTrendingStocks(signal?: AbortSignal, fetcher: typeof fetch = fetch): Promise<TrendingStocksResult> {
  try {
    const response = await fetcher(new URL('trending-stocks.json', reportUrl()).href, { cache: 'no-cache', signal });
    if (response.status === 404) return { status: 'error', message: LINE_TRENDING_MISSING };
    if (!response.ok) return { status: 'error', message: `LINE 熱門清單來源回應 HTTP ${response.status}，請稍後重試。` };
    const body: unknown = await response.json().catch(() => null);
    const parsed = trendingStocksSchema.safeParse(body);
    if (!parsed.success) return { status: 'error', message: 'LINE 熱門清單資料格式無效，請稍後重試。' };
    return { status: 'ok', data: parsed.data };
  } catch {
    return { status: 'error', message: '無法連線至 LINE 熱門清單來源，請檢查網路後重試。' };
  }
}
