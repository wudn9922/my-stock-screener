import { useChartPatterns } from '../ui/useChartPatterns';
import { useForeignRanking } from '../ui/useForeignRanking';
import { useInsiderBuys } from '../ui/useInsiderBuys';
import { useMonthlyRevenue } from '../ui/useMonthlyRevenue';
import { type ScreenerDisplayMode } from './ScreenerDisplayGroup';
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  METRIC_SORTS,
  SORT_LABELS,
  filterAndSortItems,
  itemsForView,
  rowMetricPills,
  statusCounts,
  type SortMode,
  type StatusView,
} from './screenerItems';
import {
  accelCoverage,
  activeChips,
  ambushLiquidityUnavailable,
  applyFilters,
  chartPatternsUnavailable,
  foreignSteadyUnavailable,
  insiderBuysUnavailable,
  insiderMarketCapUnavailable,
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
  type FilterContext,
  type FilterState,
  type FundamentalKind,
} from './screenerFilters';
import { useScreenerFixedMAs } from './useScreenerFixedMAs';
import type { Dispatch, SetStateAction } from 'react';
import { EMPTY_GROUP_ITEMS, type ScreenerSource } from './ScreenerGroups';
import { useGrowth, useScreenerPe, useScreenerPeRiver } from './useScreenerSources';
import { maBarScale } from './ScreenerResultRow';

export function useScreenerResults({
  source, view, sort, filters, displayMode, query, sheetOpen, pageActive, draftNeedsGrowth, charts,
  setCharts,
}: {
  source: ScreenerSource;
  view: StatusView;
  sort: SortMode;
  filters: FilterState;
  displayMode: ScreenerDisplayMode;
  query: string;
  sheetOpen: boolean;
  pageActive: boolean;
  draftNeedsGrowth: boolean;
  charts: boolean;
  setCharts: Dispatch<SetStateAction<boolean>>;
}) {
  const { group, market, manualList, universeMarket, sourceMarketData } = source;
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
  const peFigures = useScreenerPe(!!filters.pe || !!filters.excludeHighNonOp || sheetOpen, market, groupItems, peAttempt);
  const observationDate = sourceMarketData?.asOf;
  const dailyAsOf = observationDate ?? (group?.key === 'tw_all' || group?.key === 'us_all'
    ? group.scanRuleAsOf ?? group.asOf ?? (groupDates.length === 1 ? groupDates[0] : undefined)
    : undefined);
  const peRiver = useScreenerPeRiver(!!filters.per || sheetOpen, market, peRiverAttempt);
  const retryPe = () => setPeAttempt(attempt => attempt + 1);
  const retryPeRiver = () => setPeRiverAttempt(attempt => attempt + 1);
  const [monthlyRevenueAttempt, setMonthlyRevenueAttempt] = useState(0);
  const monthlyRevenue = useMonthlyRevenue(market === 'TW' && (sheetOpen || needsMonthlyRevenue(filters)), monthlyRevenueAttempt);
  // Source-wide loading/failure is not a per-stock missing value: no result can be verified yet.
  const monthlyRevenueBlocked = market === 'TW' && needsMonthlyRevenue(filters) && !monthlyRevenue;
  const [insiderAttempt, setInsiderAttempt] = useState(0);
  const insiderBuys = useInsiderBuys(market === 'US' && (sheetOpen || !!filters.insider), insiderAttempt);
  const insiderStatusFor = useCallback((state: FilterState) => state.insider
    ? insiderBuysUnavailable({ market, insiderBuys }) ?? insiderMarketCapUnavailable(state.insider, viewItems) : null, [market, insiderBuys, viewItems]);
  const insiderSourceStatus = insiderStatusFor(filters);
  const insiderBlocked = insiderSourceStatus !== null;
  const [foreignAttempt, setForeignAttempt] = useState(0);
  const foreignRanking = useForeignRanking(market === 'TW' && (sheetOpen || !!filters.fbuy), foreignAttempt);
  const foreignStatus = foreignSteadyUnavailable({ market, foreignRanking });
  const foreignBlocked = filters.fbuy ? foreignStatus : null;
  const [patternsAttempt, setPatternsAttempt] = useState(0);
  const chartPatterns = useChartPatterns(sheetOpen || !!filters.kp, patternsAttempt);
  const patternsStatus = chartPatternsUnavailable({ market, chartPatterns });
  const patternsBlocked = filters.kp ? patternsStatus : null;

  // Only the applied conditions filter rows, regardless of what requested the growth data.
  const context = useMemo<FilterContext>(() => ({ market, growth, growthLoading, monthlyRevenue, insiderBuys, foreignRanking, chartPatterns, pe: peFigures, peRiver, asOf: observationDate, dailyAsOf, fixedMAs, maReferenceReason }), [market, growth, growthLoading, monthlyRevenue, insiderBuys, foreignRanking, chartPatterns, peFigures, peRiver, observationDate, dailyAsOf, fixedMAs, maReferenceReason]);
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
    if ((state.pe || state.excludeHighNonOp) && peFigures === undefined) return '本益比載入中…';
    if ((state.pe || state.excludeHighNonOp) && peFigures === null) return '本益比資料無法取得';
    if (state.per && peRiver === undefined) return '河流分位載入中…';
    if (state.per && peRiver === null) return '河流分位資料無法取得';
    // Preserve the existing group-wide river availability/baseline restriction.
    if (state.per && availability.per) return '河流分位缺少比較資料';
    return null;
  }, [peFigures, peRiver, availability.per]);
  const valuationStatus = valuationStatusFor(filters);
  const ambushUnavailable = ambushLiquidityUnavailable(filters, market, availability);
  const resultsBlocked = insiderBlocked || foreignBlocked !== null || patternsBlocked !== null || monthlyRevenueBlocked || growthBlocked || valuationStatus !== null || ambushUnavailable !== null;
  useEffect(() => {
    if (resultsBlocked) setCharts(false);
  }, [resultsBlocked]);
  const growthKeepMissing = !!growth && filters.keepMissing && !!(filters.eps || filters.rev || filters.epsY ||
    filters.revY || filters.epss !== null || filters.accel || filters.accelY || filters.extraGates?.length);
  const filtered = useMemo(() => applyFilters(viewItems, filters, context), [viewItems, filters, context]);
  const items = useMemo(
    () => resultsBlocked ? [] : filterAndSortItems(filtered, query, activeSort, { growth, asOf: filters.dayVol != null ? dailyAsOf : observationDate, dailyLatent: filters.dayVol != null, fixedMAs }),
    [resultsBlocked, filtered, query, activeSort, growth, observationDate, dailyAsOf, filters.dayVol, fixedMAs],
  );
  const barScale = useMemo(() => maBarScale(items), [items]);
  const countFor = useCallback(
    (draft: FilterState) => (market === 'TW' && needsMonthlyRevenue(draft) && !monthlyRevenue) ||
      insiderStatusFor(draft) !== null || (draft.fbuy && foreignStatus !== null) || (draft.kp && patternsStatus !== null) || growthUnavailableFor(draft) || valuationStatusFor(draft) !== null || ambushLiquidityUnavailable(draft, market, availability) !== null
      ? null
      : filterAndSortItems(applyFilters(viewItems, draft, context), query, 'default').length,
    [market, monthlyRevenue, insiderStatusFor, foreignStatus, patternsStatus, growthUnavailableFor, valuationStatusFor, availability, viewItems, context, query],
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

  return {
    groupItems, groupDates, counts, showStatusViews, activeView, viewItems, sortModes, activeSort, fixedMAs,
    hasFixedMAs, setGrowthAttempt, growth, growthLoading, growthSourceFailed, peFigures, observationDate,
    peRiver, retryPe, retryPeRiver, setMonthlyRevenueAttempt, monthlyRevenue, monthlyRevenueBlocked,
    setPatternsAttempt, chartPatterns, patternsBlocked, setForeignAttempt, foreignRanking, foreignBlocked,
    setInsiderAttempt, insiderBuys, insiderSourceStatus, insiderBlocked, availability, monthlyMissingReasons,
    chips, growthBlocked, valuationStatusFor, valuationStatus, ambushUnavailable, resultsBlocked,
    growthKeepMissing, items, barScale, countFor, coverage, pills,
  };
}

export type ScreenerResults = ReturnType<typeof useScreenerResults>;
