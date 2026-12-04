import type { DrawingProjection } from '../drawing/DrawingModel';
import { getMarketProfile } from '../market-data/MarketProfile';

/** A synthetic drawing symbol is an identity, not an instrument's quote currency. */
export function formatDrawingPrice(projection: DrawingProjection, symbol: string, price: number): string {
  return projection.formatPrice?.(price)
    ?? `${getMarketProfile(symbol).currency === 'TWD' ? 'TWD ' : '$'}${price.toFixed(2)}`;
}
