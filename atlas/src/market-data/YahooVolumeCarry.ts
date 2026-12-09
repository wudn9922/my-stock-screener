import type { BarResult } from './MarketDataProvider';
import { yahooOrigin } from './YahooSource';
import { US_SYMBOL_REGEX } from './MarketProfile';

/** Warm cache only. A later Yahoo response has no independent total for earlier sessions.
 * Retain an observed bound only while unchanged bars alone still contradict it. Never
 * guess an outlier, attach evidence to a new price/volume basis, or rewrite raw bars. */
export function carryYahooVolumeBound(symbol: string, fresh: BarResult, prior?: BarResult): BarResult {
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
    let unchangedShares = 0;
    for (const b of fresh.bars) {
      if (b.time < w.start || b.time + 300 > w.asOf || (b.time - w.start) % 300 !== 0) continue;
      const old = priorBars.get(b.time);
      if (old && old.open === b.open && old.high === b.high && old.low === b.low && old.close === b.close
        && old.volume === b.volume && Number.isSafeInteger(b.volume) && b.volume >= 0) unchangedShares += b.volume;
    }
    if (unchangedShares > w.shares) { bounds.push(w); dates.add(w.date); }
  }
  return bounds.length === (fresh.yahooVolumeBounds?.length ?? 0)
    ? fresh : { ...fresh, volumeConflictDates: [...dates], yahooVolumeBounds: bounds };
}
