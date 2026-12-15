import { z } from 'zod';
import { reportUrl } from './loadReport';

const session = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const schema = z.object({
  version: z.literal(1),
  asOf: session,
  breadth: z.unknown(),
  breakoutWarning: z.unknown(),
  rs: z.object({
    benchmark: z.literal('^TWII'),
    ranks: z.record(z.string().regex(/^\d{4,6}\.(?:TW|TWO)$/), z.number().int().min(1).max(99)),
  }),
});

export type NightlyMarketSlices = z.infer<typeof schema>;

export function parseNightlyMarketSlices(raw: unknown): NightlyMarketSlices | null {
  const result = schema.safeParse(raw);
  return result.success ? result.data : null;
}

let memo: { until: number; request: Promise<NightlyMarketSlices | null> } | null = null;

/** Optional transitional data; its absence must never hide the canonical report. */
export function loadNightlyMarketSlices(refresh = false): Promise<NightlyMarketSlices | null> {
  if (!refresh && memo && memo.until > Date.now()) return memo.request;
  const request = (async () => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 1500);
    try {
      const response = await fetch(new URL('nightly-market-slices.json', reportUrl()), {
        cache: 'no-cache', signal: controller.signal,
      });
      return response.ok ? parseNightlyMarketSlices(await response.json()) : null;
    } catch {
      return null;
    } finally {
      clearTimeout(timeout);
    }
  })();
  memo = { until: Date.now() + 60_000, request };
  return request;
}
