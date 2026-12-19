import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';
import { getMarketProfile, marketDateTime, sessionDate } from './MarketProfile';

const US = getMarketProfile();
const PRE_START_MINUTES = 4 * 60;
const POST_END_MINUTES = 20 * 60;
/** After an early close the post-market session lasts four hours (13:00–17:00). */
const EARLY_POST_SECONDS = 4 * 3600;

export type SessionCalendar = Pick<MarketCalendarStore, 'sessionForDate'>;
export type ExtendedMode = 'pre' | 'post';
export interface ExtendedWindow { mode: ExtendedMode; start: number; end: number }

/**
 * The pre/post windows (Unix seconds, end exclusive) of one New York date. A day the published
 * calendar marks closed (weekend or holiday) has none; outside its coverage weekdays use fixed hours.
 */
export function extendedWindowsFor(date: string, calendar: SessionCalendar = marketCalendar): ExtendedWindow[] {
  const session = calendar.sessionForDate('US', date);
  if (session === null) return [];
  let open: number, close: number, earlyClose = false;
  if (session === undefined) {
    const weekday = new Date(`${date}T12:00:00Z`).getUTCDay();
    if (weekday === 0 || weekday === 6) return [];
    open = marketDateTime(date, US.sessionOpenMinutes, US);
    close = marketDateTime(date, US.sessionCloseMinutes, US);
  } else ({ open, close, earlyClose } = session);
  return [
    { mode: 'pre', start: marketDateTime(date, PRE_START_MINUTES, US), end: open },
    { mode: 'post', start: close, end: earlyClose ? close + EARLY_POST_SECONDS : marketDateTime(date, POST_END_MINUTES, US) },
  ];
}

/** The extended window containing `time` (Unix seconds), or null in the regular session, overnight and on closed days. */
export function extendedWindowAt(time: number, calendar: SessionCalendar = marketCalendar): ExtendedWindow | null {
  if (!Number.isFinite(time)) return null;
  return extendedWindowsFor(sessionDate(time, US), calendar).find((window) => time >= window.start && time < window.end) ?? null;
}
