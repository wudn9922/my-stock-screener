import { z } from 'zod';
import { defaultMarketProxyUrl } from './EdgeYahooProvider';
import { accessState } from '../auth/access';
import { isMarketLoginRequired, marketProxyAccess } from './marketProxyAccess';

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

// Keep only a denial marker in memory, never successful/positive grants or personal rows.
// The epoch changes on identity, logout and authorization changes, including A → B → A.
let deniedEpoch: number | undefined;
export const listedFlowDenied = (epoch: number) => deniedEpoch === epoch;

export async function loadListedFlow(symbol: string, epoch: number, signal: AbortSignal): Promise<ListedHistory | 'denied' | null> {
  if (listedFlowDenied(epoch)) return 'denied';
  const current = () => accessState.getSnapshot().epoch === epoch;
  const denied = () => {
    if (current()) deniedEpoch = epoch;
    return 'denied' as const;
  };
  const proxy = defaultMarketProxyUrl();
  if (!proxy || !current() || signal.aborted || !marketProxyAccess.canRequest()) return null;
  const url = new URL(proxy);
  url.search = new URLSearchParams({ listedFlow: symbol }).toString();
  let response: Response;
  try {
    response = await marketProxyAccess.fetch(fetch, url.href, {
      signal, cache: 'no-store', redirect: 'error', credentials: 'omit',
    });
  } catch (error) {
    // The shared gate turns a server 401 into this error, blocks that token and re-verifies the account. Not remembered:
    // a renewed token of the same account keeps the epoch, and an expired one says nothing about permission.
    if (isMarketLoginRequired(error)) return 'denied';
    throw error;
  }
  if (response.status === 403) return denied();
  if (!response.ok || !current() || signal.aborted) return null;
  const result = responseSchema.safeParse(await response.json());
  return current() && !signal.aborted && result.success && result.data.symbol === symbol ? result.data : null;
}
