import type { SelectedExtendedPrice } from '../market-data/extendedQuotes';
import { extendedWindowsFor } from '../market-data/liveExtendedQuotes';
import { marketCalendar, type MarketCalendarStore } from '../market-data/MarketCalendar';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';

const us = getMarketProfile();
const dayMs = 86_400_000;

/** The axis is not a historical ticker. Accept a post trade in a confirmed session, through the
 * next regular open (including weekends/holidays). If calendar coverage ends, expire at session end. */
export function postAxisUntil(value: SelectedExtendedPrice | undefined, now: number,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'> = marketCalendar): number | null {
  if (value?.mode !== 'post' || !Number.isFinite(value.price) || value.price <= 0 ||
    !Number.isFinite(value.asOf) || value.asOf <= 0 || value.asOf > now) return null;
  const date = sessionDate(value.asOf, us);
  if (!calendar.sessionForDate('US', date)) return null;
  const post = extendedWindowsFor(date, calendar).find(w => w.mode === 'post');
  if (!post || value.asOf < post.start || value.asOf >= post.end) return null;
  let until = post.end;
  const day = Date.parse(date);
  for (let i = 1; i <= 14; i++) {
    const next = calendar.sessionForDate('US', new Date(day + i * dayMs).toISOString().slice(0, 10));
    if (next === undefined) break;
    if (next) { until = next.open; break; }
  }
  return now < until ? until : null;
}
