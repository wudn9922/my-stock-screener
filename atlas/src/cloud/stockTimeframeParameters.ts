import type { Timeframe } from '../market-data/MarketDataProvider';

/** Timeframes whose chart SMA list is the stock's shared MA parameter set. Daily stays in ma1–ma4. */
export const PARAMETER_TIMEFRAMES = ['1D', '1W', '1M'] as const;
export type ParameterTimeframe = (typeof PARAMETER_TIMEFRAMES)[number];
export const MAX_PARAMETER_MAS = 4;
export const MAX_PARAMETER_PERIOD = 1000;
export const PARAMETER_LIMIT_MESSAGE = '個股均線最多 4 條，請先刪除一條';

/** Which shared MA set a chart follows: a stock's parameters (stocks) or an index's (index_configs). */
export type MaParameterKind = 'stock' | 'index';
export const MA_PARAMETER_LABEL: Record<MaParameterKind, string> = { stock: '個股均線', index: '指數均線' };
export const parameterLimitMessage = (kind: MaParameterKind) => kind === 'stock' ? PARAMETER_LIMIT_MESSAGE : `${MA_PARAMETER_LABEL[kind]}最多 4 條，請先刪除一條`;
export const parameterRangeMessage = (kind: MaParameterKind) => `${MA_PARAMETER_LABEL[kind]}週期需為 1～${MAX_PARAMETER_PERIOD}`;
/** Shown to everyone but the administrator when an index chart's 1D/1W/1M SMA edit is refused. */
export const INDEX_READ_ONLY_MESSAGE = '指數均線由管理員設定';
/** index_configs.ma1–ma4 feed Python index charts, the report and alerts: the daily set keeps at least one MA. */
export const INDEX_DAILY_REQUIRED_MESSAGE = '指數日線至少需保留 1 條均線';
/** Smallest set a timeframe may store: an index's daily MAs cannot be emptied; everything else may be. */
export const minimumParameterMas = (kind: MaParameterKind, timeframe: ParameterTimeframe) => kind === 'index' && timeframe === '1D' ? 1 : 0;

/**
 * Stored beside ma1–ma4 (stocks.timeframe_mas, nullable jsonb). Weekly and monthly periods,
 * plus the timeframes the user deliberately emptied (so the display-only default MA20 stays off).
 */
export interface TimeframeMas {
  '1W'?: number[];
  '1M'?: number[];
  empty?: ParameterTimeframe[];
  /** Deliberate reset: when daily MAs are absent, do not use group defaults for alerts. */
  resetDaily?: true;
}
export interface StockMaParameters {
  '1D': number[];
  '1W': number[];
  '1M': number[];
  empty: ParameterTimeframe[];
  resetDaily?: true;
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
  if (record.resetDaily === true) result.resetDaily = true;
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
  if (Object.keys(record).some(key => key !== '1W' && key !== '1M' && key !== 'empty' && key !== 'resetDaily')) throw new Error('週／月均線格式不正確。');
  const result: TimeframeMas = {};
  for (const timeframe of ['1W', '1M'] as const) {
    if (record[timeframe] === undefined) continue;
    const periods = validParameterPeriods(record[timeframe]);
    if (!periods) throw new Error('週／月均線請填 0～4 個不重複的整數（1～1000）。');
    if (periods.length) result[timeframe] = periods;
  }
  if (record.resetDaily !== undefined && record.resetDaily !== true) throw new Error('均線重設格式不正確。');
  if (record.resetDaily === true) result.resetDaily = true;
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

/** A stored row with daily ma1–ma4 and the weekly/monthly column: a stocks row or an index_configs row. */
export interface MaParameterRow { ma1: number; ma2: number; ma3: number; ma4: number; timeframe_mas?: unknown }

/** The 1D/1W/1M sets of a stocks or index_configs row (same columns and meaning in both tables). */
export function stockMaParameters(row?: MaParameterRow | null): StockMaParameters {
  if (!row) return { '1D': [], '1W': [], '1M': [], empty: [] };
  const extra = readTimeframeMas(row.timeframe_mas);
  const daily = [row.ma1, row.ma2, row.ma3, row.ma4].filter(period => period > 0);
  const result: StockMaParameters = { '1D': daily, '1W': extra['1W'] ?? [], '1M': extra['1M'] ?? [], empty: [] };
  // An explicit empty choice only counts while that timeframe really has no periods.
  result.empty = (extra.empty ?? []).filter(timeframe => !result[timeframe].length);
  if (extra.resetDaily && daily.length === 0) result.resetDaily = true;
  return result;
}

/** Replace one timeframe's periods; an empty list from a user edit is remembered as an explicit choice. */
export function withTimeframePeriods(current: StockMaParameters, timeframe: ParameterTimeframe, periods: readonly number[], explicitEmpty = periods.length === 0): StockMaParameters {
  const next = { ...current, [timeframe]: sorted(periods) };
  if (timeframe === '1D' && periods.length) delete next.resetDaily;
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
  if (parameters.resetDaily && !parameters['1D'].length) result.resetDaily = true;
  return Object.keys(result).length ? result : null;
}

export const samePeriods = (a: readonly number[], b: readonly number[]) => {
  const left = sorted(a), right = sorted(b);
  return left.length === right.length && left.every((value, index) => value === right[index]);
};
