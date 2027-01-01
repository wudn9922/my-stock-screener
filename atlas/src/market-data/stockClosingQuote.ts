import { marketCalendar, type CalendarSession } from './MarketCalendar';
import type { BarResult, Quote, Timeframe } from './MarketDataProvider';
import { calendarDate, getMarketProfile, isIndexSymbol, marketDateTime, sessionDate, type MarketProfile } from './MarketProfile';

/** Continuous trading stops at 13:25, so the only trade right after 13:30 is the closing auction. The
 * exchange stamps it 13:30:00; Yahoo stamps when it was matched, up to 40 seconds later. */
const CLOSING_PRINT_SECONDS = 60;

/** A vendor daily-bucket stamp alone is not a closing print. */
export function atTaiwanClose(quote: Pick<Quote, 'asOf' | 'dailyBucketTime'> | null | undefined, close: number) {
  return !!quote && quote.asOf >= close && quote.asOf < close + CLOSING_PRINT_SECONDS && !quote.dailyBucketTime;
}

/** A stock without a closing-auction trade closes at its last earlier trade. Only the official
 * daily row of the same session, already in the archive, proves that price. */
export function archivedTaiwanClose(series: Pick<BarResult, 'archive' | 'bars'> | null | undefined,
  quote: Pick<Quote, 'asOf' | 'price' | 'dailyBucketTime'> | null | undefined, profile: MarketProfile) {
  if (profile.market !== 'TW' || !quote) return false;
  const day = calendarDate(quote.asOf, profile), bar = series?.bars.at(-1);
  return !!series?.archive && series.archive.status !== 'split' && series.archive.lastDate === day && !!bar
    && !quote.dailyBucketTime && Math.abs(quote.price - bar.close) < 0.005;
}

/** Prefer a certified auction even if a later packet carries an after-hours timestamp. */
export function newestStockQuote(feed: Quote | null | undefined, fallback: Quote | null | undefined, close?: number | null) {
  if (close != null && feed && atTaiwanClose(feed, close)) return feed;
  if (close != null && fallback && atTaiwanClose(fallback, close)) return fallback;
  return feed && (!fallback || feed.asOf >= fallback.asOf) ? feed : fallback ?? null;
}

/** Expected regular close only after a real Taiwan session has ended. */
export function taiwanCloseDue(profile: MarketProfile, now: number, session?: CalendarSession | null) {
  if (profile.market !== 'TW' || session === null) return null;
  const day = calendarDate(now, profile);
  if (!session && [0, 6].includes(new Date(day).getUTCDay())) return null;
  const close = session?.close ?? marketDateTime(day, profile.sessionCloseMinutes, profile);
  return now >= close ? close : null;
}

/** True only when the calendar proves the market is closed and no finished session is newer than
 * the archived one. The price on screen is then the latest there is, quote feed or not. */
export function archiveHasLatestClose(lastDate: string, profile: MarketProfile, now: number,
  calendar: Pick<typeof marketCalendar, 'recentSessions' | 'sessionForDate'> = marketCalendar) {
  const recent = calendar.recentSessions(profile.market, calendarDate(now, profile), 2, new Set())
    .map(day => ({ day, session: calendar.sessionForDate(profile.market, day) }));
  if (!recent.length || recent.some(({ session }) => session && session.open <= now && now < session.close)) return false;
  const finished = recent.filter(({ session }) => session && session.close <= now).at(-1);
  return !!finished && lastDate >= finished.day;
}

export function waitingForStockClose(quote: Pick<Quote, 'asOf' | 'dailyBucketTime'> | null, profile: MarketProfile, now: number, session?: CalendarSession | null) {
  const close = taiwanCloseDue(profile, now, session);
  return close !== null && !atTaiwanClose(quote, close);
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

/** Use the chart's comparison basis only when the headline is the same
 * observation: a regular daily candle, the same local date and the same
 * price. Different live quotes and longer chart periods remain separate. */
export function matchingDailyPreviousClose(symbol: string, tf: Timeframe, series: BarResult | null,
  quote: Pick<Quote, 'symbol' | 'price' | 'asOf'> | null): number | null {
  if (tf !== '1D' || !series || series.session !== 'regular' || quote?.symbol !== symbol) return null;
  const bar = series.bars.at(-1), previous = series.bars.at(-2);
  if (!bar || !previous || !Number.isFinite(quote.price) || !Number.isFinite(bar.close)
    || !Number.isFinite(previous.close) || previous.close <= 0 || Math.abs(bar.close - quote.price) > 1e-8) return null;
  const market = getMarketProfile(symbol);
  return calendarDate(bar.time, market) === calendarDate(quote.asOf, market) ? previous.close : null;
}

/** Display-only reading. Never feeds an estimate, historical profile or comparison with another feed. */
export interface DailyClosingVolume { date: string; shares: number | null }
export function chartClosingVolume(symbol: string, daily: BarResult | null, now: number, provisional: boolean,
  calendar: Pick<typeof marketCalendar, 'sessionForDate'> = marketCalendar): DailyClosingVolume | undefined {
  const profile = getMarketProfile(symbol), date = sessionDate(now, profile);
  const session = calendar.sessionForDate(profile.market, date);
  if (session === null || (!session && [0, 6].includes(new Date(date + 'T12:00:00Z').getUTCDay()))
    || daily?.closedSessions?.includes(date)) return undefined;
  const close = session?.close ?? marketDateTime(date, profile.sessionCloseMinutes, profile);
  if (now < close) return undefined;
  const unavailable = { date, shares: null };
  const bar = daily?.bars.at(-1);
  if (!daily || !bar || provisional || daily.dataState === 'simulated' || daily.session !== 'regular'
    || daily.sourceStale || daily.cacheStatus === 'stale' || calendarDate(bar.time, profile) !== date
    || bar.volumeUnknown || bar.volumeSuspect || daily.missingVolumeAt?.includes(bar.time)
    || daily.volumeConflictDates?.includes(date) || !Number.isFinite(bar.volume) || bar.volume < 0) return unavailable;
  // A late download of an intraday snapshot does not certify the closing volume.
  const archived = daily.archive && daily.archive.status !== 'split' && daily.archive.lastDate === date;
  const q = daily.quote;
  const print = q?.regularSessionPrint ?? (!q?.dailyBucketTime ? q : undefined);
  const closingPrint = q?.symbol === symbol && print && print.asOf >= close && print.asOf <= Math.min(now, close + 900)
    && Math.abs(bar.close - print.price) < 0.005 && (daily.asOf ?? 0) >= close;
  return archived || closingPrint ? { date, shares: bar.volume } : unavailable;
}
