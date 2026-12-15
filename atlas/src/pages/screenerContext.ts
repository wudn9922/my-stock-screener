import type { Report, ReportGroup } from '../report/schema';
import { UNIVERSE_GROUP_KEYS, universeMarketOf, type UniverseMarketKey } from '../report/universe';
import { LINE_TRENDING_GROUP_KEY } from '../report/trendingStocks';
import { isScreenerWatchlistKey } from '../watchlists/screenerSource';
import { formatDateTime, formatPercent } from '../ui/format';

export type ScreenerMarketParam = 'tw' | 'us';

export function screenerInitialGroup(groups: readonly Pick<ReportGroup, 'key' | 'market'>[], group?: string, market?: ScreenerMarketParam) {
  if (!market || isScreenerWatchlistKey(group) || universeMarketOf(group) || group === LINE_TRENDING_GROUP_KEY || groups.some(row => row.key === group)) return group;
  const code: UniverseMarketKey = market === 'us' ? 'US' : 'TW';
  return groups.find(row => row.market === code)?.key ?? UNIVERSE_GROUP_KEYS[code];
}

export function screenerDataDate(market: UniverseMarketKey, marketAsOf: string | null | undefined, groupDate: string | null, report: Pick<Report, 'reportDate' | 'generatedAt'>) {
  const observed = marketAsOf ? formatDateTime(marketAsOf, false) : groupDate;
  const date = market === 'US' ? (observed ? `${observed}（美東）` : '未確認（美東）') : observed ?? formatDateTime(report.reportDate, false);
  const generated = report.generatedAt ? `報告產生時間 ${formatDateTime(report.generatedAt)}（台北）` :
    report.reportDate ? `報告日期 ${formatDateTime(report.reportDate, false)}（非交易資料日）` : undefined;
  return { date, generated };
}

export function nearMaEvidence(note: string) {
  const distances = new Map<number, number>();
  for (const match of note.matchAll(/(?:近\s*MA\s*(\d+)|MA\s*(\d+)\s*差距)\s*[（(]\s*([+−-]?\d+(?:\.\d+)?)\s*%\s*[）)]/giu)) {
    const days = Number(match[1] ?? match[2]);
    const distance = Number(match[3]?.replace('−', '-'));
    if (days > 0 && Number.isFinite(distance) && !distances.has(days)) distances.set(days, distance);
  }
  return [...distances].map(([days, distance]) => `MA${days}（${formatPercent(distance, 1)}）`);
}

export function comparisonEmptyLabel(period: string, result: { rows: readonly { kind: string }[] } | null | undefined, issue: string | null | undefined) {
  return result && !issue && !result.rows.some(row => row.kind !== "retained") ? `${period} 名單無變化` : null;
}
