import type { LiveDaily } from '../market-data/LiveQuotes';
import { marketCalendar } from '../market-data/MarketCalendar';
import { calendarDate, getMarketProfile } from '../market-data/MarketProfile';
import { foreignIndexDailyDate, indexZone } from '../market-data/foreignIndex';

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
