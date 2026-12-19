import { foreignIndexDailyDate, foreignIndexPrintDate, indexZone } from '../market-data/foreignIndex';
import type { LiveDaily } from '../market-data/LiveQuotes';
import { calendarDate, getMarketProfile } from '../market-data/MarketProfile';
import { marketCalendar, type MarketCalendarStore } from '../market-data/MarketCalendar';
import { hasWorldDailyReference, TINY_WORLD_MOVE, watchRoundedIndex } from './worldDailyReference';

const US = new Set(['^GSPC', '^DJI', '^IXIC', '^SOX', '^RUT']);
const OTHER = new Set(['^FCHI', '^GDAXI', '^FTSE', '^STOXX50E', '^GSPTSE', '^BVSP']);
export const usesWesternClose = (symbol: string) => US.has(symbol) || OTHER.has(symbol) || symbol === '^AXJO';

/** A date strictly before the venue's current calendar day is complete; a same-day
 * native daily candle requires a matching, source-confirmed closing print. */
export function worldWesternClose(symbol: string, live: LiveDaily, now: number, calendar: Pick<MarketCalendarStore, 'sessionForDate'> = marketCalendar) {
  if (!usesWesternClose(symbol) || live.symbol !== symbol || live.quote?.dataState === 'simulated' ||
      !Number.isFinite(live.retrievedAt) || live.retrievedAt > now) return null;
  const profile = getMarketProfile(symbol);
  const domestic = US.has(symbol);
  const date = (time: number) => domestic
    ? calendarDate(time, profile)
    : foreignIndexPrintDate(symbol, { asOf: time });
  // Archived UTC-midnight rows are not the source inputs here. Use the
  // provider's native session date, whose representation is validated.
  const barDate = (time: number) => domestic
    ? time % 86400 === 0 ? new Date(time * 1000).toISOString().slice(0, 10) : date(time)
    : foreignIndexDailyDate(symbol, time);
  const current = date(live.retrievedAt);
  if (!current) return null;
  const quote = live.quote;
  const valid = live.bars.filter(bar => bar.time <= live.retrievedAt && bar.time > 0 && bar.time !== live.healedDailyCloseAt &&
    [bar.open, bar.high, bar.low, bar.close].every(n => Number.isFinite(n) && n > 0) &&
    bar.low <= Math.min(bar.open, bar.close) && bar.high >= Math.max(bar.open, bar.close));
  const latest = valid.filter(bar => {
    const day = barDate(bar.time);
    if (!day || day > current) return false;
    if (day < current) return symbol !== '^AXJO';
    const print = quote?.indexObservation;
    const time = quote?.asOf;
    if (!quote || !time || date(time) !== day || time > live.retrievedAt || quote.symbol !== symbol ||
        Math.abs(bar.close - quote.price) >= 0.005) return false;
    if (domestic) {
      if (quote.regularSessionPrint?.asOf !== time) return false;
      const hhmm = new Intl.DateTimeFormat('en-GB', { timeZone: profile.timezone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(time * 1000);
      // Unknown special-day schedules conservatively wait for the next date.
      return hhmm >= '16:00' && hhmm < '16:15';
    }
    const end = print?.regular?.end;
    if (symbol === '^AXJO') {
      const session = calendar.sessionForDate('AU', day);
      // Unlike a normal price stamp at 16:00, the ordinary cash auction after
      // 16:10 can establish the final index level. Defer retrieval by 15 minutes.
      if (!session || !end || end < session.close || end > session.close + 900 ||
          live.retrievedAt < session.close + 900 || time < session.close + (session.earlyClose ? 0 : 600)) return false;
    }
    return !!indexZone(symbol) && print?.asOf === time && !!end &&
      date(end) === day && time >= end && time <= end + 900;
  }).at(-1);
  if (!latest) return null;
  const day = barDate(latest.time)!;
  const previous = valid.filter(bar => (barDate(bar.time) ?? day) < day).at(-1);
  if (!previous) return null;
  // A full repeated candle is not proof the source published a new session.
  if (latest.open === previous.open && latest.high === previous.high && latest.low === previous.low &&
      latest.close === previous.close && latest.volume === previous.volume) return null;
  const rate = (latest.close / previous.close - 1) * 100;
  const r1d = watchRoundedIndex(symbol) && Math.abs(rate) < TINY_WORLD_MOVE &&
    !hasWorldDailyReference(symbol, day, barDate(previous.time), previous.close) ? null : rate;
  return {
    day, last: latest.close, r1d,
    asOf: latest.time, retrievedAt: live.retrievedAt, stamp: `收盤 ${day}`,
    sourceDayOnly: true,
  };
}
