import { postAxisUntil } from '../chart/PostMarketAxis';
import type { SelectedExtendedPrice } from './extendedQuotes';
import { extendedWindowAt, extendedWindowsFor } from './liveExtendedQuotes';
import { getMarketProfile, sessionDate } from './MarketProfile';
import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';

/** Compare the selected trade's New York date with the displayed daily bar, not the browser date. */
export function extendedSessionAfterDailyClose(asOf: number, dailyDate: string | null | undefined): string | null {
  if (!dailyDate || !Number.isFinite(asOf)) return null;
  const day = sessionDate(asOf, getMarketProfile());
  return day > dailyDate ? day : null;
}

/** A selected snapshot can be shown in details without qualifying as a chart headline.
 * Use the existing exchange windows (including early closes); never use the age of the
 * regular quote to decide whether New York is still in premarket. */
export function extendedHeadlineUntil(value: SelectedExtendedPrice | undefined, now: number,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'> = marketCalendar): number | null {
  if (!value || !Number.isFinite(now) || !Number.isFinite(value.asOf)) return null;
  const observation = extendedWindowAt(value.asOf, calendar);
  if (observation?.mode !== value.mode || value.asOf > now) return null;
  const current = extendedWindowAt(now, calendar);
  if (current && observation.start !== current.start) return null;
  // A confirmed post-market print may carry overnight up to, but not through, the next regular open.
  if (value.mode === 'post' && !value.indicative) {
    const retainedUntil = postAxisUntil(value, now, calendar);
    if (retainedUntil !== null) return retainedUntil;
  }
  return now >= observation.start && now < observation.end ? observation.end : null;
}

/** An overnight post can remain in the details until the regular open, but neither the
 * visible price nor its axis badge should survive the next premarket, even on fetch failure. */
export function visibleExtendedUntil(value: SelectedExtendedPrice | undefined, now: number,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'> = marketCalendar): number | null {
  const until = extendedHeadlineUntil(value, now, calendar);
  if (until === null || value?.mode !== 'post') return until;
  const nextPre = extendedWindowsFor(sessionDate(until, getMarketProfile()), calendar).find(w => w.mode === 'pre');
  return nextPre && nextPre.start > value.asOf ? nextPre.start : until;
}
