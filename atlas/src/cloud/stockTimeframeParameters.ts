import type { Timeframe } from '../market-data/MarketDataProvider';

/** Timeframes whose chart SMA list is the stock's shared MA parameter set. Daily stays in ma1–ma4. */
export const PARAMETER_TIMEFRAMES = ['1D', '1W', '1M'] as const;
export type ParameterTimeframe = (typeof PARAMETER_TIMEFRAMES)[number];
export const MAX_PARAMETER_MAS = 4;
export const MAX_PARAMETER_PERIOD = 1000;
export const PARAMETER_LIMIT_MESSAGE = '個股均線最多 4 條，請先刪除一條';

/**
 * Stored beside ma1–ma4 (stocks.timeframe_mas, nullable jsonb). Weekly and monthly periods,
 * plus the timeframes the user deliberately emptied (so the display-only default MA20 stays off).
 */
export interface TimeframeMas {
  '1W'?: number[];
  '1M'?: number[];
  empty?: ParameterTimeframe[];
}
export interface StockMaParameters {
  '1D': number[];
  '1W': number[];
  '1M': number[];
  empty: ParameterTimeframe[];
}

export const isParameterTimeframe = (timeframe: Timeframe | string): timeframe is ParameterTimeframe =>
  (PARAMETER_TIMEFRAMES as readonly string[]).includes(timeframe);

/** 0–4 unique integers in 1–1000, or null when the list cannot be a parameter set. */
export function validParameterPeriods(value: unknown): number[] | null {
  if (!Array.isArray(value) || value.length > MAX_PARAMETER_MAS) return null;
  const periods = value.map(Number);
  if (periods.some(period => !Number.isInteger(period) || period < 1 || period > MAX_PARAMETER_PERIOD)) return null;
  return new Set(periods).size === periods.length ? periods : null;
}

/** Lenient reader: a missing column, null or malformed part reads as absent instead of failing the row. */
export function readTimeframeMas(value: unknown): TimeframeMas {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  const record = value as Record<string, unknown>;
  const result: TimeframeMas = {};
  for (const timeframe of ['1W', '1M'] as const) {
    const periods = validParameterPeriods(record[timeframe]);
    if (periods?.length) result[timeframe] = periods;
  }
  if (Array.isArray(record.empty)) {
    const empty = PARAMETER_TIMEFRAMES.filter(timeframe => (record.empty as unknown[]).includes(timeframe));
    if (empty.length) result.empty = empty;
  }
  return result;
}

/** Strict validation for writes (Edge function and device storage use the same rules). */
export function parseTimeframeMas(value: unknown): TimeframeMas | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== 'object' || Array.isArray(value)) throw new Error('週／月均線格式不正確。');
  const record = value as Record<string, unknown>;
  if (Object.keys(record).some(key => key !== '1W' && key !== '1M' && key !== 'empty')) throw new Error('週／月均線格式不正確。');
  const result: TimeframeMas = {};
  for (const timeframe of ['1W', '1M'] as const) {
    if (record[timeframe] === undefined) continue;
    const periods = validParameterPeriods(record[timeframe]);
    if (!periods) throw new Error('週／月均線請填 0～4 個不重複的整數（1～1000）。');
    if (periods.length) result[timeframe] = periods;
  }
  if (record.empty !== undefined) {
    const empty = record.empty;
    if (!Array.isArray(empty) || empty.length > PARAMETER_TIMEFRAMES.length || new Set(empty).size !== empty.length
      || empty.some(entry => !isParameterTimeframe(String(entry)) || typeof entry !== 'string'))
      throw new Error('週／月均線格式不正確。');
    if (empty.length) result.empty = empty as ParameterTimeframe[];
  }
  return Object.keys(result).length ? result : null;
}

const sorted = (periods: readonly number[]) => [...new Set(periods)].sort((a, b) => a - b);

export function stockMaParameters(row?: { ma1: number; ma2: number; ma3: number; ma4: number; timeframe_mas?: unknown } | null): StockMaParameters {
  if (!row) return { '1D': [], '1W': [], '1M': [], empty: [] };
  const extra = readTimeframeMas(row.timeframe_mas);
  const daily = [row.ma1, row.ma2, row.ma3, row.ma4].filter(period => period > 0);
  const result: StockMaParameters = { '1D': daily, '1W': extra['1W'] ?? [], '1M': extra['1M'] ?? [], empty: [] };
  // An explicit empty choice only counts while that timeframe really has no periods.
  result.empty = (extra.empty ?? []).filter(timeframe => !result[timeframe].length);
  return result;
}

/** Replace one timeframe's periods; an empty list from a user edit is remembered as an explicit choice. */
export function withTimeframePeriods(current: StockMaParameters, timeframe: ParameterTimeframe, periods: readonly number[], explicitEmpty = periods.length === 0): StockMaParameters {
  const next = { ...current, [timeframe]: sorted(periods) };
  const empty = new Set(current.empty.filter(entry => !next[entry].length));
  if (!periods.length && explicitEmpty) empty.add(timeframe);
  else empty.delete(timeframe);
  return { ...next, empty: PARAMETER_TIMEFRAMES.filter(entry => empty.has(entry)) };
}

/** The stocks.save `timeframeMas` payload; null clears the column. */
export function timeframeMasPayload(parameters: StockMaParameters): TimeframeMas | null {
  const result: TimeframeMas = {};
  if (parameters['1W'].length) result['1W'] = sorted(parameters['1W']);
  if (parameters['1M'].length) result['1M'] = sorted(parameters['1M']);
  if (parameters.empty.length) result.empty = [...parameters.empty];
  return Object.keys(result).length ? result : null;
}

export const samePeriods = (a: readonly number[], b: readonly number[]) => {
  const left = sorted(a), right = sorted(b);
  return left.length === right.length && left.every((value, index) => value === right[index]);
};
