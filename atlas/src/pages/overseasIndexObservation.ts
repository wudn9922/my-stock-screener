import type { LiveDaily } from '../market-data/LiveQuotes';
import { marketCalendar } from '../market-data/MarketCalendar';
import { calendarDate, getMarketProfile, marketDateTime } from '../market-data/MarketProfile';
import { completedAsiaIndexDay, foreignIndexDailyDate, foreignIndexPrintDate, indexZone, supportsAsiaIndexClose } from '../market-data/foreignIndex';

const taipei = new Intl.DateTimeFormat('zh-TW', {
  timeZone: 'Asia/Taipei', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
const shortDay = (day: string) => day.slice(5).replace('-', '/');

/** Report the measured age of this print, not a generic delay promised by a provider. */
export function regularPrintLag(time: number, retrievedAt: number, open?: number, close?: number): number | null {
  if (!open || !close || time < open || retrievedAt >= close || retrievedAt < time) return null;
  const minutes = Math.floor((retrievedAt - time) / 60);
  return minutes >= 5 ? minutes : null;
}

export function awaitingIndexQuote(symbol: string, reportedDay: string | null | undefined, now: number) {
  if (indexZone(symbol)) return false; // never use the US calendar to determine a foreign venue session
  const profile = getMarketProfile(symbol);
  if (profile.market !== 'US') return false;
  const day = calendarDate(now, profile);
  if (!reportedDay || reportedDay >= day) return false;
  const session = marketCalendar.session(profile, now * 1000);
  if (session === null || [0, 6].includes(new Date(day + 'T00:00:00Z').getUTCDay())) return false;
  return now >= (session?.open ?? marketDateTime(day, profile.sessionOpenMinutes, profile)) &&
    now < (session?.close ?? marketDateTime(day, profile.sessionCloseMinutes, profile));
}

/** The settlement day uses the venue's calendar, while source print time is displayed in Taipei. */
export function overseasIndexObservation(symbol: string, reportedDay?: string | null, live?: LiveDaily, now = Date.now() / 1000) {
  const quote = live?.quote;
  if (!quote) return reportedDay ? `收盤 ${shortDay(reportedDay)}（來源：日報）` : null;
  const profile = getMarketProfile(symbol);
  const venue = indexZone(symbol);
  const time = quote.asOf;
  if (quote.symbol !== symbol || quote.dataState === 'simulated' || !Number.isFinite(time) ||
      time <= 0 || !Number.isFinite(live.retrievedAt) || time > live.retrievedAt || time > now || !Number.isFinite(new Date(time * 1000).getTime())) return '報價時間未確認';
  if (venue ? quote.indexObservation?.asOf !== time : time === live.bars.at(-1)?.time && !quote.regularSessionPrint) {
    const day = foreignIndexDailyDate(symbol, time) ?? calendarDate(time, profile);
    return `日 K 資料日 ${day.replaceAll('-', '/')}`;
  }
  const session = venue ? quote.indexObservation?.regular : marketCalendar.session(profile, time * 1000);
  const rawOpen = session && ('open' in session ? session.open : session.start);
  const rawClose = session && ('close' in session ? session.close : session.end);
  const day = foreignIndexPrintDate(symbol, quote.indexObservation) ?? calendarDate(time, profile);
  // Only use a weekday regular-session fallback when the exchange calendar is not loaded.
  const usFallback = !venue && session === undefined && ![0, 6].includes(new Date(day + 'T00:00:00Z').getUTCDay());
  const open = rawOpen || (usFallback ? marketDateTime(day, profile.sessionOpenMinutes, profile) : undefined);
  const close = rawClose || (usFallback ? marketDateTime(day, profile.sessionCloseMinutes, profile) : undefined);
  const stamp = taipei.format(time * 1000).replace(/[,\s]+/g, ' ') + ' 台北';
  const settled = supportsAsiaIndexClose(symbol)
    ? completedAsiaIndexDay(symbol, quote.indexObservation, time, quote.price, live.bars.at(-1)) === day
    : close && time >= close && time <= close + 900;
  if (settled) return `收盤 ${shortDay(day)}（來源：報價 ${stamp}）`;
  if (open && close && now >= open && now < close && time >= open) {
    const lag = regularPrintLag(time, live.retrievedAt, open, close);
    return `更新於 ${stamp}${lag === null ? '' : ` · 報價落後約 ${lag} 分鐘`}`;
  }
  return `報價 ${stamp}`;
}
