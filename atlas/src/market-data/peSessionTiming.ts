import type { MarketCalendarStore } from './MarketCalendar';
import { calendarDate, calendarPeriodStart, marketDateTime, type MarketProfile } from './MarketProfile';
import { barEndTime } from './MarketTiming';

export type PeSessionCalendar = Pick<MarketCalendarStore, 'sessionForDate'>;
const DAY = 86400;

/** Close of the month's last trading day, found from the month's end backwards. */
function monthObservationTime(time: number, market: MarketProfile, asOf: number, calendar?: PeSessionCalendar): number {
  if (!Number.isFinite(time)) return NaN;
  const [year, month] = calendarDate(calendarPeriodStart(time, '1M', market), market).split('-').map(Number);
  const weekdays = Array.from({ length: 31 }, (_, i) => new Date(Date.UTC(year!, month!, -i)))
    .filter(day => day.getUTCMonth() === month! - 1 && day.getUTCDay() % 6 !== 0)
    .map(day => day.toISOString().slice(0, 10));
  for (const [i, day] of weekdays.entries()) {
    const session = calendar?.sessionForDate(market.market, day);
    if (session === null) continue;
    if (session) return Math.min(session.close, asOf);
    // No verified US close: the start of the weekday before is a conservative lower bound,
    // since a holiday can take the month's last weekday but not the last two.
    return Math.min(market.market === 'US' ? Date.parse(weekdays[i + 1] ?? day) / 1000
      : marketDateTime(day, market.sessionCloseMinutes, market), asOf);
  }
  return NaN;
}

/** Publication cutoff for a traded bar, bounded by the actual available price data. */
export function peObservationTime(
  time: number, timeframe: '1D' | '1W' | '1M', market: MarketProfile, asOf: number, calendar?: PeSessionCalendar,
): number {
  if (timeframe === '1M') return monthObservationTime(time, market, asOf, calendar);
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
