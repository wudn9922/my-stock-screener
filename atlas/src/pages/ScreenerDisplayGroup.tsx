import type { GrowthFile } from '../fundamentals/GrowthProvider';
import type { GroupItem } from '../report/schema';
import { formatPercent, formatRatio } from '../ui/format';
import { growthRecordFor } from './screenerFilters';
import './screener-display-group.css';

export const SCREENER_DISPLAY_GROUPS = {
  default: '預設',
  technical: '技術',
  fundamental: '基本面',
} as const;
export type ScreenerDisplayMode = keyof typeof SCREENER_DISPLAY_GROUPS;

export function ScreenerDisplaySelector({ mode, onSelect }: {
  mode: ScreenerDisplayMode;
  onSelect: (mode: ScreenerDisplayMode) => void;
}) {
  return (
    <div className="screener-display-options">
      <label>
        欄位
        <select aria-label="選股結果欄位" value={mode} onChange={(event) => onSelect(event.target.value as ScreenerDisplayMode)}>
          {Object.entries(SCREENER_DISPLAY_GROUPS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      {mode === 'fundamental' && <small>— 表示缺少可比較資料。</small>}
    </div>
  );
}

export function ScreenerDisplayMetrics({ mode, item, growth, growthSourceFailed }: {
  mode: Exclude<ScreenerDisplayMode, 'default'>;
  item: GroupItem;
  growth: GrowthFile | null | undefined;
  growthSourceFailed: boolean;
}) {
  const record = mode === 'fundamental' ? growthRecordFor(item, growth) : null;
  const eps = record?.epsYoY[0] ?? null;
  const revenue = record?.revYoY[0] ?? null;
  const missing = growth === undefined ? '載入中' : growth === null || growthSourceFailed ? '讀取失敗' : '—';
  const metrics = mode === 'technical' ? [
    { label: '近月報酬', detail: '近 21 個交易日報酬', value: formatPercent(item.metrics?.r21, 1) },
    { label: '量比', detail: '今日成交量 ÷ 前一交易日成交量', value: formatRatio(item.metrics?.volVsPrev) },
  ] : [
    { label: 'EPS年增', detail: '最新一季 EPS 年增率', value: eps !== null ? formatPercent(eps, 1) : record?.epsTurnQ[0] ? '轉盈' : missing },
    { label: '營收年增', detail: '最新一季營收年增率', value: revenue !== null ? formatPercent(revenue, 1) : missing },
  ];
  return (
    <span className="row-mas screener-display-metrics">
      {metrics.map(({ label, detail, value }) => (
        <span key={label} title={`${detail}：${value}`}>
          <span>{label}</span> <b>{value}</b>
        </span>
      ))}
    </span>
  );
}
