import { indicatorColors, type IndicatorInstance } from '../indicators/IndicatorRegistry';
import type { Timeframe } from '../market-data/MarketDataProvider';
import { MAX_PARAMETER_MAS, MAX_PARAMETER_PERIOD, samePeriods } from '../cloud/stockTimeframeParameters';

/** Ids of SMAs the app created from saved parameters (daily ids keep the original format). */
export const PARAMETER_MA_PREFIX = 'atlas-parameter-ma:';

const isSma = (indicator: IndicatorInstance, timeframe: Timeframe) =>
  indicator.type === 'SMA' && indicator.scope.timeframe === timeframe;
const sorted = (periods: Iterable<number>) => [...new Set(periods)].sort((a, b) => a - b);

/**
 * The parameter set a chart timeframe currently expresses: every unlocked SMA, plus locked SMAs whose
 * period already belongs to the stored set. A locked SMA outside the set is the user's own line: it is
 * never removed automatically and never pulled into the shared parameters.
 */
export function parameterChartPeriods(indicators: readonly IndicatorInstance[], timeframe: Timeframe, parameterPeriods: readonly number[]): number[] {
  return sorted(indicators.filter(indicator => isSma(indicator, timeframe)
    && (!indicator.locked || parameterPeriods.includes(indicator.period))).map(indicator => indicator.period));
}

/** Locked SMAs that are not part of the shared set (shown as 「已鎖定、不屬於個股參數／指數均線」). */
export function isForeignLockedSma(indicator: IndicatorInstance, parameterPeriods: readonly number[]) {
  return indicator.type === 'SMA' && indicator.locked && !parameterPeriods.includes(indicator.period);
}

/** Whether adding `period` as an SMA keeps the timeframe's parameter set within 4 lines. */
export function canAddParameterSma(indicators: readonly IndicatorInstance[], timeframe: Timeframe, parameterPeriods: readonly number[], period: number) {
  const current = parameterChartPeriods(indicators, timeframe, parameterPeriods);
  return current.includes(period) || current.length < MAX_PARAMETER_MAS;
}

/** A set the parameter store accepts, or the reason it cannot be saved (`minimum`: an index's daily set keeps 1). */
export function parameterSetProblem(periods: readonly number[], minimum = 0): 'limit' | 'range' | 'required' | null {
  if (periods.length > MAX_PARAMETER_MAS) return 'limit';
  if (periods.length < minimum) return 'required';
  return periods.some(period => period > MAX_PARAMETER_PERIOD) ? 'range' : null;
}

/**
 * Rewrite one timeframe's SMAs from the parameter set: unlocked extras (and duplicate periods) are removed,
 * missing periods added, matching lines keep their colour and width. Locked SMAs, EMAs, volume and other
 * timeframes are untouched.
 */
export function applyParameterPeriods(symbol: string, indicators: readonly IndicatorInstance[], timeframe: Timeframe, periods: readonly number[]): IndicatorInstance[] {
  const wanted = sorted(periods.filter(period => Number.isInteger(period) && period > 0 && period <= MAX_PARAMETER_PERIOD));
  const present = new Set(indicators.filter(indicator => isSma(indicator, timeframe) && indicator.locked).map(indicator => indicator.period));
  const next = indicators.filter(indicator => {
    if (!isSma(indicator, timeframe) || indicator.locked) return true;
    if (!wanted.includes(indicator.period) || present.has(indicator.period)) return false;
    present.add(indicator.period);
    return true;
  });
  const ids = new Set(next.map(indicator => indicator.id));
  const used = new Set(next.filter(indicator => indicator.scope.timeframe === timeframe).map(indicator => indicator.color.toLowerCase()));
  for (const [index, period] of wanted.entries()) {
    if (present.has(period)) continue;
    let id = timeframe === '1D' ? `${PARAMETER_MA_PREFIX}${symbol}:${period}` : `${PARAMETER_MA_PREFIX}${symbol}:${timeframe}:${period}`;
    while (ids.has(id)) id = `${id}:${Math.random().toString(36).slice(2, 8)}`;
    ids.add(id);
    const color = indicatorColors.find(entry => !used.has(entry)) ?? indicatorColors[index % indicatorColors.length]!;
    used.add(color);
    next.push({ id, symbol, type: 'SMA', period, source: 'close', visible: true, locked: false,
      lineWidth: 2, widthMode: 'pixels', color, scope: { timeframe } });
  }
  return next;
}

export type SyncDecision =
  /** Chart and parameters agree. */
  | 'in-sync'
  /** Fresh chart (no parameter SMAs yet): take the stored set without asking. */
  | 'adopt-parameters'
  /** The user edited the chart: write it to the parameters (debounced). */
  | 'save-chart'
  /** The parameters changed elsewhere: rewrite the chart. */
  | 'apply-parameters'
  /** First open with two different lists: the user chooses. */
  | 'ask'
  /** Read-only viewer (index MAs for everyone but the administrator) changed the chart: put the shared set back and say why. */
  | 'revert-edit';

export interface SyncInput {
  /** The user already aligned this symbol/timeframe once (persisted per symbol; two empty lists need no record). */
  aligned: boolean;
  /** A chart edit was not saved yet (persisted, so a reload retries instead of discarding it). */
  pending: boolean;
  /** Last set both sides agreed on in this session; null before the first comparison. */
  base: readonly number[] | null;
  /** The chart's set, with locked SMAs counted by the stored parameters. */
  chart: readonly number[];
  /** The chart's set with locked SMAs counted by `base` (a locked line leaving the set elsewhere is no chart edit). */
  chartAtBase?: readonly number[];
  parameters: readonly number[];
  /** The viewer may not write this set (index MAs are set by the administrator): the chart always follows it, no banner. */
  readOnly?: boolean;
}

/** Which side changed since the last agreement decides the direction; nothing is chosen for the user. */
export function decideSync({ aligned, pending, base, chart, chartAtBase = chart, parameters, readOnly = false }: SyncInput): SyncDecision {
  if (samePeriods(chart, parameters)) return 'in-sync';
  // Earlier local lines are replaced silently; a later edit in this session is reverted with a notice.
  if (readOnly) return base && !samePeriods(chartAtBase, base) ? 'revert-edit' : 'apply-parameters';
  // Agreement reached earlier in this session (base) counts as aligned: later differences are edits.
  if (!aligned && !base) return chart.length ? 'ask' : 'adopt-parameters';
  if (pending) return 'save-chart';
  if (!base) return 'apply-parameters';
  return samePeriods(chartAtBase, base) ? 'apply-parameters' : 'save-chart';
}
