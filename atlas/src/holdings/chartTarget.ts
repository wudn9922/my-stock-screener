import type { Holding, HoldingAccount } from './model';
import { mexcUnderlying } from './mexcEquities';
import { validMexcPair, type MexcMarket } from './mexcPair';

export type HoldingChartTarget =
  | { kind: 'chart'; symbol: string }
  | { kind: 'world' }
  | { kind: 'mexc'; market: MexcMarket; pair: string };

/** Compare complete exchange identifiers, never infer an equity from a coin's name or suffix. */
export function mexcChartTarget(market: MexcMarket, pair: string): HoldingChartTarget | null {
  if (!validMexcPair(market, pair)) return null;
  const stock = mexcUnderlying(market, pair);
  return stock ? { kind: 'chart', symbol: stock } : { kind: 'mexc', market, pair };
}

export function holdingChartTarget(
  holding: Pick<Holding, 'market' | 'symbol'>, broker?: HoldingAccount['broker'],
): HoldingChartTarget | null {
  if (holding.market === 'CRYPTO') {
    if (broker === 'mexc') return mexcChartTarget('spot', holding.symbol);
    return holding.symbol === 'BTC/USDT' ? { kind: 'world' } : null;
  }
  return holding.symbol.includes('/') ? null : { kind: 'chart', symbol: holding.symbol };
}

export function targetLabel(target: HoldingChartTarget | null) {
  if (!target) return '暫無對應交易對圖表';
  if (target.kind === 'chart') return `開啟 ${target.symbol} 個股圖表`;
  if (target.kind === 'mexc') return `開啟 MEXC ${target.pair} ${target.market === 'spot' ? '現貨' : '永續合約'}圖表`;
  return '開啟圖表';
}
