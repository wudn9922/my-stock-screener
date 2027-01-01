import type { GroupItem } from '../report/schema';
import type { FinancialHistory, PeriodKind } from './FinancialHistory';
import { METRICS, comparableValues, contextOf, metricSeries, yoy, type MetricId } from './financialMetrics';

export const MAX_PEERS = 4;

type PeerTheme = { name: string; constituents: readonly { symbol: string }[] };

/** Themes subdivide a matched industry, not license to compare different industries or markets. */
export function industryPeers(symbol: string, items: readonly GroupItem[], themes: readonly PeerTheme[] = []) {
  const industry = items.find(item => item.symbol === symbol)?.profile?.industry;
  const broad = industry ? items.filter(item => item.symbol !== symbol && item.profile?.industry === industry)
    .sort((a, b) => (b.profile?.marketCap ?? 0) - (a.profile?.marketCap ?? 0) || a.symbol.localeCompare(b.symbol)) : [];
  const matches = themes.filter(theme => theme.constituents.some(item => item.symbol === symbol))
    // If a company belongs to several baskets, prefer the most specific, not today's momentum rank.
    .sort((a, b) => a.constituents.length - b.constituents.length || a.name.localeCompare(b.name, 'zh-TW'));
  for (const theme of matches) {
    const members = new Set(theme.constituents.map(item => item.symbol));
    const fine = broad.filter(item => members.has(item.symbol));
    if (!fine.length) continue;
    return { peers: [...fine, ...broad.filter(item => !members.has(item.symbol))].slice(0, MAX_PEERS),
      basis: `優先依「${theme.name}」題材挑選，不足時再從「${industry}」補選` };
  }
  return { peers: broad.slice(0, MAX_PEERS), basis: `依「${industry}」產業分類挑選` };
}

export const PEER_COLUMNS = [
  { id: 'revenue', label: '營收年增', growth: true },
  { id: 'eps', label: 'EPS 年增', growth: true },
  { id: 'grossMargin', label: '毛利率', growth: false },
  { id: 'operatingMargin', label: '營業利益率', growth: false },
  { id: 'roe', label: 'ROE', growth: false },
  { id: 'fcfMargin', label: 'FCF 利潤率', growth: false },
] satisfies { id: MetricId; label: string; growth: boolean }[];

// Includes 52/53-week fiscal calendars without substituting an adjacent quarter.
const PEER_END_TOLERANCE_MS = 14 * 86_400_000;
const MIN_PEERS_FOR_MEDIAN = 3;
const dateMs = (date: string | null) => date === null ? NaN : Date.parse(`${date}T00:00:00Z`);

export function peerFigures(history: FinancialHistory, kind: PeriodKind, alignTo?: string | null) {
  const ctx = contextOf(history, kind);
  const ends = ctx.series.end.map((date, i) => ctx.series.secEnd?.[i] ?? date);
  let index = ends.length - 1;
  if (alignTo) {
    const anchor = dateMs(alignTo);
    let best = Infinity;
    for (const [i, end] of ends.entries()) {
      const distance = Math.abs(dateMs(end) - anchor);
      if (distance <= PEER_END_TOLERANCE_MS && distance < best) {
        best = distance;
        index = i;
      }
    }
  }
  // If there is no match, keep the latest row for display and explain its exclusion.
  const date = index < 0 ? null : ctx.series.end[index] ?? null;
  return {
    symbol: history.symbol, kind, market: history.market, currency: history.currency,
    date, comparisonEnd: index < 0 ? null : ends[index] ?? null,
    figures: PEER_COLUMNS.map(({ id, growth }) => {
      if (index < 0) return { value: null, reason: `沒有${kind === 'quarterly' ? '季度' : '年度'}資料` };
      if (!growth) return METRICS[id].compute(ctx, index);
      const values = comparableValues(metricSeries(ctx, id));
      const result = yoy(values, ends, index, METRICS[id].unit, id, ctx.series);
      return { value: result.value, reason: result.label ?? result.reason,
        baseEnd: result.baseIndex === null ? null : ends[result.baseIndex] };
    }),
  };
}

type PeerFigures = ReturnType<typeof peerFigures>;

export function peerExclusion(target: PeerFigures, peer: PeerFigures): string | null {
  if (peer.symbol === target.symbol) return '本股不列入同業中位數';
  if (peer.market !== target.market) return '市場不同';
  if (target.kind !== peer.kind || !target.comparisonEnd || !peer.comparisonEnd) return '沒有可對齊的期間';
  const distance = Math.abs(dateMs(target.comparisonEnd) - dateMs(peer.comparisonEnd));
  if (!(distance <= PEER_END_TOLERANCE_MS)) return '沒有期末日相差 14 天內的資料';
  return null;
}

export function metricExclusion(figure: PeerFigures['figures'][number]): string | null {
  if ('basis' in figure && figure.basis === 'approx') return '估算口徑';
  if (figure.value === null || !Number.isFinite(figure.value)) return figure.reason || '缺少可比較的數值';
  return null;
}

export function selectedPeerMedians(target: PeerFigures, selected: readonly PeerFigures[]) {
  const peers = [...new Map(selected.filter((peer) => !peerExclusion(target, peer)).map((peer) => [peer.symbol, peer])).values()];
  return PEER_COLUMNS.map((_, index) => {
    // Every current column is a dimensionless rate, including revenue/EPS YoY.
    const values = peers.flatMap((peer) => {
      const figure = peer.figures[index];
      return figure && figure.value !== null && !metricExclusion(figure) ? [figure.value] : [];
    }).sort((a, b) => a - b);
    const n = values.length;
    const mid = Math.floor(n / 2);
    const value = n < MIN_PEERS_FOR_MEDIAN ? null : n % 2 ? values[mid]! : values[mid - 1]! / 2 + values[mid]! / 2;
    return { n, value };
  });
}
