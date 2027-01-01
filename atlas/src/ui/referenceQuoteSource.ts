import type { BarResult, Timeframe } from '../market-data/MarketDataProvider';
import { chartVolumeScope } from '../market-data/chartVolumeScope';
import { taiwanSessionQuoteLabel } from '../market-data/quoteStatus';

/** A freshly fetched historical close is not a latest intraday quote. Native intraday candles
 * already describe their own receipt and coverage. Never alter a series or its cache state. */
export function referenceQuoteSource(symbol: string, tf: Timeframe, result: BarResult, nowMs: number): string | null {
  if (!['1D', '1W', '1M'].includes(tf) || result.dataState === 'simulated') return null;
  const label = taiwanSessionQuoteLabel(symbol, result.quote, nowMs);
  const tail = result.bars.at(-1);
  if (!tail || !label || (label.badge !== '收盤價' && label.badge !== '參考價')) return null;
  const cache = result.sourceStale ? 'stale' : result.cacheStatus ?? 'fresh';
  const basis = { 'split-adjusted': '分割已調整', unadjusted: '未調整', unknown: '調整方式未知' };
  const time = (s: number) => new Date(s * 1000).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei', hour12: false });
  return [label.text, result.source, 'TWD', result.session === 'regular' ? '一般交易時段' : '含盤前盤後',
    label.badge, { fresh: '本次取得', stale: '舊資料', cached: '較早取得' }[cache], basis[result.priceBasis ?? 'unknown'],
    '取得 ' + (result.asOf ? time(result.asOf) : '—'), '最後 K 棒 ' + time(tail.time),
    result.sessionCloseObservations?.length ? `${result.sessionCloseObservations.length} 筆收盤競價觀測點（瞬時樣本）` : null,
    chartVolumeScope(result, symbol, tail.time)].filter(Boolean).join(' · ');
}
