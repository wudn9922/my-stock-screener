import type { GrowthRecord } from '../fundamentals/GrowthProvider';
import { formatPercent } from '../ui/format';

export function presentQuarterlyEps(record?: GrowthRecord | null) {
  const rate = record?.epsYoY[0] ?? null;
  const pair = record?.epsLatestPair;
  const low = pair != null && Math.abs(pair.prior) < 0.1;
  const exceptional = low || (rate !== null && rate > 999);
  const exact = pair
    ? `本季 EPS ${pair.current}、去年同季 EPS ${pair.prior}（${pair.basis === 'basic' ? '基本' : '稀釋'} EPS；可比較股本基準）`
    : '來源未提供兩季原始 EPS';
  return {
    exceptional,
    label: low ? '基期過低' : exceptional ? '>999%' : rate !== null ? formatPercent(rate, 1) : record?.epsTurnQ[0] ? '轉盈' : null,
    detail: exceptional ? `最新一季 EPS 年增率：${exact}` : '最新一季 EPS 年增率',
  };
}
