import type { LiveDaily } from '../market-data/LiveQuotes';
import { marketCalendar } from '../market-data/MarketCalendar';
import { calendarDate, getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { foreignIndexDailyDate, foreignIndexPrintDate, indexZone } from '../market-data/foreignIndex';

/** Use the observation's venue date, not the HTTP receipt or a NY date for an overseas index. */
export function indexQuoteDay(symbol: string, live: LiveDaily | undefined, now: number) {
  const q = live?.quote;
  if (!live || live.symbol !== symbol || !q || q.symbol !== symbol || q.dataState === 'simulated' ||
      !Number.isFinite(q.price) || q.price <= 0 || !Number.isFinite(q.changePercent) ||
      !Number.isFinite(q.asOf) || q.asOf <= 0 || !Number.isFinite(live.retrievedAt) ||
      q.asOf > live.retrievedAt || live.retrievedAt > now || !Number.isFinite(new Date(q.asOf * 1000).getTime())) return null;
  const profile = getMarketProfile(symbol);
  const dailyBucket = q.asOf === live.bars.at(-1)?.time && !q.regularSessionPrint;
  return (q.indexObservation?.asOf === q.asOf && foreignIndexPrintDate(symbol, q.indexObservation)) ||
    foreignIndexDailyDate(symbol, q.asOf) || (dailyBucket ? calendarDate(q.asOf, profile) : sessionDate(q.asOf, profile));
}

/** Label the price's exchange-local time, never the request's receipt time. */
export function overseasIndexObservation(symbol: string, reportedDay?: string | null, live?: LiveDaily, now = Date.now() / 1000) {
  const quote = live?.quote;
  if (!quote) return reportedDay ? `報告資料日 ${reportedDay.replaceAll('-', '/')}` : null;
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
  const open = session && ('open' in session ? session.open : session.start);
  const close = session && ('close' in session ? session.close : session.end);
  const label = open && close && now >= open && now < close && time >= open
    ? '更新於' : close && time >= close && time <= close + 900 ? '收盤' : '報價';
  const stamp = new Intl.DateTimeFormat('zh-TW', {
    timeZone: venue ?? profile.timezone, month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(time * 1000).replace(/[,\s]+/g, ' ');
  return `${label} ${stamp}（當地）`;
}
