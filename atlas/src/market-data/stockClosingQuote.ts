import { marketCalendar, type CalendarSession } from './MarketCalendar';
import type { BarResult, Quote, Timeframe } from './MarketDataProvider';
import { calendarDate, getMarketProfile, isIndexSymbol, marketDateTime, sessionDate, type MarketProfile } from './MarketProfile';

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

/**
 * A closed chart must use one price basis and one NY session, even while
 * archive/quote requests race. Keep any newer regular quote separate until
 * a real candle for it is available; never turn a print into synthetic OHLC.
 */
export function usDailyClose(symbol: string, tf: Timeframe, series: BarResult, quote: Quote | null | undefined,
  now: number, calendar: Pick<typeof marketCalendar, 'sessionForDate'> = marketCalendar) {
  const profile = getMarketProfile(symbol), bar = series.bars.at(-1);
  if (tf !== '1D' || profile.market !== 'US' || isIndexSymbol(symbol) || !bar
      || !quote || quote.symbol !== symbol || quote.dataState === 'simulated') return null;
  const day = calendarDate(bar.time, profile), session = calendar.sessionForDate('US', day);
  const close = session?.close ?? marketDateTime(day, profile.sessionCloseMinutes, profile);
  if (session === null || close > now) return null;

  const quoteDay = sessionDate(quote.asOf, profile);
  const same = quoteDay === day;
  // A pre-close snapshot of the current session does not certify its final price.
  const settled = series.archive && series.archive.lastDate >= day
    || (series.asOf ?? 0) >= close || (same && quote.asOf >= close);
  if (!settled) return null;
  const previous = series.bars.at(-2);
  const verified = same && quote.asOf >= close && quote.asOf <= close + 900 &&
    Math.abs(quote.price - bar.close) < 0.005;
  const post = quote.extended?.post;
  const headline: Quote = {
    symbol, market: profile, price: bar.close, asOf: close,
    change: previous ? bar.close - previous.close : 0,
    changePercent: previous ? (bar.close / previous.close - 1) * 100 : 0,
    dataState: 'delayed', source: series.source, retrievedAt: series.asOf,
    regularSessionPrint: verified ? quote.regularSessionPrint : undefined,
    extended: { pre: quote.extended?.pre, post: post && sessionDate(post.asOf, profile) === day ? post : undefined },
  };
  return { headline, day, hasPrevious: !!previous };
}
