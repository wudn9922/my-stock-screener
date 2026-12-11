import type { LiveDaily } from '../market-data/LiveQuotes';
import { calendarDate, getMarketProfile, TAIWAN_INDEX_EXCHANGES } from '../market-data/MarketProfile';

const clock = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Taipei', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

/** Match the time to the displayed price. A daily bar start or a request receipt is not a trade time. */
export function taiwanIndexObservation(symbol: string, reportedDay: string | null | undefined, live?: LiveDaily): string | null {
  if (!Object.hasOwn(TAIWAN_INDEX_EXCHANGES, symbol)) return null;
  const quote = live?.quote;
  if (quote) {
    const time = quote.asOf;
    if (quote.symbol !== symbol || quote.dataState === 'simulated' || !Number.isFinite(time) || time <= 0 ||
        !Number.isFinite(live.retrievedAt) || time > live.retrievedAt || !Number.isFinite(new Date(time * 1000).getTime())) return '報價時間未確認';
    const day = calendarDate(time, getMarketProfile(symbol)).replaceAll('-', '/');
    // normalizeLive uses either the source print or the last daily bar. If those timestamps coincide,
    // report just the date unless the normalizer explicitly verified a live MIS print.
    const last = live.bars.at(-1);
    if (quote.dataState === 'live' || (last && time !== last.time)) return `報價 ${day} ${clock.format(time * 1000)} 台北`;
    return `日 K 資料日 ${day}（無成交時間）`;
  }
  if (reportedDay && /^\d{4}-\d{2}-\d{2}$/.test(reportedDay)) {
    const ms = Date.parse(reportedDay + 'T00:00:00Z');
    if (Number.isFinite(ms) && new Date(ms).toISOString().startsWith(reportedDay)) return `報告資料日 ${reportedDay.replaceAll('-', '/')}`;
  }
  return '報價時間未確認';
}
