import type { ParameterStock } from './settingsApi';
import { stockMaParameters } from './stockTimeframeParameters';

export const FIXED_STOCK_GROUP = 'ungrouped';

/** Match Python parameter_ticker_key without confusing TWSE with TPEx. */
export function parameterTickerKey(ticker: string): string {
  const key = ticker.trim().toUpperCase();
  if (/^\d+$/.test(key)) return `${key}.TW`;
  return /\.(TW|TWO)$/.test(key) ? key : key.replaceAll('.', '-');
}

export function parameterMAs(stock: Pick<ParameterStock, 'ma1' | 'ma2' | 'ma3' | 'ma4'>): number[] {
  return [stock.ma1, stock.ma2, stock.ma3, stock.ma4].filter(n => n > 0);
}

/**
 * One normalized ticker has one shared MA row: grouped if a member, ungrouped otherwise.
 * Transitional duplicate reads prefer the legacy ungrouped last-fixed values, then grouped.
 * Keep this ordering and ticker normalization aligned with Python fixed_parameter_map.
 * Ungrouped values never grant report/alert membership.
 */
export function stockParameterRows(stocks: readonly ParameterStock[], ticker: string): ParameterStock[] {
  const key = parameterTickerKey(ticker);
  return stocks.filter(stock => parameterTickerKey(stock.ticker) === key && stock.group_id && stock.group_id !== 'admin_index')
    .sort((a, b) => Number(b.group_id === FIXED_STOCK_GROUP) - Number(a.group_id === FIXED_STOCK_GROUP) || a.id - b.id);
}

/** Group rows carry membership; a standalone row only belongs in the parameter editor
 * when it contains an actual chart override. A reset-only tombstone is kept in storage
 * to keep the alert consumer from falling back to group defaults. */
export function isVisibleStockParameterRow(stock: ParameterStock): boolean {
  if (stock.group_id === 'admin_index') return false;
  if (stock.group_id !== FIXED_STOCK_GROUP) return true;
  const parameters = stockMaParameters(stock);
  return !!(parameters['1D'].length || parameters['1W'].length || parameters['1M'].length || parameters.empty.length);
}

/** The console summary and table share one normalized row count. */
export function stockParameterConsoleRows(stocks: readonly ParameterStock[]): ParameterStock[] {
  return [...new Set(stocks.filter(isVisibleStockParameterRow).map(stock => parameterTickerKey(stock.ticker)))].flatMap(key => {
    const rows = stockParameterRows(stocks, key);
    const effective = rows[0];
    if (!effective) return [];
    const member = rows.find(row => row.group_id !== FIXED_STOCK_GROUP) ?? effective;
    return [{ ...member, ma1: effective.ma1, ma2: effective.ma2, ma3: effective.ma3, ma4: effective.ma4 }];
  });
}

export function stockParameterMap(stocks: readonly ParameterStock[], { includeReset = false } = {}): Record<string, number[]> {
  const result: Record<string, number[]> = {};
  for (const ticker of new Set(stocks.map(stock => parameterTickerKey(stock.ticker)))) {
    const current = stockParameterRows(stocks, ticker)[0];
    if (!current) continue;
    const periods = parameterMAs(current);
    if (periods.length || (includeReset && stockMaParameters(current).resetDaily)) result[ticker] = periods;
  }
  return result;
}
