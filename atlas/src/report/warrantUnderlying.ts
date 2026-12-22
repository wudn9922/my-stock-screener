import type { Quote } from '../market-data/MarketDataProvider';
import { marketCalendar } from '../market-data/MarketCalendar';
import { getMarketProfile } from '../market-data/MarketProfile';
import { TWSE_MIS_SOURCE } from '../market-data/YahooNormalizer';
import type { Report } from './schema';
import { warrantDate } from './warrants';

const positive = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n) && n > 0;
export type WarrantPrice = { price: number; day: string; basis: 'quote' | 'closing-print' | 'report-close' | 'archive-close' };

/** A daily candle's time may just be 09:00. It cannot attest to a trade at that time or to a close. */
export function warrantObservedPrice(symbol: string, quote: Quote | null, now: number, completedDay: string | null,
  calendar = marketCalendar): WarrantPrice | null {
  const profile = getMarketProfile(symbol);
  if (profile.market !== 'TW' || !quote || quote.symbol !== symbol || !positive(quote.price) || !positive(quote.asOf)
    || quote.cacheStatus === 'stale' || quote.dataState === 'simulated' || quote.asOf * 1000 > now
    || (quote.retrievedAt !== undefined && quote.asOf > quote.retrievedAt)
    || (quote.market && (quote.market.exchange !== profile.exchange || quote.market.currency !== 'TWD'))) return null;
  const proof = quote.dataState === 'live' && quote.source === TWSE_MIS_SOURCE ||
    quote.regularSessionPrint?.asOf === quote.asOf && quote.regularSessionPrint.price === quote.price;
  if (!proof) return null;
  const day = warrantDate(quote.asOf * 1000), session = calendar.sessionForDate('TW', day);
  if (!session) return null;
  // The closing auction may be stamped seconds late, and an index's final value comes at 13:33 (as taiwanIndexObservation).
  if (day === completedDay && quote.asOf >= session.close && quote.asOf <= session.close + 900)
    return { price: quote.price, day, basis: 'closing-print' };
  // Allow delayed exchange observations, but never an old/open-only daily candle as a current estimate.
  if (day === warrantDate(now) && quote.asOf >= session.open && now < session.close * 1000
    && now - quote.asOf * 1000 <= 20 * 60_000) return { price: quote.price, day, basis: 'quote' };
  return null;
}

/** Use the stock's own date, not the report header, a group date, or a fetch timestamp. */
export function warrantReportClose(report: Report, symbol: string, day: string | null, now: number, calendar = marketCalendar): WarrantPrice | null {
  if (!day || !report.generatedAt || !/(?:Z|[+-]\d{2}:\d{2})$/i.test(report.generatedAt)
    || getMarketProfile(symbol).market !== 'TW') return null;
  const session = calendar.sessionForDate('TW', day), generated = Date.parse(report.generatedAt);
  if (!session || !Number.isFinite(generated) || generated < session.close * 1000 || generated > now) return null;
  const prices = new Set<number>();
  for (const group of report.groups) if (group.market === 'TW')
    for (const row of group.items) if (row.symbol === symbol && row.asOf === day && row.status !== 'failed' && positive(row.close))
      prices.add(row.close);
  for (const market of report.markets) if (market.key === 'tw')
    for (const row of market.indices) if (row.symbol === symbol && row.asOf === day && positive(row.close))
      prices.add(row.close);
  // Repeated consistent copies are normal; don't choose arbitrarily between conflicting closes.
  return prices.size === 1 ? { price: [...prices][0]!, day, basis: 'report-close' } : null;
}
