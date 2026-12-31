import { useState } from 'react';
import type { PeFigures } from '../fundamentals/peFigures';
import type { GroupItem } from '../report/schema';
import { maDistance, maValue, compactShareCount, formatPercent, formatRatio } from './format';
import { MONTH_RETURN, MONTH_RETURN_PERIOD } from '../pages/screenerLabels';
import './marketColumns.css';

const labels = {
  symbol: '代號／名稱',
  trend: '走勢',
  price: '收盤／漲跌',
  volume: '成交量（張）',
  ratio: '量比',
  ma: 'MA20 乖離',
  pe: '本益比',
  rs: 'RS 百分位',
  high: '距 52 週高',
  month: MONTH_RETURN,
  technical: '技術',
  fundamental: '基本面',
};
type Key = keyof typeof labels;
type Sort = { key: Key; asc: boolean };
export function metric(item: GroupItem | undefined, key: Key, pe?: number | null) {
  const m = item?.metrics;
  switch (key) {
    case 'price':
      return item?.close;
    case 'volume':
      return item?.volume;
    case 'ma':
      return m?.ma?.[20] ?? (item ? maDistance(item.close, maValue(item.maValues, 20)) : null);
    case 'rs':
      return m?.rsRank;
    case 'high':
      return m?.fromHi52;
    case 'ratio':
    case 'technical':
      return m?.volVsPrev;
    case 'trend':
    case 'month':
      return m?.r21;
    case 'fundamental':
    case 'pe':
      return pe;
    default:
      return null;
  }
}
export function orderRows<T extends { symbol: string }>(
  rows: T[],
  sort: Sort | null,
  value: (row: T, key: Key) => number | null | undefined,
) {
  if (!sort) return rows;
  const sign = sort.asc ? 1 : -1;
  return [...rows].sort((a, b) => {
    if (sort.key === 'symbol') return sign * a.symbol.localeCompare(b.symbol);
    const x = value(a, sort.key),
      y = value(b, sort.key);
    return x == null ? (y == null ? 0 : 1) : y == null ? -1 : sign * (x - y);
  });
}
export function useColumns() {
  const [sort, set] = useState<Sort | null>(null);
  const headers = (keys: Key[], shares = false) =>
    keys.map((key) => (
      <span
        role="columnheader"
        key={key}
        aria-sort={sort?.key === key ? (sort.asc ? 'ascending' : 'descending') : 'none'}
      >
        <button
          type="button"
          title={key === 'trend' || key === 'month' ? MONTH_RETURN_PERIOD
            : key === 'ma' ? '收盤相對簡單 MA20（SMA20）的乖離；不同於 EMA20 篩選／排序' : undefined}
          onClick={() => set({ key, asc: sort?.key === key ? !sort.asc : key === 'symbol' })}
        >
          {shares && key === 'volume' ? '成交量（股）' : labels[key]}
          {sort?.key === key ? (sort.asc ? ' ↑' : ' ↓') : ''}
        </button>
      </span>
    ));
  return { sort, headers, reset: () => set(null) };
}
export type TtmPe = Pick<PeFigures, 'peTtm' | 'peTtmLoss' | 'peTtmMissing'>;
export function ttmPeNumber(pe?: TtmPe): number | null {
  return pe && !pe.peTtmMissing && !pe.peTtmLoss && pe.peTtm !== null && Number.isFinite(pe.peTtm) && pe.peTtm > 0
    ? pe.peTtm : null;
}
export function ttmPeText(pe?: TtmPe, tablePrecision = false): string {
  if (pe && !pe.peTtmMissing && pe.peTtmLoss) return '虧損';
  const value = ttmPeNumber(pe);
  return tablePrecision && value !== null ? value.toFixed(2) : formatRatio(value);
}
export function MetricCell({ item, column, shares = false, className, pe }: { item?: GroupItem; column: Key; shares?: boolean; className?: string; pe?: TtmPe }) {
  const value = metric(item, column);
  return (
    <span className={className ? `market-number ${className}` : 'market-number'}
      title={column === 'volume' && shares && value != null ? `${Math.trunc(value).toLocaleString('zh-TW')} 股` : undefined}>
      {column === 'pe' ? ttmPeText(pe, !/\.TWO?$/.test(item?.symbol ?? '')) : value == null
        ? '—'
        : column === 'volume'
          ? shares ? compactShareCount(value) : Math.trunc(value / 1000).toLocaleString('zh-TW')
          : column === 'rs'
            ? value
            : column === 'ratio'
              ? formatRatio(value)
              : formatPercent(value, 1)}
    </span>
  );
}
