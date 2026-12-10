import { DEFAULT_MA_INDICATOR_ID, indicatorColors, type IndicatorInstance } from '../indicators/IndicatorRegistry';
import type { Timeframe } from '../market-data/MarketDataProvider';
import type { SymbolState } from '../storage/schema';

export const DEFAULT_MA_PERIOD = 20;
export const DEFAULT_MA_TYPE = 'EMA' as const;
export const DEFAULT_MA_ID = DEFAULT_MA_INDICATOR_ID;

/**
 * A chart with no SMA/EMA (and no parameters, which would already be SMAs) shows EMA 20 for display only.
 * It is never stored or written to parameters; deleting every MA on purpose turns it off (preferences.maEmpty).
 */
export function showsDefaultMovingAverage(state: Pick<SymbolState, 'indicators' | 'preferences'>, timeframe: Timeframe) {
  return !state.preferences.maEmpty?.includes(timeframe)
    && !state.indicators.some(indicator => indicator.type !== 'Volume' && indicator.scope.timeframe === timeframe);
}

export function defaultMovingAverage(symbol: string, timeframe: Timeframe): IndicatorInstance {
  return { id: DEFAULT_MA_ID, symbol, type: DEFAULT_MA_TYPE, period: DEFAULT_MA_PERIOD, source: 'close', visible: true, locked: false,
    lineWidth: 2, widthMode: 'pixels', color: indicatorColors[0]!, scope: { timeframe } };
}

/** The indicators the chart engine draws: stored ones plus the display-only default when it applies. */
export function chartEngineIndicators(state: SymbolState, timeframe: Timeframe): IndicatorInstance[] {
  return showsDefaultMovingAverage(state, timeframe) ? [...state.indicators, defaultMovingAverage(state.symbol, timeframe)] : state.indicators;
}

/** Mini charts: configured MAs, or the display-only default when none are configured. */
export function previewMovingAverages(periods: readonly number[]): readonly number[] {
  return periods.length ? periods : [DEFAULT_MA_PERIOD];
}
