import type { Bar, Quote } from '../market-data/MarketDataProvider';
import { getMarketProfile, marketDateTime, sessionDate } from '../market-data/MarketProfile';
import { marketCalendar } from '../market-data/MarketCalendar';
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
