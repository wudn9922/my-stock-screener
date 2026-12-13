import { useInsiderBuys } from '../ui/useInsiderBuys';
import { useMonthlyRevenue } from '../ui/useMonthlyRevenue';
import { monthlyRevenueCoverageNotice } from '../report/monthlyRevenue';
import { PageFooterNote } from '../ui/PageFooterNote';
import { screenerCsv, screenerCsvName } from './screenerCsv';
import { SCREENER_DISPLAY_GROUPS, ScreenerDisplayMetrics, ScreenerDisplaySelector, type ScreenerDisplayMode } from './ScreenerDisplayGroup';
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type MouseEvent, type UIEvent } from 'react';
import { ArrowDownUp, Info, Globe2, Search, SlidersHorizontal, X } from 'lucide-react';
import type { PageProps } from './pageProps';
import { ReportGate } from './ReportGate';
import { itemStatusOf, type GroupItem, type Report, type ReportGroup } from '../report/schema';
import { getPeFigures, getScreenerPeFigures, type PeFigures, type ScreenerPeFigures } from '../app/dataSources';
import { HelpDisclosure } from '../ui/HelpDisclosure';
import { ConsoleDialog } from '../ui/ConsoleDialog';
import { LEVEL_TEXT } from '../ui/financials/qualityLabels';
import { usePageActive } from '../app/pageActivity';
import { chartList } from '../app/listContext';
import { ScreenerChanges } from '../ui/ScreenerChanges';
import { SignalOutcomesCard } from '../ui/SignalOutcomesCard';
import {
  fetchTrendingStocks, LINE_TRENDING_GROUP_KEY, trendingStocksGroup, trendingStocksStale, type TrendingStocksResult,
} from '../report/trendingStocks';
import { mapWithConcurrency } from './worldPerformance';
import {
  METRIC_SORTS,
  SORT_LABELS,
  STATUS_VIEWS,
  STATUS_VIEW_LABELS,
  filterAndSortItems,
  gateForPill,
  isGrowthPill,
  isRedundantRowNote,
  itemsForView,
  metricPill,
  resultCountText,
  rowMetricPills,
  statusCounts,
  type MetricPill,
  type PillContent,
  type SortMode,
  type StatusView,
} from './screenerItems';
import {
  accelCoverage,
  activeChips,
  ambushLiquidityUnavailable,
  applyFilters,
  insiderBuysUnavailable,
  filterAvailability,
  growthQualityAvailability,
  growthRecordFor,
  growthSourceFields,
  GROWTH_NUMERIC_KEYS,
  GROWTH_SOURCE_KEYS,
  gateCoverage,
  streakCoverage,
  needsGrowth,
  needsMonthlyRevenue,
  parseFilters,
  removeFilter,
  serializeFilters,
  type ChipId,
  type FilterContext,
  type FilterState,
  type FundamentalKind,
  type FixedScreenerMas,
} from './screenerFilters';
import { useScreenerFixedMAs } from './useScreenerFixedMAs';
import {
  UNIVERSE_GROUP_KEYS,
  UNIVERSE_LABELS,
  loadUniverse,
  universeGroup,
  universeMarketOf,
  type UniverseLoadResult,
  type UniverseMarketKey,
} from '../report/universe';
import { growthSourceStatus, loadMarketGrowth, type GrowthFile } from '../fundamentals/GrowthProvider';
import { loadPeRiverFile, type PeRiverFile } from '../fundamentals/peRiverRank';
import { FilterSheet } from '../ui/FilterSheet';
import {
  displayTicker,
  formatDateTime,
  formatPercent,
  formatPrice,
  formatRatio,
  maDistance,
  maValue,
  toneClass,
} from '../ui/format';
import { serializeRoute } from '../app/routes';
import { getMarketProfile } from '../market-data/MarketProfile';
import { PageState } from '../ui/PageState';
import '../ui/filter-sheet.css';
import '../ui/screener-status.css';
import { EarningsBadge } from '../ui/EarningsBadge';
import { createWatchlist } from '../watchlists/model';
import { watchlistStore } from '../watchlists/store';
import { isScreenerWatchlistKey, screenerWatchlist, screenerWatchlistKey, watchlistScreenerGroup } from '../watchlists/screenerSource';
import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { CloudRestoreNotice } from '../watchlists/CloudRestoreNotice';
import '../ui/research.css';
import './screener-overview.css';
import { StockChartList } from '../ui/StockChartList';
import { useStockParameters } from '../cloud/useStockParameters';
import { useCompactLayout } from '../ui/useCompactLayout';

const ROW_HEIGHT = 64;
const OVERSCAN = 8;
const KIND_LABELS: Record<ReportGroup['kind'], string> = { fixed: '精選', custom: '自訂', scan: '掃描' };
const MARKETS: UniverseMarketKey[] = ['TW', 'US'];
const EMPTY_GROUP_ITEMS: GroupItem[] = [];

type UniverseState = { status: 'idle' } | { status: 'loading' } | UniverseLoadResult;

function GroupChips({
  groups,
  reportDay,
  active,
  universeCounts,
  trendingGroup,
  onChange,
  compactMarket,
}: {
  groups: readonly ReportGroup[];
  reportDay: string;
  active: string;
  universeCounts: Partial<Record<UniverseMarketKey, number>>;
  trendingGroup: ReportGroup;
  onChange: (key: string) => void;
  /** Phone and tablet: only this market's row is shown (the 台股｜美股 switch picks it). */
  compactMarket?: UniverseMarketKey;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.scrollIntoView?.({ block: 'nearest', inline: 'center' });
  }, [active]);
  return (
    <div className="group-chips" ref={ref} role="group" aria-label="選股群組">
      {MARKETS.map((market) => {
        const list = groups.filter((group) => group.market === market);
        const universeKey = UNIVERSE_GROUP_KEYS[market];
        return (
          <div key={market} className={compactMarket && compactMarket !== market ? 'chip-row is-other-market' : 'chip-row'}>
            <span className="chip-row-label">{market === 'TW' ? '台股' : '美股'}</span>
            <button
              type="button"
              className={`chip universe-chip ${universeKey === active ? 'active' : ''}`}
              aria-pressed={universeKey === active}
              aria-label={UNIVERSE_LABELS[market]}
              title={`${UNIVERSE_LABELS[market]}：數字為來源名單總檔數，不是符合檔數`}
              onClick={() => onChange(universeKey)}
            >
              <Globe2 size={14} aria-hidden="true" />
              {market === 'US' ? '全市場篩選' : '全市場'}
              {universeCounts[market] !== undefined && <span className="chip-count">{universeCounts[market]}</span>}
            </button>
            {market === 'US' && (
              <button type="button" className={`chip ${active === LINE_TRENDING_GROUP_KEY ? 'active' : ''}`}
                aria-pressed={active === LINE_TRENDING_GROUP_KEY} onClick={() => onChange(LINE_TRENDING_GROUP_KEY)}>
                LINE 熱門
                {trendingGroup.items.length > 0 && <span className="chip-count">{trendingGroup.items.length}</span>}
              </button>
            )}
            {list.map((group) => {
              const { matched, unmatched, failed } = statusCounts(group.items);
              return (
              <button
                key={group.key}
                type="button"
                className={`chip ${group.key === active ? 'active' : ''}`}
                aria-pressed={group.key === active}
                title={group.kind === 'fixed' ? `${group.name}：日報日期 ${reportDay}，符合 ${matched} 檔、未符合 ${unmatched} 檔、資料無法判定 ${failed} 檔` : undefined}
                onClick={() => onChange(group.key)}
              >
                {group.name.replace(/^(?:🇹🇼|🇺🇸)?\s*(?:台股|美股)\s*[-－]?\s*/u, '')}
                {market === 'US' && group.key === 'us_all' && '（日報）'}
                <span className="chip-count">{matched}</span>
                {unmatched > 0 && <span className="chip-unmatched">未符合 {unmatched}</span>}
                {failed > 0 && <span className="chip-unavailable">資料無法判定 {failed}</span>}
                {group.kind !== 'fixed' && <span className="chip-kind">{KIND_LABELS[group.kind]}</span>}
              </button>
              );
            })}
          </div>
        );
      })}
    </div>
  );
}

/** Full-scale distance for the bars: the largest first-MA distance in the list, never below ±5%. */
function maBarScale(items: readonly GroupItem[]) {
  let scale = 5;
  for (const item of items) {
    const period = item.maList[0];
    const distance = period === undefined ? null : maDistance(item.close, maValue(item.maValues, period));
    if (distance !== null && Number.isFinite(distance)) scale = Math.max(scale, Math.abs(distance));
  }
  return scale;
}

/** Distance to the row's first MA as a centred bar: right (up) for above, left (down) for below, full at ±scale%. */
function MaBar({ distance, scale = 20 }: { distance: number | null; scale?: number }) {
  const width = distance === null ? 0 : (Math.min(Math.abs(distance), scale) / scale) * 50;
  return (
    <span className={`row-ma-bar ${toneClass(distance)}`} aria-hidden="true">
      <span className="ma-bar-track">
        <span className="ma-bar-fill" style={{ width: `${width}%` }} />
      </span>
      <span className="ma-bar-value">{formatPercent(distance, 1)}</span>
    </span>
  );
}

function Row({
  item,
  pe,
  pills,
  growth,
  growthSourceFailed,
  filters,
  fixedMAs,
  top,
  onOpen,
  marketDate,
  compact = false,
  barScale,
  displayMode,
}: {
  item: GroupItem;
  pe: PeFigures | undefined;
  pills: readonly MetricPill[];
  growth: GrowthFile | null | undefined;
  growthSourceFailed: boolean;
  /** The applied conditions: 「含虧轉盈」 (whether a turnaround counts) and the growth gates the pills count against. */
  filters: FilterState;
  fixedMAs?: FixedScreenerMas;
  top: number;
  onOpen: () => void;
  marketDate?: string | null;
  /** Phone and tablet grid: distance bar, P/E column, ▲/▼ change; the MA list and the note move into the title. */
  compact?: boolean;
  barScale?: number;
  displayMode: ScreenerDisplayMode;
}) {
  const [growthDetail, setGrowthDetail] = useState<PillContent['growth']>();
  const tone = toneClass(item.changePct);
  const status = itemStatusOf(item);
  const ticker = <b>{displayTicker(item.symbol)}</b>;
  const metricPills = (displayMode === 'default' ? pills : []).flatMap((key) => {
    const pill = metricPill(item, key, growth, filters.turn, gateForPill(filters, key), fixedMAs);
    return pill ? [{ key, pill }] : [];
  });
  // A failed row has no close, so its MA distances would only read "—".
  const distances = (status === 'failed' ? [] : item.maList).slice(0, 3).map((period) => ({
    period,
    distance: maDistance(item.close, maValue(item.maValues, period)),
  }));
  const note = item.note && !isRedundantRowNote(item.note) ? item.note : '';
  const change = formatPercent(item.changePct);
  const changeSign = /^[+-]/.test(change) ? change[0] : '';
  const shownPills = compact
    ? [...metricPills.filter(({ pill }) => pill.growth), ...metricPills.filter(({ pill }) => !pill.growth)].slice(0, 2)
    : metricPills;
  const peEligible = status !== 'failed' && !item.symbol.startsWith('^');
  const pePending = peEligible && pe === undefined;
  const ttmMissing = pe?.peTtmMissing;
  const hasPe = !!pe && (ttmMissing || pe.pe !== null || pe.peTtm !== null || pe.peTtmLoss || pe.peLoss);
  const peBasis = ttmMissing || pe?.peTtmLoss || pe?.peTtm != null ? '近四季' : '年度';
  const peDescription = pe && (ttmMissing ? '近四季 EPS 資料不足' : hasPe ? [
    `近四季本益比：${pe.peTtmLoss ? '虧損，不適用' : pe.peTtm === null ? '暫無資料' : formatRatio(pe.peTtm)}`,
    `${pe.fiscalYear == null ? '' : `${pe.fiscalYear} `}年度本益比：${pe.peLoss ? '虧損，不適用' : pe.pe === null ? '暫無資料' : formatRatio(pe.pe)}`,
  ].join('；') : pe.reason);
  const unresolvedPeText = pePending ? '本益比載入中' : peEligible && !hasPe ? peDescription ?? '本益比暫無資料' : null;
  const compactTitle = compact
    ? [distances.length ? `距 ${distances.map(({ period, distance }) => `MA${period} ${formatPercent(distance, 1)}`).join('、')}` : '', note]
      .filter(Boolean)
      .join(' · ')
    : '';
  const rowProps = {
    className: status === 'matched' ? 'screener-row' : `screener-row is-${status}`,
    style: { transform: `translateY(${top}px)` },
    title: compactTitle || undefined,
  };
  const linkProps = {
    href: serializeRoute({ page: 'chart', symbol: item.symbol, tf: '1D' }),
    onClick: (event: MouseEvent<HTMLAnchorElement>) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey) return;
      event.preventDefault();
      onOpen();
    },
  };
  const identity = (
    <span className="row-id">
      {status === 'matched' ? (
        ticker
      ) : (
        <span className="row-sym">
          {ticker}
          <span className={`status-badge ${status}`} title={status === 'failed' ? '缺少可用行情，無法判定是否符合均線條件' : '有行情，但未符合均線條件'}>
            {status === 'failed' ? '無法判定' : STATUS_VIEW_LABELS[status]}
          </span>
        </span>
      )}
      <EarningsBadge symbol={item.symbol} />
      <small>{item.name !== item.symbol ? item.name : getMarketProfile(item.symbol).market === 'TW' ? '台股' : '美股'}</small>
      {marketDate && item.asOf !== marketDate && (
        <small className="row-observation-date" title={`市場資料日 ${marketDate}；本列未與其他日期直接比較`}>
          {item.asOf ? `資料日 ${item.asOf}` : '資料日不明'}
        </small>
      )}
    </span>
  );
  const defaultMetricCell = displayMode === 'default' && (
      <span className={shownPills.length ? 'row-mas has-metrics' : 'row-mas'}>
        {shownPills.map(({ key, pill }) => pill.growth ? (
          <button
            key={key}
            type="button"
            className="growth-pill"
            aria-label={[pill.text, ...pill.growth.marks, '資料說明'].join(' ')}
            aria-haspopup="dialog"
            onClick={() => setGrowthDetail(pill.growth)}
          >
            <span className={`metric-pill ${pill.tone}`} title={pill.title}>{pill.text}</span>
            {pill.growth.marks.length > 0 && (
              <span className="growth-pill-marks">
                {pill.growth.marks.map((mark) => <span key={mark}>{mark}</span>)}
              </span>
            )}
          </button>
        ) : (
          <span key={key} className={`metric-pill ${pill.tone}`} title={pill.title}>
            {pill.text}
          </span>
        ))}
        {compact && !shownPills.length && <MaBar distance={distances[0]?.distance ?? null} scale={barScale} />}
        {distances.map(({ period, distance }) => (
          <span key={period} className={`ma-pill ${toneClass(distance)}`} title={`收盤相對 MA${period} 的乖離`}>
            MA{period} {distance === null ? '—' : formatPercent(distance, 1)}
          </span>
        ))}
        {/* Repeats the close and MA pills, so it is hidden; search still reads the note. */}
        {note && <span className="row-note">{note}</span>}
      </span>
  );
  const cells = (
    <>
      {displayMode === 'default' ? defaultMetricCell : (
        <ScreenerDisplayMetrics mode={displayMode} item={item} growth={growth} growthSourceFailed={growthSourceFailed} />
      )}
      <span className="row-pe" title={unresolvedPeText ?? peDescription ?? undefined}>
        {hasPe && pe ? (
          <>
            <span className="sr-only">{peDescription}</span>
            {ttmMissing ? (
              <span className="row-pe-none" aria-hidden="true">—</span>
            ) : pe.peTtmLoss || (pe.peTtm === null && pe.pe === null) ? (
              <span className="pe-loss" aria-hidden="true">虧損</span>
            ) : (
              <span className="pe-value" aria-hidden="true">{formatRatio(pe.peTtm ?? pe.pe)}</span>
            )}
            <small className="pe-basis" aria-hidden="true">{peBasis}</small>
            {pe.peTtm !== null && pe.peLoss && (
              <small className="pe-other-basis" aria-hidden="true">年度虧損</small>
            )}
          </>
        ) : unresolvedPeText ? (
          <>
            <span className="sr-only">{unresolvedPeText}</span>
            <span className="row-pe-none" aria-hidden="true">{pePending ? '…' : '—'}</span>
          </>
        ) : compact ? (
          <span className="row-pe-none">—</span>
        ) : null}
      </span>
      <span className={`row-quote ${tone}`}>
        <b>{formatPrice(item.close)}</b>
        {/* Phone and tablet draw ▲/▼ before the unsigned value; the signed text stays on wider screens. */}
        <span className="change-pill"><i className="change-sign">{changeSign}</i>{changeSign ? change.slice(1) : change}</span>
      </span>
    </>
  );
  if (!shownPills.some(({ pill }) => pill.growth)) return <a {...rowProps} {...linkProps}>{identity}{cells}</a>;
  // Keep the chart link and the growth details buttons separate interactive targets.
  return (
    <div {...rowProps}>
      <a {...linkProps} className="screener-row-link" aria-label={`開啟 ${displayTicker(item.symbol)} ${item.name} 圖表`}>{identity}</a>
      {cells}
      {growthDetail && (
        <ConsoleDialog title={`${displayTicker(item.symbol)} 成長率資料`} onClose={() => setGrowthDetail(undefined)}>
          {growthDetail.details.map((line, index) => <p key={index}>{line}</p>)}
          <button type="button" className="ghost-button" onClick={() => setGrowthDetail(undefined)}>關閉</button>
        </ConsoleDialog>
      )}
    </div>
  );
}

/** The screener's `f` parameter, read from the address bar (the site router keeps it there). */
/** Shortest 52-week window among rows that do not have a full year yet (median of the short ones). */
function shortHighWindow(items: readonly GroupItem[]): number | null {
  const bars = items.map((item) => item.metrics?.hiBars ?? 0).filter((n) => n > 0);
  if (!bars.length) return null;
  bars.sort((a, b) => a - b);
  const median = bars[Math.floor(bars.length / 2)]!;
  return median < 240 ? median : null;
}

/** Placeholder while a full-market list loads, or why it cannot be shown. */
function UniverseStatus({ state, market, onRetry }: { state: UniverseState; market: UniverseMarketKey; onRetry: () => void }) {
  if (state.status === 'idle' || state.status === 'loading') return <PageState kind="loading" title="載入全市場資料…" />;
  if (state.status === 'ok')
    return <PageState kind="empty" title={`${UNIVERSE_LABELS[market]}資料尚未產生`} message="每日報告更新後提供。你仍可使用其他群組。" />;
  return (
    <PageState
      kind={state.status === 'missing' ? 'empty' : 'error'}
      title={state.status === 'missing' ? '全市場資料尚未產生' : '全市場資料暫時無法顯示'}
      message={`${state.message}你仍可使用其他群組。`}
      onRetry={onRetry}
    />
  );
}

function useUniverse(market: UniverseMarketKey | null) {
  const [state, setState] = useState<UniverseState>({ status: 'idle' });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!market) return;
    let live = true;
    setState((previous) => (previous.status === 'ok' ? previous : { status: 'loading' }));
    void loadUniverse().then((result) => {
      if (live) setState(result);
    });
    return () => {
      live = false;
    };
  }, [market, attempt]);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { state, retry };
}

function useTrendingStocks(wanted: boolean) {
  const [state, setState] = useState<TrendingStocksResult>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!wanted) return;
    const abort = new AbortController();
    setState(undefined);
    void fetchTrendingStocks(abort.signal).then(result => {
      if (!abort.signal.aborted) setState(result);
    });
    return () => abort.abort();
  }, [wanted, attempt]);
  return { state, retry: () => setAttempt(n => n + 1) };
}

/** One shared market snapshot for growth conditions, EPS sorting and the visible fundamental cells. */
function useGrowth(wanted: boolean, market: 'TW' | 'US', attempt = 0) {
  const [loaded, setLoaded] = useState<{ market: 'TW' | 'US'; attempt: number; file: GrowthFile | null; sourceFailed: boolean } | null>(null);
  const lastAttempt = useRef(0);
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    // An explicit retry bypasses the provider's failed-request cooldown.
    const refresh = attempt !== lastAttempt.current;
    lastAttempt.current = attempt;
    void loadMarketGrowth(market, refresh)
      .then(file => {
        const { reportFailed, yahooFailed } = growthSourceStatus();
        if (live) setLoaded({ market, attempt, file, sourceFailed: reportFailed || (market === 'US' && yahooFailed) });
      })
      .catch(() => { if (live) setLoaded({ market, attempt, file: null, sourceFailed: true }); });
    return () => { live = false; };
  }, [wanted, market, attempt]);
  // Neither another market nor the result of a previous retry may verify this request.
  const current = loaded?.market === market && loaded.attempt === attempt ? loaded : null;
  return { growth: current?.file, loading: wanted && current === null, sourceFailed: current?.sourceFailed ?? false };
}

/** Load the entire source group, never just the virtualized rows or another market's figures. */
function useScreenerPe(wanted: boolean, market: 'TW' | 'US', items: readonly GroupItem[], attempt: number) {
  const [loaded, setLoaded] = useState<{ market: 'TW' | 'US'; items: readonly GroupItem[]; attempt: number; data: ScreenerPeFigures | null }>();
  useEffect(() => {
    if (!wanted) {
      // Keep usable figures for row display; a failed request must not masquerade as a fresh load.
      setLoaded(previous => previous?.data === null ? undefined : previous);
      return;
    }
    let live = true;
    void getScreenerPeFigures(items, market, undefined, attempt > 0).then(data => {
      if (live) setLoaded({ market, items, attempt, data });
    }).catch(() => { if (live) setLoaded({ market, items, attempt, data: null }); });
    return () => { live = false; };
  }, [wanted, market, items, attempt]);
  return loaded?.market === market && loaded.items === items && loaded.attempt === attempt ? loaded.data : undefined;
}

/** The market's P/E river percentiles (one small file); undefined while loading, null when unavailable. */
function useScreenerPeRiver(wanted: boolean, market: 'TW' | 'US', attempt: number) {
  const [loaded, setLoaded] = useState<{ market: 'TW' | 'US'; attempt: number; data: PeRiverFile | null }>();
  useEffect(() => {
    if (!wanted) {
      // Keep usable figures for row display; a failed request must not masquerade as a fresh load.
      setLoaded(previous => previous?.data === null ? undefined : previous);
      return;
    }
    let live = true;
    void loadPeRiverFile(market).then(data => {
      if (live) setLoaded({ market, attempt, data });
    }).catch(() => { if (live) setLoaded({ market, attempt, data: null }); });
    return () => { live = false; };
  }, [wanted, market, attempt]);
  return loaded?.market === market && loaded.attempt === attempt ? loaded.data : undefined;
}

function ScreenerView({
  report,
  group: requested,
  f: appliedFilter,
  navigate,
  openChart,
}: { report: Report; group?: string; f?: string } & Pick<PageProps, 'navigate' | 'openChart'>) {
  const groups = report.groups;
  const store = watchlistStore();
  const { document: watchlists, error: watchlistError } = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const manualLists = watchlists.lists.filter(list => list.kind === 'manual');
  const ruleLists = watchlists.lists.filter(list => list.kind === 'rules');
  const manualList = screenerWatchlist(manualLists, requested, !!appliedFilter);
  const unavailableWatchlist = isScreenerWatchlistKey(requested) && !manualList;
  const isTrending = requested === LINE_TRENDING_GROUP_KEY;
  const universeMarket = universeMarketOf(requested);
  const sourceMarket = manualList ? (manualList.symbols.length ? manualList.market : null) : isTrending ? 'US' : universeMarket;
  const { state: universe, retry: retryUniverse } = useUniverse(sourceMarket);
  const universeData = universe.status === 'ok' ? universe.universe : null;
  const sourceMarketData = sourceMarket ? universeData?.markets[sourceMarket] : undefined;
  const universeMarketData = universeMarket ? (universeData?.markets[universeMarket] ?? null) : null;
  const { state: trending, retry: retryTrending } = useTrendingStocks(isTrending);
  const trendingData = trending?.status === 'ok' ? trending.data : undefined;
  const trendingGroup = useMemo(() => trendingStocksGroup(trendingData, universeData?.markets.US), [trendingData, universeData]);
  const manualSource = useMemo(() => manualList ? watchlistScreenerGroup(manualList, sourceMarketData?.items ?? EMPTY_GROUP_ITEMS) : null,
    [manualList, sourceMarketData]);
  const group: ReportGroup | undefined = manualSource?.group ?? (isTrending ? trendingGroup : universeMarket
    ? universeMarketData
      ? universeGroup(universeMarketData)
      : { key: UNIVERSE_GROUP_KEYS[universeMarket], name: UNIVERSE_LABELS[universeMarket], market: universeMarket, kind: 'scan', maList: [20, 50, 200], items: EMPTY_GROUP_ITEMS }
    : (groups.find((g) => g.key === requested) ?? groups[0]));
  const market = group?.market ?? 'TW';

  // Temporary conditions belong to this URL. A fresh visit never restores old market preferences.
  const filterText = appliedFilter ?? '';
  const filters = useMemo(() => parseFilters(filterText), [filterText]);
  const routeTo = useCallback(
    (key: string | undefined, text: string, replace: boolean) =>
      navigate({ page: 'screener', ...(key ? { group: key } : {}), ...(text ? { f: text } : {}) }, { replace }),
    [navigate],
  );
  const setFilters = (next: FilterState) => {
    const text = serializeFilters(next);
    routeTo(group?.key ?? requested, text, true);
  };

  const [query, setQuery] = useState('');
  const [view, setView] = useState<StatusView>('all');
  const [sort, setSort] = useState<SortMode>('default');
  const [displayMode, setDisplayMode] = useState<ScreenerDisplayMode>('default');
  const [sheetOpen, setSheetOpen] = useState(false);
  const [charts, setCharts] = useState(false);
  const chartParameters = useStockParameters(charts);
  const [savingList, setSavingList] = useState(false);
  const [listName, setListName] = useState('');
  const [saveError, setSaveError] = useState<string | null>(null);
  const [noteOpen, setNoteOpen] = useState(false);
  const [explainSymbol, setExplainSymbol] = useState("");
  const [draftNeedsGrowth, setDraftNeedsGrowth] = useState(false);
  const [scroll, setScroll] = useState({ top: 0, height: 600 });
  const [pe, setPe] = useState<Record<string, PeFigures>>({});
  const listRef = useRef<HTMLDivElement>(null);
  const filterButtonRef = useRef<HTMLButtonElement>(null);
  const compact = useCompactLayout();
  const pageActive = usePageActive();
  // The 台股｜美股 switch returns to the group last shown in that market.
  const lastGroupOf = useRef<Partial<Record<UniverseMarketKey, string>>>({});

  const groupItems = group?.items ?? EMPTY_GROUP_ITEMS;
  const groupDates = useMemo(() => [...new Set(groupItems.flatMap(item =>
    item.asOf && /^\d{4}-\d{2}-\d{2}$/.test(item.asOf) ? [item.asOf] : [],
  ))].sort(), [groupItems]);
  // Fixed and custom groups also list their unmatched / failed stocks; full-market lists never do.
  const counts = useMemo(() => statusCounts(groupItems), [groupItems]);
  const showStatusViews = !manualList && !universeMarket && (counts.unmatched > 0 || counts.failed > 0);
  const activeView: StatusView = showStatusViews ? view : 'all';
  const viewItems = useMemo(() => itemsForView(groupItems, activeView), [groupItems, activeView]);
  const hasMetrics = useMemo(() => groupItems.some((item) => item.metrics), [groupItems]);
  const sortModes = (Object.keys(SORT_LABELS) as SortMode[]).filter(
    (mode) => !METRIC_SORTS.includes(mode) || hasMetrics,
  );
  const activeSort = sortModes.includes(sort) ? sort : 'default';
  const { fixedMAs, maReferenceReason } = useScreenerFixedMAs(filters.ema20 !== null || sheetOpen || activeSort === 'ma', groupItems);
  const hasFixedMAs = !!fixedMAs && Object.keys(fixedMAs).length > 0;
  const displayNeedsGrowth = pageActive && !charts && displayMode === 'fundamental' && viewItems.length > 0;
  const wantGrowth = displayNeedsGrowth || needsGrowth(filters) || activeSort === 'eps' || (sheetOpen && draftNeedsGrowth);
  const [growthAttempt, setGrowthAttempt] = useState(0);
  const { growth, loading: growthLoading, sourceFailed: growthSourceFailed } = useGrowth(wantGrowth, market, growthAttempt);
  const [peAttempt, setPeAttempt] = useState(0);
  const [peRiverAttempt, setPeRiverAttempt] = useState(0);
  const peFigures = useScreenerPe(!!filters.pe || sheetOpen, market, groupItems, peAttempt);
  const observationDate = sourceMarketData?.asOf;
  const peRiver = useScreenerPeRiver(!!filters.per || sheetOpen, market, peRiverAttempt);
  const retryPe = () => setPeAttempt(attempt => attempt + 1);
  const retryPeRiver = () => setPeRiverAttempt(attempt => attempt + 1);
  const [monthlyRevenueAttempt, setMonthlyRevenueAttempt] = useState(0);
  const monthlyRevenue = useMonthlyRevenue(market === 'TW' && (sheetOpen || needsMonthlyRevenue(filters)), monthlyRevenueAttempt);
  // Source-wide loading/failure is not a per-stock missing value: no result can be verified yet.
  const monthlyRevenueBlocked = market === 'TW' && needsMonthlyRevenue(filters) && !monthlyRevenue;
  const [insiderAttempt, setInsiderAttempt] = useState(0);
  const insiderBuys = useInsiderBuys(market === 'US' && (sheetOpen || !!filters.insiderCluster), insiderAttempt);
  const insiderSourceStatus = insiderBuysUnavailable({ market, insiderBuys });
  const insiderBlocked = !!filters.insiderCluster && insiderSourceStatus !== null;

  // Only the applied conditions filter rows, regardless of what requested the growth data.
  const context = useMemo<FilterContext>(() => ({ market, growth, growthLoading, monthlyRevenue, insiderBuys, pe: peFigures, peRiver, asOf: observationDate, fixedMAs, maReferenceReason }), [market, growth, growthLoading, monthlyRevenue, insiderBuys, peFigures, peRiver, observationDate, fixedMAs, maReferenceReason]);
  // Preserve the strict group-wide reasons for saved-watchlist baseline protection.
  // The screener evaluates missing comparisons per stock once the required source fields exist.
  const sourceAvailability = useMemo(() => filterAvailability(groupItems, context), [groupItems, context]);
  const growthFields = useMemo(() => growth ? growthSourceFields(growth, market) : null, [growth, market]);
  // Numeric values may all be null inside a valid group; that is per-stock missingness.
  // A group with no matching records at all is unverified and must remain blocked.
  const growthGroupHasRecords = !!growth && groupItems.some(item => growthRecordFor(item, growth) !== null);
  const availability = useMemo(() => {
    const shown = market === 'TW' && monthlyRevenue
      ? { ...sourceAvailability, mrev: null, mrev3: null }
      : { ...sourceAvailability };
    if (growthFields && growthGroupHasRecords) {
      for (const key of GROWTH_NUMERIC_KEYS) if (growthFields[key]) shown[key] = null;
    }
    // These fields trigger the same-day restriction in applyFilters. Keep the
    // group-wide baseline for saved lists and other fields unchanged.
    const current = filterAvailability(context.asOf ? viewItems.filter(item => item.asOf === context.asOf) : viewItems, context);
    for (const key of ['rs', 'rs1', 'rs3', 'vr', 'vol', 'amt'] as const) shown[key] = current[key];
    // Unlike numeric gates, the quality exclusions retain unknown individual quality
    // when the same-market source is usable. Use the actual candidate rows, as applyFilters does.
    return { ...shown, ...growthQualityAvailability(viewItems, context) };
  }, [market, monthlyRevenue, sourceAvailability, growthFields, growthGroupHasRecords, viewItems, context]);
  const monthlyMissingReasons = useMemo(() => market === 'TW' && monthlyRevenue ? [
    filters.mrev ? sourceAvailability.mrev : null,
    filters.mrev3 != null ? sourceAvailability.mrev3 : null,
  ].filter((reason): reason is string => !!reason) : [], [market, monthlyRevenue, filters.mrev, filters.mrev3, sourceAvailability]);
  const chips = useMemo(() => activeChips(filters, availability, market, hasFixedMAs), [filters, availability, market, hasFixedMAs]);
  const growthUnavailableFor = useCallback((state: FilterState) => needsGrowth(state) &&
    (!growth || activeChips(state, availability, market, hasFixedMAs).some(chip =>
      chip.id !== 'turn' && GROWTH_SOURCE_KEYS.some(key => key === chip.key) && !!chip.unavailable)),
  [growth, availability, market, hasFixedMAs]);
  const growthBlocked = growthUnavailableFor(filters);
  // A source-wide failure is not a verified empty list. Use the same gate for the
  // applied conditions and the filter editor's draft, without changing individual P/E rules.
  const valuationStatusFor = useCallback((state: FilterState): string | null => {
    if (state.pe && peFigures === undefined) return '本益比載入中…';
    if (state.pe && peFigures === null) return '本益比資料無法取得';
    if (state.per && peRiver === undefined) return '河流分位載入中…';
    if (state.per && peRiver === null) return '河流分位資料無法取得';
    // Preserve the existing group-wide river availability/baseline restriction.
    if (state.per && availability.per) return '河流分位缺少比較資料';
    return null;
  }, [peFigures, peRiver, availability.per]);
  const valuationStatus = valuationStatusFor(filters);
  const ambushUnavailable = ambushLiquidityUnavailable(filters, market, availability);
  const resultsBlocked = insiderBlocked || monthlyRevenueBlocked || growthBlocked || valuationStatus !== null || ambushUnavailable !== null;
  useEffect(() => {
    if (resultsBlocked) setCharts(false);
  }, [resultsBlocked]);
  const growthKeepMissing = !!growth && filters.keepMissing && !!(filters.eps || filters.rev || filters.epsY ||
    filters.revY || filters.epss !== null || filters.accel || filters.accelY || filters.extraGates?.length);
  const filtered = useMemo(() => applyFilters(viewItems, filters, context), [viewItems, filters, context]);
  const items = useMemo(
    () => resultsBlocked ? [] : filterAndSortItems(filtered, query, activeSort, { growth, asOf: observationDate, fixedMAs }),
    [resultsBlocked, filtered, query, activeSort, growth, observationDate, fixedMAs],
  );
  const barScale = useMemo(() => maBarScale(items), [items]);
  const countFor = useCallback(
    (draft: FilterState) => (market === 'TW' && needsMonthlyRevenue(draft) && !monthlyRevenue) ||
      (draft.insiderCluster && insiderSourceStatus !== null) || growthUnavailableFor(draft) || valuationStatusFor(draft) !== null || ambushLiquidityUnavailable(draft, market, availability) !== null
      ? null
      : filterAndSortItems(applyFilters(viewItems, draft, context), query, 'default').length,
    [market, monthlyRevenue, insiderSourceStatus, growthUnavailableFor, valuationStatusFor, availability, viewItems, context, query],
  );
  const coverage = useCallback(
    (kind: FundamentalKind | 'accel' | 'accelY' | 'streak', periods: number, includeTurn: boolean) => ({
      covered:
        kind === 'accel' || kind === 'accelY'
          ? accelCoverage(viewItems, growth, includeTurn, kind === 'accelY' ? 'annual' : 'quarterly')
          : kind === 'streak'
            ? streakCoverage(viewItems, growth, periods, includeTurn)
            : gateCoverage(viewItems, growth, kind, periods, includeTurn),
      total: viewItems.length,
    }),
    [viewItems, growth],
  );
  const pills = useMemo(() => rowMetricPills(activeSort, filters, group?.maList ?? []), [activeSort, filters, group?.maList]);

  useEffect(() => {
    listRef.current?.scrollTo?.({ top: 0 });
    setScroll((previous) => ({ ...previous, top: 0 }));
  }, [group?.key, query, activeSort, filterText, activeView]);
  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    const measure = () => setScroll((previous) => ({ ...previous, height: list.clientHeight || 600 }));
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(list);
    return () => observer.disconnect();
  }, [group?.key, charts]);
  const start = Math.max(0, Math.floor(scroll.top / ROW_HEIGHT) - OVERSCAN);
  const end = Math.min(items.length, Math.ceil((scroll.top + scroll.height) / ROW_HEIGHT) + OVERSCAN);
  const slice = items.slice(start, end);
  // P/E for the rows on screen only, after scrolling settles.
  const visibleKey = slice.map((item) => item.symbol).join(',');
  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      const wanted = slice.filter((item) => !pe[item.symbol] && !item.symbol.startsWith('^') && item.status !== 'failed');
      void mapWithConcurrency(wanted, 3, async (item) => {
        const figures = await getPeFigures(item.symbol, item.close);
        if (live) setPe((previous) => ({ ...previous, [item.symbol]: figures }));
      });
    }, 250);
    return () => {
      live = false;
      clearTimeout(timer);
    };
    // `slice`/`pe` are read at the moment the visible set settles.
  }, [visibleKey]);
  const closeSheet = useCallback(() => {
    setSheetOpen(false);
    setDraftNeedsGrowth(false);
  }, []);
  const onNeedGrowth = useCallback(() => setDraftNeedsGrowth(true), []);
  // Leaving the page (nav, Back) closes the sheet; the applied filters stay.
  useEffect(() => {
    if (!pageActive) closeSheet();
  }, [pageActive, closeSheet]);
  // Previous/next on the chart walks the whole result as displayed (filtered and sorted), not only rendered rows.
  const groupName = group?.name ?? '';
  const chartListContext = useMemo(() => chartList(groupName, items), [groupName, items]);
  const shownKey = group?.key;
  const shownMarket = group?.market;
  useEffect(() => {
    if (shownKey && shownMarket) lastGroupOf.current[shownMarket] = shownKey;
  }, [shownKey, shownMarket]);
  if (unavailableWatchlist)
    return <PageState kind="empty" title="這份自選清單無法開啟" message={watchlistError ?? '它不在目前帳號的自選清單中，沒有改用其他股票。'}>
      <button type="button" className="ghost-button" onClick={() => navigate({ page: 'screener', group: UNIVERSE_GROUP_KEYS.TW })}>改用台股全市場</button>
      <button type="button" className="text-button" onClick={() => navigate({ page: 'watchlist' })}>回自選</button>
    </PageState>;
  if (!group)
    return (
      <div className="page-state empty" role="status">
        <b>報告沒有選股群組</b>
      </div>
    );
  const onScroll = (event: UIEvent<HTMLDivElement>) => {
    const top = event.currentTarget.scrollTop;
    setScroll((previous) => (Math.abs(previous.top - top) < ROW_HEIGHT / 2 ? previous : { ...previous, top }));
  };
  const changeGroup = (key: string) => {
    setView('all');
    setCharts(false);
    closeSheet();
    routeTo(key, '', false);
  };
  const universeCounts: Partial<Record<UniverseMarketKey, number>> = {};
  for (const key of MARKETS) if (universeData?.markets[key]) universeCounts[key] = universeData.markets[key]!.items.length;
  const universePending = !!sourceMarket && !sourceMarketData;
  const groupPending = universePending || (isTrending && !trendingData);
  const manualDataStatus = manualList && universePending
    ? (universe.status === 'idle' || universe.status === 'loading' ? '自選篩選資料載入中…' : '自選篩選資料無法取得')
    : null;
  // A modal draft is not the applied list. Do not allow actions (including an
  // already-open save form) behind the editor, even before its source has resolved.
  const actionsBlocked = groupPending || resultsBlocked || sheetOpen;
  const appliedCount = chips.filter((chip) => !chip.unavailable).length;
  const monthlyRevenueStatus = monthlyRevenueBlocked
    ? (monthlyRevenue === undefined ? '月營收資料載入中…' : '月營收資料無法取得')
    : null;
  const growthStatus = growthBlocked
    ? (growth === undefined ? '財報成長資料載入中…' :
      growth === null ? '財報成長資料無法取得' : '所選財報成長條件缺少比較資料')
    : null;
  const latestReportDay = [report.reportDate, universeData?.reportDate, sourceMarketData?.asOf].filter((date): date is string => !!date).sort().at(-1);
  // Result rows' data day(s): the same text as the date line under the toolbar.
  const groupDateText = groupDates.length
    ? `${formatDateTime(groupDates[0]!, false)}${groupDates.length > 1 ? ` ～ ${formatDateTime(groupDates.at(-1)!, false)}` : ''}`
    : null;
  const headDate = universeMarketData?.asOf ? formatDateTime(universeMarketData.asOf, false) : (groupDateText ?? formatDateTime(report.reportDate, false));
  const fixedDailyGroup = !manualList && !isTrending && !universeMarket && group.kind === 'fixed';
  const scopedResults = fixedDailyGroup || !!universeMarket;
  // A fixed group can be empty, so its report date cannot depend on the rows' data dates.
  const reportDay = report.reportDate ? formatDateTime(report.reportDate, false) : '未提供';
  const resultCount = manualDataStatus ?? monthlyRevenueStatus ?? growthStatus ?? valuationStatus ?? (insiderBlocked ? insiderSourceStatus : null) ?? ambushUnavailable ??
    (universeMarket && universePending ? '全市場名單尚未取得' : resultCountText(items, viewItems.length, activeView, showStatusViews));
  const switchMarket = (next: UniverseMarketKey) => {
    if (next === market) return;
    const nextList = manualList && manualLists.find(list => list.market === next && list.symbols.length > 0);
    const last = lastGroupOf.current[next];
    const usableLast = !isScreenerWatchlistKey(last) || screenerWatchlist(manualLists, last, false) ? last : undefined;
    changeGroup(usableLast ?? (nextList ? screenerWatchlistKey(nextList.id)
      : groups.find((g) => g.market === next)?.key ?? UNIVERSE_GROUP_KEYS[next]));
  };
  // The list actions (存成自選清單, 匯出 CSV, 連續看圖) sit in a toolbar row on wide screens and in the dock on phones and tablets.
  const toggleSaving = () => {
    if (actionsBlocked || (manualList && !items.length)) return;
    setSavingList((previous) => !previous);
    setListName(group.name);
  };
  // Download only the currently displayed, filtered and sorted result rows.
  const exportCsv = () => {
    if (actionsBlocked) return;
    const url = URL.createObjectURL(new Blob([screenerCsv(items)], { type: 'text/csv;charset=utf-8' }));
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = screenerCsvName(group.key, observationDate);
    anchor.click();
    URL.revokeObjectURL(url);
  };
  const csvTitle = '下載目前列表（已套用篩選與排序）';
  const showChartToggle = !actionsBlocked && (items.length > 0 || charts);
  const saveQueryNoteId = 'screener-save-query-note';
  const saveQueryNote = !manualList && query.trim() ? (isTrending
    ? '會儲存原本的 LINE 熱門名單，不會儲存搜尋關鍵字。'
    : '搜尋關鍵字不會儲存。清單會依「篩選條件」更新。') : null;
  const saveForm = savingList && !actionsBlocked && <form className={saveQueryNote ? 'save-watchlist with-query-note' : 'save-watchlist'} onSubmit={(event) => {
    event.preventDefault();
    if (actionsBlocked || (manualList && !items.length)) return;
    try {
      const list = createWatchlist({ name: listName, market, group: manualList ? UNIVERSE_GROUP_KEYS[market] : group.key,
        filters: manualList ? '' : serializeFilters(filters), maList: group.maList.length ? group.maList.slice(0, 4) : [20, 50, 200],
        ...(manualList ? { kind: 'manual', symbols: items.map(item => item.symbol) }
          : isTrending ? { kind: 'manual', symbols: groupItems.map(item => item.symbol) } : {}) });
      store.save(list); navigate({ page: 'watchlist', list: list.id });
    } catch (error) { setSaveError(error instanceof Error ? error.message : '清單儲存失敗'); }
  }}>
    {saveQueryNote && <p id={saveQueryNoteId} className="muted-text save-query-note">{saveQueryNote}</p>}
    <input aria-label="自選清單名稱" value={listName} onChange={(event) => setListName(event.target.value)} maxLength={40} required />
    <button type="submit" className="primary-button" aria-describedby={saveQueryNote ? saveQueryNoteId : undefined}>儲存並追蹤清單</button>
  </form>;
  const selected = explainSymbol ? items.find(item => item.symbol === explainSymbol) : undefined;
  const explain = (history: string) => selected && (
    <ConsoleDialog title={`${displayTicker(selected.symbol)} ${selected.name} · 名單原因`} onClose={() => setExplainSymbol('')}>
      <p>{group.name} · {selected.asOf ?? '資料日不明'}</p>
      <p>{selected.status === 'failed' ? '缺少有效行情，無法判定。' : selected.status === 'unmatched'
        ? '未符合分組條件，目前檢視包含未符合股票。' : group.kind === 'scan' ? '入選當日掃描名單。' : '列於目前選取的名單。'}</p>
      {selected.note && <p>{selected.note}</p>}
      {chips.length > 0 && <p>目前條件：{chips.map(chip => chip.label + (chip.unavailable ? '（未套用）' : '')).join('、')}</p>}
      <p>{history}</p>
      <button type="button" className="ghost-button" onClick={() => setExplainSymbol('')}>關閉</button>
    </ConsoleDialog>
  );
  const changes = !isTrending && !manualList && !resultsBlocked && !filters.insiderCluster
    ? <ScreenerChanges market={market} group={group.key} filters={filters} query={query} view={activeView}
        openChart={openChart} selected={selected} explain={explain} />
    : explain('這份清單或條件不支援歷史名單比較。');
  // The header names one MA only when every shown row measures against that same period.
  const groupFirstMa = group.maList[0];
  const firstMa = groupFirstMa !== undefined && items.every(item => !item.maList.length || item.maList[0] === groupFirstMa) ? groupFirstMa : undefined;
  // Rows below the list's visible area (phone and tablet show the count under the list, like the reference).
  const remaining = items.length - Math.min(items.length, Math.floor((scroll.top + scroll.height) / ROW_HEIGHT));

  return (
    <>
    <div className="screener-body">
      {compact && (
        <div className="screener-market-head">
          <span className="screener-head-date">資料日 {headDate}</span>
          <div className="screener-market-switch" role="group" aria-label="市場">
            {MARKETS.map((key) => (
              <button key={key} type="button" className={key === market ? 'active' : ''} aria-pressed={key === market} onClick={() => switchMarket(key)}>
                {key === 'TW' ? '台股' : '美股'}
              </button>
            ))}
          </div>
        </div>
      )}
      <div className="screener-context">
      <div className="screener-watchlist-source">
        <label>
          <span>篩選來源</span>
          <select aria-label="自選清單篩選來源" value={manualList ? group.key : ''} onChange={event => {
            const key = event.target.value;
            const rule = ruleLists.find(list => screenerWatchlistKey(list.id) === key);
            // A tracked list needs its canonical fresh-data evaluation, not a snapshot of its last visit.
            if (rule) navigate({ page: 'watchlist', list: rule.id });
            else if (key) changeGroup(key);
            else changeGroup(UNIVERSE_GROUP_KEYS[market]);
          }}>
            <option value="">市場／策略群組</option>
            {manualLists.length > 0 && <optgroup label="手動自選清單">
              {manualLists.map(list => <option key={list.id} value={screenerWatchlistKey(list.id)}>
                {list.market === 'TW' ? '台股' : '美股'} · {list.name}（{new Set(list.symbols).size} 檔）
              </option>)}
            </optgroup>}
            {ruleLists.length > 0 && <optgroup label="條件自選（前往追蹤）">
              {ruleLists.map(list => <option key={list.id} value={screenerWatchlistKey(list.id)}>
                {list.market === 'TW' ? '台股' : '美股'} · {list.name} · 查看追蹤
              </option>)}
            </optgroup>}
          </select>
        </label>
        <button type="button" className="text-button" onClick={() => navigate({ page: 'console', view: 'lists' })}>管理自選清單</button>
      </div>
      {/* Phone and tablet keep these below the list, so the list still fills the screen down to the dock. */}
      {!compact && changes}
      {!compact && !isTrending && <SignalOutcomesCard market={market} />}
      </div>
      {!manualList && <GroupChips groups={groups} reportDay={reportDay} active={group.key} universeCounts={universeCounts} trendingGroup={trendingGroup} onChange={changeGroup}
        compactMarket={compact ? market : undefined} />}
      {scopedResults && <div className="screener-scope" role="group" aria-label="目前篩選範圍">
        <div className="screener-scope-copy">
          <b>目前範圍：{fixedDailyGroup ? `固定日報分組 · ${group.name}` : UNIVERSE_LABELS[market]}</b>
          <p>{fixedDailyGroup
            ? `日報日期 ${reportDay} · 分組主要數字為符合當日條件的檔數，範圍限於本分組。`
            : '全市場數字為來源名單總檔數，固定分組的主要數字為日報符合檔數。'}</p>
        </div>
        {fixedDailyGroup && <div className="screener-scope-action">
          <button type="button" className="text-button" onClick={() => changeGroup(UNIVERSE_GROUP_KEYS[market])}>改用{UNIVERSE_LABELS[market]}</button>
          {filterText && <span>切換後請重新套用篩選條件</span>}
        </div>}
      </div>}
      <div className="screener-tools">
        {!compact && !isTrending && <span className={universeMarketData ? 'screener-date' : 'screener-meta'}>資料日 {headDate}</span>}
        <label className="filter-field">
          <Search size={compact ? 18 : 15} aria-hidden="true" />
          <input
            type="search"
            aria-label={manualList ? '在自選清單內篩選' : '在群組內篩選'}
            // The phone toolbar leaves this field about six characters wide; the long form was cut mid-word.
            placeholder={window.matchMedia('(max-width: 767px)').matches ? '代號／名稱' : `在「${group.name}」中篩選`}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <button
          ref={filterButtonRef}
          type="button"
          className={`filter-open-button ${chips.length ? 'active' : ''}`}
          aria-haspopup="dialog"
          aria-expanded={sheetOpen}
          aria-label={chips.length ? `篩選條件（已設定 ${chips.length} 項）` : '篩選條件'}
          disabled={groupPending}
          onClick={() => setSheetOpen(true)}
        >
          <SlidersHorizontal size={compact ? 18 : 15} aria-hidden="true" />
          <span className="filter-open-label">篩選</span>
          {chips.length > 0 && <span className="filter-badge">{chips.length}</span>}
        </button>
        <label className={compact && activeSort !== 'default' ? 'sort-field active' : 'sort-field'}>
          <span className="sr-only">排序</span>
          {/* Phone and tablet show a 排序 button; the native select stays on top of it, transparent, and opens the picker. */}
          {compact && (
            <span className="sort-face" aria-hidden="true">
              <ArrowDownUp size={18} />
              排序
            </span>
          )}
          <select aria-label="排序" value={activeSort} onChange={(event) => setSort(event.target.value as SortMode)}>
            {sortModes.map((mode) => (
              <option key={mode} value={mode}>
                {manualList && mode === 'default' ? '自選清單順序' : SORT_LABELS[mode]}
              </option>
            ))}
          </select>
        </label>
        {!scopedResults && <span className="result-count">{resultCount}</span>}
      {!compact && <div className="screener-actions" role="group" aria-label="清單操作">
        <button type="button" className="ghost-button" disabled={actionsBlocked || (!!manualList && !items.length)} onClick={toggleSaving}>
          {manualList ? '另存為手動自選' : '存成自選清單'}
        </button>
        <button type="button" className="text-button" disabled={actionsBlocked || !items.length} title={csvTitle} onClick={exportCsv}>匯出 CSV</button>

      {showChartToggle && <button type="button" className="ghost-button screener-chart-toggle"
        aria-pressed={charts} onClick={() => { if (!actionsBlocked) setCharts(value => !value); }}>
        {charts ? '返回篩選結果' : `連續看全部股票圖表（${items.length} 檔）`}
      </button>}
        </div>}
      </div>
      {!compact && <>
        {saveForm}
        {saveError && <span role="alert">{saveError}</span>}
      </>}
      {isTrending && trendingData && <div className="screener-meta line-trending-meta" aria-label="LINE 熱門資料時間">
        <p>抓取時間 {formatDateTime(trendingData.fetchedAt)} · LINE 推播時間 {formatDateTime(trendingData.sentAt)}</p>
        {trendingStocksStale(trendingData, latestReportDay) && <p className="screener-date-notice" role="status">
          LINE 熱門清單早於最新報告日 {latestReportDay}，目前顯示上次成功推播的名單。
        </p>}
      </div>}
      {manualList && !universePending && !!manualSource?.missing.length && (
        <details className="screener-watchlist-missing">
          <summary>{manualSource.missing.length} 檔自選股缺少篩選資料，未納入結果</summary>
          <ul>{manualSource.missing.map(symbol => <li key={symbol}><button type="button" className="text-button"
            onClick={() => openChart({ symbol, tf: '1D', maList: manualList.maList })}>{symbol} · 看圖</button></li>)}</ul>
        </details>
      )}
      <div className="screener-view-tools">
      {showStatusViews && (
        <div className="segmented compact status-seg" role="group" aria-label="依分組判定篩選">
          {STATUS_VIEWS.map((mode) => (
            <button
              key={mode}
              type="button"
              className={mode === activeView ? 'active' : ''}
              aria-pressed={mode === activeView}
              onClick={() => setView(mode)}
            >
              {STATUS_VIEW_LABELS[mode]}
              <span className="seg-count">
                {mode === 'all' ? groupItems.length : counts[mode]}
              </span>
            </button>
          ))}
        </div>
      )}
      {scopedResults && <div className="screener-result-scope" role="group" aria-label="結果範圍與計數">
        <b>{fixedDailyGroup ? '目前列表（僅本分組，非全市場）' : '目前列表（全市場名單內）'}</b>
        <span className="result-count" aria-live="polite">{resultCount}</span>
        {fixedDailyGroup && <span className="screener-scope-note">日報符合 {counts.matched.toLocaleString('en-US')} 檔 · 日報日期 {reportDay}</span>}
      </div>}
      {!charts && <ScreenerDisplaySelector mode={displayMode} onSelect={setDisplayMode} />}
      </div>
      {chips.length > 0 && (
        <div className="active-filters" role="group" aria-label="已套用的篩選條件">
          <span className="active-filters-count" aria-live="polite">
            {resultsBlocked ? (insiderBlocked ? '內部人買進條件尚未驗證' : monthlyRevenueBlocked ? '月營收條件尚未驗證' : growthBlocked ? '財報成長條件尚未驗證' : ambushUnavailable ? '潛伏流動性條件尚未驗證' : '估值條件尚未驗證') : monthlyMissingReasons.length && filters.keepMissing
              ? <>依缺值設定保留 <b>{items.length.toLocaleString('en-US')}</b> / {viewItems.length.toLocaleString('en-US')}（非營收達標）</>
              : growthKeepMissing
                ? <>依缺值設定保留 <b>{items.length.toLocaleString('en-US')}</b> / {viewItems.length.toLocaleString('en-US')}（非全數有數值達標）</>
                : <>符合 <b>{items.length.toLocaleString('en-US')}</b> / {viewItems.length.toLocaleString('en-US')}</>}
          </span>
          {chips.map((chip) => (
            <button
              key={chip.id}
              type="button"
              className={`filter-chip ${chip.unavailable ? 'unavailable' : ''}`}
              title={chip.unavailable ?? chip.detail ?? '移除這個條件'}
              aria-description={chip.unavailable ? undefined : chip.detail}
              aria-label={`移除條件：${chip.label}${chip.unavailable ? `（未套用：${chip.unavailable}）` : ''}`}
              onClick={() => setFilters(removeFilter(filters, chip.id as ChipId))}
            >
              {chip.label}
              {chip.unavailable && <span className="chip-off">{chip.key === 'rs' ? 'RS 今日無資料，未套用' : '未套用'}</span>}
              <X size={13} aria-hidden="true" />
            </button>
          ))}
          {chips.length > 1 && (
            <button type="button" className="text-button" onClick={() => setFilters(parseFilters(''))}>
              全部清除
            </button>
          )}
        </div>
      )}
      {((monthlyMissingReasons.length > 0) || (market === 'TW' && !!monthlyRevenue && filters.keepMissing && needsMonthlyRevenue(filters))) && (
        <p className="screener-date-notice" role="status">
          {monthlyMissingReasons.length > 0 && `${monthlyMissingReasons.join('；')}。`}
          {filters.keepMissing
            ? '「資料不足時保留」已啟用；清單可能包含缺少月營收比較值的股票，並不代表其營收年增率達標。'
            : '缺少月營收比較值的股票依「資料不足時排除」不列入結果。'}
        </p>
      )}
      {growthKeepMissing && !resultsBlocked && (
        <p className="screener-date-notice" role="status">
          「資料不足時保留」已啟用；部分股票可能因缺少 EPS／營收成長比較值而保留，不代表該股票已達成門檻。
        </p>
      )}
      {!resultsBlocked && (filters.fq || filters.fqeps) && items.some(item => growthRecordFor(item, growth)?.quality == null) && (
        <p className="screener-date-notice" role="status">
          財報品質未知的股票在「良好或未知」與「排除有限」下皆保留，不代表其品質已確認良好。
        </p>
      )}
      {universeMarketData && (
        <p className="screener-meta" title={universeMarketData.universe}>
          {universeMarketData.rosterCounts
            ? <>原始名單 {universeMarketData.rosterCounts.listed.toLocaleString('en-US')} 檔 · 有資料 {universeMarketData.rosterCounts.rows.toLocaleString('en-US')} 檔（含指標異常 {universeMarketData.rosterCounts.anomalies.toLocaleString('en-US')} 檔） · 篩選前可用 {universeMarketData.items.length.toLocaleString('en-US')} 檔</>
            : <>{universeMarketData.items.length.toLocaleString('en-US')} 檔</>}
          {universeMarketData.asOf ? ` · 資料日 ${formatDateTime(universeMarketData.asOf, false)}` : ''} · 相對強弱基準{' '}
          {universeMarketData.benchmark === '^TWII' ? '加權指數' : universeMarketData.benchmark} · {universeMarketData.universe}
        </p>
      )}
      {/* Phone and tablet show this date in the page head instead. */}
      {compact && !universeMarketData && groupDateText && (
        <p className="screener-meta is-in-head">資料日 {groupDateText}</p>
      )}
      {observationDate && groupItems.some(item => item.asOf !== observationDate) && (
        <p className="screener-date-notice" role="status">
          不同資料日分組排序；成交量、量比與 RS 條件只比較 {observationDate}，各列另標示不同日期。
        </p>
      )}
      {universeMarketData?.note && (
        <button
          type="button"
          className={`screener-note ${noteOpen ? 'open' : ''}`}
          aria-expanded={noteOpen}
          aria-label={`名單範圍說明：${universeMarketData.note}`}
          onClick={() => setNoteOpen((open) => !open)}
        >
          名單範圍說明{noteOpen && <span>{universeMarketData.rosterCounts && '來源所稱「列出」是有資料的列數，不是套用條件後的結果。'}{universeMarketData.note}</span>}
        </button>
      )}
      {!charts && displayMode === 'default' && growth && pills.some(isGrowthPill) && (
        <p className="screener-growth-legend">推＝含推算第 4 季，低＝低信心 EPS 排除，{LEVEL_TEXT.partial}／{LEVEL_TEXT.limited}＝財報品質。點成長率查看來源。</p>
      )}
      {!charts && (compact ? (
        <div className="screener-head" aria-hidden="true">
          <span>代號／名稱</span>
          <span className="head-ma">{displayMode !== 'default' ? SCREENER_DISPLAY_GROUPS[displayMode] : pills.length ? '指標' : firstMa ? `距 MA${firstMa}` : '均線乖離'}</span>
          <span className="num">本益比</span>
          <span className="num">收盤／漲跌</span>
        </div>
      ) : (
        <div className="screener-head" aria-hidden="true">
          <span>代號／名稱</span>
          <span>{displayMode !== 'default' ? SCREENER_DISPLAY_GROUPS[displayMode] : pills.length ? '指標・均線乖離' : '均線乖離・備註'}</span>
          <span className="num">本益比</span>
          <span className="num">收盤／漲跌</span>
          <span />
        </div>
      ))}
      {isTrending && !trendingData ? (
        <PageState kind={trending ? 'empty' : 'loading'} title={trending?.status === 'error' ? trending.message : '載入 LINE 熱門美股…'}
          onRetry={trending ? retryTrending : undefined} />
      ) : universePending ? (
        <UniverseStatus state={universe} market={sourceMarket!} onRetry={retryUniverse} />
      ) : insiderBlocked ? (
        <PageState kind={market === 'US' && insiderBuys === undefined ? 'loading' : 'error'}
          title={insiderSourceStatus ?? ''}
          message="內部人集體買進條件尚未驗證，不會顯示未經篩選的結果。"
          onRetry={insiderBuys === null ? () => setInsiderAttempt(attempt => attempt + 1) : undefined} />
      ) : monthlyRevenueBlocked ? (
        <PageState
          kind={monthlyRevenue === undefined ? 'loading' : 'error'}
          title={monthlyRevenue === undefined ? '載入月營收資料…' : '月營收資料尚未產生或暫時無法取得'}
          message="月營收條件尚未驗證；請等待資料、重試或移除條件。不會顯示未經篩選的結果。"
          onRetry={monthlyRevenue === null ? () => setMonthlyRevenueAttempt(attempt => attempt + 1) : undefined}
        />
      ) : growthBlocked ? (
        <PageState
          kind={growth === undefined ? 'loading' : 'error'}
          title={growth === undefined ? '載入基本面資料（財報成長）…'
            : growth === null ? '基本面資料（財報成長）尚未產生或暫時無法取得'
              : '所選財報成長條件缺少比較資料'}
          message={growth
            ? '已取得部分成長資料，但所選條件的比較欄位或群組財報品質資料無法驗證；請重試或移除條件。不會顯示未經驗證的結果。'
            : '已套用的財報成長條件尚未驗證；請等待資料、重試或移除條件。不會顯示未經篩選的結果。'}
          onRetry={growth !== undefined ? () => setGrowthAttempt(attempt => attempt + 1) : undefined}
        />
      ) : filters.pe && peFigures === undefined ? (
        <PageState kind="loading" title="載入本益比資料…" />
      ) : filters.pe && peFigures === null ? (
        <PageState kind="error" title="本益比資料尚未產生或暫時無法取得" message="請重新載入，或移除本益比條件；不會顯示未經篩選的結果。" onRetry={retryPe} />
      ) : filters.per && peRiver === undefined ? (
        <PageState kind="loading" title="載入本益比河流資料…" />
      ) : filters.per && peRiver === null ? (
        <PageState kind="error" title="本益比河流資料尚未產生或暫時無法取得" message="請重新載入，或移除河流分位條件；不會顯示未經篩選的結果。" onRetry={retryPeRiver} />
      ) : ambushUnavailable ? (
        <PageState kind="error" title={ambushUnavailable} message="流動性條件無法套用；請移除條件或等資料更新。" />
      ) : valuationStatus ? (
        <PageState kind="error" title="這個群組的股票沒有可用的本益比河流" message="河流分位條件尚未驗證；請移除該條件。" />
      ) : charts && items.length > 0 ? (
        <div className="screener-charts">
          {chartParameters.error && <p role="status">{chartParameters.error}</p>}
          <StockChartList key={group.key} rows={items} parameters={chartParameters.stocks} groupPeriods={group.maList}
            openChart={options => openChart({ ...options, tf: '1D', maList: items.find(item => item.symbol === options.symbol)?.maList, list: chartListContext })} />
        </div>
      ) : (
        <>
        <div className="screener-list card" ref={listRef} onScroll={onScroll} role="list" aria-label={`${group.name}篩選結果`}>
          {items.length ? (
            <div className="screener-rows" style={{ height: items.length * ROW_HEIGHT }}>
              {slice.map((item, offset) => (
                <div role="listitem" key={item.symbol}>
                  <Row
                    item={item}
                    marketDate={observationDate}
                    pe={peFigures?.[item.symbol] ?? pe[item.symbol]}
                    pills={pills}
                    growth={growth}
                    growthSourceFailed={growthSourceFailed}
                    filters={filters}
                    fixedMAs={fixedMAs}
                    top={(start + offset) * ROW_HEIGHT}
                    compact={compact}
                    barScale={barScale}
                    displayMode={displayMode}
                    onOpen={() => openChart({ symbol: item.symbol, name: item.name, tf: '1D', maList: item.maList, list: chartListContext })}
                  />
                  <button type="button" className="screener-why" style={{ top: (start + offset) * ROW_HEIGHT }}
                    aria-label={`查看 ${displayTicker(item.symbol)} 名單原因`} aria-haspopup="dialog"
                    onClick={() => setExplainSymbol(item.symbol)}>
                    <Info size={17} aria-hidden="true" />
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="list-empty">
              {manualList?.symbols.length === 0 ? (
                <>這份手動自選清單還沒有股票。<br />
                  <button type="button" className="text-button" onClick={() => navigate({ page: 'console', view: 'lists' })}>加入或移除股票</button></>
              ) : query ? (
                `沒有符合「${query}」的股票`
              ) : appliedCount ? (
                <>
                  沒有符合篩選條件的股票
                  <br />
                  <button type="button" className="text-button" onClick={() => setSheetOpen(true)}>
                    調整條件
                  </button>
                </>
              ) : (
                activeView === 'all' ? '此群組今日沒有股票' : `此群組今日沒有${STATUS_VIEW_LABELS[activeView]}的股票`
              )}
            </div>
          )}
        </div>
        {compact && remaining > 0 && (
          <p className="screener-more">往下還有 <span className="num">{remaining.toLocaleString('en-US')}</span> 檔</p>
        )}
        </>
      )}
      {compact && (
        <div className="screener-dock">
          {saveForm}
          {saveError && <span role="alert">{saveError}</span>}
          <div className="screener-dock-actions">
            {showChartToggle && (
              <button type="button" className="screener-chart-toggle screener-dock-charts" aria-pressed={charts} onClick={() => { if (!actionsBlocked) setCharts(value => !value); }}>
                {charts ? '返回篩選結果' : `連續看圖 · ${items.length} 檔`}
              </button>
            )}
            {/* Reads 存成清單 like the reference; the accessible name stays 存成自選清單 as on wide screens. */}
            <button type="button" className="screener-dock-save" aria-label={manualList ? '另存為手動自選' : '存成自選清單'}
              disabled={actionsBlocked || (!!manualList && !items.length)} onClick={toggleSaving}>
              {manualList ? '另存自選' : '存成清單'}
            </button>
            <button type="button" className="screener-dock-csv" aria-label="匯出 CSV" disabled={actionsBlocked || !items.length} title={csvTitle} onClick={exportCsv}>
              CSV
            </button>
          </div>
        </div>
      )}
      <FilterSheet
        open={sheetOpen}
        market={market}
        groupName={group.name}
        hasFixedMAs={hasFixedMAs}
        value={filters}
        availability={availability}
        countFor={countFor}
        valuationStatusFor={valuationStatusFor}
        insiderAsOf={insiderBuys?.asOf}
        retryPe={peFigures === null ? retryPe : undefined}
        retryPeRiver={peRiver === null ? retryPeRiver : undefined}
        growth={growth}
        growthLoading={growthLoading}
        monthlyRevenueNotice={monthlyRevenueCoverageNotice(monthlyRevenue)}
        coverage={coverage}
        onNeedGrowth={onNeedGrowth}
        shortHighWindow={shortHighWindow(groupItems)}
        onApply={(next) => {
          setFilters(next);
          closeSheet();
        }}
        onPreset={(preset) => {
          setFilters(preset.filters);
          setSort(preset.sort);
          closeSheet();
        }}
        onClose={closeSheet}
      />
    </div>
    {/* Phone and tablet: below the list (which fills the screen above the dock), before the page footer. */}
    {compact && changes}
    {compact && !isTrending && <SignalOutcomesCard market={market} />}
    </>
  );
}

export default function ScreenerPage({ report, reload, navigate, openChart, group, f }: PageProps & { group?: string; f?: string }) {
  // Never retain the previous account's private selection, drafts or groups as preferences of a new account.
  useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const context = getStorageContextKey();
  return (
    <div className="page screener-page">
      <div className="page-head">
        <div>
          <h2 className="page-title">選股</h2>
          {report.status === 'ok' && (
            <PageFooterNote><HelpDisclosure label="選股說明">可用手動自選清單、每日策略群組或全市場作為篩選來源。這裡只顯示篩選結果；條件自選會開啟追蹤頁，以目前的資料重新計算。新增或移除手動自選股請到清單管理。點選股票可開啟圖表。台股潛伏：LINE 日報看當日成交量，Atlas「潛伏」預設看 20 日平均成交量，因此兩邊名單可能不同。</HelpDisclosure></PageFooterNote>
          )}
        </div>
      </div>
      <CloudRestoreNotice />
      <ReportGate report={report} reload={reload}>
        {(data) => <ScreenerView key={context} report={data} group={group} f={f} navigate={navigate} openChart={openChart} />}
      </ReportGate>
    </div>
  );
}
