import { z } from 'zod';
import { defaultMarketProxyUrl } from './EdgeYahooProvider';
import { marketProxyAccess } from './marketProxyAccess';

const flow = z.object({ date: z.iso.date(), net: z.int() });
const position = z.object({ date: z.iso.date(), count: z.int().nonnegative(), pct: z.number().min(0).max(100).nullable() });
const ordered = (rows: { date: string }[]) => rows.every((row, index) => !index || row.date > rows[index - 1]!.date);
const responseSchema = z.union([
  z.object({ symbol: z.string(), status: z.enum(['empty', 'quota', 'unavailable']) }),
  z.object({
    symbol: z.string(), status: z.literal('ok'),
    flow: z.array(flow).min(1).max(366).refine(ordered),
    holdings: z.union([z.enum(['quota', 'unavailable']), z.array(position).max(366).refine(ordered)]),
  }),
]);
export type ListedHistory = z.infer<typeof responseSchema>;

// The response is private to this chart mount, not an input to the shared research or candle caches.
// 'denied' means this account may not read it; null means the request itself failed and may be retried.
export async function loadListedFlow(symbol: string, signal: AbortSignal): Promise<ListedHistory | 'denied' | null> {
  const proxy = defaultMarketProxyUrl();
  if (!proxy || !marketProxyAccess.canRequest()) return 'denied';
  const url = new URL(proxy);
  url.search = new URLSearchParams({ listedFlow: symbol }).toString();
  const response = await marketProxyAccess.fetch(fetch, url.href, {
    signal, cache: 'no-store', redirect: 'error', credentials: 'omit',
  });
  if (response.status === 401 || response.status === 403) return 'denied';
  if (!response.ok) return null;
  const result = responseSchema.safeParse(await response.json());
  return result.success && result.data.symbol === symbol ? result.data : null;
}
