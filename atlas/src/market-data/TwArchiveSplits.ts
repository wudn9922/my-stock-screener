/** Compact projection of independently confirmed archive split witnesses. */
import { z } from 'zod';
import { defaultReportBase } from './StaticSeriesProvider';
import { calendarDate, getMarketProfile } from './MarketProfile';
import type { Bar } from './MarketDataProvider';

const twSymbol = /^[0-9][A-Z0-9]{3,5}\.TW(?:O)?$/;
const near = (value: number, ref: number, tolerance: number) =>
  value > 0 && ref > 0 && Math.abs(value / ref - 1) < tolerance;
const proof = z.object({
  effectiveDate: z.iso.date(), preDate: z.iso.date(), throughDate: z.iso.date(),
  priceFactor: z.number().positive(), preClose: z.number().positive(), postClose: z.number().positive(),
}).refine(value => {
  const factor = value.priceFactor;
  const n = Math.round(Math.max(factor, 1 / factor));
  const span = (Date.parse(value.effectiveDate) - Date.parse(value.preDate)) / 86_400_000;
  return n >= 2 && n <= 50 && (factor === n || factor === 1 / n)
    && span > 0 && span <= 20 && value.preDate <= value.throughDate && value.throughDate < value.effectiveDate
    && near(value.postClose, value.preClose * factor, .20);
});
const factors = z.object({ version: z.literal(1), symbols: z.record(z.string().regex(twSymbol),
  z.array(proof).refine(rows => new Set(rows.map(row => row.effectiveDate)).size === rows.length)) });
type Proof = z.infer<typeof proof>;
type Catalog = z.infer<typeof factors>['symbols'];
type Load = { day: string; request: Promise<Catalog>; retryAt: number };
const loads = new WeakMap<typeof fetch, Load>();
/** A failed or timed-out read is retried after this delay instead of hiding splits for the rest of the day. */
export const TW_SPLIT_RETRY_MS = 5 * 60_000;

export function loadTwArchiveSplits(fetcher: typeof fetch, now: number): Promise<Catalog> {
  const day = new Date(now).toISOString().slice(0, 10), previous = loads.get(fetcher);
  if (previous?.day === day && now < previous.retryAt) return previous.request;
  const entry: Load = { day, request: Promise.resolve({}), retryAt: Number.POSITIVE_INFINITY };
  entry.request = (async () => {
    try {
      const response = await fetcher(`${defaultReportBase()}tw-split-factors.json`, { signal: AbortSignal.timeout(1500) });
      if (response.ok) {
        const parsed = factors.safeParse(await response.json());
        if (parsed.success) return parsed.data.symbols;
      }
    } catch { /* Unavailable catalog cannot authorize adjusting any new price basis. */ }
    entry.retryAt = now + TW_SPLIT_RETRY_MS;
    return previous?.request ?? {};
  })();
  loads.set(fetcher, entry);
  return entry.request;
}

export function adjustTwArchiveBars(bars: Bar[], symbol: string, factors: readonly Proof[] | undefined,
  witnessBars: readonly Bar[] = []): Bar[] {
  if (!twSymbol.test(symbol) || !factors?.length) return bars;
  const market = getMarketProfile(symbol);
  const dated = bars.map(bar => [calendarDate(bar.time, market), bar] as const);
  // Proof-only bars must not appear in the projection or take precedence over requested rows.
  const byDay = new Map(witnessBars.map(bar => [calendarDate(bar.time, market), bar] as const));
  for (const [day, bar] of dated) byDay.set(day, bar);
  const chosen = factors.filter(s => {
    const before = byDay.get(s.preDate), after = byDay.get(s.effectiveDate);
    return before && after && before.volume > 0 && after.volume > 0
      && near(before.close, s.preClose, .0001) && near(after.close, s.postClose, .0001);
  });
  if (!chosen.length) return bars;
  return dated.map(([day, bar]) => {
    // Charts intentionally keep observed raw OHLC for post-throughDate flat placeholders.
    // Analysis CSVs may project those non-trading rows, but they are not verified chart trades.
    const scale = chosen.reduce((n, s) => day <= s.throughDate ? n * s.priceFactor : n, 1);
    return scale === 1 ? bar : { ...bar, open: bar.open * scale, high: bar.high * scale, low: bar.low * scale,
      close: bar.close * scale, volume: bar.volume / scale };
  });
}
