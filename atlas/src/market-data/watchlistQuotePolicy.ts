import { inRegularSession } from './LiveQuotes';
import { indexZone } from './foreignIndex';
import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';
import { calendarDate, getMarketProfile, sessionDate } from './MarketProfile';
import type { Bar, Quote } from './MarketDataProvider';
import { quoteStatus } from './quoteStatus';

type Calendar = Pick<MarketCalendarStore, 'recentSessions' | 'sessionForDate'>;
const noClosures = new Set<string>();
export type WatchlistMarketCutoff = {
  lastCompletedDay: string;
  lastCompletedClose: number;
  oldestVisibleDay?: string;
};

/** Compare against completed exchange sessions, including holidays and early closes. */
export function watchlistMarketCutoff(market: 'TW' | 'US', now: number, calendar: Calendar = marketCalendar): WatchlistMarketCutoff | undefined {
  const profile = getMarketProfile(market === 'TW' ? '2330.TW' : 'AAPL');
  const today = sessionDate(now / 1000, profile);
  const completed = calendar.recentSessions(market, today, 3, noClosures).flatMap(day => {
    const session = calendar.sessionForDate(market, day);
    return session && session.close <= now / 1000 ? [{ day, close: session.close }] : [];
  });
  const latest = completed.at(-1);
  if (!latest) return;
  return { lastCompletedDay: latest.day, lastCompletedClose: latest.close, oldestVisibleDay: completed.at(-2)?.day };
}

export function watchlistDailyIsStale(day: string | null | undefined, cutoff: WatchlistMarketCutoff | undefined): boolean {
  return !!day && !!cutoff?.oldestVisibleDay && day < cutoff.oldestVisibleDay;
}

/** The end of a New York date's daily bar is not proof of an individual trade time. */
export function watchlistQuoteStatus(symbol: string, quote: Quote | undefined, bar: Pick<Bar, 'time'> | undefined,
  receivedAt: number, now = Date.now(), calendar: Calendar = marketCalendar): string {
  const profile = getMarketProfile(symbol);
  if (profile.market !== 'US' || indexZone(symbol) || quote?.dataState === 'simulated' || inRegularSession(profile, now, 0))
    // This toolbar timestamps a multi-symbol batch, not one stock's price.
    return quoteStatus(symbol, quote, receivedAt, now, 'batch');
  if (!bar || !Number.isFinite(bar.time) || bar.time > now / 1000 || quote?.cacheStatus === 'stale') return '已收盤';
  const day = calendarDate(bar.time, profile);
  const session = calendar.sessionForDate('US', day);
  if (!session || now < session.close * 1000 || watchlistDailyIsStale(day, watchlistMarketCutoff('US', now, calendar))) return '已收盤';
  return `已收盤 · ${day.slice(5).replace('-', '/')} 收盤（紐約）`;
}
