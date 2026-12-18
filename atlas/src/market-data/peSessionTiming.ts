import type { MarketCalendarStore } from './MarketCalendar';
import { calendarDate, calendarPeriodStart, type MarketProfile } from './MarketProfile';
import { barEndTime } from './MarketTiming';

export type PeSessionCalendar = Pick<MarketCalendarStore, 'sessionForDate'>;
const DAY = 86400;

/** Publication cutoff for a traded bar, bounded by the actual available price data. */
export function peObservationTime(
  time: number, timeframe: '1D' | '1W', market: MarketProfile, asOf: number, calendar?: PeSessionCalendar,
): number {
  if (market.market !== 'US') return Math.min(barEndTime(time, timeframe, market), asOf);
  if (!Number.isFinite(time)) return NaN;
  const start = timeframe === '1D'
    ? Math.floor(time / DAY) * DAY
    : calendarPeriodStart(time, '1W', market);
  let lastClose: number | undefined;
  for (let i = 0; i < (timeframe === '1D' ? 1 : 5); i++) {
    const day = calendarDate(start + i * DAY, market);
    const session = calendar?.sessionForDate('US', day);
    // Without a verified close, never guess 16:00 or a Friday close. Period
    // start is a conservative lower bound, not a claimed trading instant.
    if (session === undefined) return Math.min(start, asOf);
    if (session !== null) lastClose = session.close;
  }
  return lastClose === undefined ? NaN : Math.min(lastClose, asOf);
}
