import type { Bar, Quote } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { formatDateTime } from './format';
import { watchlistPrint } from './watchlistSession';

export function tradingDayLabel(day: string, market: 'US' | 'TW') {
  return day.slice(5).replace('-', '/') + (market === 'US' ? ' 紐約交易日' : ' 台北交易日');
}

/** A forming daily bar is not a close; no minute amount is inferred from its timestamp. */
export function watchlistCompletedBars(bars: readonly Bar[], symbol: string, now: number, usOpen: boolean) {
  const profile = getMarketProfile(symbol);
  if (profile.market !== 'US' || !usOpen) return bars;
  const day = sessionDate(now, profile);
  return bars.filter(bar => calendarDate(bar.time, profile) < day);
}

export function watchlistRegularPrice(symbol: string, quote: Quote | undefined, now: number, dailyBar: Bar['time'] | undefined,
  usOpen: boolean, previousClose: number | null) {
  if (!usOpen || quote?.dataState === 'simulated' || getMarketProfile(symbol).market !== 'US') return null;
  const print = watchlistPrint(symbol, quote, now, dailyBar);
  if (!print || print.day !== sessionDate(now, getMarketProfile(symbol)) || print.time >= print.close) return null;
  return {
    ...print,
    changePct: previousClose !== null && previousClose > 0 ? (print.price / previousClose - 1) * 100
      : quote?.price === print.price && Number.isFinite(quote.changePercent) ? quote.changePercent : null,
    timeLabel: formatDateTime(print.time).slice(5) + ' 台北',
  };
}
