import type { BarResult } from '../market-data/MarketDataProvider';
import type { IndexStatus } from '../report/schema';
import { indexQuoteDay, overseasIndexObservation } from './overseasIndexObservation';
import { taiwanIndexObservation } from './taiwanIndexObservation';
import type { LiveDaily } from '../market-data/LiveQuotes';
import { calendarDate, getMarketProfile, marketDateTime } from '../market-data/MarketProfile';
import { foreignIndexDailyDate, indexZone } from '../market-data/foreignIndex';
import { worldClosedIndexQuote } from './worldPerformance';
import { marketCalendar } from '../market-data/MarketCalendar';

/** Archive rows have passed the completed-session checks upstream. Neither a
 * same-day forming row nor the HTTP receipt can become the card's close. */
export function archivedIndexCardPrice(symbol: string, reportedDay: string | null | undefined, daily: BarResult | null,
  live?: LiveDaily, now = Date.now() / 1000, finalQuote = worldClosedIndexQuote(symbol, reportedDay ?? null, live, now)) {
  const archive = daily?.archive;
  const certifiedDay = archive?.lastDate ?? (symbol === '^TWOII' ? daily?.officialTpexCloseDay : undefined);
  if (!daily || !certifiedDay || archive?.status === 'split') return null;
  const profile = getMarketProfile(symbol);
  const barDay = (time: number) => foreignIndexDailyDate(symbol, time) ?? calendarDate(time, profile);
  const [previous, last] = daily.bars.filter(bar => barDay(bar.time) <= certifiedDay).slice(-2);
  if (!last || !previous || !(last.close > 0) || !(previous.close > 0) ||
      !Number.isFinite(last.close) || !Number.isFinite(previous.close)) return null;
  const day = barDay(last.time);
  if (day !== certifiedDay || day <= barDay(previous.time) || (reportedDay && day < reportedDay)) return null;
  const foreign = indexZone(symbol);
  const session = foreign ? undefined : marketCalendar.sessionForDate(profile.market, day);
  if (session === null) return null;
  const cutoff = session?.close ?? (foreign ? Date.parse(day + 'T23:59:59Z') / 1000 :
    marketDateTime(day, profile.sessionCloseMinutes, profile));
  if (now < cutoff || (!archive && !(daily.asOf !== undefined && daily.asOf >= cutoff && daily.asOf <= now))) return null;
  const printDay = indexQuoteDay(symbol, live, now);
  if (printDay && (printDay > day || (printDay === day && finalQuote?.day === day &&
      finalQuote.last === last.close && live?.quote?.price === last.close))) return null;
  return { close: last.close, changePct: (last.close / previous.close - 1) * 100, day,
    observation: `收盤 ${day.slice(5).replace('-', '/')}（來源：${archive ? '日 K 封存' : '櫃買中心官方日 K'}）` };
}

/** Select the level, return and date as one observation. A report or a verified archive
 * can be ahead of the quote batch, especially when venues close on different dates. */
export function indexCardPrice(reported: Pick<IndexStatus, 'symbol' | 'asOf' | 'close' | 'changePct'>,
  daily: BarResult | null, live?: LiveDaily, now = Date.now() / 1000) {
  const { symbol, asOf } = reported;
  const printDay = indexQuoteDay(symbol, live, now);
  // A Western index batch can contain completed, native daily rows without a quote.
  // Do not use a quote-less row that was still forming when the batch was received.
  const eligible = live?.symbol === symbol && Number.isFinite(live.retrievedAt) &&
    live.retrievedAt > 0 && live.retrievedAt <= now && (!live.quote || printDay) ? live : undefined;
  const settled = worldClosedIndexQuote(symbol, asOf, eligible, now);
  // An earlier intraday observation cannot roll a published same-day close backwards.
  const current = printDay && (!asOf || printDay > asOf || (printDay === asOf &&
    (reported.close === null || (settled?.day === printDay && settled.last === live?.quote?.price)))) ? live : undefined;
  const archive = archivedIndexCardPrice(symbol, asOf, daily, current, now, settled);
  const observation = taiwanIndexObservation(symbol, asOf, current) ?? overseasIndexObservation(symbol, asOf, current, now);
  if (settled && settled.r1d !== null && Number.isFinite(settled.r1d) && (!archive || settled.day > archive.day) &&
      (!current || !printDay || settled.day > printDay || (settled.day === printDay && settled.last === current.quote?.price))) {
    const matchingCloseStamp = settled.day === printDay && observation?.startsWith('收盤 ');
    return { day: settled.day, close: settled.last, changePct: settled.r1d,
      observation: matchingCloseStamp ? observation : `收盤 ${settled.day.slice(5).replace('-', '/')}（來源：延遲日 K）` };
  }
  if (archive) return archive;
  return { day: current ? printDay : asOf, close: current?.quote?.price ?? reported.close,
    changePct: current?.quote?.changePercent ?? reported.changePct, observation };
}
