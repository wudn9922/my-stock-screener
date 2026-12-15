import type { Bar, BarResult, Quote } from '../market-data/MarketDataProvider';
import { getMarketProfile, marketDateTime, sessionDate } from '../market-data/MarketProfile';
import { marketCalendar, type MarketCalendarStore } from '../market-data/MarketCalendar';
import { yahooOrigin } from '../market-data/YahooSource';
import { TWSE_MIS_SOURCE } from '../market-data/YahooNormalizer';

export interface Sample {
  time: number;
  price: number;
}
interface Bounds {
  day: string;
  open: number;
  close: number;
}

/** Not the daily candle timestamp: require an actual, identified regular-session price print. */
export function watchlistPrint(symbol: string, quote: Quote | undefined, now: number, dailyBarTime?: number) {
  if (!quote || quote.symbol !== symbol || quote.cacheStatus === 'stale') return null;
  const profile = getMarketProfile(symbol);
  // In a Yahoo daily batch the normalizer falls back to the bucket timestamp when metadata is absent.
  // A later, same-session asOf is therefore a source print, not an update inferred from wall time.
  const twYahooPrint =
    profile.market === 'TW' &&
    quote.dataState === 'delayed' &&
    yahooOrigin(quote.source ?? '') &&
    dailyBarTime !== undefined &&
    quote.asOf > dailyBarTime &&
    sessionDate(quote.asOf, profile) === sessionDate(dailyBarTime, profile);
  const trade =
    profile.market === 'US'
      ? quote.regularSessionPrint
      : (quote.dataState === 'live' && quote.source?.includes(TWSE_MIS_SOURCE)) || twYahooPrint
        ? quote
        : undefined;
  if (
    !trade ||
    !Number.isFinite(trade.price) ||
    trade.price <= 0 ||
    !Number.isSafeInteger(trade.asOf) ||
    trade.asOf > now ||
    now - trade.asOf > 7 * 86400
  )
    return null;
  const day = sessionDate(trade.asOf, profile),
    session = marketCalendar.sessionForDate(profile.market, day);
  const today = sessionDate(now, profile),
    todaySession = marketCalendar.sessionForDate(profile.market, today);
  if (day !== today && todaySession && now >= todaySession.open) return null;
  const weekday = new Date(day + 'T12:00:00Z').getUTCDay();
  if (session === null || weekday === 0 || weekday === 6) return null;
  const open = session?.open ?? marketDateTime(day, profile.sessionOpenMinutes, profile);
  const close = session?.close ?? marketDateTime(day, profile.sessionCloseMinutes, profile);
  if (trade.asOf < open || trade.asOf > close) return null;
  return { day, open, close, time: trade.asOf, price: trade.price };
}

type SessionClock = Pick<MarketCalendarStore, 'sessionForDate'>;
const LATE_CLOSE_WINDOW = 5 * 60;
const USD_CLOSE_TOLERANCE = 0.005;

/** A regular close timestamp just after the bell identifies the session, but is not a timed trade. */
export function watchlistClosePublication(symbol: string, quote: Quote | undefined, now: number,
  dailyBar: Pick<Bar, 'time' | 'close'> | undefined, calendar: SessionClock = marketCalendar) {
  const profile = getMarketProfile(symbol);
  const regular = quote?.regularSessionPrint;
  if (profile.market !== 'US' || !quote || quote.symbol !== symbol || !regular || !dailyBar
    || quote.market?.market !== 'US' || quote.market.currency !== 'USD'
    || quote.market.timezone !== profile.timezone || quote.dataState !== 'delayed'
    || quote.cacheStatus === 'stale' || !yahooOrigin(quote.source ?? '')
    || !Number.isSafeInteger(regular.asOf) || regular.asOf !== quote.asOf
    || regular.asOf > now || now - regular.asOf > 7 * 86400
    || !Number.isFinite(regular.price) || regular.price <= 0
    || !Number.isSafeInteger(dailyBar.time) || !Number.isFinite(dailyBar.close) || Math.abs(dailyBar.close - regular.price) >= USD_CLOSE_TOLERANCE
    || Object.values(quote.extended ?? {}).some(print => print?.asOf === regular.asOf)) return null;
  const day = sessionDate(regular.asOf, profile);
  if (sessionDate(dailyBar.time, profile) !== day) return null;
  const session = calendar.sessionForDate('US', day);
  // Late publication requires the actual exchange calendar, including early closes.
  if (!session || regular.asOf <= session.close || regular.asOf - session.close > LATE_CLOSE_WINDOW
    || dailyBar.time < session.open || dailyBar.time > session.close) return null;
  const today = sessionDate(now, profile);
  const todaySession = calendar.sessionForDate('US', today);
  if (day !== today && (todaySession === undefined || todaySession && now >= todaySession.open)) return null;
  return { day, open: session.open, close: session.close, reportedAt: regular.asOf };
}

/** Draw only genuine native trading buckets; the late metadata never furnishes a chart point. */
export function confirmedRegularSessionPoints(symbol: string, result: BarResult, bounds: Bounds, now: number): Sample[] {
  const identity = result.yahooRegular5mIdentity;
  if (identity?.symbol !== symbol || identity.currency !== 'USD' || identity.timezone !== 'America/New_York'
    || result.market?.market !== 'US' || result.market.currency !== 'USD'
    || result.session !== 'regular' || result.dataState !== 'delayed'
    || (result.asOf !== undefined && (!Number.isFinite(result.asOf) || result.asOf > now))
    || !yahooOrigin(result.source) || result.cacheStatus === 'stale' || result.sourceStale) return [];
  const points = sessionSeed(result.bars, bounds, now);
  return points.length > 1 && points.at(-1)?.time === bounds.close ? points : [];
}

/** Five-minute bar times are starts; place the witnessed close at the bucket end, not five minutes early. */
export function sessionSeed(bars: readonly Bar[], bounds: Bounds, through: number): Sample[] {
  return bars
    .filter(
      (b) =>
        b.time >= bounds.open &&
        b.time < bounds.close &&
        (b.time - bounds.open) % 300 === 0 &&
        b.time + 300 <= through &&
        b.volume > 0 &&
        !b.volumeUnknown &&
        Number.isFinite(b.close) &&
        b.close > 0,
    )
    .map((b) => ({ time: Math.min(b.time + 300, bounds.close), price: b.close }));
}

export function sessionPath(seed: readonly Sample[], prints: readonly Sample[], bounds: Bounds) {
  const points = [
    ...new Map(
      [...seed, ...prints]
        .filter((p) => p.time >= bounds.open && p.time <= bounds.close)
        .map((p) => [p.time, p]),
    ).values(),
  ].sort((a, b) => a.time - b.time);
  const prices = points.map((p) => p.price),
    lo = Math.min(...prices),
    hi = Math.max(...prices);
  const xy = points.map((p) =>
    [
      (72 * (p.time - bounds.open)) / (bounds.close - bounds.open),
      hi > lo ? 22 - (20 * (p.price - lo)) / (hi - lo) : 12,
    ].map((n) => n.toFixed(2)),
  );
  return {
    line: xy.map((pair) => pair.join(',')).join(' '),
    last: xy.at(-1),
    trend: (prices.at(-1) ?? 0) - (prices[0] ?? 0),
  };
}

/** Cold history only; minute refreshes reuse the existing visible-row quote batch.
 * Limit simultaneous 5m history reads independently of the quote batch. Canceled rows never start. */
let reading = 0;
const queue: (() => void)[] = [];
export function queueSessionSeed(work: () => Promise<void>, signal: AbortSignal) {
  const run = () => {
    if (signal.aborted) {
      queue.shift()?.();
      return;
    }
    reading++;
    void work()
      .catch(() => undefined)
      .finally(() => {
        reading--;
        queue.shift()?.();
      });
  };
  if (reading < 2) run();
  else queue.push(run);
}
