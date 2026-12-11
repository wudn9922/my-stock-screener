import { postAxisUntil } from '../chart/PostMarketAxis';
import type { SelectedExtendedPrice } from './extendedQuotes';
import { extendedWindowAt } from './liveExtendedQuotes';
import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';

/** A selected snapshot can be shown in details without qualifying as a chart headline.
 * Use the existing exchange windows (including early closes); never use the age of the
 * regular quote to decide whether New York is still in premarket. */
export function extendedHeadlineUntil(value: SelectedExtendedPrice | undefined, now: number,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'> = marketCalendar): number | null {
  if (!value || !Number.isFinite(now) || !Number.isFinite(value.asOf)) return null;
  const observation = extendedWindowAt(value.asOf, calendar);
  if (observation?.mode !== value.mode) return null;
  // A confirmed post-market print may carry overnight up to, but not through, the next regular open.
  if (value.mode === 'post') {
    const retainedUntil = postAxisUntil(value, now, calendar);
    if (retainedUntil !== null) return retainedUntil;
  }
  return now >= observation.start && now < observation.end ? observation.end : null;
}
