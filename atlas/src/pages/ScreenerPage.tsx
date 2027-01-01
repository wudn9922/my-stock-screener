import { retainedMarketNotice } from '../report/marketDate';
import { foreignSteadyNotice } from '../report/foreignRanking';
import { insiderCoverageNotice } from '../report/insiderBuys';
import { monthlyRevenueCoverageNotice } from '../report/monthlyRevenue';
import { useDismissOutside } from '../ui/dismissOutside';
import { PageFooterNote } from '../ui/PageFooterNote';
// Keep the original stylesheet order even when display controls live in child modules.
import './screener-display-group.css';
import type { ScreenerDisplayMode } from './ScreenerDisplayGroup';
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { PageProps } from './pageProps';
import { ReportGate } from './ReportGate';
import { type GroupItem, type Report } from '../report/schema';
import {metric,orderRows,useColumns} from '../ui/MarketColumns';
import { screenerPeValue,getScreenerPeFigures,getPeFigures, type PeFigures } from '../app/dataSources';
import { HelpDisclosure } from '../ui/HelpDisclosure';
import { usePageActive } from '../app/pageActivity';
import { chartList } from '../app/listContext';
import { ScreenerComparison } from './ScreenerComparison';
import { SignalOutcomesCard } from '../ui/SignalOutcomesCard';
import { mapWithConcurrency } from './worldPerformance';
import { resultCountText, type SortMode, type StatusView } from './screenerItems';
import { parseFilters, serializeFilters, type FilterState } from './screenerFilters';
import { UNIVERSE_GROUP_KEYS, type UniverseMarketKey } from '../report/universe';
import { FilterSheet } from '../ui/FilterSheet';
import { formatDateTime } from '../ui/format';
import { PageState } from '../ui/PageState';
import '../ui/filter-sheet.css';
import '../ui/screener-status.css';
import { isScreenerWatchlistKey, screenerWatchlist, screenerWatchlistKey } from '../watchlists/screenerSource';
import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { CloudRestoreNotice } from '../watchlists/CloudRestoreNotice';
import { useStockParameters } from '../cloud/useStockParameters';
import { useCompactLayout, useWideCompactLayout } from '../ui/useCompactLayout';
import type { Route } from '../app/routes';
import { NearBreakoutList, ScreenerViewNav } from './NearBreakoutList';
import { ScreenerGroups, useScreenerGroup } from './ScreenerGroups';
import { useScreenerResults } from './useScreenerResults';
import { screenerToolbar } from './ScreenerToolbar';
import { ScreenerResultSummary, ScreenerSourceMeta, ScreenerSourceNote, ScreenerViewControls } from './ScreenerResultSummary';
import { ScreenerResultList } from './ScreenerResultList';
import '../ui/research.css';
import './screener-overview.css';
import { HOT_LINE_HEIGHT, useScreenerViewport } from './useScreenerViewport';
import './screener-cards.css';

/** The screener's `f` parameter, read from the address bar (the site router keeps it there). */
/** Shortest 52-week window among rows that do not have a full year yet (median of the short ones). */
function shortHighWindow(items: readonly GroupItem[]): number | null {
  const bars = items.map((item) => item.metrics?.hiBars ?? 0).filter((n) => n > 0);
  if (!bars.length) return null;
  bars.sort((a, b) => a - b);
  const median = bars[Math.floor(bars.length / 2)]!;
  return median < 240 ? median : null;
}

function ScreenerView({
  report,
  group: requested,
  market: requestedMarket,
  f: appliedFilter,
  navigate,
  openChart,
}: { report: Report; group?: string; market?: 'tw' | 'us'; f?: string } & Pick<PageProps, 'navigate' | 'openChart'>) {
  const routeMarket = requestedMarket === 'us' ? 'US' : requestedMarket === 'tw' ? 'TW' : undefined;
  const source = useScreenerGroup(report, requested, appliedFilter, routeMarket);
  const { group, groups, manualList, manualLists, unavailableWatchlist, watchlistError, isHot, market,
    universeMarket, universe, universeMarketData, sourceMarket, sourceMarketData, hotData } = source;

  // Temporary conditions belong to this URL. A fresh visit never restores old market preferences.
  const filterText = appliedFilter ?? '';
  const filters = useMemo(() => parseFilters(filterText), [filterText]);
  const routeTo = useCallback(
    (key: string | undefined, text: string, replace: boolean) =>
      navigate({ page: 'screener', ...(replace && requestedMarket ? { market: requestedMarket } : {}),
        ...(key ? { group: key } : {}), ...(text ? { f: text } : {}) }, { replace }),
    [navigate, requestedMarket],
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
  const [moreOpen, setMoreOpen] = useState(false);
  useDismissOutside(moreOpen, () => [...document.querySelectorAll('#screener-more,[aria-controls="screener-more"]')], () => setMoreOpen(false), true);
  useDismissOutside(noteOpen, () => [...document.querySelectorAll('.screener-note')], () => setNoteOpen(false), true);
  const [explainSymbol, setExplainSymbol] = useState("");
  const [draftNeedsGrowth, setDraftNeedsGrowth] = useState(false);
  const [pe, setPe] = useState<Record<string, PeFigures>>({});
  const filterButtonRef = useRef<HTMLButtonElement>(null);
  const compact = useCompactLayout();
  const tablet = useWideCompactLayout();
  const pageActive = usePageActive();
  // The 台股｜美股 switch returns to the group last shown in that market.
  const lastGroupOf = useRef<Partial<Record<UniverseMarketKey, string>>>({});

  const results = useScreenerResults({
    source, view, sort, filters, displayMode, query, sheetOpen, pageActive, draftNeedsGrowth, charts,
    setCharts,
  });
  const { groupItems, groupDates, activeView, activeSort, items, viewItems, showStatusViews, hasFixedMAs,
    foreignBlocked, foreignRanking, insiderBlocked, insiderBuys, insiderSourceStatus, monthlyRevenueBlocked, monthlyRevenue, growthBlocked,
    growth, growthLoading, valuationStatus, valuationStatusFor, availability, countFor, coverage,
    resultsBlocked, ambushUnavailable, peFigures, peRiver, retryPe, retryPeRiver, chartPatterns, patternsBlocked } = results;

  const columns = useColumns();
  const viewport = useScreenerViewport(pageActive, items.length,
    JSON.stringify([group?.key, query, activeSort, filterText, activeView, columns.sort]), isHot ? HOT_LINE_HEIGHT : 0);
  const { start, end, density } = viewport;
  const grid=!compact && density==='detail' && !charts;
  const sortColumn=grid?columns.sort:null;
  useEffect(()=>{
    if(sortColumn?.key!=='pe'||peFigures)return;
    let current=true;
    void getScreenerPeFigures(items,market).then(data=>{if(current&&data)setPe(prev=>({...prev,...data}))});
    return ()=>{current=false};
  },[sortColumn,market,items,peFigures]);
  const ordered=useMemo(()=>orderRows(items,sortColumn,(item,key)=>metric(item,key,screenerPeValue(peFigures?.[item.symbol]??pe[item.symbol]))),[items,pe,peFigures,sortColumn]);
  const slice = ordered.slice(start, end);
  // P/E for the rows on screen only, after scrolling settles.
  const visibleKey = density === 'compact' ? '' : slice.map((item) => item.symbol).join(',');
  useEffect(() => {
    if (!visibleKey) return;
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
  const chartListContext = useMemo(() => chartList(groupName, ordered), [groupName, ordered]);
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
  const changeGroup = (key: string) => {
    setView('all');
    setCharts(false);
    closeSheet();
    routeTo(key, '', false);
  };
  const universePending = !!sourceMarket && !sourceMarketData;
  const groupPending = universePending || (isHot && !hotData);
  const manualDataStatus = manualList && universePending
    ? (universe.status === 'idle' || universe.status === 'loading' ? '自選篩選資料載入中…' : '自選篩選資料無法取得')
    : null;
  // A modal draft is not the applied list. Do not allow actions (including an
  // already-open save form) behind the editor, even before its source has resolved.
  const actionsBlocked = groupPending || resultsBlocked || sheetOpen;
  const monthlyRevenueStatus = monthlyRevenueBlocked
    ? (monthlyRevenue === undefined ? '月營收資料載入中…' : '月營收資料無法取得')
    : null;
  const growthStatus = growthBlocked
    ? (growth === undefined ? '財報成長資料載入中…' :
      growth === null ? '財報成長資料無法取得' : '所選財報成長條件缺少比較資料')
    : null;
  // Result rows' data day(s): the same text as the date line under the toolbar.
  const groupDateText = groupDates.length
    ? `${formatDateTime(groupDates[0]!, false)}${groupDates.length > 1 ? ` ～ ${formatDateTime(groupDates.at(-1)!, false)}` : ''}`
    : null;
  const headDate = universeMarketData?.asOf ? formatDateTime(universeMarketData.asOf, false) : (groupDateText ?? formatDateTime(report.reportDate, false));
  const retainedNotice = retainedMarketNotice(report, market);
  const fixedDailyGroup = !manualList && !isHot && !universeMarket && group.kind === 'fixed';
  const scopedResults = fixedDailyGroup || !!universeMarket;
  // A fixed group can be empty, so its report date cannot depend on the rows' data dates.
  const reportDay = report.reportDate ? formatDateTime(report.reportDate, false) : '未提供';
  const resultCount = manualDataStatus ?? monthlyRevenueStatus ?? growthStatus ?? valuationStatus ?? (insiderBlocked ? insiderSourceStatus : null) ?? foreignBlocked ?? patternsBlocked ?? ambushUnavailable ??
    (universeMarket && universePending ? '全市場名單尚未取得' : resultCountText(items, viewItems.length, activeView, showStatusViews));
  const switchMarket = (next: UniverseMarketKey) => {
    if (next === market) return;
    const nextList = manualList && manualLists.find(list => list.market === next && list.symbols.length > 0);
    const last = lastGroupOf.current[next];
    const usableLast = !isScreenerWatchlistKey(last) || screenerWatchlist(manualLists, last, false) ? last : undefined;
    changeGroup(usableLast ?? (nextList ? screenerWatchlistKey(nextList.id)
      : groups.find((g) => g.market === next)?.key ?? UNIVERSE_GROUP_KEYS[next]));
  };
  const { tools, dock } = screenerToolbar({
    source, results, group, compact, actionsBlocked, charts, setCharts, savingList, setSavingList, listName,
    setListName, saveError, setSaveError, filters, query, setQuery, navigate, filterButtonRef, sheetOpen,
    setSheetOpen, groupPending, headDate, scopedResults, resultCount, setSort: next => { columns.reset(); setSort(next); },
  });
  const changeDisplay = (mode: ScreenerDisplayMode) => { columns.reset(); setDisplayMode(mode); };
  const changes = (
    <ScreenerComparison
      source={source} results={results} group={group} filters={filters} query={query}
      explainSymbol={explainSymbol} setExplainSymbol={setExplainSymbol} openChart={openChart}
    />
  );

  return (
    <>
    <div className="screener-body" data-grid={grid?displayMode:undefined} data-density={density} data-manual={manualList ? true : undefined} data-hot={isHot || undefined}>
      <ScreenerGroups
        source={source} group={group} compact={compact} headDate={headDate} reportDay={reportDay}
        filterText={filterText} fixedDailyGroup={fixedDailyGroup} scopedResults={scopedResults}
        switchMarket={switchMarket} changeGroup={changeGroup} navigate={navigate} changes={changes}
        tablet={tablet} moreOpen={moreOpen} setMoreOpen={setMoreOpen}
        viewControls={!charts && <ScreenerViewControls density={density} displayMode={displayMode} setDisplayMode={changeDisplay} />}
        sourceNotes={<><ScreenerSourceMeta data={universeMarketData} />
          <ScreenerSourceNote data={universeMarketData} open={noteOpen} setOpen={setNoteOpen} /></>}
      />
      {retainedNotice && <p className="screener-source-caption" role="status">{retainedNotice}</p>}
      {tools}
      <ScreenerResultSummary tablet={tablet} density={density}
        source={source} results={results} compact={compact} filters={filters} setFilters={setFilters}
        setView={setView} charts={charts} displayMode={displayMode} setDisplayMode={changeDisplay}
        scopedResults={scopedResults} fixedDailyGroup={fixedDailyGroup} reportDay={reportDay}
        resultCount={resultCount} groupDateText={groupDateText}
        universePending={universePending} noteOpen={noteOpen} setNoteOpen={setNoteOpen} openChart={openChart}
      />
      <ScreenerResultList columns={columns}
        source={source} results={results} group={group} compact={compact} filters={filters} query={query}
        displayMode={displayMode} universePending={universePending} charts={charts}
        chartParameters={chartParameters} chartListContext={chartListContext} viewport={viewport}
        slice={slice} pe={pe} setExplainSymbol={setExplainSymbol}
        setSheetOpen={setSheetOpen} navigate={navigate} openChart={openChart}
      />
      {dock}
      <FilterSheet
        open={sheetOpen}
        market={market}
        groupName={group.name}
        hasFixedMAs={hasFixedMAs}
        value={filters}
        availability={availability}
        countFor={countFor}
        valuationStatusFor={valuationStatusFor}
        insiderNotice={insiderCoverageNotice(insiderBuys)}
        foreignNotice={foreignSteadyNotice(foreignRanking)}
        patternsAsOf={chartPatterns?.[market]?.asOf}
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
          columns.reset();
          setSort(preset.sort);
          closeSheet();
        }}
        onClose={closeSheet}
      />
    </div>
    {/* Phone and tablet: below the list, before the page footer. */}
    {compact && changes}
    {compact && <SignalOutcomesCard market={market} />}
    </>
  );
}

export default function ScreenerPage({ report, reload, navigate, openChart, group, market, f, view }: PageProps & {
  group?: string; market?: 'tw' | 'us'; f?: string; view?: 'near' }) {
  // Never retain the previous account's private selection, drafts or groups as preferences of a new account.
  useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const context = getStorageContextKey();
  // 篩選 reopens with the group and conditions it was left with.
  const filterRoute = useRef<Extract<Route, { page: 'screener' }>>({ page: 'screener' });
  if (!view) filterRoute.current = { page: 'screener', ...(group ? { group } : {}), ...(market ? { market } : {}), ...(f ? { f } : {}) };
  return (
    <div className="page screener-page">
      <div className="page-head">
        <div>
          <h2 className="page-title">選股</h2>
          {!view && report.status === 'ok' && (
            <PageFooterNote><p>設定選股條件、追蹤名單變化；保存方式由帳號授權決定。</p><HelpDisclosure label="選股說明">可用手動自選清單、每日策略群組或全市場作為篩選來源。這裡只顯示篩選結果；條件自選會開啟追蹤頁，以目前的資料重新計算。新增或移除手動自選股請到清單管理。點選股票可開啟圖表。台股潛伏：LINE 日報看當日成交量，Atlas「潛伏」預設看 20 日平均成交量，因此兩邊名單可能不同。</HelpDisclosure></PageFooterNote>
          )}
        </div>
      </div>
      <ScreenerViewNav near={!!view} filterRoute={filterRoute.current} navigate={navigate} />
      <CloudRestoreNotice />
      {view ? <NearBreakoutList market={market === 'us' ? 'US' : 'TW'} navigate={navigate} openChart={openChart} />
        : <ReportGate report={report} reload={reload}>
          {(data) => <ScreenerView key={context} report={data} group={group} market={market} f={f} navigate={navigate} openChart={openChart} />}
        </ReportGate>}
    </div>
  );
}
