import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';
import { getMarketProfile, sessionDate } from './MarketProfile';

const us = getMarketProfile();
type Calendar = Pick<MarketCalendarStore, 'sessionForDate'>;
const dateOffset = (date: string, days: number) =>
  new Date(Date.parse(date) + days * 86400000).toISOString().slice(0, 10);

/** The calendar owns holidays, DST and early closes. Do not guess if outside its coverage. */
export function extendedQuoteWindow(now: number, calendar: Calendar = marketCalendar) {
  const date = sessionDate(now, us);
  const today = calendar.sessionForDate('US', date);
  if (today === undefined) return;
  let lastDate = date, last = today;
  while (!last || last.close > now) {
    lastDate = dateOffset(lastDate, -1);
    const prior = calendar.sessionForDate('US', lastDate);
    if (prior === undefined) return;
    last = prior;
  }
  return { date, today, lastDate, lastClose: last.close };
}

export function inExtendedQuoteWindow(mode: 'pre' | 'post', stamp: number, now: number,
  window: ReturnType<typeof extendedQuoteWindow>): boolean {
  if (!window || !Number.isFinite(stamp) || stamp < window.lastClose) return false;
  const day = sessionDate(stamp, us);
  return mode === 'post' ? day === window.lastDate
    : !!window.today && day === window.date && stamp > window.lastClose && now < window.today.open && stamp < window.today.open;
}

// One calendar clock across visible rows and chart, independently of quote traffic.
// Wake at an actual exchange boundary, not on a fixed weekday schedule.
const listeners = new Set<() => void>();
let version = 0, generation = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
export const extendedCalendarVersion = () => version;
async function tick() {
  const token = ++generation;
  await marketCalendar.ensure(Date.now());
  if (token !== generation || !listeners.size) return;
  version++;
  for (const listener of listeners) listener();
  const now = Date.now(), seconds = now / 1000;
  // Re-read the shared calendar on its UTC-day boundary, including on closed days.
  let next = (Math.floor(now / 86400000) + 1) * 86400000;
  const date = sessionDate(seconds, us);
  for (const tradingDate of [date, dateOffset(date, 1)]) {
    const session = marketCalendar.sessionForDate('US', tradingDate);
    if (!session) continue;
    for (const boundary of [session.open, session.close]) {
      if (boundary > seconds) next = Math.min(next, boundary * 1000);
    }
  }
  timer = setTimeout(() => { void tick(); }, Math.max(1, next - Date.now()));
}
export function subscribeExtendedCalendar(listener: () => void): () => void {
  listeners.add(listener);
  if (listeners.size === 1) void tick();
  return () => {
    listeners.delete(listener);
    if (!listeners.size) { ++generation; clearTimeout(timer); }
  };
}
