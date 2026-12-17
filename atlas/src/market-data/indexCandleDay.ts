import { foreignIndexDailyDate, foreignIndexPrintDate, indexZone } from './foreignIndex';
import type { Quote, Timeframe } from './MarketDataProvider';
import { calendarDate, getMarketProfile, isIndexSymbol, sessionDate, TAIWAN_INDEX_EXCHANGES } from './MarketProfile';

/** A daily candle's session is its own exchange date, never the independently timed quote's date. */
export function indexCandleDay(symbol: string, timeframe: Timeframe, time?: number): string | null {
  return timeframe === '1D' && Object.hasOwn(TAIWAN_INDEX_EXCHANGES, symbol)
    && time != null && Number.isFinite(time) && time > 0 ? calendarDate(time, getMarketProfile(symbol)) : null;
}

export function pendingIndexCandleDay(symbol: string, timeframe: Timeframe, lastBarTime?: number, quote?: Quote | null): string | null {
  if (!quote || quote.symbol !== symbol || quote.dataState === 'simulated') return null;
  if (timeframe === '1D' && indexZone(symbol)) {
    const last = foreignIndexDailyDate(symbol, lastBarTime);
    const quoted = foreignIndexPrintDate(symbol, quote.indexObservation);
    return last && quoted && quoted > last ? quoted : null;
  }
  const last = indexCandleDay(symbol, timeframe, lastBarTime);
  const quoted = indexCandleDay(symbol, timeframe, quote.asOf);
  return last && quoted && quoted > last ? quoted : null;
}

/** Daily equity buckets carry a trading-date key; a quote is a New York instant. */
export function usStockCandleGap(symbol: string, timeframe: Timeframe, lastBarTime?: number, quote?: Quote | null):
  { candleDay: string; quoteDay: string } | null {
  const market = getMarketProfile(symbol);
  if (timeframe !== '1D' || market.market !== 'US' || isIndexSymbol(symbol) ||
      !quote || quote.symbol !== symbol || quote.dataState === 'simulated' ||
      lastBarTime == null || !Number.isFinite(lastBarTime) || lastBarTime <= 0 ||
      !Number.isFinite(quote.asOf) || quote.asOf <= 0) return null;
  const candleDay = calendarDate(lastBarTime, market);
  const quoteDay = sessionDate(quote.asOf, market);
  return quoteDay > candleDay ? { candleDay, quoteDay } : null;
}
