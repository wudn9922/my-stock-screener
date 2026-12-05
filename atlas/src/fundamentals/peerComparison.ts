import type { GroupItem } from '../report/schema';
import type { FinancialHistory, PeriodKind } from './FinancialHistory';
import { METRICS, comparableValues, contextOf, metricSeries, yoy, type MetricId } from './financialMetrics';

/** An industry match is required; a shared broad sector alone is not a peer match. */
export function industryPeers(symbol: string, items: readonly GroupItem[]): GroupItem[] {
  const current = items.find((item) => item.symbol === symbol);
  const industry = current?.profile?.industry;
  if (!industry) return [];
  return items
    .filter((item) => item.symbol !== symbol && item.profile?.industry === industry)
    .sort((a, b) => (b.profile?.marketCap ?? 0) - (a.profile?.marketCap ?? 0))
    .slice(0, 4);
}

export const PEER_COLUMNS = [
  { id: 'revenue', label: '營收年增', growth: true },
  { id: 'eps', label: 'EPS 年增', growth: true },
  { id: 'grossMargin', label: '毛利率', growth: false },
  { id: 'operatingMargin', label: '營業利益率', growth: false },
  { id: 'roe', label: 'ROE', growth: false },
  { id: 'fcfMargin', label: 'FCF 利潤率', growth: false },
] satisfies { id: MetricId; label: string; growth: boolean }[];

export function peerFigures(history: FinancialHistory, kind: PeriodKind) {
  const ctx = contextOf(history, kind);
  const index = ctx.series.end.length - 1;
  // A missing period must stay nullable even with unchecked array indexing.
  const date = index < 0 ? null : ctx.series.end[index] ?? null;
  const comparisonEnd = index < 0 ? null : ctx.series.secEnd?.[index] ?? date;
  return {
    symbol: history.symbol,
    kind,
    market: history.market,
    currency: history.currency,
    date,
    comparisonEnd,
    figures: PEER_COLUMNS.map(({ id, growth }) => {
      if (index < 0) return { value: null, reason: `沒有${kind === 'quarterly' ? '季度' : '年度'}資料` };
      if (!growth) return METRICS[id].compute(ctx, index);
      // EPS growth on today's share basis (a 配股 or split between the two periods is not growth).
      const values = comparableValues(metricSeries(ctx, id));
      const result = yoy(values, ctx.series.end, index, METRICS[id].unit);
      return { value: result.value, reason: result.label ?? result.reason };
    }),
  };
}


// Nearly aligned period ends include 52/53-week retail calendars, but not old or shifted fiscal periods.
const PEER_END_TOLERANCE_MS = 14 * 86_400_000;
const MIN_PEERS_FOR_MEDIAN = 3;
const knownCurrency = (currency: string) => /^[A-Z]{3}$/.test(currency) && !['UNK', 'XXX', 'XTS'].includes(currency);
const dateMs = (date: string | null) => date === null ? NaN : Date.parse(`${date}T00:00:00Z`);

type PeerFigures = ReturnType<typeof peerFigures>;

export function selectedPeerMedians(target: PeerFigures, selected: readonly PeerFigures[]) {
  const targetEnd = dateMs(target.comparisonEnd);
  const comparablePeers = new Map<string, PeerFigures>();
  for (const peer of selected) {
    const endDistance = Math.abs(targetEnd - dateMs(peer.comparisonEnd));
    if (peer.symbol === target.symbol || peer.kind !== target.kind || peer.market !== target.market ||
        !Number.isFinite(endDistance) || endDistance > PEER_END_TOLERANCE_MS) continue;
    comparablePeers.set(peer.symbol, peer);
  }
  return PEER_COLUMNS.map((column, index) => {
    const values = [...comparablePeers.values()].flatMap((peer) => {
      // Currency affects YoY comparisons, but not same-statement ratios such as operating margin.
      if (column.growth && (!knownCurrency(target.currency) || peer.currency !== target.currency)) return [];
      const figure = peer.figures[index];
      return figure?.value != null && Number.isFinite(figure.value) &&
        !('basis' in figure && figure.basis === 'approx') ? [figure.value] : [];
    }).sort((a, b) => a - b);
    const n = values.length;
    const mid = Math.floor(n / 2);
    const value = n < MIN_PEERS_FOR_MEDIAN ? null : n % 2 ? values[mid]! : values[mid - 1]! / 2 + values[mid]! / 2;
    return { n, value };
  });
}
