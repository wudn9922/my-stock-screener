import type { Bar, BarResult } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile } from '../market-data/MarketProfile';
import { taiwanCandleCoverage } from '../market-data/taiwanIntradayClock';
import { indexZone } from '../market-data/foreignIndex';
import type { Timeframe } from '../market-data/Timeframes';

// The last candle's own timestamp, never request time, quote time, or normalization metadata.
function candleStamp(symbol: string, tf: Timeframe, time: number): string {
  const market = getMarketProfile(symbol);
  if (tf === '1D' || tf === '1W' || tf === '1M') return calendarDate(time, market);
  const zone = indexZone(symbol) ?? market.timezone;
  const stamp = new Intl.DateTimeFormat('zh-TW', {
    timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(time * 1000);
  return stamp + ' ' + (zone === 'Asia/Taipei' ? '台北' : zone === 'America/New_York' ? '紐約' : zone);
}

export function chartRefreshFeedback(symbol: string, tf: Timeframe, prior: Bar | undefined, next: BarResult) {
  const last = next.bars.at(-1);
  const label = symbol + ' ' + tf;
  if (!last) return { display: false, text: label + '：來源沒有回傳 K 線' + (prior ? '，保留原圖。' : '。') };
  if (prior && last.time < prior.time) return {
    display: false, text: label + '：來源回傳較舊的 K 線，保留原圖；最後一根 ' + candleStamp(symbol, tf, prior.time) + '。',
  };
  // The TW clock already distinguishes a real interval from a 13:30 closing observation.
  // null omits its real-time lag suffix: this receipt describes bars, not the acquisition clock.
  const tw = taiwanCandleCoverage(next, tf, getMarketProfile(symbol), last.time, null);
  const intraday = tf !== '1D' && tf !== '1W' && tf !== '1M';
  const latest = (tw ?? ((intraday ? '末根時間標記 ' : '最後一根 ') + candleStamp(symbol, tf, last.time))) + '。';
  if (!prior) return { display: true, text: label + '：已載入 K 線；' + latest };
  if (last.time > prior.time) return { display: true, text: label + '：已有較新的 K 線；' + latest };
  const changed = last.open !== prior.open || last.high !== prior.high || last.low !== prior.low ||
    last.close !== prior.close || last.volume !== prior.volume || !!last.volumeUnknown !== !!prior.volumeUnknown;
  return { display: true, text: label + (changed ? '：最後一根價量已更新，尚無更新時段；' : '：已重新查詢，沒有較新的 K 線；') + latest };
}
