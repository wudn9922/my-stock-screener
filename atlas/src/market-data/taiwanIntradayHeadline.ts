import type { BarResult, Quote } from './MarketDataProvider';
import { getMarketProfile, marketDateTime, sessionDate } from './MarketProfile';
import { intervalSeconds, type Timeframe } from './Timeframes';
import { isTaiwanNativeInterval } from './taiwanIntradayClock';
import { formatLiveTime } from './LiveQuotes';
import { TWSE_MIS_SOURCE } from './YahooNormalizer';

/** Quote time must come from a corroborated print or validated MIS, never a daily bar. */
function knownTaiwanPrint(quote: Quote): boolean {
  return (quote.retrievedAt === undefined || quote.asOf <= quote.retrievedAt)
    && (quote.regularSessionPrint?.asOf === quote.asOf && quote.regularSessionPrint.price === quote.price ||
      quote.dataState === 'live' && quote.source === TWSE_MIS_SOURCE);
}

export function retainTaiwanPrint(previous: Quote | undefined, incoming: Quote | undefined): Quote | undefined {
  if (!incoming || !knownTaiwanPrint(incoming)) return previous;
  if (!previous || incoming.asOf > previous.asOf ||
    incoming.asOf === previous.asOf && incoming.dataState === 'live' && previous.dataState !== 'live') return incoming;
  return previous;
}

interface TaiwanIntradayHeadline {
  price: number;
  change: number | null;
  changePercent: number | null;
  status: string;
  live: boolean;
  /** The validated print, when it owns the displayed price. */
  tradeQuote?: Quote;
  /** Visual projection only. The providers' OHLCV, alerts and backtests keep raw bars. */
  chart: BarResult;
}

/**
 * A Fugle candle has a bucket start, not a last-print timestamp. The upstream
 * observation (or, on older Edge, receipt) gives a safe upper bound. Prefer the
 * realtime close when the two prints cannot be ordered inside that interval.
 */
export function taiwanIntradayHeadline(symbol: string, tf: Timeframe, series: BarResult | null,
  quotes: readonly (Quote | null | undefined)[]): TaiwanIntradayHeadline | null {
  const market = getMarketProfile(symbol);
  const tail = series?.bars.at(-1);
  if (!tail || series?.realtime?.kind !== 'fugle' || !series.asOf || !isTaiwanNativeInterval(market, tf)) return null;
  const day = sessionDate(tail.time, market);
  const open = marketDateTime(day, market.sessionOpenMinutes, market);
  const close = marketDateTime(day, market.sessionCloseMinutes, market);
  const observedAt = series.realtime.observedAt ?? series.asOf;
  const end = Math.min(tail.time + intervalSeconds[tf], close);
  const quoteList = quotes.filter((quote): quote is Quote => !!quote && quote.symbol === symbol
    && sessionDate(quote.asOf, market) === day && Number.isFinite(quote.price) && quote.price > 0)
    .sort((a, b) => b.asOf - a.asOf);
  const print = quoteList.find(quote => quote.asOf >= open && quote.asOf <= close && knownTaiwanPrint(quote));
  const quoteWins = print && (print.asOf > observedAt || print.asOf >= end && end < close);
  if (quoteWins) {
    const sameBucket = print.asOf >= tail.time && (print.asOf < end || tail.time === close && print.asOf === close);
    const chart = sameBucket && print.price !== tail.close ? {
      ...series,
      source: series.source + ' · 末根收盤採用較新報價',
      bars: [...series.bars.slice(0, -1), {
        ...tail, close: print.price, high: Math.max(tail.high, print.price), low: Math.min(tail.low, print.price),
      }],
    } : series;
    return { price: print.price, change: print.change, changePercent: print.changePercent, live: print.dataState === 'live',
      tradeQuote: print, status: `${print.dataState === 'live' ? '即時報價' : '延遲報價'} · 成交於 ${formatLiveTime(print.asOf * 1000)}`, chart };
  }
  const previous = quoteList.map(quote => quote.price - quote.change).find(value => Number.isFinite(value) && value > 0);
  return { price: tail.close, change: previous === undefined ? null : tail.close - previous,
    changePercent: previous === undefined ? null : (tail.close / previous - 1) * 100,
    live: true, status: `富果即時 K 棒 · 讀取於 ${formatLiveTime(observedAt * 1000)}`, chart: series };
}
