import { z } from 'zod';
import { accessState } from '../auth/access';
import { defaultMarketProxyUrl } from '../market-data/EdgeYahooProvider';
import { isMarketLoginRequired, marketProxyAccess } from '../market-data/marketProxyAccess';

/**
 * EPS as analysts count it (without one-off items) and what they expect, per US company. Only the owner of the site gets
 * them, from the market proxy while looking; nothing is stored. They have no common definition, so they stand next to the
 * filed EPS and are never used for a price-earnings ratio.
 */
const day = z.iso.date();
const company = z.object({
  symbol: z.string(),
  quarters: z.array(z.object({ end: day, actual: z.number(), estimate: z.number().nullable() })).max(40),
  next: z.array(z.object({ period: z.string(), end: day, estimate: z.number(), analysts: z.number().nullable() })).max(10),
});
export type AnalystEps = z.infer<typeof company>;

// Only a refusal is remembered, for the signed-in account it was given to (the epoch changes with the account).
let deniedEpoch: number | undefined;

export async function loadAnalystEps(symbol: string, epoch: number, signal: AbortSignal): Promise<AnalystEps | null> {
  const current = () => accessState.getSnapshot().epoch === epoch && !signal.aborted;
  const proxy = defaultMarketProxyUrl();
  if (deniedEpoch === epoch || !proxy || !current() || !marketProxyAccess.canRequest()) return null;
  const url = new URL(proxy);
  url.search = new URLSearchParams({ analystEps: symbol }).toString();
  try {
    const response = await marketProxyAccess.fetch(fetch, url.href, { signal, cache: 'no-store', redirect: 'error', credentials: 'omit' });
    if (!current()) return null;
    if (response.status === 403) deniedEpoch = epoch;
    if (!response.ok) return null;
    const result = company.safeParse(await response.json());
    return current() && result.success && result.data.symbol === symbol ? result.data : null;
  } catch (error) {
    if (!signal.aborted && !isMarketLoginRequired(error)) console.warn('Analyst EPS is not available', error);
    return null;
  }
}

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

/**
 * Newest first. A quarter is matched with the one filed quarter that ends near it, else it has no filed EPS. The company's
 * own figures fill the quarters without an estimate: an estimate is only comparable with the figure of its own source.
 */
export function analystEpsRows(
  data: Pick<AnalystEps, 'quarters'>,
  filed: readonly { end: string; eps: number | null }[],
  issuer: readonly { end: string; actual: number }[] = [],
): AnalystEpsRow[] {
  const own = issuer.filter(({ end }) => !data.quarters.some((quarter) => daysApart(quarter.end, end) <= NEAR_DAYS));
  return [...data.quarters, ...own.map((quarter) => ({ ...quarter, estimate: null }))].sort((a, b) => b.end.localeCompare(a.end)).slice(0, SHOWN).map(({ end, actual, estimate }) => {
    const near = filed.filter((quarter) => daysApart(quarter.end, end) <= NEAR_DAYS);
    return {
      end, actual, estimate,
      surprise: estimate === null || Math.abs(estimate) < 0.05 ? null : (actual - estimate) / Math.abs(estimate) * 100,
      filed: near.length === 1 ? near[0]!.eps : null,
    };
  });
}

const NEXT_LABELS: Record<string, string> = { '0q': '下次公布', '+1q': '再下一季', '0y': '本年度', '+1y': '下年度' };
export const analystEpsNext = (data: Pick<AnalystEps, 'next'>) => Object.entries(NEXT_LABELS).flatMap(([period, label]) => {
  const found = data.next.find((item) => item.period === period);
  return found ? [{ ...found, label }] : [];
});
