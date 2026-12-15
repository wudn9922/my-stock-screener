import { worldAssetFor } from './worldAssets';
import type { BarResult } from './MarketDataProvider';
import { calendarDate, getMarketProfile, isIndexSymbol, TAIWAN_SYMBOL_REGEX } from './MarketProfile';

/** Name the actual provider's scope; an exchange session or currency cannot prove which trade types a vendor includes. */
export function chartVolumeScope(result: BarResult, symbol: string, at?: number): string | null {
  if (isIndexSymbol(symbol) || worldAssetFor(symbol) || result.dataState === 'simulated') return null;
  const market = getMarketProfile(symbol);
  if (market.market === 'TW' && TAIWAN_SYMBOL_REGEX.test(symbol)) {
    if (result.realtime?.kind === 'fugle' && result.realtime.observedAt && at !== undefined &&
        calendarDate(at, market) === calendarDate(result.realtime.observedAt, market))
      return '富果：一般整股交易，不含零股、盤後定價及鉅額交易。';
    return '台股成交量以 K 線來源為準；未驗證是否包含零股、盤後定價或鉅額交易，不等同交易所全日總量。';
  }
  if (market.market === 'US' && /^(?:[A-Z][A-Z0-9.-]*)$/.test(symbol))
    return '美股成交量以 K 線來源為準；未能驗證為主要市場或全美合併成交量，不等同全美合併總量。';
  return null;
}
