import type { Bar, BarResult, Quote, Timeframe } from '../market-data/MarketDataProvider';
import { getMarketProfile, marketDateTime, sessionDate, US_SYMBOL_REGEX } from '../market-data/MarketProfile';
import { worldAssetFor } from '../market-data/worldAssets';

export function usFiveMinuteReadout(symbol: string, timeframe: Timeframe) {
  return timeframe === '5m' && US_SYMBOL_REGEX.test(symbol) && !worldAssetFor(symbol);
}

export function latestTradedReadout(bars: readonly Bar[], scoped: boolean, unknownVolumeTimes?: readonly number[]): Bar | undefined {
  const last = bars.at(-1);
  if (!scoped || !last || last.volume !== 0 || last.volumeSuspect || unknownVolumeTimes?.includes(last.time)
    || last.open !== last.close || last.high !== last.close || last.low !== last.close) return last;
  const market = getMarketProfile();
  const date = sessionDate(last.time, market);
  // Do not take yesterday's trade for today's chart or infer volume for the flat row.
  for (let index = bars.length - 2; index >= 0; index--) {
    const bar = bars[index]!;
    if (sessionDate(bar.time, market) !== date) break;
    if (bar.volume > 0) return bar;
  }
  return last;
}

export function alignedRegularQuote(symbol: string, timeframe: Timeframe, result: BarResult | null,
  quote: Quote | null, now: number): { price: number; asOf: number } | null {
  if (!usFiveMinuteReadout(symbol, timeframe) || !result || !quote || quote.symbol !== symbol
    || quote.dataState === 'simulated' || result.dataState === 'simulated' || result.session !== 'regular') return null;
  const tail = result.bars.at(-1);
  const print = quote.regularSessionPrint
    ?? (result.intradayQuoteObservation?.time === quote.asOf && result.intradayQuoteObservation.price === quote.price
      ? { price: quote.price, asOf: quote.asOf } : undefined);
  if (!tail || !print || print.price !== quote.price || print.asOf !== quote.asOf
    || !Number.isFinite(print.price) || print.price <= 0
    || print.asOf < tail.time || print.asOf > tail.time + 600
    || print.asOf > now || now - print.asOf > 1200) return null;
  const market = getMarketProfile(symbol);
  const date = sessionDate(tail.time, market);
  if (sessionDate(print.asOf, market) !== date || print.asOf > marketDateTime(date, market.sessionCloseMinutes, market)) return null;
  return print;
}
