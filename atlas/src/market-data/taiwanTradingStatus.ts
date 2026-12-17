import type { Bar, Timeframe } from './MarketDataProvider';
import { calendarDate, getMarketProfile, TAIWAN_SYMBOL_REGEX } from './MarketProfile';

// A direct suspension notice, not the absence of a vendor response. The
// label is contingent on the chart still recording consecutive no-trade days.
const otcNotices: Readonly<Record<string, { since: string; url: string }>> = {
  '4804.TWO': { since: '2026-04-14', url: 'https://www.tpex.org.tw/storage/eb_data/11509/11502024351.html' },
};
export function taiwanTradingStatus(symbol: string, timeframe: Timeframe, bars: readonly Bar[]) {
  if (timeframe !== '1D' || !TAIWAN_SYMBOL_REGEX.test(symbol)) return null;
  const tail = bars.slice(-3);
  if (tail.length !== 3 || tail.some(bar => !bar.noTrade || bar.volumeUnknown || bar.volume !== 0)) return null;
  const market = getMarketProfile(symbol);
  const day = calendarDate(tail.at(-1)!.time, market);
  const notice = otcNotices[symbol];
  const lastTrade = [...bars].reverse().find(bar => !bar.noTrade && !bar.volumeUnknown && bar.volume > 0);
  return { notice: notice && day >= notice.since ? notice : null,
    lastTradedDay: lastTrade ? calendarDate(lastTrade.time, market) : null,
    reference: lastTrade?.close ?? tail.at(-1)!.close };
}
