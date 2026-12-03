import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import { applyParameterPeriods } from './stockMaSync';

/** Saved daily parameters rewrite the daily SMAs only, without touching drawings or other scopes. */
export function reconcileParameterIndicators(symbol: string, indicators: readonly IndicatorInstance[], periods: readonly number[]): IndicatorInstance[] {
  return applyParameterPeriods(symbol, indicators, '1D', periods);
}
