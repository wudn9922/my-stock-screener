import { z } from 'zod';
import { dataHealth } from './dataHealth';
import { forgetOptionalArtifactMissing, recordOptionalArtifactError, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from './optionalArtifact';
import { reportUrl } from './loadReport';

const session = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const schema = z.object({
  version: z.literal(1),
  asOf: session,
  // Older snapshots had no recorded generation time. A bad optional timestamp
  // must not hide otherwise usable breadth, breakout or relative strength.
  generatedAt: z.string().refine(value => /^\d{4}-\d{2}-\d{2}T.+(?:Z|[+-]\d{2}:\d{2})$/i.test(value)
    && Number.isFinite(Date.parse(value))).optional().catch(undefined),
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
  const url = new URL('nightly-market-slices.json', reportUrl()).href;
  if (!refresh && wasOptionalArtifactMissing(url)) return Promise.resolve(null);
  const label = '晚間市場指標';
  const request = (async () => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 1500);
    try {
      const response = await fetch(url, {
        cache: 'no-cache', signal: controller.signal,
      });
      if (response.status === 404) {
        rememberOptionalArtifactMissing(url);
        return null;
      }
      if (!response.ok) { recordOptionalArtifactError(label, response.status); return null; }
      const slice = parseNightlyMarketSlices(await response.json().catch(() => null));
      if (slice) {
        forgetOptionalArtifactMissing(url);
        dataHealth.record({
          id: `optional:${label}`, label, status: 'ok',
          date: slice.generatedAt ?? null,
          source: '台股全市場 · 寬度、突破、相對強弱',
          detail: `資料日 ${slice.asOf}`,
        });
      } else recordOptionalArtifactError(label, 'invalid');
      return slice;
    } catch {
      recordOptionalArtifactError(label, 'network');
      return null;
    } finally {
      clearTimeout(timeout);
    }
  })();
  memo = { until: Date.now() + 60_000, request };
  return request;
}
