import type { Bar, Timeframe } from '../market-data/MarketDataProvider';
import { intervalSeconds } from '../market-data/Timeframes';
import { calendarDate, calendarPeriodStart, marketDateTime, sessionDate, type MarketProfile } from '../market-data/MarketProfile';
import type { CalendarSession } from '../market-data/MarketCalendar';

/** Treat an absent expected bar as a break in observation, not as a price or MA of zero.
 * Outside the exchange calendar's coverage, unknown weekday closures are conservatively gaps.
 */
export function maReturnGaps(
  bars: readonly Pick<Bar, 'time'>[],
  timeframe: Timeframe,
  market: MarketProfile,
  closedDates: ReadonlySet<string> = new Set(),
  sessionAt: (date: string) => CalendarSession | null | undefined = () => undefined,
): Set<number> {
  function noMissingSessions(from: string, to: string) {
    const start = Date.parse(from + 'T00:00:00Z'), end = Date.parse(to + 'T00:00:00Z');
    if (!(end > start)) return false;
    for (let stamp = start + 86400000; stamp < end; stamp += 86400000) {
      const date = new Date(stamp).toISOString().slice(0, 10);
      if (closedDates.has(date)) continue;
      const session = sessionAt(date);
      if (session === null) continue;
      if (session !== undefined || ![0, 6].includes(new Date(stamp).getUTCDay())) return false;
    }
    return true;
  }
  function contiguous(previous: number, next: number) {
    if (!(next > previous)) return false;
    if (timeframe === '1W') return calendarPeriodStart(next, '1W', market) - calendarPeriodStart(previous, '1W', market) === 604800;
    if (timeframe === '1M') {
      const month = (t: number) => {
        const [y, m] = calendarDate(t, market).split('-').map(Number);
        return y * 12 + m;
      };
      return month(next) - month(previous) === 1;
    }
    if (timeframe === '1D') return noMissingSessions(calendarDate(previous, market), calendarDate(next, market));
    const from = sessionDate(previous, market), to = sessionDate(next, market);
    if (from === to) return next - previous === intervalSeconds[timeframe];
    if (!noMissingSessions(from, to)) return false;
    const prevSession = sessionAt(from), nextSession = sessionAt(to);
    if (prevSession === null || nextSession === null) return false;
    const end = prevSession?.close ?? marketDateTime(from, market.sessionCloseMinutes, market);
    const start = nextSession?.open ?? marketDateTime(to, market.sessionOpenMinutes, market);
    return previous < end && previous + intervalSeconds[timeframe] >= end && next === start;
  }
  const gaps = new Set<number>();
  for (let i = 1; i < bars.length; i++) {
    if (!contiguous(bars[i - 1].time, bars[i].time)) gaps.add(bars[i].time);
  }
  return gaps;
}
