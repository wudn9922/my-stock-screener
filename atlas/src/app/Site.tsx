import { MarketsPage, WorldPage, ThemesPage, RankingsPage, WarrantsPage, ScreenerPage, MexcMarketChart, FinancialsPage, ChartPage, ConsolePage } from './siteLazyPages';
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react';
import { takeConsoleListScroll } from './consoleListScroll';
import { Plus, Search, Settings, X } from 'lucide-react';
import { DEFAULT_PAGE, NAV, pageTitleOf } from './siteNavigation';
import { useRoute } from './useRoute';
import { chartRouteForSymbol, type Page, type Route } from './routes';
import { SCREENER_HOSTING } from './HostingMode';
import { useReport } from '../report/useReport';
import type { Report } from '../report/schema';
import { SymbolSearch, type LocalSymbol, type SearchResult } from '../ui/SymbolSearch';
import { applyColorConvention, sitePreferences } from './sitePreferences';
import { marketHeadDate } from '../report/marketDate';
import { formatDateTime } from '../ui/format';
import { MAINLAND_UNSUPPORTED_MESSAGE, unsupportedMainlandSymbol } from '../market-data/MarketProfile';
import { PageState } from '../ui/PageState';
import type { ChartRequest } from './chartRequest';
import { researchComparison, type ResearchComparison } from './stockResearchRoute';
import type { StockView } from '../ui/StockTabs';
import type { Timeframe } from '../market-data/MarketDataProvider';
import './siteNav.css';
import { DataHealthPanel } from '../ui/DataHealthPanel';
import { StorageNotice } from '../auth/StorageNotice';
import { MarketQuotaNotice } from '../ui/MarketLogin';
import { StorageModeNotice } from '../ui/StorageModeNotice';
import { RouteBoundary } from './RouteBoundary';
import { DisplaySettings } from '../ui/DisplaySettings';
import { MarketSectionNav } from '../ui/MarketSectionNav';
import { marketSectionOf } from './marketSections';
import { WORLD_ASSETS, worldAssetFor } from '../market-data/worldAssets';
import { KeptPage, scrollKeptPageToTop } from './KeptPage';
import {
  forgetDestination, INITIAL_ROUTE_MEMORY, isKeptPage, KEPT_PAGES, keptPagesOf, navDefault, navDestination, navPageOf,
  rememberRoute, routeIsDefault, scrollIdentity, scrollSection, type KeptPage as KeptPageName, type NavPage,
} from './routeMemory';
import { chartListFor, listPosition, listState, rememberChartList, type ChartListContext, type ChartListItem } from './listContext';
import { ListNavBar } from '../ui/ListNavBar';
import { requestWatchlistActions, watchlistActionsRequest } from './watchlistActionsRequest';

const LegacyImportCard = lazy(() => import('../ui/LegacyImportCard').then(module => ({ default: module.LegacyImportCard })));

const mobileQuery = window.matchMedia('(max-width: 1099px)');
const subscribeMobile = (callback: () => void) => {
  mobileQuery.addEventListener('change', callback);
  return () => mobileQuery.removeEventListener('change', callback);
};

export interface OpenChartOptions {
  symbol: string;
  name?: string;
  tf?: Timeframe;
  /** Report metadata only; chart indicators are always chosen by the user. */
  maList?: readonly number[];
  /**
   * The full ordered list the stock was opened from (as displayed), so the chart offers previous/next. Kept in memory
   * for this navigation only; search opens and reloads have none.
   */
  list?: ChartListContext;
}

function reportSymbols(report: Report | null): LocalSymbol[] {
  if (!report) return [];
  const map = new Map<string, string>();
  for (const market of report.markets) for (const index of market.indices) map.set(index.symbol, index.name);
  for (const index of report.worldIndices) if (!map.has(index.symbol)) map.set(index.symbol, index.name);
  for (const group of report.groups)
    for (const item of group.items) if (item.status !== 'failed' && !map.has(item.symbol)) map.set(item.symbol, item.name);
  return [...map].map(([symbol, name]) => ({ symbol, name }));
}

function keepDisplaySettingsFocus(event: ReactKeyboardEvent<HTMLDialogElement>) {
  // Global shortcuts (search, drawing) belong to the inert background.
  event.stopPropagation();
  if (event.key !== 'Tab' || event.altKey || event.ctrlKey || event.metaKey) return;
  const stops = [...event.currentTarget.querySelectorAll<HTMLElement>(
    'button:not(:disabled),input:not(:disabled):not([type="hidden"]),a[href],summary,[tabindex]',
  )].filter((node) => (
    (node.tabIndex >= 0 || node.matches('summary:not([tabindex])')) && node.getClientRects().length > 0
  ));
  // Some browsers leave the document for browser chrome at a native modal's edges.
  // Wrap explicitly while allowing the browser to handle native controls inside it.
  const first = stops[0];
  const last = stops.at(-1);
  if (!first || !last || document.activeElement !== (event.shiftKey ? first : last)) return;
  event.preventDefault();
  (event.shiftKey ? last : first).focus();
}

export function Site() {
  const mobile = useSyncExternalStore(subscribeMobile, () => mobileQuery.matches);
  const { route, id: navId, source: navSource, state: historyState, navigate, syncRoute } = useRoute(DEFAULT_PAGE);
  // Each main page remembers the route it was left at (screener group/filters, watchlist, 市場 section); the bottom
  // bar reopens it. 市場 also remembers every section as it was left.
  const routeMemory = useRef(INITIAL_ROUTE_MEMORY);
  routeMemory.current = rememberRoute(routeMemory.current, route);
  const marketSection = marketSectionOf(route);
  // Main pages stay mounted (detached from the document) after their first visit; a reset remounts one.
  const visited = useRef(new Set<KeptPageName>());
  const visits = useRef(new Map<KeptPageName, number>());
  const lastPage = useRef<Page | null>(null);
  if (isKeptPage(route.page)) {
    visited.current.add(route.page);
    if (lastPage.current !== route.page) visits.current.set(route.page, (visits.current.get(route.page) ?? 0) + 1);
  }
  lastPage.current = route.page;
  const [generations, setGenerations] = useState<Partial<Record<KeptPageName, number>>>({});

  // Builds without a published report (upstream Atlas) only fetch it when a report page opens.
  const { state: reportState, reload } = useReport(SCREENER_HOSTING || route.page !== 'chart');
  const report = reportState.status === 'ok' ? reportState.report : null;
  const [searchOpen, setSearchOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const settingsButton = useRef<HTMLButtonElement>(null);
  const settingsDialog = useRef<HTMLDialogElement>(null);
  const settingsCloseButton = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (!settingsOpen || !settingsDialog.current) return;
    const dialog = settingsDialog.current;
    const opener = settingsButton.current;
    dialog.showModal();
    // Native initial focus differs between browsers; enter at the close button.
    settingsCloseButton.current?.focus({ preventScroll: true });
    return () => {
      dialog.close();
      // WebKit doesn't always focus a button on click; restore the actual opener.
      opener?.focus({ preventScroll: true });
    };
  }, [settingsOpen]);
  const preferences = useSyncExternalStore(sitePreferences.subscribe, sitePreferences.get);
  // The kept chart workspace must see the request in the same render that reactivates it.
  // Otherwise it can write the previous stock to the URL before the new request is applied.
  const chartSymbol = route.page === 'chart' ? route.symbol : undefined;
  const unsupportedStock = (route.page === 'chart' || route.page === 'financials') && route.symbol && unsupportedMainlandSymbol(route.symbol);
  const chartTimeframe = route.page === 'chart' ? route.tf : undefined;
  const chartRequest = useMemo<ChartRequest | null>(
    () => chartSymbol ? { id: navId, symbol: chartSymbol, timeframe: chartTimeframe, source: navSource } : null,
    [navId, navSource, chartSymbol, chartTimeframe],
  );
  const stockView = route.page === 'chart' ? route.view ?? 'chart' : 'chart';
  const comparisonMemory = useRef<{ symbol?: string; options: ResearchComparison } | null>(null);
  if (route.page === 'chart' && comparisonMemory.current?.symbol !== route.symbol) comparisonMemory.current = null;
  if (route.page === 'chart' && route.view === 'research')
    comparisonMemory.current = { symbol: route.symbol, options: researchComparison(route.symbol, route.benchmark, route.sessions) };
  const chartVisited = useRef(false);
  if (route.page === 'chart' && !unsupportedStock) chartVisited.current = true;
  const localSymbols = useMemo(() => [...reportSymbols(report), ...WORLD_ASSETS.map(asset => ({ symbol: asset.symbol, name: `${asset.ticker} ${asset.name}` }))], [report]);

  useEffect(() => applyColorConvention(preferences.colors), [preferences.colors]);
  useEffect(() => {
    if (route.page !== 'watchlist') watchlistActionsRequest.consume();
  }, [route.page]);
  // The shell scrolls inside <main>. Returning to a kept page puts back its scroll (same view only); any other page,
  // and another market/group/view/symbol within a page, starts at the top.
  const pageScrolls = useRef(new Map<Page, { identity: string; top: number }>());
  const scrolled = useRef<{ page: Page; section: string; identity: string } | null>(null);
  useEffect(() => {
    const main = document.getElementById('main');
    if (!main) return;
    const record = () => {
      const current = scrolled.current;
      if (current) pageScrolls.current.set(current.page, { identity: current.identity, top: main.scrollTop });
    };
    main.addEventListener('scroll', record, { passive: true });
    return () => main.removeEventListener('scroll', record);
  }, []);
  const section = scrollSection(route);
  const identity = scrollIdentity(route);
  // 我的 sub-views open at the top; going back to the 我的 list puts its scroll back.
  const consoleListScroll = useRef(0);
  useLayoutEffect(() => {
    const previous = scrolled.current;
    scrolled.current = { page: route.page, section, identity };
    if (previous && previous.page === route.page && previous.section === section) return;
    const inConsole = previous?.page === 'console' && route.page === 'console';
    // Read the list's scroll from the last scroll event: the shorter sub-view may already have clamped scrollTop.
    if (inConsole && previous.section === '')
      consoleListScroll.current = takeConsoleListScroll() ?? pageScrolls.current.get('console')?.top ?? 0;
    const saved = previous && previous.page !== route.page && isKeptPage(route.page) ? pageScrolls.current.get(route.page) : undefined;
    const restoreList = inConsole && section === '';
    const top = restoreList ? consoleListScroll.current : saved?.identity === identity ? saved.top : 0;
    const main = document.getElementById('main');
    main?.scrollTo?.({ top });
    if (!restoreList || !main) return;
    // Content below the rows (the footer) can mount a few frames later, so the list may be briefly too short and the
    // browser clamps the scroll; keep applying it for a few frames until it holds.
    let frame = 0;
    let tries = 0;
    const settle = () => {
      if (Math.abs(main.scrollTop - top) > 1) main.scrollTo?.({ top });
      if (Math.abs(main.scrollTop - top) > 1 && ++tries < 12) frame = requestAnimationFrame(settle);
    };
    frame = requestAnimationFrame(settle);
    return () => cancelAnimationFrame(frame);
  }, [route.page, section, identity]);
  useEffect(() => {
    const titles =
      route.page === 'chart' && route.symbol
        ? `${worldAssetFor(route.symbol)?.ticker ?? route.symbol} · 圖表`
        : route.page === 'financials' && route.symbol
          ? `${route.symbol} · 財報`
          : pageTitleOf(route);
    document.title = `${titles} — Atlas 股市報告`;
  }, [route]);
  // `/` focuses the desktop search box.
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (event.key !== '/' || target?.closest('input,textarea,select,[contenteditable]')) return;
      event.preventDefault();
      if (mobile) setSearchOpen(true);
      else document.querySelector<HTMLInputElement>('.site-topbar .search-field input')?.focus();
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [mobile]);

  const openChart = useCallback(
    (options: OpenChartOptions) => {
      setSearchOpen(false);
      navigate({ page: 'chart', symbol: options.symbol, ...(options.tf ? { tf: options.tf } : {}) },
        { state: options.list ? rememberChartList(options.list) : null });
    },
    [navigate],
  );
  // The list a chart was opened from follows its chart/financials entries (history state, this page load only).
  const onStockPage = route.page === 'chart' || route.page === 'financials';
  const chartList = onStockPage ? chartListFor(historyState) : null;
  const stockSymbol = onStockPage ? route.symbol : undefined;
  useEffect(() => {
    if (!stockSymbol || unsupportedMainlandSymbol(stockSymbol)) return;
    const name = localSymbols.find(item => item.symbol === stockSymbol)?.name ??
      sitePreferences.get().recent.find(item => item.symbol === stockSymbol)?.name ?? stockSymbol;
    sitePreferences.addRecent({ symbol: stockSymbol, name }, localSymbols);
  }, [stockSymbol, localSymbols]);
  const onFinancialStock = route.page === 'financials' && !!stockSymbol;
  const position = useMemo(() => listPosition(chartList, stockSymbol), [chartList, stockSymbol]);
  /** Chart/financials navigations keep the list reference; any other destination drops it. */
  const navigateStock = useCallback(
    (next: Route, options: { replace?: boolean } = {}) =>
      navigate(next, { ...options, state: next.page === 'chart' || next.page === 'financials' ? listState(window.history.state) : null }),
    [navigate],
  );
  const manageLists = useCallback(() => navigate({ page: 'console', view: 'lists' }), [navigate]);
  const onSearchSelect = useCallback(
    (result: SearchResult) => openChart({ symbol: result.symbol, name: result.name }),
    [openChart],
  );
  // 「K線｜財務」 round trips keep the financials display choices without adding them to the chart URL.
  const financialsMemory = useRef<Pick<Extract<Route, { page: 'financials' }>, 'p' | 'view' | 'statement' | 'part'>>({});
  useEffect(() => {
    if (route.page === 'financials') financialsMemory.current = { p: route.p, view: route.view, statement: route.statement, part: route.part };
  }, [route]);
  const onChartState = useCallback(
    (symbol: string, tf: Timeframe) => {
      if (route.page === 'chart') syncRoute(chartRouteForSymbol(route, symbol, tf), navId);
    },
    [navId, route, syncRoute],
  );
  const openFinancials = useCallback(
    (symbol: string, tf?: Timeframe) =>
      navigateStock({ page: 'financials', symbol, tf, ...financialsMemory.current }),
    [navigateStock],
  );
  const changeStockView = (view: StockView) => {
    if (route.page !== 'financials' && route.page !== 'chart') return;
    const { symbol, tf } = route;
    const options = view === 'research' && comparisonMemory.current?.symbol === symbol ? comparisonMemory.current?.options : {};
    const next = { page: 'chart' as const, symbol, tf, ...(view !== 'chart' ? { view } : {}), ...options };
    // A chart's subviews share one history entry and one chart navigation request.
    if (route.page === 'chart') syncRoute(next, navId);
    else navigateStock(next);
  };
  const changeComparison = (options: ResearchComparison) => {
    if (route.page === 'chart' && route.view === 'research')
      syncRoute({ ...route, benchmark: undefined, sessions: undefined, ...researchComparison(route.symbol, options.benchmark, options.sessions) }, navId);
  };
  // Previous/next in the list: same timeframe, same K線／籌碼／分析 view (or the financials page); the entry is
  // replaced so Back still returns to the list.
  const stepList = useCallback((item: ChartListItem) => {
    const state = listState(window.history.state);
    if (route.page === 'financials')
      navigate({ ...route, symbol: item.symbol }, { replace: true, state });
    else if (route.page === 'chart')
      navigate(chartRouteForSymbol(route, item.symbol), { replace: true, state });
  }, [navigate, route]);
  // `[` / `]` step through the list, except while typing.
  useEffect(() => {
    if (!position) return;
    const key = (event: KeyboardEvent) => {
      if ((event.key !== '[' && event.key !== ']') || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (target?.closest?.('input,textarea,select,[contenteditable]:not([contenteditable="false"])')) return;
      const item = event.key === '[' ? position.previous : position.next;
      if (!item) return;
      event.preventDefault();
      stepList(item);
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [position, stepList]);
  // Phone/tablet chart header 返回: the previous in-app page when this chart was opened inside Atlas (a history
  // entry Atlas pushed); a deep link or reload has no such entry, so it opens 自選 instead of leaving the site.
  const initialHistoryLength = useRef(window.history.length);
  const chartBack = useCallback(() => {
    if (navSource === 'app' && window.history.length > initialHistoryLength.current) window.history.back();
    else navigate(navDestination(routeMemory.current, 'watchlist'));
  }, [navSource, navigate]);
  const listNav = position && chartList ? <ListNavBar name={chartList.name} position={position} onStep={stepList} /> : null;

  /**
   * Tapping the current destination again: a page with a non-default route (filters, a group, an open list, another
   * 市場 section) returns to its default and forgets its temporary view; otherwise it only scrolls to the top.
   * Saved data (watchlists, strategies, cloud settings) is never touched.
   */
  const resetDestination = (nav: NavPage) => {
    const main = document.getElementById('main');
    if (nav === 'chart' || !isKeptPage(route.page) || routeIsDefault(route)) {
      if (isKeptPage(route.page)) scrollKeptPageToTop(route.page);
      main?.scrollTo?.({ top: 0 });
      return;
    }
    // The default page remounts fresh; the destination's other pages (other 市場 sections) unmount until revisited.
    const target = navDefault(nav);
    const fresh = target.page as KeptPageName;
    routeMemory.current = forgetDestination(routeMemory.current, nav);
    for (const page of keptPagesOf(nav)) {
      pageScrolls.current.delete(page);
      if (page !== fresh) visited.current.delete(page);
    }
    setGenerations((previous) => ({ ...previous, [fresh]: (previous[fresh] ?? 0) + 1 }));
    main?.scrollTo?.({ top: 0 });
    navigate(target, { replace: true });
  };
  const go = (nav: NavPage) => {
    setSearchOpen(false);
    if (navPageOf(route.page) === nav && (nav !== 'chart' || route.page === 'chart')) {
      resetDestination(nav);
      return;
    }
    // Back from financials to the chart of the same symbol, with the timeframe it was opened with.
    if (nav === 'chart')
      navigateStock(route.page === 'financials' && route.symbol ? { page: 'chart', symbol: route.symbol, ...(route.tf ? { tf: route.tf } : {}) } : { page: 'chart' });
    else navigate(navDestination(routeMemory.current, nav));
  };
  const reportDate = report?.reportDate ?? null;
  const pageProps = { report: reportState, reload, navigate, openChart };
  const pageFallback = <PageState kind="loading" title="載入中…" />;
  const keptContent = (shown: Route): ReactNode => {
    switch (shown.page) {
      case 'markets': return <MarketsPage {...pageProps} market={shown.market} />;
      case 'rankings': return <RankingsPage {...pageProps} market={shown.market} />;
      case 'warrants': return <WarrantsPage {...pageProps} symbol={shown.symbol} />;
      case 'world': return <WorldPage {...pageProps} view={shown.view} />;
      case 'themes': return <ThemesPage {...pageProps} theme={shown.theme} market={shown.market} view={shown.v} />;
      case 'screener': return <ScreenerPage {...pageProps} group={shown.group} market={shown.market} f={shown.f} view={shown.view} />;
      case 'watchlist': return <ConsolePage {...pageProps} section="lists" list={shown.list} />;
      case 'console':
        return <ConsolePage {...pageProps} section="settings" view={shown.page === 'console' ? shown.view : undefined} />;
      default: return null;
    }
  };

  return (
    <div className={`site ${(route.page === 'chart' || route.page === 'mexc') ? 'on-chart' : onFinancialStock ? 'on-financial-stock' : ''}`} data-page={route.page}
      data-console-view={mobile && route.page === 'console' ? route.view : undefined}>
      <header className="site-topbar">
        <a
          className="site-brand"
          href="?page=watchlist"
          onClick={(event) => {
            event.preventDefault();
            navigate({ page: 'watchlist' });
          }}
          aria-label="Atlas 股市報告首頁"
        >
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="18" height="18">
              <path d="M3 17l5-6 4 4 4-7 5 9" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </span>
          <b>Atlas</b>
          <span className="brand-sub">股市報告</span>
        </a>
        <h1 className="site-page-title">{pageTitleOf(route)}</h1>
        {/* Phones and tablets: a page's own switch (選股) sits beside the title and takes no row from its list. */}
        <div id="site-title-nav" />
        {!mobile && (
          <div className="site-search">
            <SymbolSearch mode="dropdown" includeTaiwanFunds localSymbols={localSymbols} onSelect={onSearchSelect} />
          </div>
        )}
        <div className="site-topbar-end">
          {mobile && route.page === 'watchlist' && <button type="button" className="icon-button site-watchlist-add" aria-label="新增清單" title="新增清單" onClick={requestWatchlistActions}>
            <Plus size={21} aria-hidden="true" />
          </button>}
          {mobile && <button type="button" className="icon-button site-mobile-search" aria-label="搜尋股票" title="搜尋股票" onClick={() => setSearchOpen(true)}>
            <Search size={21} aria-hidden="true" />
          </button>}
          {reportDate && (route.page !== 'world' || route.view === 'indices') && (
            <span className="report-date" hidden={route.page === 'themes' || route.page === 'rankings' || route.page === 'warrants'} title={report?.generatedAt ? `產生時間 ${formatDateTime(report.generatedAt)}` : undefined}>
              報告日 {formatDateTime(reportDate, false)}
            </span>
          )}
          <button ref={settingsButton} type="button" className="icon-button" aria-label="顯示設定" aria-haspopup="dialog" title="顯示設定（漲跌顏色）" onClick={() => setSettingsOpen(true)}>
            <Settings size={18} />
          </button>
        </div>
      </header>
      <nav className="site-rail" aria-label="主要頁面">
        {NAV.map(({ page, label, icon: Icon }) => (
          <button
            key={page}
            type="button"
            className={navPageOf(route.page) === page ? 'active' : ''}
            aria-current={navPageOf(route.page) === page ? 'page' : undefined}
            onClick={() => go(page)}
          >
            <Icon size={20} aria-hidden="true" />
            <span>{label}</span>
          </button>
        ))}
      </nav>
      <main className="site-main" id="main">
        {/* Full account controls on 我的; elsewhere only an in-progress login or handoff shows. */}
        <div className="site-account-flow">{SCREENER_HOSTING && <StorageNotice variant={route.page === 'console' && !(mobile && route.view) ? 'full' : 'alerts'} />}<MarketQuotaNotice /></div>
        {marketSection &&
          <div className="market-head">
            {route.page === 'markets' && report && reportDate && <span className="market-head-date">{marketHeadDate(report, route.market)}</span>}
            <MarketSectionNav active={marketSection} routes={routeMemory.current.sections} navigate={navigate} />
          </div>}
        {KEPT_PAGES.filter((page) => visited.current.has(page)).map((page) => {
          const shown = routeMemory.current.pages[page];
          return shown && (
            <KeptPage key={`${page}:${generations[page] ?? 0}`} page={page} active={route.page === page}>
              <RouteBoundary resetKey={visits.current.get(page)} active={route.page === page}>
                <Suspense fallback={pageFallback}>{keptContent(shown)}</Suspense>
              </RouteBoundary>
            </KeptPage>
          );
        })}
        {route.page === 'mexc' && (
          <RouteBoundary key={`mexc:${route.market}:${route.pair}`}>
            {route.market && route.pair
              ? <Suspense fallback={pageFallback}><MexcMarketChart market={route.market} pair={route.pair} onBack={chartBack} /></Suspense>
              : <PageState kind="empty" title="這個連結沒有有效的 MEXC 交易對" message="請返回持股重新選擇。">
                <button type="button" className="ghost-button" onClick={chartBack}>返回</button>
              </PageState>}
          </RouteBoundary>
        )}
        {unsupportedStock && <PageState kind="empty" title={`${stockSymbol}：${MAINLAND_UNSUPPORTED_MESSAGE}`}>
          <button type="button" className="ghost-button" onClick={() => navigate({ page: 'world', view: 'indices' })}>查看世界指數</button>
        </PageState>}
        {route.page === 'financials' && !unsupportedStock && (
          <RouteBoundary key={route.page}>
            {listNav}
            <Suspense fallback={pageFallback}>
              <FinancialsPage {...pageProps} navigate={navigateStock} symbol={route.symbol} p={route.p} tf={route.tf} view={route.view} statement={route.statement} part={route.part}
                onExit={chartBack}
                onManageLists={manageLists}
                onStockView={changeStockView} />
            </Suspense>
          </RouteBoundary>
        )}
        {chartVisited.current && !unsupportedStock && (
          <div className="chart-page-host" hidden={route.page !== 'chart'}>
            <RouteBoundary active={route.page === 'chart'}>
              <Suspense fallback={route.page === 'chart' ? <PageState kind="loading" title="載入圖表工作台…" /> : null}>
              <ChartPage
                listNav={route.page === 'chart' ? listNav : null}
                active={route.page === 'chart'}
                request={chartRequest}
                onStateChange={onChartState}
                onOpenSearch={() => setSearchOpen(true)}
                onOpenFinancials={openFinancials}
                view={stockView}
                onViewChange={changeStockView}
                comparison={route.page === 'chart' && route.view === 'research' ? route : undefined}
                onComparisonChange={changeComparison}
                onBack={chartBack}
                onManageLists={manageLists}
                reportSymbols={localSymbols}
              />
              </Suspense>
            </RouteBoundary>
          </div>
        )}
        <div className="site-data-footer">
          <div id="site-page-notes" />
          {route.page === 'console' && !(mobile && route.view) && (
            <RouteBoundary errorTitle="舊版資料暫時無法開啟">
              <Suspense fallback={null}><LegacyImportCard /></Suspense>
            </RouteBoundary>
          )}
          {/* Phones and tablets keep the storage mode and data health under 我的 › 資料狀態, not under every page. */}
          {!mobile && route.page === 'console' && <StorageModeNotice />}
          {!mobile && <DataHealthPanel report={reportState} />}
        </div>
      </main>
      <nav className="site-tabbar" aria-label="主要頁面">
        {NAV.map(({ page, label, icon: Icon }) => (
          <button
            key={page}
            type="button"
            className={navPageOf(route.page) === page && !searchOpen ? 'active' : ''}
            aria-current={navPageOf(route.page) === page ? 'page' : undefined}
            onClick={() => go(page)}
          >
            <Icon size={22} aria-hidden="true" />
            <span>{label}</span>
          </button>
        ))}
      </nav>
      {searchOpen && (
        <div className="search-sheet-backdrop" onClick={() => setSearchOpen(false)}>
          <div className="search-sheet" role="dialog" aria-modal="true" aria-label="搜尋股票" onClick={(event) => event.stopPropagation()}>
            <div className="search-sheet-head">
              <SymbolSearch
                mode="sheet"
                includeTaiwanFunds
                autoFocus
                localSymbols={localSymbols}
                onSelect={onSearchSelect}
                onClose={() => setSearchOpen(false)}
              />
              <button type="button" className="text-button" onClick={() => setSearchOpen(false)}>
                取消
              </button>
            </div>
          </div>
        </div>
      )}
      {settingsOpen && (
        <dialog
          ref={settingsDialog}
          className="dialog-backdrop site-pwa-backdrop"
          aria-label="顯示設定"
          onKeyDown={keepDisplaySettingsFocus}
          onCancel={(event) => {
            event.preventDefault();
            setSettingsOpen(false);
          }}
          onClick={(event) => {
            if (event.target === event.currentTarget) setSettingsOpen(false);
          }}
        >
          <div className="site-dialog site-pwa-dialog">
            <div className="dialog-head">
              <b>顯示設定</b>
              <button ref={settingsCloseButton} type="button" className="icon-button" aria-label="關閉" onClick={() => setSettingsOpen(false)}>
                <X size={18} />
              </button>
            </div>
            <DisplaySettings reportDate={reportDate} generatedAt={report?.generatedAt ?? null} />
          </div>
        </dialog>
      )}
    </div>
  );
}
