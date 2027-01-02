import type { CorporateEvent, CorporateEventsResult, MarketDataProvider } from './MarketDataProvider';
import { calendarDate, getMarketProfile, isIndexSymbol, sessionDate } from './MarketProfile';
import { worldAssetFor } from './worldAssets';

/** Private provider receipt. In particular, an unavailable read is NOT proof of zero cash events. */
export type DividendReceipt = { symbol: string; result: CorporateEventsResult };
export function usesUsDecisionDividends(symbol: string) {
  return getMarketProfile(symbol).market === 'US' && !isIndexSymbol(symbol) && !worldAssetFor(symbol);
}
export async function readDecisionDividends(provider: Pick<MarketDataProvider, 'getCorporateEvents'>, symbol: string, signal: AbortSignal): Promise<DividendReceipt | null> {
  const result = await provider.getCorporateEvents?.(symbol, undefined, signal).catch(() => null);
  return !signal.aborted && result ? { symbol, result } : null;
}
export function confirmedCash(symbol: string, receipt: DividendReceipt | null | undefined, nowMs: number): readonly CorporateEvent[] | null {
  const market = getMarketProfile(symbol), today = sessionDate(nowMs / 1000, market);
  if (!receipt || receipt.symbol !== symbol || receipt.result.status !== 'available') return null;
  const { events, asOf, cacheStatus } = receipt.result;
  if (cacheStatus === 'stale' || !Number.isFinite(asOf) || sessionDate(asOf, market) !== today) return null;
  if (events.some(e => e.symbol !== symbol || !Number.isFinite(e.time) ||
    (e.type === 'dividend' && (!(e.value > 0) || !Number.isFinite(e.value) || (e.currency && e.currency !== 'USD'))))) return null;
  return events.filter(e => e.type === 'dividend' && calendarDate(e.time, market) <= today);
}
