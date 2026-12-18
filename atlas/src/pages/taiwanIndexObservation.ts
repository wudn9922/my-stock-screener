import type { LiveDaily } from '../market-data/LiveQuotes';
import { calendarDate, getMarketProfile, marketDateTime, TAIWAN_INDEX_EXCHANGES } from '../market-data/MarketProfile';

const shortDay = (day: string) => day.slice(5).replace('-', '/');
const clock = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Taipei', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

/** Match the time to the displayed price. A daily bar start or a request receipt is not a trade time. */
export function taiwanIndexObservation(symbol: string, reportedDay: string | null | undefined, live?: LiveDaily): string | null {
  if (!Object.hasOwn(TAIWAN_INDEX_EXCHANGES, symbol)) return null;
  const quote = live?.quote;
  if (quote) {
    const time = quote.asOf;
    if (quote.symbol !== symbol || quote.dataState === 'simulated' || !Number.isFinite(time) || time <= 0 ||
        !Number.isFinite(live.retrievedAt) || time > live.retrievedAt || !Number.isFinite(new Date(time * 1000).getTime())) return '報價時間未確認';
    const profile = getMarketProfile(symbol);
    const day = calendarDate(time, profile);
    // normalizeLive uses either the source print or the last daily bar. If those timestamps coincide,
    // report just the date unless the normalizer explicitly verified a live MIS print.
    const last = live.bars.at(-1);
    if (live.officialTpexCloseDay === day) return `收盤 ${shortDay(day)}（來源：櫃買中心官方日 K）`;
    const close = marketDateTime(day, profile.sessionCloseMinutes, profile);
    const verifiedPrint = quote.dataState === 'live' || quote.regularSessionPrint?.asOf === time;
    if (verifiedPrint && time >= close && time <= close + 900) {
      const source = quote.dataState === 'live' ? '交易所報價' : '報價';
      return `收盤 ${shortDay(day)}（來源：${source} ${clock.format(time * 1000)}）`;
    }
    if (verifiedPrint || (last && time !== last.time)) return `報價 ${day.replaceAll('-', '/')} ${clock.format(time * 1000)} 台北`;
    return `日 K 資料日 ${day.replaceAll('-', '/')}（無成交時間）`;
  }
  if (reportedDay && /^\d{4}-\d{2}-\d{2}$/.test(reportedDay)) {
    const ms = Date.parse(reportedDay + 'T00:00:00Z');
    if (Number.isFinite(ms) && new Date(ms).toISOString().startsWith(reportedDay)) return `收盤 ${shortDay(reportedDay)}（來源：日報）`;
  }
  return '報價時間未確認';
}

/** A last print older than the published report must not replace the report's close. */
export function usableTaiwanIndexQuote(symbol: string, reportedDay: string | null | undefined, live?: LiveDaily): LiveDaily | undefined {
  const quote = live?.quote;
  if (!live || !quote || !Object.hasOwn(TAIWAN_INDEX_EXCHANGES, symbol) || quote.symbol !== symbol ||
      quote.dataState === 'simulated' || !(quote.price > 0) || !Number.isFinite(quote.price) ||
      !Number.isFinite(quote.changePercent) || !Number.isFinite(quote.asOf) || quote.asOf <= 0 ||
      !Number.isFinite(live.retrievedAt) || quote.asOf > live.retrievedAt ||
      !Number.isFinite(new Date(quote.asOf * 1000).getTime())) return undefined;
  const day = calendarDate(quote.asOf, getMarketProfile(symbol));
  return reportedDay && day < reportedDay ? undefined : live;
}

export function reportIndicatorDate(symbol: string, day?: string | null): string | null {
  if (!Object.hasOwn(TAIWAN_INDEX_EXCHANGES, symbol)) return null;
  return day && /^\d{4}-\d{2}-\d{2}$/.test(day)
    ? `指標依 ${day.slice(5).replace('-', '/')} 報告` : '指標報告日未確認';
}
