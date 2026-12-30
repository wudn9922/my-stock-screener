import { foreignIndexDailyDate, foreignIndexPrintDate, indexZone, previousSydneySession, provenSydneyDailyBars } from '../market-data/foreignIndex';
import type { LiveDaily } from '../market-data/LiveQuotes';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { marketCalendar, type MarketCalendarStore } from '../market-data/MarketCalendar';
import { hasWorldDailyReference, TINY_WORLD_MOVE, watchRoundedIndex } from './worldDailyReference';

const US = new Set(['^GSPC', '^DJI', '^IXIC', '^SOX', '^RUT']);
const OTHER = new Set(['^FCHI', '^GDAXI', '^FTSE', '^STOXX50E', '^GSPTSE', '^BVSP']);
export const usesWesternClose = (symbol: string) => US.has(symbol) || OTHER.has(symbol) || symbol === '^AXJO';

/** A date strictly before the venue's current calendar day is complete; a same-day
 * native daily candle requires a matching, source-confirmed closing print. */
export function worldWesternClose(symbol: string, live: LiveDaily, now: number, calendar: Pick<MarketCalendarStore, 'sessionForDate' | 'recentSessions'> = marketCalendar) {
  if (!usesWesternClose(symbol) || live.symbol !== symbol || live.quote?.dataState === 'simulated' ||
      !Number.isFinite(live.retrievedAt) || live.retrievedAt > now) return null;
  const profile = getMarketProfile(symbol);
  const domestic = US.has(symbol);
  const date = (time: number) => domestic
    ? sessionDate(time, profile)
    : foreignIndexPrintDate(symbol, { asOf: time });
  // Archived UTC-midnight rows are not the source inputs here. Use the
  // provider's native session date, whose representation is validated.
  const barDate = (time: number) => domestic
    ? time % 86400 === 0 ? new Date(time * 1000).toISOString().slice(0, 10) : date(time)
    : foreignIndexDailyDate(symbol, time);
  const current = date(live.retrievedAt);
  if (!current) return null;
  const quote = live.quote;
  const witnessed = symbol === '^AXJO' ? provenSydneyDailyBars(live.bars, live.sydneyObservation) : live.bars;
  const valid = witnessed.filter(bar => bar.time <= live.retrievedAt && bar.time > 0 && bar.time !== live.healedDailyCloseAt &&
    [bar.open, bar.high, bar.low, bar.close].every(n => Number.isFinite(n) && n > 0) &&
    bar.low <= Math.min(bar.open, bar.close) && bar.high >= Math.max(bar.open, bar.close));
  const latest = valid.filter(bar => {
    const day = barDate(bar.time);
    if (!day || day > current) return false;
    if (day < current) return symbol !== '^AXJO';
    if (symbol === '^AXJO') {
      const print = live.sydneyObservation;
      const time = print?.asOf, regular = print?.regular, price = print?.sydneyCashIndex?.price;
      const session = calendar.sessionForDate('AU', day);
      // The ordinary CSPA ends at 16:11. Published Christmas/New Year's Eve
      // schedules finish it at 14:11 (rather than the 14:10 calendar close).
      if (!session || !regular || !time || !price || date(time) !== day || time > live.retrievedAt ||
          Math.abs(bar.close - price) >= 0.005 || regular.end < session.close || regular.end > session.close + 900 ||
          live.retrievedAt < session.close + 900 || time < session.close + (session.earlyClose ? 60 : 660)) return false;
      // The dated native cash-index row and independent post-auction meta price agree.
      // Yahoo can timestamp the final index publication over an hour after the CSPA.
      return date(regular.end) === day && time >= regular.end;
    }
    const print = quote?.indexObservation;
    const time = quote?.asOf;
    if (!quote || !time || date(time) !== day || time > live.retrievedAt || quote.symbol !== symbol ||
        Math.abs(bar.close - quote.price) >= 0.005) return false;
    if (domestic) {
      if (quote.regularSessionPrint?.asOf !== time) return false;
      const session = calendar.sessionForDate('US', day);
      if (session === null) return false;
      if (session) return time >= session.close && time <= session.close + 900;
      const hhmm = new Intl.DateTimeFormat('en-GB', { timeZone: profile.timezone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(time * 1000);
      // Unknown special-day schedules conservatively wait for the next date.
      return hhmm >= '16:00' && hhmm < '16:15';
    }
    const end = print?.regular?.end;
    return !!indexZone(symbol) && print?.asOf === time && !!end &&
      date(end) === day && time >= end && time <= end + 900;
  }).at(-1);
  if (!latest) return null;
  const day = barDate(latest.time)!;
  const previous = valid.filter(bar => (barDate(bar.time) ?? day) < day).at(-1);
  if (!previous && symbol !== '^AXJO') return null;
  // A full repeated candle is not proof the source published a new session.
  if (previous && latest.open === previous.open && latest.high === previous.high && latest.low === previous.low &&
      latest.close === previous.close && latest.volume === previous.volume) return null;
  const previousDay = previous ? barDate(previous.time) : null;
  const sydneyPreviousDay = symbol === '^AXJO'
    ? previousSydneySession(calendar, day) : null;
  const rate = previous && (symbol !== '^AXJO' || previousDay === sydneyPreviousDay)
    ? (latest.close / previous.close - 1) * 100 : null;
  const r1d = previous && rate !== null && watchRoundedIndex(symbol) && Math.abs(rate) < TINY_WORLD_MOVE &&
    !hasWorldDailyReference(symbol, day, previousDay, previous.close) ? null : rate;
  return {
    day, last: latest.close, r1d,
    asOf: latest.time, retrievedAt: live.retrievedAt, stamp: `收盤 ${day}`,
    sourceDayOnly: true,
  };
}
