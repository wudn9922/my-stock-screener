import { marketCalendar } from '../../market-data/MarketCalendar';
import type { BarResult } from '../../market-data/MarketDataProvider';
import { calendarDate, calendarPeriodStart, marketDateTime, sessionDate, type MarketProfile } from '../../market-data/MarketProfile';
import type { CurrentPe } from '../../fundamentals/peRiver';

export interface WeeklyPeQuote {
  time: number;
  /** The actual session supplying the price, never the time the file was fetched. */
  date: string | null;
  week: string;
  completed: boolean;
}

const laterDay = (date: string, count: number) => new Date(Date.parse(date) + count * 86_400_000).toISOString().slice(0, 10);
const validDay = (date: string) => /^\d{4}-\d{2}-\d{2}$/.test(date) && Number.isFinite(Date.parse(date)) && laterDay(date, 0) === date;
const dateText = (date: string) => date.replaceAll('-', '/');

export function weeklyPeQuote(result: BarResult, market: MarketProfile): WeeklyPeQuote | undefined {
  const bar = result.bars.at(-1);
  if (!bar) return undefined;
  const period = calendarPeriodStart(bar.time, '1W', market);
  const week = calendarDate(period, market);
  const friday = laterDay(week, 4);
  const belongs = (day: string) => validDay(day) && day >= week && day <= friday;
  const quoted = result.quote && !result.quote.researchSession ? result.quote : undefined;
  const trade = quoted?.regularSessionPrint ?? quoted;
  const tradeDay = trade?.asOf && Number.isFinite(trade.asOf) ? sessionDate(trade.asOf, market) : null;
  const quoteMatches = trade && tradeDay && belongs(tradeDay) && trade.price === bar.close;
  const archived = result.archive && (result.archive.status === 'archive' || result.archive.status === 'unavailable')
    && belongs(result.archive.lastDate) ? result.archive.lastDate : null;
  const rebuilt = result.normalization?.currentPeriod;
  const daily = rebuilt?.timeframe === '1W' && rebuilt.periodStart === period && Number.isFinite(rebuilt.lastDailyTime)
    ? calendarDate(rebuilt.lastDailyTime, market) : null;
  const date = archived ?? (daily && belongs(daily) ? daily : quoteMatches ? tradeDay : null);
  if (!date) return { time: bar.time, date: null, week, completed: false };

  const session = marketCalendar.sessionForDate(market.market, date);
  const at = session?.close ?? marketDateTime(date, market.sessionCloseMinutes, market);
  const verifiedClose = archived !== null || (quoteMatches && tradeDay === date && trade.asOf >= at);
  // If a holiday shortened the week, use only an already verified calendar, not a guessed session ending.
  let restClosed = date === friday;
  if (!restClosed) {
    restClosed = true;
    for (let next = laterDay(date, 1); next <= friday; next = laterDay(next, 1)) {
      if (marketCalendar.sessionForDate(market.market, next) !== null) { restClosed = false; break; }
    }
  }
  return { time: bar.time, date, week, completed: Boolean(verifiedClose && restClosed) };
}

export function weeklyPeBasis(current: CurrentPe, quote?: WeeklyPeQuote): string {
  const suitable = quote?.time === current.time ? quote : undefined;
  const date = suitable?.date ? dateText(suitable.date) : null;
  const rate = date
    ? `${date} ${suitable?.completed ? '週收盤' : '週 K 暫值'}`
    : suitable ? `${dateText(suitable.week)} 當週 · 收盤日未確認` : '週 K · 收盤日未確認';
  return `${rate} · ${current.basis === 'ttm' ? '近四季' : '年度'} EPS ${current.eps.toFixed(2)}`;
}
