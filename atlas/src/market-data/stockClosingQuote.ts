import type { CalendarSession } from './MarketCalendar';
import type { Quote } from './MarketDataProvider';
import { calendarDate, marketDateTime, type MarketProfile } from './MarketProfile';

/** A cached response arriving later is not a later trade. Prefer the feed on an equal stamp. */
export function newestStockQuote(feed: Quote | null | undefined, fallback: Quote | null | undefined) {
  return feed && (!fallback || feed.asOf >= fallback.asOf) ? feed : fallback ?? null;
}

/** On an actual Taiwan session after regular close, do not call a prior-day print today's close. */
export function waitingForStockClose(quote: Pick<Quote, 'asOf'> | null, profile: MarketProfile, now: number, session?: CalendarSession | null) {
  if (profile.market !== 'TW' || session === null) return false;
  const day = calendarDate(now, profile);
  if (!session && [0, 6].includes(new Date(day).getUTCDay())) return false;
  const close = session?.close ?? marketDateTime(day, profile.sessionCloseMinutes, profile);
  return now >= close && (!quote || quote.asOf < close || quote.asOf > now + 30);
}
