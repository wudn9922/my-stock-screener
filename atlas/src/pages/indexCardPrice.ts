import type { BarResult } from '../market-data/MarketDataProvider';
import type { LiveDaily } from '../market-data/LiveQuotes';
import { calendarDate, getMarketProfile, marketDateTime } from '../market-data/MarketProfile';
import { foreignIndexDailyDate, foreignIndexPrintDate, indexZone } from '../market-data/foreignIndex';
import { worldClosedIndexQuote } from './worldPerformance';

/** Archive rows have passed the completed-session checks upstream. Neither a
 * same-day forming row nor the HTTP receipt can become the card's close. */
export function archivedIndexCardPrice(symbol: string, reportedDay: string | null | undefined, daily: BarResult | null,
  live?: LiveDaily, now = Date.now() / 1000) {
  const archive = daily?.archive;
  if (!daily || !archive || archive.status === 'split') return null;
  const profile = getMarketProfile(symbol);
  const barDay = (time: number) => foreignIndexDailyDate(symbol, time) ?? calendarDate(time, profile);
  const [previous, last] = daily.bars.filter(bar => barDay(bar.time) <= archive.lastDate).slice(-2);
  if (!last || !previous || !(last.close > 0) || !(previous.close > 0) ||
      !Number.isFinite(last.close) || !Number.isFinite(previous.close)) return null;
  const day = barDay(last.time);
  if (day !== archive.lastDate || day <= barDay(previous.time) || (reportedDay && day < reportedDay)) return null;
  const cutoff = indexZone(symbol) ? Date.parse(day + 'T23:59:59Z') / 1000 : marketDateTime(day, profile.sessionCloseMinutes, profile);
  if (now < cutoff) return null;
  const finalQuote = worldClosedIndexQuote(symbol, day, live, now);
  const quote = live?.quote;
  if (live && quote?.symbol === symbol && quote.dataState !== 'simulated' && quote.price > 0
    && Number.isFinite(quote.price) && Number.isFinite(quote.changePercent) && quote.asOf > 0
    && quote.asOf <= now && quote.asOf <= live.retrievedAt) {
    const quoteDay = foreignIndexPrintDate(symbol, quote.indexObservation) ?? calendarDate(quote.asOf, profile);
    if (quoteDay > day || (finalQuote?.day === day && finalQuote.last === last.close)) return null;
  }
  return { close: last.close, changePct: (last.close / previous.close - 1) * 100, day,
    observation: `收盤 ${day.slice(5).replace('-', '/')}（來源：日 K 封存）` };
}
