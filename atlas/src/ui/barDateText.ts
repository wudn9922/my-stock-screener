import { calendarDate, getMarketProfile } from '../market-data/MarketProfile';
import type { Timeframe } from '../market-data/Timeframes';
import { foreignIndexDailyDate, indexZone } from '../market-data/foreignIndex';

/** Daily buckets encode trading dates; intraday bars are exchange-local instants. */
export function barDateText(time: number, symbol: string, timeframe: Timeframe, profile = getMarketProfile(symbol)) {
  if (timeframe === '1D' || timeframe === '1W' || timeframe === '1M')
    return foreignIndexDailyDate(symbol, time) ?? calendarDate(time, profile);
  const timeZone = indexZone(symbol) ?? profile.timezone;
  const stamp = new Intl.DateTimeFormat('zh-TW', {
    timeZone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(time * 1000);
  return stamp + ' ' + (timeZone === 'America/New_York' ? '紐約' : timeZone === 'Asia/Taipei' ? '台北' : timeZone);
}
