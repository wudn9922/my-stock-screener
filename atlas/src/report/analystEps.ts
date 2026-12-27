import { z } from 'zod';
import { reportUrl } from './loadReport';
import { forgetOptionalArtifactMissing, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from './optionalArtifact';

/**
 * EPS as analysts count it (without one-off items) and what they expect, per US company: report/analyst-eps/us.json.
 * It has no common definition, so it is shown next to the filed EPS and never used for a price-earnings ratio.
 */
const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const company = z.object({
  quarters: z.array(z.object({ end: day, actual: z.number().nullable(), estimate: z.number().nullable() })),
  next: z.array(z.object({ period: z.string(), end: day, estimate: z.number().nullable(), analysts: z.number().nullish() })).default([]),
});
const schema = z.object({ version: z.literal(1), asOf: z.string(), items: z.record(z.string(), z.unknown()) });
export type AnalystEps = z.infer<typeof company>;
export type AnalystEpsFile = z.infer<typeof schema>;
export const parseAnalystEps = (raw: unknown): AnalystEpsFile | null => schema.safeParse(raw).data ?? null;

/** One company's part; a malformed one hides only itself. */
export const analystEpsFor = (file: AnalystEpsFile | null, symbol: string): AnalystEps | null =>
  file && Object.hasOwn(file.items, symbol) ? company.safeParse(file.items[symbol]).data ?? null : null;

const SHOWN = 8;
/** The source names a quarter by its month end; the filed one ends up to this many days from it. */
const NEAR_DAYS = 20;
const daysApart = (a: string, b: string) => Math.abs(Date.parse(a) - Date.parse(b)) / 86_400_000;

export interface AnalystEpsRow {
  end: string;
  actual: number;
  estimate: number | null;
  /** Actual above (+) or below (−) the estimate, in percent of it; null when the estimate is too small to divide by. */
  surprise: number | null;
  /** The filed (GAAP) EPS of the same quarter, or null while there is none. */
  filed: number | null;
}

/** Newest first. A quarter is matched with the one filed quarter that ends near it, else it has no filed EPS. */
export function analystEpsRows(data: AnalystEps, filed: readonly { end: string; eps: number | null }[]): AnalystEpsRow[] {
  return [...data.quarters].sort((a, b) => b.end.localeCompare(a.end)).flatMap(({ end, actual, estimate }) => {
    if (actual === null) return [];
    const near = filed.filter((quarter) => daysApart(quarter.end, end) <= NEAR_DAYS);
    return [{
      end, actual, estimate,
      surprise: estimate === null || Math.abs(estimate) < 0.05 ? null : (actual - estimate) / Math.abs(estimate) * 100,
      filed: near.length === 1 ? near[0]!.eps : null,
    }];
  }).slice(0, SHOWN);
}

const NEXT_LABELS: Record<string, string> = { '0q': '下次公布', '+1q': '再下一季', '0y': '本年度', '+1y': '下年度' };
export const analystEpsNext = (data: AnalystEps) => Object.entries(NEXT_LABELS).flatMap(([period, label]) => {
  const found = data.next.find((item) => item.period === period);
  return found && found.estimate !== null ? [{ label, end: found.end, estimate: found.estimate, analysts: found.analysts ?? null }] : [];
});

let loaded: Promise<AnalystEpsFile | null> | null = null;
export function loadAnalystEps(): Promise<AnalystEpsFile | null> {
  const url = new URL('analyst-eps/us.json', reportUrl()).href;
  if (!loaded && wasOptionalArtifactMissing(url)) return Promise.resolve(null);
  return loaded ??= fetch(url, { cache: 'no-cache' }).then(async response => {
    if (response.status === 404) rememberOptionalArtifactMissing(url);
    const file = response.ok ? parseAnalystEps(await response.json()) : null;
    if (file) forgetOptionalArtifactMissing(url);
    else loaded = null;
    return file;
  }).catch(() => { loaded = null; return null; });
}
