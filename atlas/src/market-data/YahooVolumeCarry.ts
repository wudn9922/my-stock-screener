import type { Bar, BarResult } from './MarketDataProvider';
import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';
import { yahooOrigin } from './YahooSource';
import { US_SYMBOL_REGEX } from './MarketProfile';

const priceFields = ['open', 'high', 'low', 'close'] as const;
function priceRevision(old: Bar, fresh: Bar): 'same' | 'small' | 'different' {
  if (priceFields.every(k => old[k] === fresh[k])) return 'same';
  // A comparison bound, not a claim about the exchange's tick. At $1 use
  // the smaller bound if either observation is below the threshold.
  return priceFields.every(k => {
    const a = old[k], b = fresh[k];
    const bound = Math.min(a, b) >= 1 ? 0.01 : 0.0001;
    return Math.abs(a - b) <= bound + Number.EPSILON * Math.max(a, b, 1);
  }) ? 'small' : 'different';
}

/** Warm cache only. A later Yahoo response has no independent total for earlier sessions.
 * Retain an observed bound only while observed quantities in the same buckets still contradict it. Never
 * guess an outlier, attach evidence to a new price/volume basis, or rewrite raw bars. */
export function carryYahooVolumeBound(symbol: string, fresh: BarResult, prior?: BarResult,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'> = marketCalendar): BarResult {
  if (!Array.isArray(prior?.yahooVolumeBounds) || !US_SYMBOL_REGEX.test(symbol)
    || fresh.market?.market !== 'US' || prior.market?.market !== 'US'
    || fresh.session !== 'regular' || prior.session !== 'regular'
    || fresh.priceBasis !== 'split-adjusted' || prior.priceBasis !== fresh.priceBasis
    || !yahooOrigin(fresh.source) || yahooOrigin(fresh.source) !== yahooOrigin(prior.source)) return fresh;
  const bounds = [...(fresh.yahooVolumeBounds ?? [])];
  const dates = new Set(fresh.volumeConflictDates ?? []);
  const priorBars = new Map(prior.bars.map(b => [b.time, b]));
  for (const w of prior.yahooVolumeBounds) {
    if (!w || w.symbol !== symbol || dates.has(w.date) || !prior.volumeConflictDates?.includes(w.date)
      || !Number.isSafeInteger(w.start) || !Number.isSafeInteger(w.asOf) || w.asOf < w.start
      || w.asOf - w.start > 390 * 60 || w.asOf > (fresh.asOf ?? 0)
      || !Number.isSafeInteger(w.shares) || w.shares <= 0) continue;
    const official = calendar.sessionForDate('US', w.date);
    if (official === null || (official && official.open !== w.start)) continue;
    const end = Math.min(official?.close ?? Infinity, w.start + 390 * 60,
      ...[prior.yahooVolumeSession, fresh.yahooVolumeSession].flatMap(session =>
        session?.date === w.date && session.start === w.start ? [session.end] : []));
    // Do not carry a bound whose source clock is outside the known regular session.
    if (w.asOf > end) continue;
    const confirmation = fresh.yahooVolumeReconciled;
    // A bigger cumulative number alone can be a different clock/scope. Only
    // a checked, complete regular-session prefix can supersede that session.
    if (confirmation?.symbol === symbol && confirmation.date === w.date && confirmation.start === w.start
      && confirmation.asOf >= w.asOf && confirmation.asOf <= Math.min(end, fresh.asOf ?? 0)
      && (confirmation.asOf - w.start) % 300 === 0 && confirmation.shares >= w.shares) continue;
    let unchangedShares = 0, priceOnlyShares = 0;
    for (const b of fresh.bars) {
      if (b.time < w.start || b.time + 300 > w.asOf || (b.time - w.start) % 300 !== 0) continue;
      const old = priorBars.get(b.time);
      if (!old || old.volume !== b.volume || !Number.isSafeInteger(b.volume) || b.volume <= 0) continue;
      const revision = priceRevision(old, b);
      if (revision === 'same') unchangedShares += b.volume;
      else if (revision === 'small') priceOnlyShares += b.volume;
    }
    // Demand a separate, positive-volume, unchanged-price anchor before counting
    // a price-only revision. A wholesale change of basis is not a matching session.
    if (unchangedShares > 0 && unchangedShares + priceOnlyShares > w.shares) { bounds.push(w); dates.add(w.date); }
  }
  return bounds.length === (fresh.yahooVolumeBounds?.length ?? 0)
    ? fresh : { ...fresh, volumeConflictDates: [...dates], yahooVolumeBounds: bounds };
}
