import { profitQualityText } from '../fundamentals/peFigures';
import { useTabletLayout } from '../ui/useCompactLayout';
import { afterChartInteraction } from '../chart/afterInteraction';
import { isKnownFund } from '../market-data/fundIdentity';
import { taiwanTradingStatus } from '../market-data/taiwanTradingStatus';
import { roundTaiwanStockPrice } from '../market-data/taiwanStockPriceTick';
import { MarketSymbolNotFoundError } from '../market-data/ProviderErrors';
import { archivedTaiwanClose, archiveHasLatestClose, atTaiwanClose, chartClosingVolume, matchingDailyPreviousClose, newestStockQuote, taiwanCloseDue, usDailyClose } from '../market-data/stockClosingQuote';
import { shareStockLink, StockHeaderShare, StockHeaderStar, StockHeaderSymbol } from '../ui/StockHeaderIdentity';
import { readWorkspaceBars } from '../market-data/twRealtime';
import { retainTaiwanPrint, taiwanIntradayHeadline } from '../market-data/taiwanIntradayHeadline';
import { isStorageScopeChange } from '../market-data/CachedMarketDataProvider';
import { accessState } from '../auth/access';
import { STATIC_SERIES_TIMEFRAMES } from '../market-data/StaticSeriesProvider';
import { getStorageContextKey } from '../auth/storage';
import { chartRefreshFeedback } from './chartRefreshFeedback';
import { indexUnit } from '../market-data/foreignIndex';
import type { ResearchComparison } from './stockResearchRoute';
import { ExtendedQuoteLine, ExtendedQuotes } from '../ui/ExtendedQuotes';
import { useDismissOutside } from '../ui/dismissOutside';
import { useLiveExtendedQuote } from '../ui/useLiveExtendedQuote';
import { requestExtendedRefresh } from '../market-data/extendedQuotes';
import { quoteStatus, staleDailyBarStatus, taiwanSessionQuoteLabel } from '../market-data/quoteStatus';
import { referenceQuoteSource } from '../ui/referenceQuoteSource';
import { isUsIndexDailyHeadline, newestIndexQuote, usIndexHeadlineStatus } from '../market-data/usIndexHeadline';
import { pePaneTimeframe } from '../chart/PePaneData';
import { flowPaneTimeframe } from '../chart/ForeignFlowPeriods';
import { DailyForeignFlow, StockResearch, RelativeStrengthPanel } from './chartLazyPanels';
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import {
  Activity,
  BellRing,
  ChevronLeft,
  ChevronsRight,
  Download,
  Upload,
  Undo2,
  Redo2,
  Expand,
  PanelRightClose,
  PanelRightOpen,
  Layers,
  List,
  LockKeyhole,
  UnlockKeyhole,
  Trash2,
  Settings2,
  SlidersHorizontal,
  ZoomIn,
  ZoomOut,
  Minimize2,
  MoreHorizontal,
  X,
  HelpCircle,
  Info,
  FlaskConical,
  RefreshCw,
} from 'lucide-react';
import { useChartHistoryLoad } from '../market-data/useChartHistoryLoad';
import { createChartRuntime, useChartWorkspaceState, type ProviderId } from './chartRuntime';
import { initializeChartStore } from './chartStore';
import { canPersist } from '../auth/storage';
import type { CloudSyncState } from '../cloud/startDrawingSync';
import { CandleReader } from '../ui/CandleReader';
import { DEFAULT_MA_RETURN_MIN_PERCENT } from '../chart/MaReturnExcursions';
import { ChartEngine } from '../chart/ChartEngine';
import { indexTurnoverView, turnoverTimeframe, withIndexTurnover } from '../chart/indexTurnoverView';
import { hasUnverifiedChartVolume } from '../chart/RutVolumePresentation';
import {
  type Quote,
  type BarResult,
  type Bar,
  type MarketDataProvider,
  type Timeframe,
} from '../market-data/MarketDataProvider';
import { measurementValues } from '../tools/Measurement';
import { placementHint, toolNames, type ActiveTool, type Point } from '../drawing/DrawingModel';
import { useDialogFocus } from '../ui/useDialogFocus';
import { useChartFocus } from '../ui/useChartFocus';
import { IconButton } from '../ui/IconButton';
import { TimeframePicker } from '../ui/TimeframePicker';
import { ChartDateJump } from '../ui/ChartDateJump';
import { ANALYSIS_VIEWS, StockSubTabs, StockTabs, stockTabOf, type StockTab, type StockView } from '../ui/StockTabs';
import { StockVolatility } from '../ui/StockVolatility';
import { MaRecommendation } from '../ui/MaRecommendation';
import { maSelectorTicker } from '../report/maRecommendation';
import { useStockParameters } from '../cloud/useStockParameters';
import { stockParameterRows } from '../cloud/stockParameters';
import { useStockMaSync } from './useStockMaSync';
import { useIndexMaSync } from './useIndexMaSync';
import { chartEngineIndicators, defaultMovingAverage, showsDefaultMovingAverage } from './defaultMovingAverage';
import { StockMaSyncNotice } from '../ui/StockMaSyncNotice';
import { FinancialBasisNote } from '../ui/FinancialBasisNote';
import { StockStatsMenu } from '../ui/StockStatsMenu';
import { DrawingToolGlyph, DrawingToolPicker } from '../ui/DrawingToolPicker';
import { Watchlist, companies } from '../ui/Watchlist';
import { IndicatorPanel } from '../ui/IndicatorPanel';
import { DrawingPanel } from '../ui/DrawingPanel';
import { DrawingSettings } from '../ui/DrawingSettings';
import { DrawingQuickMenu } from '../ui/DrawingQuickMenu';
import { ConsoleDialog } from '../ui/ConsoleDialog';
import { WorkspaceSettings } from '../ui/WorkspaceSettings';
import { BacktestPanel } from '../ui/BacktestPanel';
import { AlertPanel } from '../ui/AlertPanel';
import { PanelBoundary } from '../ui/PanelBoundary';
import { closedBars } from '../market-data/MarketDataProvider';
import { readDecisionDividends, type DividendReceipt } from '../market-data/usDecisionDividends';
import { evaluateAlerts, usAlertDecisionBars } from '../alerts/AlertEngine';
import type { StrategyResult } from '../strategy';
import { errorLog, reportError } from '../errors/UserErrors';
import { PUBLIC_BASE, SCREENER_HOSTING, STATIC_HOSTING } from './HostingMode';
import { serializeRoute } from './routes';
import { parseLaunchParams } from './LaunchParams';
import { legacyVolumeEnabled } from '../storage/schema';
import { pendingIndexCandleDay, usStockCandleGap } from '../market-data/indexCandleDay';
import { calendarDate, getMarketProfile, isIndexSymbol, marketDateTime, sessionDate } from '../market-data/MarketProfile';
import { fullSessionVolume, sameTimeVolume, type SameTimeVolume } from '../market-data/SameTimeVolume';
import { intradayIndexVolume, todayVolumeMissing, TWII_SOURCE_VOLUME_NOTE, TWII_VOLUME_LABEL, withIntradayIndexVolume } from '../market-data/IntradayVolume';
import { watchIntradayRefresh } from '../market-data/intradayRefresh';
import { INDEX_VOLUME_PROXIES } from '../report/indexVolume';
import { isForecastSymbol, isTwForecastSymbol, isTurnoverIndex } from '../market-data/volumeForecastFeed';
import { useStockVolumeForecast } from '../ui/useStockVolumeForecast';
import { useIntradayVolumeBars } from '../ui/useIntradayVolumeBars';
import { SameTimeVolumeChip } from '../ui/SameTimeVolumeChip';
import { hasIndexTurnover, OfficialTurnoverChip, StockVolumeForecastChip } from '../ui/StockVolumeForecast';
import { useOfficialIndexTurnover } from '../ui/useOfficialIndexTurnover';
import { defaultMarketProxyUrl, EDGE_YAHOO_SOURCE } from '../market-data/EdgeYahooProvider';
import { archiveUnavailableSource, mergeArchivedLive } from '../market-data/ArchiveFirstProvider';
import { PageActiveContext } from './pageActivity';
import { subscribeWatchlistQuotes, syncVisibleQuotes } from '../market-data/watchlistQuotes';
import { getWatchlistDailyResult } from './dataSources';
import { usableBarResult } from '../market-data/KlineIntegrity';
import { inRegularSession, isLiveSymbol, LIVE_INTERVAL_MS, liveQuotes, mergeDailyBars, mergePeriodBars, sameBars, type LiveDaily } from '../market-data/LiveQuotes';
import { applyLiveQuoteMetadata } from '../market-data/YahooNormalizer';
import { taiwanCandleCoverage, taiwanClosingReadKey } from '../market-data/taiwanIntradayClock';
import { marketCalendar } from '../market-data/MarketCalendar';
import {
  getLoadedSymbolDirectory,
  isAbsentFromDirectory,
  loadSymbolCatalog,
  loadSymbolDirectory,
  resolveSymbolInput,
  symbolForName,
  type SymbolCatalogEntry,
} from '../market-data/SymbolCatalog';
import { getStockPeFigures, type PeFigures } from '../fundamentals/peFigures';
import { restoresDividends, sitePreferences, upDownColors } from './sitePreferences';
import { displayTicker, formatDateTime, formatHeaderChange, formatPercent, formatPe, formatPrice, formatSignedPriceChange, formatStockMove, formatStockPrice, percentOfPriceChange, toneClass } from '../ui/format';
import type { ChartRequest } from './chartRequest';
import { formatCalendarDates, marketVolumeUnit } from '../ui/format';
import { worldAssetFor } from '../market-data/worldAssets';
import { worldQuoteStamp } from '../market-data/WorldAssetProvider';
import type { LocalSymbol } from '../ui/SymbolSearch';
import '../ui/stockHeader.css';
import '../ui/workspace.css';
import { ForeignFlowRegion, ListedFlowLoading, ListedSession, showForeignFlow } from '../ui/ForeignFlowRegion';
import '../ui/foreignFlow.css';
import { useCompactForeignFlow, useNarrowForeignFlow } from '../ui/mobileForeignFlow';
import { isMarketLoginRequired, marketProxyAccess } from '../market-data/marketProxyAccess';
import { MarketLoginPrompt } from '../ui/MarketLogin';
import { ListPicker } from '../ui/ListPicker';
import { symbolInAnyList } from '../lists/unifiedLists';
import { watchlistStore } from '../watchlists/store';

const ChartPePane = lazy(() => import('../ui/financials/ChartPePane'));
const StockChipsView = lazy(() => import('../ui/StockChipsView'));
const EntrySimulator = lazy(() => import('../risk/EntrySimulator').then(m => ({ default: m.EntrySimulator })));

type Panel = 'indicators' | 'drawings' | 'backtest' | 'alerts' | 'settings';
type DockTab = 'watchlist' | Panel;
const panelNames: Record<DockTab, string> = {
  watchlist: '圖表收藏',
  indicators: '指標',
  drawings: '畫線物件',
  backtest: '策略回測',
  alerts: '價格提醒',
  settings: '工作區設定',
};
const dockTabs: { id: DockTab; icon: typeof List }[] = [
  { id: 'watchlist', icon: List },
  { id: 'indicators', icon: Activity },
  { id: 'drawings', icon: Layers },
  { id: 'backtest', icon: FlaskConical },
  { id: 'alerts', icon: BellRing },
  { id: 'settings', icon: Settings2 },
];
const cloudLabels: Record<CloudSyncState, string> = {
  off: '已儲存於本機',
  syncing: '同步雲端中…',
  synced: '已同步雲端',
  error: '已存本機・雲端失敗',
  expired: '已存本機・登入過期',
};
const cloudTitles: Record<CloudSyncState, string | undefined> = {
  off: undefined,
  syncing: '畫線正在上傳到雲端',
  synced: '畫線已同步到雲端（LINE 帳號）',
  error: '雲端同步失敗，畫線已存在這台裝置，稍後會自動重試',
  expired: 'LINE 登入已過期，畫線已存在這台裝置；從 LINE 重新開啟即可同步',
};
const NO_BARS: BarResult['bars'] = [];
const dividendCount = (events: readonly { type: string }[]) => events.filter(event => event.type === 'dividend').length;
const chartRuntime = createChartRuntime();
const { providers } = chartRuntime;
const providerLabels: Record<ProviderId, string> = {
  market: '市場行情（延遲）',
  snapshot: '延遲快照',
  yahoo: STATIC_HOSTING ? 'Yahoo（需要後端）' : 'Yahoo 後端',
  demo: '模擬資料（DEMO）',
};
/**
 * Provider for a symbol opened from the site (search, report lists, deep links). Static deployments
 * open real delayed data, never Demo's simulated prices; elsewhere the chosen provider is kept.
 */
const linkProvider = (current: ProviderId): ProviderId =>
  SCREENER_HOSTING ? 'market' : STATIC_HOSTING ? 'snapshot' : current;
/** Demo has no Taiwan listings; a Taiwan symbol switches Demo to real delayed data. */
const taiwanProvider: ProviderId = SCREENER_HOSTING ? 'market' : 'snapshot';
const staticHostingText = SCREENER_HOSTING
  ? '行情為延遲資料（非即時），僅供研究參考，非投資建議。'
  : 'GitHub Pages：延遲行情快照，非即時；即時 Yahoo 需要後端。';
const demoDataText = 'DEMO 價格為模擬資料，並非市場行情。';
/** Forex snapshots have no traded volume; keep their existing volume-free default. */
const legacyVolumeFor = (symbol: string, ...args: Parameters<typeof legacyVolumeEnabled>) =>
  worldAssetFor(symbol)?.kind !== 'fx' && legacyVolumeEnabled(...args);
const supportsTimeframe = (
  provider: { supportedTimeframes: readonly Timeframe[] },
  timeframe: Timeframe,
) => provider.supportedTimeframes.includes(timeframe);

export interface ChartWorkspaceProps {
  /** False while another site page is shown (the workspace stays mounted but hidden). */
  active?: boolean;
  request?: ChartRequest | null;
  onStateChange?: (symbol: string, timeframe: Timeframe) => void;
  onOpenSearch?: () => void;
  /** Opens the financials page for a symbol with the chart timeframe; the header shows 「K線｜財務」 only when provided. */
  onOpenFinancials?: (symbol: string, timeframe: Timeframe) => void;
  reportSymbols?: readonly LocalSymbol[];
  /** 「K線｜價量｜研究」 view of the chart page; the tabs show these views only when onViewChange is provided. */
  view?: StockView;
  onViewChange?: (view: StockView) => void;
  comparison?: ResearchComparison;
  onComparisonChange?: (choice: ResearchComparison) => void;
  /** Phone/tablet header back button: returns to the page the chart was opened from. */
  onBack?: () => void;
  /** Opens 我的 › 清單 from the 加入清單 sheet. */
  onManageLists?: () => void;
}

/** SMA 20 prints as MA20 on phones, the name the index cards already use. */
const phoneAverageName = (type: string, period: number) => (type === 'SMA' ? 'MA' : type) + period;
export function App({
  active = true,
  request = null,
  onStateChange,
  onOpenSearch,
  onOpenFinancials,
  reportSymbols = [],
  view = 'chart',
  onViewChange,
  comparison,
  onComparisonChange,
  onManageLists,
  onBack,
}: ChartWorkspaceProps = {}) {
  const { store, mobile, preferences, cloud, state, symbol, s, tf, providerId } = useChartWorkspaceState(chartRuntime);
  const appliedRequest = useRef(0);
  const pendingRequest = useRef<number | null>(null);
  if (!request) pendingRequest.current = null;
  else if (appliedRequest.current !== request.id) pendingRequest.current = request.id;
  const [resolvedRequest, setResolvedRequest] = useState<number | null>(null);
  // An explicit route owns the initial load, even when symbol/timeframe
  // resolution is asynchronous. Do not prefetch the saved/default stock.
  const symbolReady = state.ready && (!request || resolvedRequest === request.id);

  const visibleChart = useRef(false);
  visibleChart.current = active && view === 'chart';
  const intradayClock = useRef<{ key: string; lastAttempt: number } | null>(null);
  const accountEpoch = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot).epoch;
  const indexScope = providerId === 'market' && isTurnoverIndex(symbol) ? ':' + accountEpoch : '';
  const privateTpex = providerId === 'market' && symbol === '^TWOII';
  const chartContext = `${symbol}:${tf}:${providerId}` + indexScope;
  const parameters = useStockParameters(symbolReady && providerId !== 'demo' && !symbol.startsWith('^'));
  const savedListStore = watchlistStore();
  const { document: savedLists } = useSyncExternalStore(savedListStore.subscribe, savedListStore.getSnapshot);
  const [listPickerOpen, setListPickerOpen] = useState(false);
  const closeListPicker = useCallback(() => setListPickerOpen(false), []);
  const parameter = stockParameterRows(parameters.stocks, symbol)[0];
  // 1D/1W/1M chart SMAs and the stock's shared MA parameters stay equal (two-way, auto-saved).
  useStockMaSync(store, symbol, s, parameters.stocks, symbolReady && providerId !== 'demo' && parameters.ready);
  // Index charts follow index_configs (one shared set; only the administrator edits it).
  useIndexMaSync(store, symbol, s, symbolReady && providerId !== 'demo');
  const activeIndicators = useMemo(
    () => s.indicators.filter((indicator) => indicator.scope.timeframe === tf),
    [s.indicators, tf],
  );
  const activeDrawings = useMemo(
    () => s.drawings.filter((drawing) => drawing.scope.timeframes.includes(tf)),
    [s.drawings, tf],
  );
  const [tool, setTool] = useState<ActiveTool>('select'),
    [selected, setSelected] = useState<string | null>(null),
    [loading, setLoading] = useState(true),
    [dataError, setDataError] = useState(''),
    [absentSymbol, setAbsentSymbol] = useState<{ symbol: string; provider: ProviderId } | null>(null),
    // Signed out (or the token was refused) and this chart has no static data: show the LINE login.
    [loginRequired, setLoginRequired] = useState(false),
    [notice, setNotice] = useState(''),
    [result, setResult] = useState<BarResult | null>(null),
    // The data a backtest runs on: set by loads and manual refreshes, not by the live minute refresh
    // (which would otherwise clear a finished backtest every minute).
    [loadedSeries, setLoadedSeries] = useState<{ context: string; result: BarResult } | null>(null),
    [quote, setQuote] = useState<{ symbol: string; provider: string; quote: Quote } | null>(null),
    [pe, setPe] = useState<{ symbol: string; price: number | null; day: string | null; figures: PeFigures } | null>(null),
    [quotes, setQuotes] = useState<Record<string, Quote>>({}),
    [eventsStatus, setEventsStatus] = useState('公司事件：模擬資料不提供'),
    [dividends, setDividends] = useState<{ symbol: string; count: number | null; login?: boolean; context?: string; receipt?: DividendReceipt } | null>(null),
    [alertDaily, setAlertDaily] = useState<{ context: string; bars: readonly Bar[] } | null>(null),
    [sheet, setSheet] = useState<DockTab | null>(null),
    [watchlistDock, setWatchlistDock] = useState(false),
    [help, setHelp] = useState(false),
    [drawingPickerOpen, setDrawingPickerOpen] = useState(false),
    [reloadToken, setReloadToken] = useState(0);
  const [drawingMenuPoint, setDrawingMenuPoint] = useState<Point | null>(null);
  // Signed out, the live source cannot say that a symbol is missing; the loaded directory sometimes can.
  const directoryAbsent = loginRequired && !dataError && !worldAssetFor(symbol) && isAbsentFromDirectory(symbol, getLoadedSymbolDirectory());
  const symbolNotFound = directoryAbsent || (absentSymbol?.symbol === symbol && absentSymbol.provider === providerId);
  const chartError = directoryAbsent ? `股票目錄中沒有 ${symbol}，請確認代號。` : dataError;
  const currentSeries = loadedSeries?.context === chartContext ? loadedSeries.result : null;
  const [drawingMenuBounds, setDrawingMenuBounds] = useState<{ top: number; bottom: number } | null>(null);
  const [quickEditing, setQuickEditing] = useState(false);
  const [visibleWatchSymbols, setVisibleWatchSymbols] = useState<string[]>([]);
  useEffect(() => setQuickEditing(false), [symbol, tf, selected]);
  const [catalogEntries, setCatalogEntries] = useState<SymbolCatalogEntry[]>([]);
  const drawingStockCatalog = useRef(catalogEntries);
  useEffect(() => { drawingStockCatalog.current = catalogEntries; }, [catalogEntries]);
  const refreshController = useRef<AbortController | null>(null);
  // Reloads after the account's storage scope changed mid-load (sign-in settling on a cold start).
  const storageScopeReloads = useRef(0);
  const [refreshing, setRefreshing] = useState(false);
  const loadHistory = useChartHistoryLoad(active && !result && !refreshing);
  const refreshPendingNotice = useRef('');
  useEffect(() => {
    setRefreshing(false);
    return () => {
      refreshController.current?.abort();
      refreshController.current = null;
      // An abandoned refresh must not leave its "fetching" notice on the next chart.
      const pending = refreshPendingNotice.current;
      refreshPendingNotice.current = '';
      if (pending) setNotice(current => current === pending ? '' : current);
    };
  }, [symbol, tf, providerId, active, reloadToken]);

  const refreshCurrentStock = async () => {
    const provider: MarketDataProvider = providers[providerId];
    if (!provider.refreshBars || refreshController.current) return;
    const abort = new AbortController();
    refreshController.current = abort;
    setRefreshing(true);
    refreshPendingNotice.current = `${symbol} ${tf}：正在重新抓取 K 線…`;
    setNotice(refreshPendingNotice.current);
    requestExtendedRefresh(symbol);
    engine.current?.controller?.cancel();
    engine.current?.flushView();
    try {
      const refreshed = await readWorkspaceBars(provider, symbol, tf, abort.signal, visibleChart.current, true);
      if (abort.signal.aborted || !engine.current) return;
      const prior = currentSeries ? liveState.current.result?.bars.at(-1) : undefined;
      const feedback = chartRefreshFeedback(symbol, tf, prior, refreshed);
      const privateIndex = isTurnoverIndex(symbol) && liveState.current.result?.realtime?.kind.startsWith('fugle');
      if (!feedback.display && !(privateIndex && refreshed.realtime?.kind !== 'fugle')) {
        setNotice(feedback.text);
        return;
      }
      const settings = store.symbol(symbol);
      engine.current.load(symbol, tf, refreshed, settings.drawings, chartEngineIndicators(settings, tf),
        settings.preferences.views[tf], legacyVolumeFor(symbol, settings.preferences, tf), worldAssetFor(symbol)?.calendar);
      engine.current.setPricePrecision(worldAssetFor(symbol)?.precision ?? 2);
      engine.current.sync(settings.drawings, chartEngineIndicators(settings, tf), settings.preferences.magnet, 'select',
        legacyVolumeFor(symbol, settings.preferences, tf));
      setTool('select');
      setSelected(null);
      setResult(refreshed);
      setLoadedSeries({ context: chartContext, result: refreshed });
      setDataError('');
      if (refreshed.quote) setQuote({ symbol, provider: providerId, quote: refreshed.quote });
      setNotice(feedback.text);
      if (provider.getCorporateEvents) {
        const events = await provider.getCorporateEvents(symbol, undefined, abort.signal).catch(() => null);
        if (!abort.signal.aborted && events?.status === 'available') {
          engine.current?.setCorporateEvents(events.events);
          setDividends({ symbol, count: dividendCount(events.events), context: chartContext, receipt: { symbol, result: events } });
        } else if (!abort.signal.aborted) setDividends({ symbol, count: null });
      }
    } catch (error) {
      if (!abort.signal.aborted && isTurnoverIndex(symbol) && liveState.current.result?.realtime?.kind.startsWith('fugle')) {
        setReloadToken(n => n + 1);
        return;
      }
      if (!abort.signal.aborted) setNotice(`${symbol} 更新失敗${currentSeries?.bars.length ? '，保留原有 K 線' : ''}。${error instanceof Error ? error.message : String(error)}`);
    } finally {
      if (refreshController.current === abort) {
        refreshController.current = null;
        refreshPendingNotice.current = '';
        setRefreshing(false);
      }
    }
  };
  const [symbolTimeframes, setSymbolTimeframes] = useState<{ key: string; values: readonly Timeframe[] } | null>(null);
  const market = getMarketProfile(symbol);
  const asset = worldAssetFor(symbol);
  const isIndex = isIndexSymbol(symbol);
  // The display choice never changes saved bars, raw-price alerts or the portfolio book.
  const canRestoreDividends = !isIndex && !asset && providerId !== 'demo';
  const dividendChoice = useSyncExternalStore(sitePreferences.subscribe, sitePreferences.get).dividends;
  const dividendView = canRestoreDividends && restoresDividends(market.market, dividendChoice);
  const maReturnKey = `${symbol}:${tf}:${providerId}`;
  const [maReturnLimits, setMaReturnLimits] = useState<Record<string, number>>({});
  const maReturnMin = maReturnLimits[maReturnKey] ?? DEFAULT_MA_RETURN_MIN_PERCENT;
  const [maReturnContexts, setMaReturnContexts] = useState<ReadonlySet<string>>(() => new Set());
  const excursionEnabled = maReturnContexts.has(maReturnKey + ':close');
  const wickEnabled = maReturnContexts.has(maReturnKey + ':wick');
  const showMaReturnControl = !isIndexSymbol(symbol) && !asset;
  const showMaReturns = showMaReturnControl && (excursionEnabled || wickEnabled);
  // Indices and simulated data have no 籌碼／分析 views; the chart stays the only view there.
  const stockViews = !!onViewChange && !isIndex && providerId !== 'demo';
  // Indices and commodities ma-selector covers get the same 建議均線 card as stocks.
  const instrumentMa = isIndex && providerId !== 'demo' && maSelectorTicker(symbol) !== null;
  // Commodities, currencies and crypto have no shareholders and no company filings, so no 籌碼 or 公告.
  const stockView: StockView = stockViews && !(asset && (view === 'chips' || view === 'notices')) ? view : 'chart';
  const stockTabs: readonly StockTab[] | undefined = !stockViews ? ['chart', 'financials'] : asset ? ['chart', 'financials', 'analysis'] : undefined;
  const [volumeMenuOpen, setVolumeMenuOpen] = useState(false);
  // Views mount on first visit and then stay mounted (hidden), so their data loads once per symbol.
  const [visitedViews, setVisitedViews] = useState<ReadonlySet<StockView>>(() => new Set(['chart']));
  if (!visitedViews.has(stockView)) setVisitedViews(new Set([...visitedViews, stockView]));
  // A Taiwan bar and its average can use different units, which are shown on each value.
  const chartVolumeUnit = marketVolumeUnit(symbol);
  const marketLabel = asset ? asset.kind === 'fx' ? '匯率' : asset.id === 'btcusdt' ? '加密現貨' : '原物料期貨' : isIndex
    ? market.market === 'TW' ? '台股指數' : '指數'
    : market.market === 'TW' ? (market.exchange === 'TWSE' ? '上市' : '上櫃') : '美股';
  const fund = isKnownFund(symbol, catalogEntries);
  const companyName = [
    asset?.name,
    catalogEntries.find((entry) => entry.symbol === symbol)?.name,
    getLoadedSymbolDirectory()?.entries.find((entry) => entry.symbol === symbol)?.name,
    reportSymbols.find((entry) => entry.symbol === symbol)?.name,
    companies[symbol],
  ].find((name) => !!name && name !== symbol);
  const timeframeKey = `${providerId}:${symbol}` + indexScope;
  const resolvedFrames = symbolTimeframes?.key === timeframeKey ? symbolTimeframes.values : null;
  const availableTimeframes: readonly Timeframe[] = resolvedFrames ??
    (privateTpex ? STATIC_SERIES_TIMEFRAMES : providers[providerId].supportedTimeframes);
  // Saved intraday preferences must pass the same grant check as the picker.
  const tpexAccess = !privateTpex || availableTimeframes.includes(tf) ? 'ready' : resolvedFrames ? 'denied' : 'pending';
  const [, setDirectoryLoads] = useState(0);
  const [catalogStatus, setCatalogStatus] = useState<'loading' | 'ready' | 'unavailable'>('loading');
  const catalogSettled = catalogStatus === 'ready';
  const waitingForValuationCatalog = market.market === 'TW' && !catalogSettled;
  useEffect(() => {
    const abort = new AbortController();
    void loadSymbolCatalog(abort.signal).then(entries => {
      if (!abort.signal.aborted) {
        setCatalogEntries(entries);
        setCatalogStatus('ready');
      }
    }, () => {
      // Failed classification is not evidence that a Taiwan instrument is a company.
      if (!abort.signal.aborted) setCatalogStatus('unavailable');
    });
    return () => abort.abort();
  }, [symbol]);
  useEffect(() => {
    const abort = new AbortController();
    // Company names for US symbols come from the full-market directory.
    void loadSymbolDirectory(abort.signal)
      .then(() => setDirectoryLoads((n) => n + 1))
      .catch(() => undefined);
    return () => abort.abort();
  }, []);
  useEffect(() => {
    if (!symbolReady) return;
    const abort = new AbortController();
    const provider: MarketDataProvider = providers[providerId];
    let revision = 0;
    const publish = (values: readonly Timeframe[]) => {
      if (!abort.signal.aborted) setSymbolTimeframes({ key:timeframeKey, values });
    };
    const check = async () => {
      if (!provider.getSymbolTimeframes || (privateTpex && (!active || document.hidden))) return;
      const request = ++revision;
      try {
        const values = await provider.getSymbolTimeframes(symbol, abort.signal);
        if (request === revision) publish(values);
      } catch {
        if (request !== revision || abort.signal.aborted) return;
        // A failed check is not a refusal: keep what this account was already offered.
        // Moving a granted chart to 1D here would also overwrite the saved timeframe.
        setSymbolTimeframes((held) => privateTpex && held?.key === timeframeKey ? held
          : { key: timeframeKey, values: privateTpex ? STATIC_SERIES_TIMEFRAMES : [] });
      }
    };
    const denied = privateTpex ? provider.onTwIndexDenied?.(() => {
      revision++;
      publish(STATIC_SERIES_TIMEFRAMES);
    }) : undefined;
    void check();
    // No reusable positive grants. Recheck while open, including outside session,
    // on return to the tab, and on account changes. Refusals invalidate in-flight reads.
    const timer = privateTpex && active ? setInterval(check,60_000) : undefined;
    if (privateTpex) {
      window.addEventListener('focus',check);
      document.addEventListener('visibilitychange',check);
    }
    return () => {
      abort.abort();
      denied?.();
      clearInterval(timer);
      window.removeEventListener('focus',check);
      document.removeEventListener('visibilitychange',check);
    };
  }, [symbolReady, symbol, providerId, timeframeKey, reloadToken, privateTpex, active]);
  const storedTab = state.app.workspace.rightTab;
  const right = state.app.workspace.rightOpen,
    rightTab: DockTab = watchlistDock ? 'watchlist' : storedTab === 'financials' ? 'indicators' : storedTab;
  const setRight = (rightOpen: boolean) =>
    store.updateApp({ workspace: { ...store.getSnapshot().app.workspace, rightOpen } });
  const setRightTab = (tab: DockTab) => {
    setWatchlistDock(tab === 'watchlist');
    if (tab !== 'watchlist') store.updateApp({ workspace: { ...store.getSnapshot().app.workspace, rightTab: tab } });
  };
  const chartFocus = useChartFocus<HTMLDivElement>(active);
  const tablet = useTabletLayout();
  const shownSheet = mobile || chartFocus.isFocused ? sheet : null;
  useLayoutEffect(() => {
    if (mobile || chartFocus.isFocused || !sheet) return;
    // The open tab is already the selected dock tab. Rotate without leaving
    // a desktop modal or burrowing the chart and toolbar behind a backdrop.
    store.updateApp({ workspace: { ...store.getSnapshot().app.workspace, rightOpen: true } });
    setSheet(null);
  }, [mobile, chartFocus.isFocused, sheet, store]);
  const modal = active && ((!!shownSheet && !tablet) || help || drawingPickerOpen || quickEditing);
  const inertBackground = modal || (active && listPickerOpen);
  const errors = useSyncExternalStore(errorLog.subscribe, errorLog.getSnapshot);
  const alertSession = useRef('');
  useDialogFocus(modal, drawingPickerOpen ? 'drawing-tool-picker' : undefined);
  const hostRef = useRef<HTMLDivElement>(null),
    headerRef = useRef<HTMLDivElement>(null),
    legendRef = useRef<HTMLDivElement>(null),
    maReturnReadoutRef = useRef<HTMLDivElement>(null),
    engine = useRef<ChartEngine | null>(null),
    importRef = useRef<HTMLInputElement>(null),
    drawingLauncherRef = useRef<HTMLButtonElement>(null);
  // The engine writes the data source into one element for its lifetime; the desktop header and the phone 更多 menu
  // both mount this same node, so switching layouts (iPad rotation) never leaves it writing to a detached copy.
  const [sourceLabel] = useState(() => {
    const element = document.createElement('div');
    element.className = 'data-source';
    element.dataset.testid = 'source-label';
    return element;
  });
  const mountSourceLabel = useCallback((slot: HTMLDivElement | null) => {
    if (slot && sourceLabel.parentNode !== slot) slot.appendChild(sourceLabel);
  }, [sourceLabel]);
  const closeDrawingPicker = useCallback(() => {
    setDrawingPickerOpen(false);
    requestAnimationFrame(() => drawingLauncherRef.current?.focus({ preventScroll: true }));
  }, []);
  const openDrawingPicker = useCallback(() => {
    engine.current?.controller?.cancel();
    setSheet(null);
    setHelp(false);
    setDrawingPickerOpen(true);
  }, []);
  useEffect(() => {
    void initializeChartStore(store);
  }, []);
  useEffect(() => {
    if (!state.ready || !hostRef.current || !headerRef.current) return;
    const chart = new ChartEngine(
      hostRef.current,
      headerRef.current,
      sourceLabel,
      {
        defaults: (type) => store.getSnapshot().app.drawingDefaults[type] ?? {},
        horizontalPrice: (symbol, price) => /\.TWO?$/.test(symbol) && drawingStockCatalog.current.some(entry => entry.symbol === symbol && entry.kind === 'stock')
          ? roundTaiwanStockPrice(price) : price,
        commit: (symbol, drawings, label, timeframe) => store.commitDrawings(symbol, drawings, label, timeframe),
        selection: (id, point) => {
          setSelected(id); setDrawingMenuPoint(point ?? null);
          setDrawingMenuBounds(id ? engine.current?.drawingVerticalBounds(id) ?? null : null);
        },
        tool: setTool,
        view: (symbol, timeframe, range) =>
          store.updateSymbol(symbol, (s) => ({
            ...s,
            preferences: {
              ...s.preferences,
              views: { ...s.preferences.views, [timeframe]: range },
            },
          })),
      },
      legendRef.current ?? undefined,
    );
    chart.setUpDownColors(upDownColors(sitePreferences.get().colors));
    engine.current = chart;
    return () => {
      chart.destroy();
      engine.current = null;
    };
  }, [state.ready, sourceLabel]);
  const colorConvention = preferences.colors;
  const appliedColors = useRef(colorConvention);
  useEffect(() => {
    if (appliedColors.current === colorConvention) return;
    appliedColors.current = colorConvention;
    engine.current?.setUpDownColors(upDownColors(colorConvention));
    // Volume bars carry per-bar colors; reload recolors them.
    setReloadToken((n) => n + 1);
  }, [colorConvention]);
  useEffect(() => {
    const chart = engine.current;
    if (!symbolReady || !chart) return;
    const abort = new AbortController();
    let live = true;
    chart.clear();
    setTool('select');
    setSelected(null);
    setLoading(true);
    setResult(null);
    setLoadedSeries(null);
    setDataError('');
    setLoginRequired(false);
    setEventsStatus(
      STATIC_HOSTING && providerId === 'yahoo' ? '公司事件：需要後端' : '公司事件：載入中…',
    );
    setDividends(null);
    const provider: MarketDataProvider = providers[providerId];
    if (tpexAccess === 'pending') return () => abort.abort();
    if (tpexAccess === 'denied' || !supportsTimeframe(provider, tf)) {
      store.updateSymbol(symbol, (s) => ({
        ...s,
        preferences: { ...s.preferences, timeframe: '1D' },
      }));
      return () => {
        live = false;
        abort.abort();
      };
    }
    const stopHistory = loadHistory(
      () => readWorkspaceBars(provider, symbol, tf, abort.signal, visibleChart.current),
      (result) => {
        const settings = store.symbol(symbol);
        chart.load(
          symbol,
          tf,
          result,
          settings.drawings,
          chartEngineIndicators(settings, tf),
          settings.preferences.views[tf],
          legacyVolumeFor(symbol, settings.preferences, tf),
          worldAssetFor(symbol)?.calendar,
        );
        chart.setPricePrecision(worldAssetFor(symbol)?.precision ?? 2);
        chart.sync(
          settings.drawings,
          chartEngineIndicators(settings, tf),
          settings.preferences.magnet,
          'select',
          legacyVolumeFor(symbol, settings.preferences, tf),
        );
        setResult(result);
        setAbsentSymbol(null);
        storageScopeReloads.current = 0;
        liveState.current.result = result;
        intradayClock.current = { key: chartContext, lastAttempt: Date.now() };
        setLoadedSeries({ context: chartContext, result });
        setLoading(false);
        if (result.archive && (tf === '1W' || tf === '1M') && provider.getOlderBars) {
          void provider.getOlderBars(symbol, tf, result, abort.signal).then(extended => {
            if (!live) return;
            afterChartInteraction(() => chart.interacting, abort.signal, () => {
              if (!live || engine.current !== chart) return;
              const active = liveState.current.result ?? result;
              if (active.archive?.status === 'split' && extended.archive?.status !== 'split') return;
              const bars = [...extended.bars.filter(bar => bar.time < active.bars[0]!.time), ...active.bars];
              const next = extended.archive?.status === 'split' ? extended : { ...active, bars, source: active.source + extended.source.slice(result.source.length) };
              const settings = store.symbol(symbol);
              chart.reloadLive(next, settings.drawings, chartEngineIndicators(settings, tf), settings.preferences.views[tf],
                legacyVolumeFor(symbol, settings.preferences, tf), worldAssetFor(symbol)?.calendar);
              liveState.current.result = next;
              setResult(next); setLoadedSeries({ context: chartContext, result: next });
            });
          }).catch(() => undefined);
        }
        if (!provider.getCorporateEvents) {
          setEventsStatus('公司事件：此資料來源不提供');
          setDividends({ symbol, count: null });
          return;
        }
        void provider
          .getCorporateEvents(symbol, undefined, abort.signal)
          .then((events) => {
            if (!live) return;
            setEventsStatus(
              events.status === 'available'
                ? `公司事件 ${events.events.length} 筆 · ${events.source}`
                : '公司事件：此資料來源不提供',
            );
            if (events.status === 'available') chart.setCorporateEvents(events.events);
            setDividends({ symbol, count: events.status === 'available' ? dividendCount(events.events) : null, context: chartContext, receipt: { symbol, result: events } });
          })
          .catch((error: unknown) => {
            if (!live) return;
            const login = isMarketLoginRequired(error);
            setEventsStatus(login ? '公司事件：登入後可查看' : '公司事件：來源暫時無法使用');
            setDividends({ symbol, count: null, login });
          });
      },
      (error) => {
        // The cache refuses to finish a read started under another account scope. That is the
        // account settling, not a market-data failure, so load again under the current scope.
        if (live && !abort.signal.aborted && isStorageScopeChange(error) && storageScopeReloads.current < 3) {
          storageScopeReloads.current++;
          setReloadToken((n) => n + 1);
          return;
        }
        if (isMarketLoginRequired(error)) setLoginRequired(true);
        else {
          if (error instanceof MarketSymbolNotFoundError && error.symbol === symbol) {
            setAbsentSymbol({ symbol, provider: providerId });
            setListPickerOpen(false);
          }
          setDataError(reportError('market', error));
        }
        setLoading(false);
      },
      () => { setDataError(''); setLoading(true); },
    );
    return () => {
      stopHistory();
      live = false;
      abort.abort();
      chart.flushView();
    };
  }, [symbolReady, symbol, tf, providerId, reloadToken, loadHistory, chartContext, tpexAccess]);
  const hasSeries = !!currentSeries;
  const usMa = canRestoreDividends && market.market === 'US' && state.app.alerts.some(a =>
    a.symbol === symbol && a.timeframe === tf && a.enabled && !a.invalidReason && a.kind === 'ma');
  useEffect(() => {
    const chart = engine.current;
    if (!chart || !hasSeries) return;
    chart.setDividendView(dividendView);
    if ((!dividendView && !usMa) || (tf !== '1W' && tf !== '1M')) return;
    // A week or month with an ex-date needs its days to split the prices before and after it.
    const abort = new AbortController();
    void providers[providerId].getBars(symbol, '1D', undefined, abort.signal)
      .then(daily => {
        if (abort.signal.aborted || engine.current !== chart) return;
        if (dividendView) chart.setDividendView(true, daily.bars);
        if (usMa) setAlertDaily(daily.priceBasis === 'split-adjusted' ? { context: chartContext, bars: daily.bars } : null);
      }).catch(() => { if (!abort.signal.aborted && usMa) setAlertDaily(null); });
    return () => abort.abort();
  }, [dividendView, hasSeries, symbol, tf, providerId, sourceLabel, usMa, chartContext]);
  // Header quote (daily change, independent of the chart interval) and P/E.
  useEffect(() => {
    if (!symbolReady) return;
    const abort = new AbortController();
    void providers[providerId]
      .getQuote(symbol, abort.signal)
      .then((value) => {
        if (!abort.signal.aborted) setQuote({ symbol, provider: providerId, quote: value });
      })
      .catch(() => undefined);
    return () => abort.abort();
  }, [symbolReady, symbol, providerId, reloadToken]);
  // Reuse the subscribed daily rows; mounting the ratio must not restart polling after an early close.
  const [fullDaily, setFullDaily] = useState<LiveDaily>();
  // Live refresh of the open chart: a fresh price right away, then once a minute during the session.
  // Taiwan's quote can arrive before archive history, and is independent of the selected bar interval.
  const quoteAccess = useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot);
  const useTaiwanQuoteFeed = active && symbolReady && providerId === 'market' && !!defaultMarketProxyUrl()
    && getMarketProfile(symbol).market === 'TW' && isLiveSymbol(symbol);
  const [taiwanQuote, setTaiwanQuote] = useState<{ symbol: string; quote?: Quote; intradayPrint?: Quote } | null>(null);
  useEffect(() => {
    if (!useTaiwanQuoteFeed || quoteAccess.status !== 'ready') return;
    setTaiwanQuote(null);
    return liveQuotes().subscribe(symbol, value => {
      setFullDaily(value);
      const { quote } = value;
      setTaiwanQuote(previous => ({
        symbol, quote,
        intradayPrint: retainTaiwanPrint(previous?.symbol === symbol ? previous.intradayPrint : undefined, quote),
      }));
    }, {
      freshOnSubscribe: true,
      awaitTaiwanClose: true,
      onError: () => setTaiwanQuote(previous => ({
        symbol, intradayPrint: previous?.symbol === symbol ? previous.intradayPrint : undefined,
      })),
    });
  }, [symbol, useTaiwanQuoteFeed, quoteAccess.status]);
  // Intraday charts refresh their own candles once a minute but carry no daily quote, so the header price
  // stayed at the price read when the page opened while the candles moved on. Keep it on the shared
  // once-a-minute daily feed (the 1D/1W/1M chart already does this in its live refresh; Taiwan uses its own feed).
  const intradayHeaderFeed = active && symbolReady && providerId === 'market' && !!defaultMarketProxyUrl()
    && tf !== '1D' && tf !== '1W' && tf !== '1M' && getMarketProfile(symbol).market !== 'TW' && isLiveSymbol(symbol);
  useEffect(() => {
    if (!intradayHeaderFeed) return;
    return liveQuotes().subscribe(symbol, daily => {
      setFullDaily(daily);
      const value = daily.quote;
      if (!value) return;
      // An unchanged print keeps its object, so the header's update time only moves when the price does.
      setQuote(previous => previous?.symbol === symbol && previous.provider === providerId
        && previous.quote.price === value.price && previous.quote.asOf === value.asOf
        ? previous : { symbol, provider: providerId, quote: value });
    }, { freshOnSubscribe: true });
  }, [intradayHeaderFeed, symbol, providerId]);
  const closingRead = useRef(new Map<string, string>());
  const intradayVisible = active && stockView === 'chart';
  const liveState = useRef({ result, tool, selected });
  liveState.current = { result, tool, selected };
  const unverifiedChartVolume = hasUnverifiedChartVolume(symbol);
  const indexForecastActive = providerId === 'market' && isTurnoverIndex(symbol) && intradayVisible && symbolReady;
  // An index without any source volume follows its labelled ETF; the chart's own volume is never filled from it.
  const volumeProxy = INDEX_VOLUME_PROXIES[symbol]?.symbol;
  const volumeSymbol = volumeProxy ?? symbol;
  const forecastStock = providerId === 'market' && !asset && isForecastSymbol(volumeSymbol);
  const showLegacyVolume = !unverifiedChartVolume && legacyVolumeFor(symbol, s.preferences, tf)
    && !activeIndicators.some(i => i.type === 'Volume');
  const volumeReadoutVisible = tf === '1D' && (showLegacyVolume || activeIndicators.some(i => i.type === 'Volume' && i.visible));
  const forecastActive = forecastStock && active && !!currentSeries && symbolReady &&
    (stockView === 'volume' || (!stockViews && volumeMenuOpen) || (intradayVisible && volumeReadoutVisible));
  // US reuses the normal chart's authorized Yahoo 5m series. TW needs a separately verified
  // regular-lot channel: never send the mixed Yahoo/Fugle display history to the estimator.
  // Keep the existing public daily TWII reference in its original units. Missing
  // Yahoo quantities stay unknown and never enter the private turnover forecast.
  const legacyIndexVolume = symbol === '^TWII' && tf === '1D';
  const volumeBars = useIntradayVolumeBars(volumeSymbol, volumeProxy ? '1D' : tf, providers[providerId], result,
    forecastStock ? forecastActive && !isTwForecastSymbol(symbol) && quoteAccess.status === 'ready'
      : active && symbolReady && providerId === 'market' && isLiveSymbol(symbol) && !worldAssetFor(symbol)
        && !unverifiedChartVolume && (!isTurnoverIndex(symbol) || legacyIndexVolume),
    intradayVisible, forecastStock ? 'forecast' : 'legacy');
  const { forecast: stockForecast, legacyTwRatio } = useStockVolumeForecast(volumeSymbol,providers[providerId],
    isTurnoverIndex(symbol) ? null : volumeBars,forecastActive || indexForecastActive,quoteAccess.status === 'ready',
    taiwanQuote?.symbol === symbol ? taiwanQuote.quote : quote?.symbol === symbol && quote.provider === providerId ? quote.quote : null,
    tf === '1D' && currentSeries && result?.cacheStatus !== 'stale' && !result?.sourceStale
      ? result?.nativeDailyVolumeReceipt : undefined,
    fullDaily?.symbol === symbol ? fullDaily.nativeDailyVolumeReceipt : undefined);
  const showStockForecast = forecastStock && !legacyTwRatio && stockForecast?.metric !== 'turnover';
  const indexTurnover = indexForecastActive && hasIndexTurnover(stockForecast) ? stockForecast : null;
  // Nights, holidays and readers without the live feed still get the exchange's own last full day.
  const officialIndex = useOfficialIndexTurnover(symbol, indexForecastActive);
  const officialTurnover = indexTurnover ? null : officialIndex.lastDay;
  // Taiwan's two market indices are read by money traded. Only an unreadable file brings the source's own volume back.
  const moneyBars = providerId === 'market' && isTurnoverIndex(symbol) && turnoverTimeframe(tf) && officialIndex.doc !== null;
  const liveMoneyDate = indexTurnover?.date, liveMoney = indexTurnover?.currentCumVolume ?? null;
  const turnoverView = useMemo(() => moneyBars ? indexTurnoverView(symbol, officialIndex.doc,
    liveMoneyDate && liveMoney !== null ? { date: liveMoneyDate, amount: liveMoney } : null) : null,
  [moneyBars, symbol, officialIndex.doc, liveMoneyDate, liveMoney]);
  useEffect(() => { engine.current?.setIndexTurnover(turnoverView); }, [turnoverView, hasSeries]);
  const referenceVolume = symbol === '^TWII' && !turnoverView;
  const chartVolumeLabel = turnoverView ? '成交金額' : referenceVolume ? TWII_VOLUME_LABEL : '成交量';
  // Phones print a plain 成交量 as 量; ^TWII's caveated label keeps its
  // full text on both widths; its source note remains available on the label and value.
  const volumeLabelMark = chartVolumeLabel === '成交量' ? 'short' : true;
  const volumeLabelShort = turnoverView ? '金額' : referenceVolume ? TWII_VOLUME_LABEL : undefined;
  const volumeLabelNote = turnoverView ? turnoverView.notice || undefined : referenceVolume ? TWII_SOURCE_VOLUME_NOTE : undefined;
  // Only the interactive forecast needs the compact 44px tab-row position; the old ratio is passive.
  const volumeInCompactTabs = mobile && !chartFocus.isFocused && !!onOpenFinancials && !isIndex && showStockForecast;
  const todaySessionDate = sessionDate(Date.now() / 1000, market);
  // The calendar store has no subscription; render again once it is read so a holiday or closed
  // session is known before the first layout instead of appearing on an unrelated later render.
  const [, calendarLoaded] = useState(0);
  useEffect(() => {
    let mounted = true;
    void marketCalendar.ensure(Date.now()).then(() => { if (mounted) calendarLoaded(version => version + 1); });
    return () => { mounted = false; };
  }, [todaySessionDate]);
  const currentSession = marketCalendar.session(market, Date.now());
  // Only a covered exchange holiday counts; unavailable calendars do not imply a closure.
  const stockVolumeHoliday = showStockForecast && currentSession === null;
  const marketClosed = currentSession !== null &&
    Date.now() / 1000 >= (currentSession?.close ?? marketDateTime(todaySessionDate, market.sessionCloseMinutes, market));
  // A confirmed permission refusal restores just the old Yahoo comparison, never feeds Yahoo bars
  // into the TW forecast, and shares a single reader with the legacy chip and panel.
  const fallbackBars = useIntradayVolumeBars(symbol, tf, providers[providerId], currentSeries ? result : null,
    legacyTwRatio && !marketClosed, intradayVisible, 'tw-yahoo-fallback');
  const comparisonBars = legacyTwRatio ? fallbackBars : volumeBars;
  const volumeAccount = getStorageContextKey();
  const [volumeComparison, setVolumeComparison] = useState<{ bars: BarResult; symbol: string; account: string; value: SameTimeVolume }>();
  useEffect(() => {
    if (showStockForecast || !comparisonBars) return;
    let live = true;
    const now = Date.now();
    void marketCalendar.ensure(now).then(() => {
      if (live && getStorageContextKey() === volumeAccount) setVolumeComparison({ bars: comparisonBars, symbol, account: volumeAccount,
        value: sameTimeVolume(comparisonBars, symbol, now / 1000, marketCalendar) });
    });
    return () => { live = false; };
  }, [comparisonBars, symbol, showStockForecast, volumeAccount]);
  const postClose = !showStockForecast && active && (stockView === 'chart' || stockView === 'volume') && isLiveSymbol(symbol) && !asset && !isIndexSymbol(symbol)
    && providerId === 'market' && marketClosed;
  const dailyForRatio = tf === '1D' && result?.archive && result.archive.lastDate >= todaySessionDate
    ? result : postClose && fullDaily?.symbol === symbol
      ? { bars: [...fullDaily.bars], missingVolumeAt: fullDaily.missingVolumeAt, quote: fullDaily.quote,
        asOf: fullDaily.retrievedAt, source: fullDaily.source ?? '日 K' }
      : tf === '1D' && currentSeries ? result : null;
  const sameTime: SameTimeVolume | null = postClose
    ? dailyForRatio ? fullSessionVolume(dailyForRatio, symbol, Date.now() / 1000, marketCalendar)
      : { status: 'unavailable', reason: '尚無可核對的日 K 全日成交量。', volumeUnverified: true }
    : volumeComparison?.bars === comparisonBars && volumeComparison.symbol === symbol && volumeComparison.account === volumeAccount
      ? volumeComparison.value : null;
  const volumeResearch = { forecast: showStockForecast ? stockForecast : undefined,
    fullDay: postClose ? sameTime : undefined, intraday: legacyTwRatio && !postClose ? sameTime : undefined };
  const indexVolume = useMemo(() => !unverifiedChartVolume && tf === '1D' && result && isIndexSymbol(symbol)
    ? intradayIndexVolume(result.bars, volumeProxy ? null : volumeBars, symbol) : null, [tf, result, volumeBars, volumeProxy, symbol, unverifiedChartVolume]);
  const indexVolumeRef = useRef(indexVolume);
  indexVolumeRef.current = indexVolume;
  const liveChart = active && (tf === '1D' || tf === '1W' || tf === '1M' || intradayVisible) && symbolReady && providerId === 'market' && !!result
    && (result.archive || result.source.startsWith(EDGE_YAHOO_SOURCE) || getMarketProfile(symbol).market === 'TW') && isLiveSymbol(symbol);
  useEffect(() => {
    if (!liveChart) return;
    let live = true;
    const abort = new AbortController();
    const apply = (next: BarResult) => {
      const chart = engine.current,
        current = liveState.current.result;
      if (!live || !chart || !current) return;
      try {
        next = withIntradayIndexVolume(usableBarResult(next, symbol, tf), tf === '1D' ? indexVolumeRef.current : null, symbol);
      } catch {
        return;
      }
      // 'unavailable' intentionally does not distinguish access loss from source failure.
      // Never retain the previous private bars/backtest across a downgrade, even with a drawing active.
      const leavingPrivateBars = current.realtime?.kind === 'fugle' && next.realtime?.kind === 'yahoo';
      if (current.realtime?.kind !== next.realtime?.kind &&
          (current.realtime?.kind === 'fugle-history' || next.realtime?.kind === 'fugle-history')) {
        setLoadedSeries({ context: chartContext, result: next });
      }
      if (leavingPrivateBars) {
        chart.controller?.cancel();
        setTool('select'); setSelected(null);
        setLoadedSeries({ context: chartContext, result: next });
      }
      if (sameBars(current.bars, next.bars)) {
        chart.refreshSource(next);
        liveState.current.result = next;
        setResult(next);
        return;
      }
      if (!chart.patchBars(next)) {
        // A new bar needs a full redraw; never while the user is drawing or editing a drawing.
        if (!leavingPrivateBars && (chart.interacting || liveState.current.tool !== 'select' || liveState.current.selected)) return;
        chart.flushView();
        const settings = store.symbol(symbol);
        chart.reloadLive(next, settings.drawings, chartEngineIndicators(settings, tf), settings.preferences.views[tf],
          legacyVolumeFor(symbol, settings.preferences, tf), worldAssetFor(symbol)?.calendar);
        chart.sync(settings.drawings, chartEngineIndicators(settings, tf), settings.preferences.magnet, 'select',
          legacyVolumeFor(symbol, settings.preferences, tf));
      }
      liveState.current.result = next; setResult(next);
    };
    if (tf === '1D' || tf === '1W' || tf === '1M') {
      const market = getMarketProfile(symbol);
      const unsubscribe = liveQuotes().subscribe(symbol, (value) => {
        const current = liveState.current.result;
        if (!live || !current) return;
        setFullDaily(value);
        if (value.quote) setQuote({ symbol, provider: providerId, quote: value.quote });
        if (current.archive) {
          void mergeArchivedLive(current, value, tf).then(next => {
            if (!live) return;
            apply(next);
            const provider: MarketDataProvider = providers[providerId];
            if (next.archive?.status === 'split' && current.archive?.status !== 'split' && provider.getOlderBars)
              void provider.getOlderBars(symbol, tf, next, abort.signal).then(full => { if (live) apply(full); }).catch(() => undefined);
          }).catch(() => undefined);
          return;
        }
        const bars = tf === '1D' ? mergeDailyBars(current.bars, value.bars) : mergePeriodBars(current.bars, value.bars, tf, market);
        if (bars) apply(applyLiveQuoteMetadata({ ...current, bars, latestBarAt: bars.at(-1)!.time,
          asOf: value.retrievedAt, cacheStatus: 'fresh' }, value.quote, value.source));
      }, { onError: () => {
        const current = liveState.current.result;
        if (live && current?.archive) {
          const split = current.archive.status === 'split';
          const next: BarResult = { ...current,
            archive: { ...current.archive, status: split ? 'split' : 'unavailable' },
            source: split ? `${current.source} · 即時報價暫時無法取得` : archiveUnavailableSource(current.archive.lastDate, current.archive.incomplete) };
          engine.current?.refreshSource(next); liveState.current.result = next; setResult(next);
        }
      } });

      return () => {
        live = false;
        unsubscribe();
      };
    }
    // Intraday: the open chart re-downloads its own interval once a minute in session.
    const provider = providers[providerId];
    if (!provider.refreshBars) return;
    // Warm session boundaries on open; the calendar store coalesces reads for this UTC day.
    if (!document.hidden) void marketCalendar.ensure(Date.now());
    const key = `${symbol}:${tf}:${providerId}`;
    if (intradayClock.current?.key !== key) intradayClock.current = { key, lastAttempt: Date.now() };
    const stop = watchIntradayRefresh(intradayClock.current, LIVE_INTERVAL_MS, async () => {
      await marketCalendar.ensure(Date.now());
      if (!live || document.hidden) return;
      const now = Date.now(), profile = getMarketProfile(symbol);
      if (!inRegularSession(profile, now)) {
        const current = liveState.current.result;
        const closingKey = current && taiwanClosingReadKey(current, tf, symbol, now / 1000, marketCalendar.session(profile, now));
        if (!closingKey || closingRead.current.get(key) === closingKey) return;
        closingRead.current.set(key, closingKey);
      }
      let next: BarResult;
      try {
        next = await readWorkspaceBars(provider, symbol, tf, abort.signal, visibleChart.current, true);
      } catch (error) {
        if (live && isTurnoverIndex(symbol) && liveState.current.result?.realtime?.kind.startsWith('fugle')) {
          // A failed grant refresh cannot leave a previous private chart on screen.
          setReloadToken(n => n + 1);
        }
        throw error;
      }
      if (!live) return;
      apply(next);
      if (next.quote) setQuote({ symbol, provider: providerId, quote: next.quote });
    });
    return () => {
      live = false;
      stop();
      abort.abort();
    };
  }, [liveChart, symbol, tf, providerId, chartContext]);
  // A verified intraday index volume reaches the loaded daily bar too (live updates patch it in apply).
  useEffect(() => {
    const current = liveState.current.result, chart = engine.current;
    if (tf !== '1D' || !current || !chart || indexVolume?.status !== 'ok') return;
    const next = withIntradayIndexVolume(current, indexVolume, symbol);
    if (next === current || !chart.patchBars(next)) return;
    liveState.current.result = next;
    setResult(next);
  }, [indexVolume, symbol, tf]);
  const dedicatedQuote = quote?.symbol === symbol && quote.provider === providerId ? quote.quote : null;
  const barQuote = result?.quote?.symbol === symbol ? result.quote : null;
  const usIndexHeadline = isUsIndexDailyHeadline(symbol, tf, providerId);
  const twStockQuote = useTaiwanQuoteFeed && !isIndex && !asset;
  const nowForQuote = Date.now();
  const closeDue = twStockQuote ? taiwanCloseDue(market, nowForQuote / 1000, marketCalendar.session(market, nowForQuote)) : null;
  const fallbackQuote = usIndexHeadline
    ? newestIndexQuote(symbol, dedicatedQuote, currentSeries ? barQuote : null)
    : closeDue !== null ? newestStockQuote(dedicatedQuote, barQuote, closeDue) : dedicatedQuote ?? barQuote;
  const entryQuote = useTaiwanQuoteFeed && quoteAccess.status === 'ready' && taiwanQuote?.symbol === symbol ? taiwanQuote : null;
  const loadingTaiwanQuote = useTaiwanQuoteFeed && (quoteAccess.status === 'pending' || quoteAccess.status === 'ready')
    && !entryQuote && fallbackQuote?.dataState !== 'live' && inRegularSession(getMarketProfile(symbol), Date.now(), 0);
  const taiwanHeadline = useMemo(() => active && stockView === 'chart' && currentSeries
    ? taiwanIntradayHeadline(symbol, tf, result, [entryQuote?.intradayPrint, entryQuote?.quote, dedicatedQuote, barQuote]) : null,
  [active, stockView, currentSeries, symbol, tf, result, entryQuote?.intradayPrint, entryQuote?.quote, dedicatedQuote, barQuote]);
  // The quote and the visible candle commit together, without changing provider
  // data or creating a bar for a later bucket whose OHLCV has not arrived.
  const projectedCandle = useRef<{ context: string; raw: BarResult } | null>(null);
  useLayoutEffect(() => {
    const chart = engine.current;
    if (!chart || !result || !currentSeries) {
      projectedCandle.current = null;
      return;
    }
    if (taiwanHeadline && taiwanHeadline.chart !== result) {
      if (chart.patchBars(taiwanHeadline.chart)) projectedCandle.current = { context: chartContext, raw: result };
    } else if (projectedCandle.current) {
      if (projectedCandle.current.context === chartContext && projectedCandle.current.raw === result) chart.patchBars(result);
      projectedCandle.current = null;
    }
  }, [taiwanHeadline, chartContext, result, currentSeries]);
  const historyOnly = !!currentSeries && result?.realtime?.kind === 'fugle-history';
  // Yesterday's private candles have no quote of their own; the public close of that same day is their last price.
  const historyDate = result?.realtime?.kind === 'fugle-history' ? result.realtime.date : null;
  const historyClose = historyOnly ? barQuote ?? [entryQuote?.quote, fallbackQuote].find(q => q && calendarDate(q.asOf, market) === historyDate) ?? null : null;
  const chosenQuote = historyOnly ? historyClose : twStockQuote ? newestStockQuote(entryQuote?.quote, fallbackQuote, closeDue) : entryQuote?.quote ?? fallbackQuote;
  const witnessedAuction = taiwanHeadline && result?.bars.at(-1)?.time && result.bars.at(-1)!.volume > 0
    ? { asOf: result.bars.at(-1)!.time } : null;
  const archivedStockClose = closeDue !== null && !atTaiwanClose(chosenQuote, closeDue) && !!chosenQuote
    && calendarDate(chosenQuote.asOf, market) === calendarDate(closeDue, market)
    && archivedTaiwanClose(currentSeries ? result : null, chosenQuote, market);
  const staleStockClose = closeDue !== null && witnessedAuction?.asOf !== closeDue && !atTaiwanClose(chosenQuote, closeDue) && !archivedStockClose;
  const pendingStockClose = staleStockClose && !entryQuote && (quoteAccess.status === 'pending' || quoteAccess.status === 'ready')
    && (!chosenQuote || calendarDate(chosenQuote.asOf, market) !== calendarDate(nowForQuote / 1000, market));
  const showTaiwanQuoteLoading = !historyOnly && loadingTaiwanQuote && !taiwanHeadline;
  const regularOpen = inRegularSession(market, nowForQuote, 0);
  const closedUsDaily = active && stockView === 'chart' && providerId === 'market' && !asset && !regularOpen && currentSeries && result
    ? usDailyClose(symbol, tf, result, chosenQuote, nowForQuote / 1000) : null;
  const pendingUsDaily = closedUsDaily && usStockCandleGap(symbol, tf, result?.bars.at(-1)?.time, chosenQuote);
  const headerQuote = showTaiwanQuoteLoading || pendingStockClose ? null : closedUsDaily?.headline ?? chosenQuote;
  const inactiveTaiwan = providerId !== 'demo' && currentSeries ? taiwanTradingStatus(symbol, tf, currentSeries.bars) : null;
  // Live US pre/post-market price of the open stock chart: Yahoo delayed data, polled once a minute only
  // in New York's extended windows while the tab is visible (signed in, Edge proxy; never TW/index/world/Demo).
  const liveExtended = useLiveExtendedQuote(symbol, active && symbolReady && providerId === 'market' && !!defaultMarketProxyUrl()
    && market.market === 'US' && !isIndex && !asset && isLiveSymbol(symbol) && quoteAccess.status === 'ready');
  const reflectPostPrice = useCallback((price: number | null) => {
    engine.current?.setPostPrice(symbol, currentSeries && active && stockView === 'chart' ? price : null);
  }, [symbol, currentSeries, active, stockView]);
  const latestSourceWarning = currentSeries?.bars.at(-1)?.volumeSuspect;
  const pendingCandleDay = currentSeries && pendingIndexCandleDay(symbol, tf, result?.bars.at(-1)?.time, headerQuote);
  const unit = asset?.unit ?? indexUnit(symbol, headerQuote?.indexObservation ?? result?.indexObservation) ?? market.currency;
  const worldSnapshot = asset && headerQuote && providerId !== 'demo' ? (
    <small className="ws-world-snapshot" data-testid="world-quote-stamp">{worldQuoteStamp(asset.sourceSymbol, headerQuote.researchSession)}</small>
  ) : null;
  const headerPrice = inactiveTaiwan ? inactiveTaiwan.reference : pendingStockClose ? null : taiwanHeadline?.price ?? headerQuote?.price ?? null;
  const stockPriceMarket = providerId === 'market' && !isIndex && !asset
    && (market.market === 'US' || catalogEntries.some(e => e.symbol === symbol && e.kind === 'stock')) ? market.market : null;
  useLayoutEffect(() => {
    engine.current?.setStockReadoutMarket(symbol, stockPriceMarket);
  }, [symbol, stockPriceMarket, currentSeries]);
  const hideHeaderChange = inactiveTaiwan || staleStockClose || closedUsDaily?.hasPrevious === false;
  const previousCandleClose = stockPriceMarket && !hideHeaderChange && !dividendView && stockView === 'chart' && currentSeries
    ? matchingDailyPreviousClose(symbol, tf, result, headerQuote) : null;
  const headerChange = hideHeaderChange ? null : previousCandleClose !== null
    ? result!.bars.at(-1)!.close - previousCandleClose : taiwanHeadline ? taiwanHeadline.change : headerQuote?.change ?? null;
  const headerChangePercent = hideHeaderChange ? null : previousCandleClose !== null && headerChange !== null
    ? percentOfPriceChange(headerChange, previousCandleClose) : taiwanHeadline ? taiwanHeadline.changePercent : headerQuote?.changePercent ?? null;
  const headlinePrice = stockPriceMarket && headerPrice !== null ? formatStockPrice(headerPrice, stockPriceMarket, headerPrice)
    : formatPrice(headerPrice, asset?.precision);
  const headlineMovePrice = (change: number) => stockPriceMarket && headerPrice !== null && headerChange !== null
    ? formatStockMove(change, stockPriceMarket, headerPrice, previousCandleClose ?? headerPrice - headerChange)
    : formatHeaderChange(change, market.market);
  const valuationDay = headerPrice !== null && (taiwanHeadline ? taiwanHeadline.tradeQuote?.asOf ?? currentSeries?.bars.at(-1)?.time ?? headerQuote?.asOf : headerQuote?.asOf);
  const priceDay = inactiveTaiwan ? inactiveTaiwan.lastTradedDay : valuationDay ? calendarDate(valuationDay, market) : null;
  const [extendedDetails, setExtendedDetails] = useState<{ symbol: string; open: boolean }>();
  const extendedOpen = extendedDetails?.symbol === symbol && extendedDetails.open;
  useDismissOutside(active && extendedOpen, () => [...document.querySelectorAll('#extended-quote-details,[aria-controls="extended-quote-details"]')],
    () => setExtendedDetails(undefined), true);
  useEffect(() => {
    if (!symbolReady || fund || (market.market === 'TW' && !catalogSettled) || providerId === 'demo') return;
    let live = true;
    void getStockPeFigures(symbol, headerPrice, priceDay)
      .then((figures) => {
        if (live) setPe({ symbol, price: headerPrice, day: priceDay, figures });
      });
    return () => {
      live = false;
    };
  }, [symbolReady, fund, market.market, catalogSettled, symbol, headerPrice, priceDay, providerId]);
  // A market valuation snapshot can contain an exchange P/E even without a price. Wait for the header's own dated
  // price, not for this timeframe's candles: a visitor has none on 5m/1H while the price above stays the same.
  const stockTtmReady = headerPrice !== null && priceDay !== null && !pendingStockClose;
  const peFigures = providerId !== 'demo' && pe?.symbol === symbol && pe.price === headerPrice && pe.day === priceDay ? pe.figures : null;
  useEffect(() => {
    engine.current?.sync(
      s.drawings,
      chartEngineIndicators(s, tf),
      s.preferences.magnet,
      tool,
      legacyVolumeFor(symbol, s.preferences, tf),
    );
  }, [s.drawings, s.indicators, s.preferences.maEmpty, s.preferences.magnet, s.preferences.legacyVolume, s.preferences.volumeOverrides, tf, tool]);
  useEffect(() => { engine.current?.setMaReturnMin(maReturnMin); }, [maReturnMin, maReturnKey, state.ready]);
  useEffect(() => {
    const chart = engine.current;
    if (!chart) return;
    chart.setMaReturnOverlay(showMaReturns ? maReturnReadoutRef.current : null, excursionEnabled, wickEnabled);
    if (!showMaReturns) return;
    let live = true;
    void marketCalendar.ensure(Date.now()).then(() => {
      if (live && engine.current === chart) chart.refreshMaReturnCoverage();
    });
    return () => { live = false; };
  }, [state.ready, showMaReturns, maReturnKey, excursionEnabled, wickEnabled]);
  useEffect(() => {
    if (!active) return;
    const keyboard = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        const target = e.target as HTMLElement | null;
        if (drawingPickerOpen) {
          e.preventDefault();
          engine.current?.controller?.cancel();
          closeDrawingPicker();
          return;
        }
        const hadGesture = !!engine.current?.controller?.machine.gesture;
        if (sheet || help || hadGesture || chartFocus.isFocused) {
          e.preventDefault();
          engine.current?.controller?.cancel();
          if (tool !== 'select') setTool('select');
          if (sheet) setSheet(null);
          if (help) setHelp(false);
          if (!sheet && !help && !hadGesture && tool === 'select' && chartFocus.isFocused) void chartFocus.exit();
          return;
        }
        if (target?.closest('input,select,textarea,[contenteditable]')) return;
        if (tool !== 'select') {
          e.preventDefault();
          engine.current?.controller?.cancel();
          setTool('select');
        }
        return;
      }
      const target = e.target as HTMLElement | null;
      if (target?.closest('input,select,textarea,[contenteditable]')) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        engine.current?.controller?.cancel();
        if (e.shiftKey) store.redo();
        else store.undo();
      }
      if ((e.key === 'Delete' || e.key === 'Backspace') && selected) {
        e.preventDefault();
        engine.current?.controller?.cancel();
        store.mutateDrawing(selected, 'delete');
      }
    };
    window.addEventListener('keydown', keyboard);
    return () => window.removeEventListener('keydown', keyboard);
  }, [active, selected, sheet, help, drawingPickerOpen, closeDrawingPicker, tool, chartFocus.isFocused, chartFocus.exit]);
  useEffect(() => {
    const save = () => engine.current?.flushView();
    window.addEventListener('pagehide', save);
    return () => window.removeEventListener('pagehide', save);
  }, []);
  useEffect(() => {
    // Leaving the chart page: persist the view and drop any half-finished gesture.
    if (active) return;
    engine.current?.controller?.cancel();
    engine.current?.flushView();
    setSheet(null);
    setHelp(false);
    setDrawingPickerOpen(false);
  }, [active]);
  /** Shared by the watchlist, site search and deep links. `provider` forces a data source. */
  const switchSymbol = (symbol: string, provider?: ProviderId) => {
    engine.current?.controller?.cancel();
    const current = store.getSnapshot().app.provider as ProviderId;
    store.updateApp({
      activeSymbol: symbol,
      ...(provider
        ? { provider }
        : getMarketProfile(symbol).market === 'TW' && current === 'demo' ? { provider: taiwanProvider } : {}),
      recentSymbols: [
        symbol,
        ...store.getSnapshot().app.recentSymbols.filter((x) => x !== symbol),
      ].slice(0, 20),
    });
    setSheet(null);
    setNotice('');
  };
  const selectSymbol = (value: string) => {
    try {
      switchSymbol(resolveSymbolInput(value, catalogEntries));
    } catch (e) {
      setNotice(String(e));
    }
  };
  const selectTimeframe = (timeframe: Timeframe) => {
    engine.current?.controller?.cancel();
    store.updateSymbol(symbol, current => ({ ...current, preferences: { ...current.preferences, timeframe } }));
  };
  // Apply each site navigation (search, report lists, deep links) once, after the store is ready.
  useEffect(() => {
    if (!state.ready || !request || appliedRequest.current === request.id) return;
    appliedRequest.current = request.id;
    // The symbol catalog or timeframe check can finish after the user opens another stock.
    const stillPending = () => pendingRequest.current === request.id;
    const parse = (requested: string) => parseLaunchParams(
      `?symbol=${encodeURIComponent(requested)}${request.timeframe ? `&tf=${request.timeframe}` : ''}`,
    );
    void (async () => {
      try {
        let launch = parse(request.symbol);
        if (launch?.error) {
          // A link may carry the stock's Chinese name (?symbol=台積電).
          const named = await symbolForName(request.symbol).catch(() => null);
          if (!stillPending()) return;
          if (named) launch = parse(named);
        }
        if (!launch || launch.error || !launch.symbol) {
          setNotice(launch?.error ?? '網址中的股票代號無效。');
          return;
        }
        let target: string;
        try {
          const entries = launch.needsCatalog
            ? await loadSymbolCatalog().catch(() => [] as SymbolCatalogEntry[])
            : [];
          if (!stillPending()) return;
          target = resolveSymbolInput(launch.symbol, entries);
        } catch (e) {
          setNotice(String(e));
          return;
        }
        // A reload of the synced URL (same symbol) keeps the user's data source.
        const currentApp = store.getSnapshot().app;
        const currentProvider = currentApp.provider as ProviderId;
        const nextProvider =
          request.source === 'app' || target === currentApp.activeSymbol
            ? currentProvider === 'demo' && getMarketProfile(target).market === 'TW'
              ? taiwanProvider
              : currentProvider
            : linkProvider(currentProvider);
        let message = '';
        if (launch.timeframe) {
          const provider: MarketDataProvider = providers[nextProvider];
          if (!supportsTimeframe(provider, launch.timeframe)) {
            message = `${launch.timeframe} 不適用於目前的資料來源，維持原週期。`;
          } else {
            const available = provider.getSymbolTimeframes
              ? await provider.getSymbolTimeframes(target).catch(() => undefined)
              : undefined;
            if (!stillPending()) return;
            const current = store.symbol(target).preferences.timeframe;
            const timeframe: Timeframe | undefined =
              !available || available.includes(launch.timeframe)
                ? launch.timeframe
                : available.includes(current) ? undefined : available.includes('1D') ? '1D' : undefined;
            if (available && !available.includes(launch.timeframe))
              message = `${target} 沒有 ${launch.timeframe} 資料，${timeframe ? `改用 ${timeframe}` : '維持原週期'}。`;
            if (timeframe && timeframe !== current)
              store.updateSymbol(target, (s) => ({ ...s, preferences: { ...s.preferences, timeframe } }));
          }
        }
        switchSymbol(target, nextProvider !== store.getSnapshot().app.provider ? nextProvider : undefined);
        if (launch.ignoredTimeframe) message = `網址週期 ${launch.ignoredTimeframe} 無效，已忽略。`;
        if (message) setNotice(message);
      } finally {
        if (stillPending()) {
          pendingRequest.current = null;
          setResolvedRequest(request.id);
        }
      }
    })();
    // switchSymbol is recreated each render; each request id is applied once.
  }, [state.ready, request]);
  // Keep the page URL in step with the workspace (no new history entry).
  useEffect(() => {
    if (!symbolReady || !active || pendingRequest.current) return;
    // Applying a chart request in the preceding effect can change the store
    // before this render's symbol/timeframe have caught up.
    if (store.getSnapshot().app.activeSymbol !== symbol || store.symbol(symbol).preferences.timeframe !== tf) return;
    onStateChange?.(symbol, tf);
  }, [symbolReady, active, symbol, tf, onStateChange, store]);
  const chooseTool = (next: ActiveTool) => {
    engine.current?.controller?.setTool(next);
    setTool(next);
    setSheet(null);
  };
  const toggleMagnet = () =>
    store.updateSymbol(symbol, (current) => ({
      ...current,
      preferences: { ...current.preferences, magnet: !current.preferences.magnet },
    }));
  const undoDrawing = () => {
    engine.current?.controller?.cancel();
    store.undo();
  };
  const redoDrawing = () => {
    engine.current?.controller?.cancel();
    store.redo();
  };
  const openPanel = (panel: DockTab) => {
    setRightTab(panel);
    if (mobile || chartFocus.isFocused) setSheet(panel);
    else setRight(true);
  };
  const toggleDock = (panel: DockTab) => {
    if (right && rightTab === panel) setRight(false);
    else {
      setRightTab(panel);
      setRight(true);
    }
  };
  const pickDrawing = (id: string) => {
    engine.current?.setSelection(id);
    setSelected(id);
  };
  const drawingAction = (id: string, action: 'lock' | 'delete') => {
    engine.current?.controller?.cancel();
    store.mutateDrawing(id, action);
  };
  const selectedDrawing = activeDrawings.find((d) => d.id === selected);
  const measurement =
    selectedDrawing && engine.current?.controller && selectedDrawing.type.includes('range')
      ? measurementValues(engine.current.shownDrawing(selectedDrawing), engine.current.controller.machine.projection)
      : null;
  const history = store.history(symbol);
  const exportAll = async () => {
    try {
      if (!canPersist()) throw new Error('此帳號目前僅可暫存，未獲准匯出個人設定。');
      engine.current?.flushView();
      const data = await store.export(),
        blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }),
        url = URL.createObjectURL(blob),
        a = document.createElement('a');
      a.href = url;
      a.download = `atlas-settings-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice('所有股票設定已匯出');
    } catch (e) {
      setNotice(String(e));
    }
  };
  const importAll = async (file: File) => {
    try {
      const contents = await file.text();
      engine.current?.controller?.cancel();
      engine.current?.flushView();
      await store.import(contents);
      setSelected(null);
      setTool('select');
      setNotice('設定已還原');
      setReloadToken((n) => n + 1);
    } catch (e) {
      setNotice(reportError('import', e));
    }
  };
  const pePaneSupported = symbolReady && !fund && !waitingForValuationCatalog && !symbolNotFound && !isIndex && !asset && providerId !== 'demo';
  const pePaneEnabled = s.preferences.pePane === true;
  const togglePePane = () => store.updateSymbol(symbol, current => ({
    ...current, preferences: { ...current.preferences, pePane: current.preferences.pePane !== true },
  }));
  const foreignFlowSupported = providerId !== 'demo' && /^[1-9]\d{3}\.TWO?$/.test(symbol);
  const foreignFlowEnabled = s.preferences.dailyForeignFlow !== false;
  // Keep the flow panel (and its single private request) while another timeframe of the same stock loads.
  const [flowSymbol, setFlowSymbol] = useState<string>();
  if (currentSeries && flowSymbol !== symbol) setFlowSymbol(symbol);
  const flowBars = currentSeries?.bars ?? (flowSymbol === symbol ? NO_BARS : null);
  const narrowFlow = useNarrowForeignFlow();
  const compactFlow = useCompactForeignFlow() && (isIndex || /\.TWO?$/.test(symbol));
  // The native axes align across all panes. Use stable plot columns on
  // narrow OTC charts so showing or hiding foreign flow does not zoom candles.
  const [listedPane, setListedPane] = useState<string>();
  const listedLayout = listedPane === symbol && flowPaneTimeframe(tf) && foreignFlowEnabled && stockView === 'chart';
  const reserveOtcFlowAxes = narrowFlow && symbol.endsWith('.TWO');
  const flowAxes = !compactFlow && flowPaneTimeframe(tf) && foreignFlowSupported && (reserveOtcFlowAxes
    || (stockView === 'chart' && foreignFlowEnabled && symbol.endsWith('.TWO'))
    || (listedLayout && !narrowFlow));
  useLayoutEffect(() => {
    if (!state.ready) return;
    engine.current?.setListedFlowLayout(listedLayout);
    engine.current?.chart.applyOptions({
      leftPriceScale: { visible: flowAxes, minimumWidth: flowAxes && reserveOtcFlowAxes ? 68 : 0, borderVisible: false },
      // Phones use as much axis as the price needs, never less than TradingView's corner mark.
      rightPriceScale: { minimumWidth: compactFlow ? 44 : flowAxes ? 82 : 0 },
    });
  }, [state.ready, sourceLabel, flowAxes, reserveOtcFlowAxes, listedLayout, compactFlow]);

  const indicatorPanel = (
    <IndicatorPanel
      key={`${symbol}:${tf}`}
      store={store}
      symbol={symbol}
      timeframe={tf}
      indicators={activeIndicators}
      dividends={canRestoreDividends ? {
        enabled: dividendView, onToggle: () => sitePreferences.setDividends(market.market, !dividendView),
        ...(dividends?.symbol === symbol ? { count: dividends.count, login: dividends.login } : {}),
      } : undefined}
      peHistory={pePaneSupported ? { enabled: pePaneEnabled && pePaneTimeframe(tf), supportedTimeframe: pePaneTimeframe(tf), onToggle: togglePePane } : undefined}
      foreignFlow={foreignFlowSupported ? {
        enabled: foreignFlowEnabled,
        onToggle: () => store.updateSymbol(symbol, current => ({
          ...current, preferences: { ...current.preferences, dailyForeignFlow: current.preferences.dailyForeignFlow === false },
        })),
      } : undefined}
      maReturnOverlay={showMaReturnControl ? {
        excursionEnabled, wickEnabled, min: maReturnMin,
        onMin: value => setMaReturnLimits(prev => ({ ...prev, [maReturnKey]: value })),
        onToggle: kind => setMaReturnContexts(current => {
          const key = maReturnKey + ':' + kind;
          const next = new Set(current);
          if (next.has(key)) next.delete(key);
          else next.add(key);
          return next;
        }),
      } : undefined}
    />
  );
  const drawingPanel = (
    <DrawingPanel
      drawings={activeDrawings.map(d => engine.current?.shownDrawing(d) ?? d)}
      selected={selected}
      onSelect={pickDrawing}
      onAction={drawingAction}
      onVisibility={(id, visible) => {
        engine.current?.controller?.cancel();
        store.updateDrawing(id, { visible });
      }}
    />
  );
  const onStrategy = useCallback(
    (research: StrategyResult | null) => engine.current?.setStrategy(research),
    [],
  );
  const watchlistKey = state.app.watchlist.join(',');
  const visibleWatchlistKey = visibleWatchSymbols.filter(ticker => state.app.watchlist.includes(ticker)).join(',');
  const watchSubscriptions = useRef(new Map<string, () => void>());
  useEffect(() => {
    const subscriptions = watchSubscriptions.current;
    setQuotes({});
    return () => {
      for (const stop of subscriptions.values()) stop();
      subscriptions.clear();
    };
  }, [state.ready, watchlistKey, providerId]);
  useEffect(() => {
    if (!state.ready) return;
    const visible = visibleWatchlistKey.split(',').filter(Boolean);
    syncVisibleQuotes(watchSubscriptions.current, visible, ticker => {
      const receive = (symbol: string, quote: Quote) => setQuotes(previous =>
        previous[symbol]?.asOf > quote.asOf ? previous : { ...previous, [symbol]: quote });
      if (providerId === 'market') return subscribeWatchlistQuotes([ticker], liveQuotes(), getWatchlistDailyResult, receive);
      const abort = new AbortController();
      void providers[providerId].getQuote(ticker, abort.signal).then(quote => {
        if (!abort.signal.aborted) receive(ticker, quote);
      }).catch(() => undefined);
      return () => abort.abort();
    });
  }, [state.ready, watchlistKey, visibleWatchlistKey, providerId]);
  useEffect(() => {
    if (!usMa) return;
    const abort = new AbortController();
    const id = window.setInterval(async () => {
      if (document.hidden) return;
      const receipt = await readDecisionDividends(providers[providerId], symbol, abort.signal);
      if (abort.signal.aborted) return;
      if (receipt?.result.status === 'available') {
        engine.current?.setCorporateEvents(receipt.result.events);
        setDividends({ symbol, context: chartContext, count: dividendCount(receipt.result.events), receipt });
      } else setDividends({ symbol, count: null });
    }, 300_000);
    return () => { abort.abort(); window.clearInterval(id); };
  }, [usMa, symbol, providerId, chartContext]);
  const evaluateCurrentAlerts = useCallback(
    (data: BarResult, initialize = false) => {
      const app = store.getSnapshot().app;
      const current = store.symbol(symbol);
      if (app.activeSymbol !== symbol || app.provider !== providerId || current.preferences.timeframe !== tf || document.hidden)
        return;
      const definitions = app.alerts.filter((a) => a.symbol === symbol && (a.kind === 'level' || a.timeframe === tf));
      if (!definitions.length) return;
      try {
        const evaluated = evaluateAlerts(
          definitions,
          closedBars(data, tf, data.asOf ?? Date.now() / 1000),
          current.drawings,
          initialize,
          usMa ? usAlertDecisionBars(symbol, data, tf, dividends?.context === chartContext ? dividends.receipt : null,
            Date.now(), alertDaily?.context === chartContext ? alertDaily.bars : null) : undefined,
        );
        const updates = new Map(evaluated.definitions.map((a) => [a.id, a]));
        const alerts = store.getSnapshot().app.alerts.map((a) => updates.get(a.id) ?? a);
        if (JSON.stringify(alerts) !== JSON.stringify(store.getSnapshot().app.alerts))
          store.updateAlerts(alerts);
        if (evaluated.events.length) setNotice(evaluated.events.at(-1)!.message);
      } catch (e) {
        setNotice(reportError('strategy', e));
      }
    },
    [activeDrawings, symbol, tf, providerId, usMa, dividends, chartContext, alertDaily],
  );
  useEffect(() => {
    if (!result || !currentSeries) return;
    const key = chartContext;
    evaluateCurrentAlerts(result, alertSession.current !== key);
    alertSession.current = key;
  }, [result, currentSeries, chartContext, state.app.alerts, s.drawings, evaluateCurrentAlerts]);
  useEffect(() => {
    let live = true,
      pending = false;
    const abort = new AbortController();
    const timer = setInterval(() => {
      if (
        pending ||
        document.hidden ||
        !store
          .getSnapshot()
          .app.alerts.some((a) => a.enabled && a.symbol === symbol && (a.kind === 'level' || a.timeframe === tf))
      )
        return;
      pending = true;
      // Alert refresh is independent of chart/backtest state and never cancels a drawing gesture.
      void providers[providerId]
        .getBars(symbol, tf, undefined, abort.signal)
        .then((data) => {
          if (!live) return;
          // Match the chart's extended weekly/monthly history, including its EMA seed.
          const chart = liveState.current.result;
          if (usMa && chart?.archive && data.archive && chart.priceBasis === data.priceBasis &&
            (chart.archive.status === 'split') === (data.archive.status === 'split') && data.bars.length)
            evaluateCurrentAlerts({ ...data, bars: [...chart.bars.filter(b => b.time < data.bars[0]!.time), ...data.bars] });
          else evaluateCurrentAlerts(data);
        })
        .catch((error) => {
          if (live && !abort.signal.aborted && !isMarketLoginRequired(error)) reportError('market', error);
        })
        .finally(() => {
          pending = false;
        });
    }, 60000);
    return () => {
      live = false;
      abort.abort();
      clearInterval(timer);
    };
  }, [symbol, tf, providerId, evaluateCurrentAlerts, usMa]);
  const drawingControls =
    selectedDrawing && tool === 'select' ? (
      <>
        <IconButton
          label="鎖定所選畫線"
          active={selectedDrawing.locked}
          onClick={() => drawingAction(selectedDrawing.id, 'lock')}
        >
          {selectedDrawing.locked ? <LockKeyhole size={16} /> : <UnlockKeyhole size={16} />}
        </IconButton>
        <IconButton
          label="刪除所選畫線"
          disabled={selectedDrawing.locked}
          onClick={() => drawingAction(selectedDrawing.id, 'delete')}
        >
          <Trash2 size={16} />
        </IconButton>
        <IconButton label="畫線設定" onClick={() => setQuickEditing(true)}>
          <Settings2 size={16} />
        </IconButton>
        <IconButton
          label="取消選取"
          onClick={() => {
            engine.current?.setSelection(null);
            setSelected(null);
          }}
        >
          <X size={16} />
        </IconButton>
      </>
    ) : null;
  const backupActions = (
    <div className="backup-actions">
      <button type="button" className="ghost-button" title="下載備份：圖表畫線、指標與偏好設定" onClick={() => void exportAll()}>
        <Download size={16} />
        匯出圖表設定檔
      </button>
      <button type="button" className="ghost-button" title="從 JSON 檔案匯入圖表設定，確認後取代本機設定" onClick={() => importRef.current?.click()}>
        <Upload size={16} />
        匯入圖表設定檔
      </button>
      <button type="button" className="ghost-button" onClick={() => setHelp(true)}>
        <HelpCircle size={16} />
        操作說明
      </button>
    </div>
  );
  const renderPanel = (panel: DockTab) => (
    <PanelBoundary key={`${symbol}:${panel}`}>
      {panel === 'watchlist' ? (
        watchPanel
      ) : panel === 'indicators' ? (
        <>
          {active && currentSeries && result && !chartError && !showMarketLogin && (
            <CandleReader key={chartContext} symbol={symbol} timeframe={tf} bars={turnoverView ? withIndexTurnover(result, turnoverView, tf).bars : engine.current?.shownBars(result) ?? result.bars}
              money={!!turnoverView} market={result.market ?? market} precision={asset?.precision} />
          )}
          {indicatorPanel}
        </>
      ) : panel === 'drawings' ? (
        <>
          {drawingPanel}
          {measurement && (
            <p className="small" aria-label="測量資訊">
              價差 {unit} {measurement.priceDelta.toFixed(asset?.precision ?? 2)} ·{' '}
              {measurement.pricePercent === null
                ? '不適用'
                : measurement.pricePercent.toFixed(2) + '%'}
              <br />
              {measurement.barDelta.toFixed(Number.isInteger(measurement.barDelta) ? 0 : 1)} 根 K 棒 · 經過時間 {measurement.humanDuration}
            </p>
          )}
          {selectedDrawing && (
            <DrawingSettings
              store={store}
              drawing={selectedDrawing}
              onCancelGesture={() => engine.current?.controller?.cancel()}
            />
          )}
        </>
      ) : panel === 'backtest' ? (
        <BacktestPanel symbol={symbol} timeframe={tf} market={market} result={currentSeries} onResult={onStrategy}
          refreshDaily={market.market === 'TW' && tf === '1D' && providerId !== 'demo' && 'refreshBars' in providers[providerId]
            ? (signal) => readWorkspaceBars(providers[providerId], symbol, '1D', signal, false, true) : undefined} />
      ) : panel === 'alerts' ? (
        symbolNotFound ? <p role="status">查無此代號，無法建立價格提醒。</p> : <AlertPanel store={store} symbol={symbol} timeframe={tf} drawings={activeDrawings} currentPrice={headerPrice} precision={asset?.precision} anchor={!loading && currentSeries && result?.bars.length ? { time: result.bars.at(-1)!.time, logical: result.bars.length - 1, timeframe: tf } : undefined} />
      ) : (
        <>
          <label className="provider-field">
            <span>資料來源</span>
            <select
              aria-label="資料來源"
              value={providerId}
              onChange={(e) => store.updateApp({ provider: e.target.value as ProviderId })}
            >
              {(Object.keys(providers) as ProviderId[]).map((id) => (
                <option key={id} value={id} disabled={id === 'yahoo' && STATIC_HOSTING}>
                  {providerLabels[id]}
                </option>
              ))}
            </select>
          </label>
          <button className="primary-button" type="button" onClick={() => setReloadToken((n) => n + 1)}>
            <RefreshCw size={15} />
            重新整理行情
          </button>
          {backupActions}
          <WorkspaceSettings store={store} />
        </>
      )}
    </PanelBoundary>
  );
  const watchPanel = (
    <Watchlist
      symbols={state.app.watchlist}
      active={symbol}
      quotes={quotes}
      onVisibleSymbolsChange={setVisibleWatchSymbols}
      catalogEntries={catalogEntries}
      onSelect={selectSymbol}
      onChange={(watchlist) => store.updateApp({ watchlist })}
    />
  );
  const chartIndicators = activeIndicators.filter((i) => !unverifiedChartVolume || i.type !== 'Volume').sort(
    (a, b) => Number(a.type === 'Volume') - Number(b.type === 'Volume'),
  );
  const changeTone = toneClass(headerChange);
  // Cloud MA groups are still editable in 加入清單, but only favorites and saved watchlists fill the star.
  const inAnyList = symbolInAnyList(symbol, { favorites: state.app.watchlist, watchlists: savedLists.lists });
  const headerStar = <StockHeaderStar symbol={symbol} inList={inAnyList} open={listPickerOpen}
    ready={state.ready && !symbolNotFound} onOpen={() => setListPickerOpen(true)} />;
  const fiscalYear = peFigures?.fiscalYear;
  // This denominator is the last completed year, not a forecast or an annualized partial year.
  const annualPeLabel = fiscalYear == null ? '年度本益比'
    : <span title={`上個完整年度（FY${fiscalYear}）本益比`}><span className="ws-pe-basis-full">上個完整年度（FY{fiscalYear}）</span><span className="ws-pe-basis-short">FY{fiscalYear}</span></span>;
  const annualPeHelp = fiscalYear == null ? '本益比（年度 EPS）' : `本益比（上個完整年度 FY${fiscalYear}${peFigures?.annualEpsUsed == null ? '' : `，EPS ${peFigures.annualEpsUsed.toLocaleString('zh-TW', { maximumFractionDigits: 6 })} ${market.currency}`}）`;
  const profitHint = stockTtmReady && peFigures?.profitQuality ? profitQualityText(peFigures.profitQuality) : null;
  const peTitle = (label: string, value: number | null, ttm = false) => {
    const explanation = ttm ? peFigures?.ttmExplanation : peFigures?.annualExplanation;
    if (explanation && (ttm ? peFigures?.ttmShareReview : peFigures?.annualShareReview || peFigures?.annualFiledStatus))
      return formatCalendarDates(`${label} · ${explanation}`);
    return value !== null
      ? `${label} · ${(ttm ? peFigures?.ttmExplanation : peFigures?.annualExplanation) ?? [peFigures?.source, peFigures?.asOf].filter(Boolean).join(' · ')}`
      : `${label}：${(ttm ? peFigures?.peTtmLoss : peFigures?.peLoss) ? '虧損，本益比不適用'
        : peFigures?.peTtmMissing && !ttm ? '暫無 EPS 資料' : peFigures?.reason ?? '暫無資料'}`;
  };
  const ticker = asset?.ticker ?? symbol;
  const compactTicker = ticker.startsWith(displayTicker(symbol)) ? displayTicker(symbol) : ticker;
  const clockNow = Date.now();
  const intradayCoverage = currentSeries && result && !asset && providerId !== 'demo'
    ? taiwanCandleCoverage(result, tf, market, clockNow / 1000, marketCalendar.session(market, clockNow)) : null;
  const showMarketLogin = loginRequired && !chartError;
  const displayedTaiwanQuote = !asset && !taiwanHeadline && headerQuote
    ? taiwanSessionQuoteLabel(symbol, headerQuote, clockNow) : null;
  const referenceBadge = displayedTaiwanQuote?.badge === '收盤價' || displayedTaiwanQuote?.badge === '參考價'
    ? displayedTaiwanQuote.badge : null;
  const closedQuoteLabel = !asset && !regularOpen && providerId !== 'demo'
    ? (staleStockClose || !archivedStockClose && quoteStatus(symbol, taiwanHeadline?.tradeQuote ?? headerQuote, undefined, clockNow).includes('尚待收盤價') ? '最近報價' : '收盤價') : null;
  const historyLabel = historyOnly && !(headerQuote && closedQuoteLabel);
  const dataStateLabel = historyLabel ? '歷史' : closedQuoteLabel ?? referenceBadge ?? (providerId === 'demo' ? '模擬'
    : result?.dataState === 'live' ? '即時' : providerId === 'yahoo' ? '後端' : '延遲');
  const compactQuoteState = historyLabel ? '歷史' : closedQuoteLabel ?? referenceBadge ?? (taiwanHeadline ? (taiwanHeadline.live ? '即時' : '延遲')
    : headerQuote?.dataState === 'live' ? '即時' : entryQuote?.quote ? '延遲' : dataStateLabel);
  const compactQuoteBadge = pendingStockClose ? <span role="status" data-testid="stock-close-pending">收盤資料更新中…</span>
    : showTaiwanQuoteLoading ? '報價載入中…'
    : <><span className={`demo-badge ${providerId}`} data-testid="chart-data-state">{compactQuoteState}</span>{compactQuoteState.endsWith('價') ? '' : '報價'}</>;
  const chartSourceNote = historyOnly ? result.source
    : currentSeries && result?.realtime?.kind === 'fugle'
      ? privateTpex ? '今日 K 棒使用富果即時行情，先前交易日使用富果歷史行情。' : '今日 K 棒使用富果即時行情，先前交易日使用 Yahoo。'
      : regularOpen ? staticHostingText : staticHostingText.replaceAll('延遲行情', '行情').replaceAll('延遲報價', '報價');
  const chartStatus = (idle: boolean) => (
    <div className={`chart-status ${idle ? 'chart-status-idle' : 'ws-more-status'}`}>
      <span aria-hidden="true" />
      <span className="status-counts">
        畫線 {activeDrawings.length} 條 · 指標 {activeIndicators.length} 個
        <span className="status-divider">{' · '}</span>
        <span
          className={`save-state ${state.storageError || cloud === 'error' ? 'danger-text' : ''}`}
          data-testid="save-state"
          title={cloudTitles[cloud]}
        >
          {!canPersist() ? '僅本次瀏覽暫存' : state.storageError ? '儲存失敗' : state.saving ? '儲存中…' : cloudLabels[cloud]}
        </span>
      </span>
    </div>
  );
  const shareStock = async () => {
    // Only the canonical stock route: no list context, account or session identifiers.
    const url = `${window.location.origin}${PUBLIC_BASE}${serializeRoute({
      page: 'chart', symbol, tf, ...(stockView !== 'chart' ? { view: stockView } : {}),
      ...(stockView === 'research' ? { benchmark: comparison?.benchmark, sessions: comparison?.sessions } : {}),
    })}`;
    const title = `${ticker}${companyName ? ` ${companyName}` : ''} · Atlas`;
    await shareStockLink(title, url, setNotice);
  };
  // Phone and tablet (≤1099px): one title row, the price row and the K線｜財務｜價量｜研究 tabs; everything the
  // desktop header shows beside them opens from the 更多 (⋯) menu.
  const publishedQuote = taiwanHeadline?.tradeQuote ?? headerQuote;
  const dailyTime = tf === '1D' && currentSeries ? result?.bars.at(-1)?.time : undefined;
  const dailyDate = dailyTime === undefined ? undefined : calendarDate(dailyTime, market);
  const today = calendarDate(clockNow / 1000, market);
  const dailyRange = fullDaily?.symbol === symbol ? fullDaily.taiwanRange : undefined;
  const drawnDay = tf === '1D' && currentSeries ? result?.bars.at(-1) : undefined;
  const provisionalTwDay = closeDue !== null && dailyDate === today && !inactiveTaiwan && drawnDay
    && !(result?.archive && result.archive.status !== 'split' && result.archive.lastDate >= today)
    && (dailyRange?.asOf !== closeDue ||
        (['open','high','low','close'] as const).some(key => dailyRange.bar[key] !== drawnDay[key]));
  const dailyClosingVolume = showStockForecast && tf === '1D' && marketClosed
    ? chartClosingVolume(symbol, currentSeries ? result : null, clockNow / 1000, !!provisionalTwDay) : undefined;
  const staleDaily = !inactiveTaiwan?.notice && !asset && providerId !== 'demo' && !isIndex
    ? staleDailyBarStatus(symbol, dailyDate, clockNow, currentSeries?.closedSessions) : null;
  const compactLiveStatus = staleDaily ?? (inactiveTaiwan
    ? [inactiveTaiwan.notice ? '曾公告停止買賣' : '近期無成交', inactiveTaiwan.lastTradedDay
      ? '最後成交 ' + formatDateTime(inactiveTaiwan.lastTradedDay, false) : '歷史參考價'].join(' · ')
    : pendingStockClose ? null : staleStockClose && headerQuote
    ? headerQuote.dailyBucketTime ? `收盤價尚未取得 · ${formatDateTime(headerQuote.asOf, false).slice(5)} 日線，成交時間未確認`
    : `收盤價尚未取得 · ${formatDateTime(headerQuote.asOf).slice(calendarDate(headerQuote.asOf, market) === today ? 11 : 5)} 報價` : (regularOpen ? taiwanHeadline?.status : null) ?? (!asset && publishedQuote
    ? usIndexHeadline ? usIndexHeadlineStatus(publishedQuote) : displayedTaiwanQuote?.text ?? quoteStatus(symbol, archivedStockClose ? { ...publishedQuote, closeSettled: true } : publishedQuote, undefined, clockNow)
    : !asset && !regularOpen && taiwanHeadline ? '已收盤' : null));
  // Keep the date-only label where no US extended session is shown, so the
  // valuation stays on the same row. When New York quotes can sit beside it,
  // make the Taipei timestamp explicit. Assistive tech gets the full status.
  const showExtendedQuote = !pendingUsDaily && market.market === 'US' && !isIndex && !asset && providerId !== 'demo';
  const compactIsClosed = compactLiveStatus?.startsWith('已收盤');
  const twPendingStamp = compactLiveStatus?.startsWith('收盤價尚未取得 · ');
  // A pending stamp already names its basis. On phones avoid repeating 最近報價 and
  // keep both the date and actual trade time when the most recent print is older.
  const compactTwStamp = !twPendingStamp || !headerQuote ? compactLiveStatus : headerQuote.dailyBucketTime
    ? `待收盤價 · ${formatDateTime(headerQuote.asOf, false).slice(5)} 時間未明`
    : calendarDate(headerQuote.asOf, market) !== today
      ? `待收盤價 · ${formatDateTime(headerQuote.asOf).slice(5)} 報價` : compactLiveStatus;
  const compactLiveShort = compactTwStamp
    ?.replace(/^已收盤 · 尚待收盤價（最近報價 (\d{2}\/\d{2}) (\d{2}:\d{2}) 台北）$/, '$1 $2 台北')
    .replace(/^(即時|延遲|模擬)報價 · /, '')
    .replace(/\s+·\s*$/, '')
    // Give the zone the space of 更新於 in the compact row. The full status remains accessible.
    .replace(/^更新於 (\d{2}:\d{2}:\d{2} 台北)$/, '$1')
    .replace(/^已收盤 · 最後成交 (\d{2}\/\d{2}) (\d{2}:\d{2}) 台北$/, (_, date, time) =>
      showExtendedQuote ? `收盤 ${date} ${time} 台北` : `${date} 收盤`);
  const stampLabelsClosingPrice = compactQuoteState === '收盤價' && !pendingStockClose && !showTaiwanQuoteLoading
    && compactIsClosed && compactLiveShort?.includes('收盤');
  const stampIncludesQuoteState = stampLabelsClosingPrice || twPendingStamp;
  const referenceSource = currentSeries && result ? referenceQuoteSource(symbol, tf, result, clockNow) : null;
  const sourceInfo = !currentSeries ? <p className="data-source" role="status">{loading ? '載入此圖表的行情資料…' : '此圖表尚無行情資料'}</p>
    : referenceSource ? <div key="reference" className="data-source-slot"><div className="data-source" data-testid="source-label" title={referenceSource}>{referenceSource}</div></div>
    : <div key="chart" ref={mountSourceLabel} className="data-source-slot" />;
  const compactHeader = (
    <header className="ws-header ws-header-compact" inert={inertBackground} aria-hidden={inertBackground}>
      <div className="ws-title-row">
        {onBack && (
          <button type="button" className="icon-button ws-back" aria-label="返回" title="返回" onClick={onBack}>
            <ChevronLeft size={22} aria-hidden="true" />
          </button>
        )}
        <StockHeaderSymbol chart compact ticker={compactTicker} suffix={ticker.slice(compactTicker.length)}
          name={companyName} market={marketLabel} onSearch={onOpenSearch} />
        <div className="ws-header-actions">
          {headerStar}
          <StockHeaderShare onShare={() => void shareStock()} />
          <StockStatsMenu label="更多" triggerLabel="更多操作" testId="stock-more-toggle" className="ws-more-menu" trigger={<MoreHorizontal size={22} aria-hidden="true" />}>
            {(open, close) => (
              <div className="ws-more-list">
                {providerId === 'demo' && (
                  <button
                    className="demo-switch ws-more-item"
                    type="button"
                    title="改用真實的延遲行情；你的設定仍保留在這台裝置。"
                    onClick={() => { close(); store.updateApp({ provider: SCREENER_HOSTING ? 'market' : 'snapshot' }); }}
                  >
                    模擬資料 · 改用真實行情
                  </button>
                )}
                {SCREENER_HOSTING ? (
                  <button className="ws-more-item" type="button" aria-label={`更新 ${symbol} K 線`}
                    title="只重新抓取目前股票的最新可用 K 線；不會重新載入其他股票。"
                    disabled={loading || refreshing || !state.ready}
                    onClick={() => { close(); void refreshCurrentStock(); }}>
                    <RefreshCw size={18} aria-hidden="true" />{refreshing ? '更新中…' : '更新 K 線'}
                  </button>
                ) : (
                  <button className="ws-more-item" type="button" onClick={() => setReloadToken((n) => n + 1)}>
                    <RefreshCw size={18} aria-hidden="true" />重新整理行情
                  </button>
                )}
                {symbolReady && !symbolNotFound && !isIndex && providerId !== 'demo' && (
                  <>
                    {!stockViews && (
                      <StockStatsMenu inline label="價量" parentVisible={open} onOpenChange={setVolumeMenuOpen} testId="volume-analysis-toggle">
                        <Suspense fallback={<p>載入價量分析…</p>}><StockResearch key={`volume-${symbol}`} symbol={symbol} provider={providers[providerId]} mode="volume" {...volumeResearch} /></Suspense>
                      </StockStatsMenu>
                    )}
                    <StockStatsMenu inline label="建議均線" testId="ma-recommendation-toggle">
                      {(maOpen) => <><MaRecommendation active={symbolReady && open && maOpen} store={store} symbol={symbol} timeframe={tf} indicators={s.indicators} savedStock={parameter} parameterError={parameters.error} onNotice={setNotice} />
                        <p className="stock-view-hint">套用後關閉選單即可在圖上看到均線。</p>
                        {!stockViews && <Suspense fallback={<p>載入官方公告…</p>}><StockResearch key={`official-${symbol}`} symbol={symbol} mode="official" /></Suspense>}</>}
                    </StockStatsMenu>
                    <StockVolatility inline symbol={symbol} provider={providers[providerId]} reloadToken={reloadToken} />
                  </>
                )}
                {symbolReady && !symbolNotFound && instrumentMa && (
                  <StockStatsMenu inline label="建議均線" testId="ma-recommendation-toggle">
                    {(maOpen) => <MaRecommendation active={symbolReady && open && maOpen} store={store} symbol={symbol} timeframe={tf} indicators={s.indicators} onNotice={setNotice} />}
                  </StockStatsMenu>
                )}
                <StockStatsMenu inline label="行情資料說明" testId="source-info-toggle" trigger="資料說明">
                  {(sourceOpen) => <div className="source-details">
                    {sourceInfo}
                    {STATIC_HOSTING && <p className="static-hosting-note">{chartSourceNote}</p>}
                    {providerId === 'demo' && <p className="demo-data-note">{demoDataText}</p>}
                    {currentSeries && <div className="events-source">{eventsStatus}</div>}
                    {market.market === 'US' && !isIndex && !asset && providerId !== 'demo' && <ExtendedQuotes key={symbol} symbol={symbol} quote={headerQuote} live={liveExtended} active={open && sourceOpen} />}
                  </div>}
                </StockStatsMenu>
                <button className="ws-more-item ws-more-fullscreen" type="button" onClick={() => { close(); void chartFocus.enter(); }}>
                  <Expand size={18} aria-hidden="true" />全螢幕圖表
                </button>
                <button className="ws-more-item" type="button" onClick={() => { close(); setSheet(rightTab); }}>
                  <PanelRightOpen size={18} aria-hidden="true" />更多面板
                </button>
                {chartStatus(false)}
              </div>
            )}
          </StockStatsMenu>
        </div>
      </div>
      <section className="ws-price-row" aria-label="報價">
        <div className="ws-price-block">
          <div className={`ws-quote ${changeTone}`} aria-live="polite" data-testid="header-quote" title={closedUsDaily ? `紐約交易日 ${closedUsDaily.day} 收盤` : undefined}>
            {/* The compact timestamp already supplies the visual label. Keep the basis
                associated with the announced price even after the timestamp arrives. */}
            {stampIncludesQuoteState && <span className="sr-only" data-testid="chart-data-state">{compactQuoteState}</span>}
            <b>{headlinePrice}</b>
            <span>
              {headerChange !== null ? `${formatSignedPriceChange(headerChange, headlineMovePrice, true)} (${formatPercent(headerChangePercent)})` : ''}
            </span>
            <small className={asset ? 'ws-quote-unit' : 'ws-quote-unit sr-only'}>{unit}</small>
          </div>
          {worldSnapshot}
          <div className={twPendingStamp || compactLiveStatus?.startsWith('已收盤 · 尚待收盤價') ? 'ws-price-meta ws-delayed-stamp' : 'ws-price-meta'}>
            {!stampIncludesQuoteState && <span className="ws-meta-item">{compactQuoteBadge}</span>}
            {compactLiveStatus !== null && (
              <span className="ws-meta-item">
                {compactIsClosed ? <span className="ws-live-short" data-testid="live-time" title={compactLiveStatus}>{compactLiveShort}</span>
                  : <><small className="ws-live-time sr-only" data-testid="live-time">{compactLiveStatus}</small>
                    <span className="ws-live-short" title={compactLiveStatus} aria-hidden="true">{compactLiveShort}</span></>}
              </span>
            )}
            {symbolReady && !symbolNotFound && !isIndex && !fund && waitingForValuationCatalog && providerId !== 'demo' && (
              <span className="ws-meta-item" role="status">{catalogStatus === 'loading' ? '載入證券分類中…' : '證券分類暫無法確認'}</span>
            )}
            {symbolReady && !symbolNotFound && !isIndex && fund && providerId !== 'demo' && (
              <span className="ws-meta-item ws-stock-statistics ws-help-only">
                <StockStatsMenu label="本益比說明" testId="valuation-help-toggle" trigger={<Info size={14} />}>
                  <p>ETF 持有一籃子資產，不適用以單一公司的年度或近四季 EPS 計算本益比。</p>
                </StockStatsMenu>
              </span>
            )}
            {symbolReady && !symbolNotFound && !isIndex && !fund && !waitingForValuationCatalog && providerId !== 'demo' && (
              <span className="ws-meta-item ws-stock-statistics">
                <dl className="ws-valuation" data-testid="valuation">
                  <div>
                    <dt>{annualPeLabel}</dt>
                    <dd className={peFigures?.peLoss ? 'pe-loss' : undefined}>{peFigures?.annualShareReview ? '股數待核對' : formatPe(peFigures?.pe, !!peFigures?.peLoss)}{peFigures?.annualEstimated && peFigures.pe != null && '（推算）'}</dd>
                  </div>
                  <div>
                    <dt>TTM</dt>
                    <dd className={stockTtmReady && peFigures?.peTtmLoss ? 'pe-loss' : undefined}>{stockTtmReady ? peFigures?.ttmShareReview ? '股數待核對' : formatPe(peFigures?.peTtm, !!peFigures?.peTtmLoss) : '—'}</dd>
                  </div>
                </dl>
                <StockStatsMenu label="本益比說明" testId="valuation-help-toggle" className={profitHint ? 'pe-quality-help' : undefined} trigger={<>{profitHint && <small title={profitHint.info}>{profitHint.label}</small>}<Info size={14} /></>}>
                  {(open) => <>
                    <p>{peTitle(annualPeHelp, peFigures?.pe ?? null)}</p>
                    <p>{stockTtmReady ? peTitle('本益比 TTM（近四季 EPS）', peFigures?.peTtm ?? null, true) : '本益比 TTM（近四季 EPS）：等候行情資料'}</p>
                    {profitHint && <p>{profitHint.info}</p>}
                    {peFigures?.epsNote && <p data-testid="valuation-eps-note">{peFigures.epsNote}</p>}
                    {open && <FinancialBasisNote key={symbol} symbol={symbol} />}
                  </>}
                </StockStatsMenu>
              </span>
            )}
          </div>
          {showExtendedQuote && <ExtendedQuoteLine symbol={symbol} active={active} signedOut={quoteAccess.status === 'signed-out'} dailyDate={dailyDate} quote={headerQuote} live={liveExtended} onPostPrice={reflectPostPrice} closeQuotes={[result?.quote, currentSeries?.quote]} expanded={extendedOpen} onToggle={() => setExtendedDetails({ symbol, open: !extendedOpen })} />}
        </div>
      </section>
      {!isIndex && providerId !== 'demo' && onOpenFinancials && (
        <div className="ws-stock-view-row">
          <div className="ws-stock-controls stock-page-controls">
            <StockTabs
              active={stockTabOf(stockView)}
              tabs={stockTabs}
              onSelect={(tab) => (tab === 'financials' ? onOpenFinancials(symbol, tf) : onViewChange?.(tab))}
            />
          </div>
          {volumeInCompactTabs && stockView === 'chart' && volumeReadoutVisible && (
            <StockVolumeForecastChip key={symbol} symbol={symbol} forecast={stockForecast} dailyClose={dailyClosingVolume} holiday={stockVolumeHoliday} />
          )}
        </div>
      )}
    </header>
  );
  return (
    <div
      ref={chartFocus.containerRef}
      className={`app-shell ${tablet && shownSheet ? 'tablet-context-open' : ''} ${chartFocus.isFocused ? 'chart-focus' : ''} ${stockView !== 'chart' ? 'stock-view-open' : ''} ${stockView === 'volume' ? 'stock-volume-open' : ''}`}
    >
      {mobile ? compactHeader : <header className="ws-header" inert={inertBackground} aria-hidden={inertBackground}>
        <StockHeaderSymbol chart ticker={ticker} name={companyName} market={marketLabel} onSearch={onOpenSearch} />
        <div className="ws-price-block"><div className={`ws-quote ${changeTone}`} aria-live="polite" data-testid="header-quote" title={closedUsDaily ? `紐約交易日 ${closedUsDaily.day} 收盤` : undefined}>
          <b>{headlinePrice}</b>
          <span>
            {headerChange !== null ? formatSignedPriceChange(headerChange, headlineMovePrice) : ''}
            {headerChangePercent !== null ? ` (${formatPercent(headerChangePercent)})` : ''}
          </span>
          <small>{unit}</small>
          {pendingStockClose && <small role="status" data-testid="stock-close-pending">收盤資料更新中…</small>}
          {showTaiwanQuoteLoading && !pendingStockClose && <small className="ws-live-time">報價載入中…</small>}
          {compactLiveStatus && <small className="ws-live-time" data-testid="live-time">{compactLiveStatus}</small>}
        </div>
        {worldSnapshot}
        {showExtendedQuote && <ExtendedQuoteLine symbol={symbol} active={active} signedOut={quoteAccess.status === 'signed-out'} dailyDate={dailyDate} quote={headerQuote} live={liveExtended} onPostPrice={reflectPostPrice} closeQuotes={[result?.quote, currentSeries?.quote]} expanded={extendedOpen} onToggle={() => setExtendedDetails({ symbol, open: !extendedOpen })} />}
        </div>
        {symbolReady && !symbolNotFound && !isIndex && !fund && waitingForValuationCatalog && providerId !== 'demo' && (
          <span className="ws-meta-item" role="status">{catalogStatus === 'loading' ? '載入證券分類中…' : '證券分類暫無法確認'}</span>
        )}
        {symbolReady && !symbolNotFound && !isIndex && fund && providerId !== 'demo' && (
          <div className="ws-stock-statistics">
            <StockStatsMenu label="本益比說明" testId="valuation-help-toggle" trigger={<Info size={13} />}>
              <p>ETF 持有一籃子資產，不適用以單一公司的年度或近四季 EPS 計算本益比。</p>
            </StockStatsMenu>
          </div>
        )}
        {symbolReady && !symbolNotFound && !isIndex && !fund && !waitingForValuationCatalog && providerId !== 'demo' && (
          <div className="ws-stock-statistics">
            <dl className="ws-valuation" data-testid="valuation">
              <div>
                <dt>{annualPeLabel}</dt>
                <dd className={peFigures?.peLoss ? 'pe-loss' : undefined}>{peFigures?.annualShareReview ? '股數待核對' : formatPe(peFigures?.pe, !!peFigures?.peLoss)}{peFigures?.annualEstimated && peFigures.pe != null && '（推算）'}</dd>
              </div>
              <div>
                <dt>TTM</dt>
                <dd className={stockTtmReady && peFigures?.peTtmLoss ? 'pe-loss' : undefined}>{stockTtmReady ? peFigures?.ttmShareReview ? '股數待核對' : formatPe(peFigures?.peTtm, !!peFigures?.peTtmLoss) : '—'}</dd>
              </div>
            </dl>
            <StockStatsMenu label="本益比說明" testId="valuation-help-toggle" className={profitHint ? 'pe-quality-help' : undefined} trigger={<>{profitHint && <small title={profitHint.info}>{profitHint.label}</small>}<Info size={13} /></>}>
              {(open) => <>
                <p>{peTitle(annualPeHelp, peFigures?.pe ?? null)}</p>
                <p>{stockTtmReady ? peTitle('本益比 TTM（近四季 EPS）', peFigures?.peTtm ?? null, true) : '本益比 TTM（近四季 EPS）：等候行情資料'}</p>
                {profitHint && <p>{profitHint.info}</p>}
                {peFigures?.epsNote && <p data-testid="valuation-eps-note">{peFigures.epsNote}</p>}
                {open && <FinancialBasisNote key={symbol} symbol={symbol} />}
              </>}
            </StockStatsMenu>
          </div>
        )}
        {symbolReady && !symbolNotFound && !isIndex && providerId !== 'demo' && (
          <div className="ws-stock-controls stock-page-controls">
            {onOpenFinancials && (
              <StockTabs
                active={stockTabOf(stockView)}
                tabs={stockTabs}
                onSelect={(tab) => (tab === 'financials' ? onOpenFinancials(symbol, tf) : onViewChange?.(tab))}
              >
                {!stockViews && <StockStatsMenu label="價量" onOpenChange={setVolumeMenuOpen} testId="volume-analysis-toggle" tabStyle>
                    <Suspense fallback={<p>載入價量分析…</p>}><StockResearch key={`volume-${symbol}`} symbol={symbol} provider={providers[providerId]} mode="volume" {...volumeResearch} /></Suspense>
                  </StockStatsMenu>}
                <StockStatsMenu label="建議均線" testId="ma-recommendation-toggle" tabStyle>
                  {open => <><MaRecommendation active={symbolReady && open} store={store} symbol={symbol} timeframe={tf} indicators={s.indicators} savedStock={parameter} parameterError={parameters.error} onNotice={setNotice} />
                  <p className="stock-view-hint">套用後切回「K線」即可在圖上看到均線。</p>
                  {!stockViews && <Suspense fallback={<p>載入官方公告…</p>}><StockResearch key={`official-${symbol}`} symbol={symbol} mode="official" /></Suspense>}</>}
                </StockStatsMenu>
                <StockVolatility symbol={symbol} provider={providers[providerId]} reloadToken={reloadToken} tabStyle />
              </StockTabs>
            )}
            {!onOpenFinancials && <div className="ws-analysis-tools">
              <StockVolatility symbol={symbol} provider={providers[providerId]} reloadToken={reloadToken} />
              {!stockViews && <><StockStatsMenu label="價量" onOpenChange={setVolumeMenuOpen} testId="volume-analysis-toggle">
                <Suspense fallback={<p>載入價量分析…</p>}><StockResearch key={`volume-${symbol}`} symbol={symbol} provider={providers[providerId]} mode="volume" {...volumeResearch} /></Suspense>
              </StockStatsMenu>
              <StockStatsMenu label="建議均線" testId="ma-recommendation-toggle">
                {open => <><MaRecommendation active={symbolReady && open} store={store} symbol={symbol} timeframe={tf} indicators={s.indicators} savedStock={parameter} parameterError={parameters.error} onNotice={setNotice} />
                <Suspense fallback={<p>載入官方公告…</p>}><StockResearch key={`official-${symbol}`} symbol={symbol} mode="official" /></Suspense></>}
              </StockStatsMenu></>}
            </div>}
          </div>
        )}
        {symbolReady && !symbolNotFound && instrumentMa && (
          <div className="ws-stock-controls stock-page-controls">
            <div className="ws-analysis-tools">
              <StockStatsMenu label="建議均線" testId="ma-recommendation-toggle">
                {open => <MaRecommendation active={symbolReady && open} store={store} symbol={symbol} timeframe={tf} indicators={s.indicators} onNotice={setNotice} />}
              </StockStatsMenu>
            </div>
          </div>
        )}
        <div className="ws-header-actions">
          {providerId === 'demo' && (
            <button
              className="demo-switch"
              type="button"
              title="改用真實的延遲行情；你的設定仍保留在這台裝置。"
              onClick={() => store.updateApp({ provider: SCREENER_HOSTING ? 'market' : 'snapshot' })}
            >
              模擬資料 · 改用真實行情
            </button>
          )}
          {headerStar}
          {SCREENER_HOSTING ? (
            <button className="ghost-button ws-refresh-button" type="button" aria-label={`更新 ${symbol} K 線`}
              title="只重新抓取目前股票的最新可用 K 線；不會重新載入其他股票。"
              disabled={loading || refreshing || !state.ready}
              onClick={() => void refreshCurrentStock()}>
              <RefreshCw size={17} aria-hidden="true" />{refreshing ? '更新中…' : '更新 K 線'}
            </button>
          ) : (
            <IconButton label="重新整理行情" onClick={() => setReloadToken((n) => n + 1)}>
              <RefreshCw size={17} />
            </IconButton>
          )}
          <StockStatsMenu label="行情資料說明" testId="source-info-toggle" trigger={<Info size={16} />}>
            {open => <div className="source-details">
              {sourceInfo}
              {STATIC_HOSTING && <p className="static-hosting-note">{chartSourceNote}</p>}
              {providerId === 'demo' && <p className="demo-data-note">{demoDataText}</p>}
              {currentSeries && <div className="events-source">{eventsStatus}</div>}
              {market.market === 'US' && !isIndex && !asset && providerId !== 'demo' && <ExtendedQuotes key={symbol} symbol={symbol} quote={headerQuote} live={liveExtended} active={open} />}
              <StockHeaderShare inMenu onShare={() => void shareStock()} />
            </div>}
          </StockStatsMenu>
        </div>
      </header>}
      {extendedOpen && market.market === 'US' && !isIndex && !asset && providerId !== 'demo' && <section id="extended-quote-details" className="ws-extended-details" role="region" aria-label="盤前盤後報價">
        <ExtendedQuotes key={symbol} symbol={symbol} quote={headerQuote} live={liveExtended} active />
      </section>}
      {symbolReady && stockTabOf(stockView) === 'analysis' && (
        <div className="stock-subtabs-row" inert={inertBackground} aria-hidden={inertBackground}>
          <StockSubTabs label="分析項目" items={asset ? ANALYSIS_VIEWS.filter(item => item.id !== 'notices') : ANALYSIS_VIEWS} active={stockView} onSelect={id => onViewChange?.(id)} />
        </div>
      )}
      {symbolReady && stockViews && visitedViews.has('chips') && (
        <section className="stock-view" aria-label="籌碼" hidden={stockView !== 'chips'} inert={inertBackground} aria-hidden={inertBackground}>
          <Suspense fallback={<p>載入籌碼…</p>}><StockChipsView symbol={symbol} /></Suspense>
        </section>
      )}
      {symbolReady && stockViews && visitedViews.has('volume') && (
        <section className="stock-view" aria-label="價量" hidden={stockView !== 'volume'} inert={inertBackground} aria-hidden={inertBackground}>
          <div className="stock-view-card">
            <PageActiveContext.Provider value={active && stockView === 'volume'}>
              <Suspense fallback={<p>載入價量分析…</p>}><StockResearch key={`volume-${symbol}`} symbol={symbol} provider={providers[providerId]} mode="volume" {...volumeResearch} /></Suspense>
            </PageActiveContext.Provider>
          </div>
        </section>
      )}
      {symbolReady && stockViews && visitedViews.has('research') && (
        <section className="stock-view" aria-label="研究" hidden={stockView !== 'research'} inert={inertBackground} aria-hidden={inertBackground}>
          {!asset && !isIndex && stockView === 'research' && <div className="stock-view-card">
            <Suspense fallback={<p>載入進場計算器…</p>}><EntrySimulator key={symbol + ':' + providerId} symbol={symbol}
              provider={providers[providerId]} daily={tf === '1D' ? currentSeries : null} indicators={s.indicators}
              defaultDailyMA={showsDefaultMovingAverage(s, '1D')} drawings={s.drawings} quote={headerQuote} tickRule={market.market === 'TW' && catalogEntries.find(e => e.symbol === symbol)?.kind === 'stock' ? 'tw-stock' : 'unverified'} />
            </Suspense>
          </div>}
          <div className="stock-view-card">
            <Suspense fallback={<p>載入相對大盤比較…</p>}><RelativeStrengthPanel key={symbol} symbol={symbol} name={companyName} options={comparison} onChange={onComparisonChange} /></Suspense>
          </div>
        </section>
      )}
      {symbolReady && stockViews && visitedViews.has('notices') && (
        <section className="stock-view" aria-label="公告" hidden={stockView !== 'notices'} inert={inertBackground} aria-hidden={inertBackground}>
          <div className="stock-view-card">
            <h2>{market.market === 'TW' ? '官方公告與處置' : 'SEC 8-K 重大事件'}</h2>
            <Suspense fallback={<p>載入官方公告…</p>}><StockResearch key={`official-${symbol}`} symbol={symbol} mode="official" /></Suspense>
          </div>
        </section>
      )}
      <div className="chart-toolbar" inert={inertBackground} aria-hidden={inertBackground}>
        <TimeframePicker value={tf} available={availableTimeframes}
          supported={providers[providerId].supportedTimeframes} onChange={selectTimeframe} />
        <button type="button" className="chart-return-latest icon-button"
          aria-label="回到最新 K 棒" title="保留縮放，回到最後一根 K 棒"
          onClick={() => { engine.current?.returnToLatest(); hostRef.current?.focus({ preventScroll: true }); }}>
          <ChevronsRight size={18} aria-hidden="true" />
        </button>
        {!mobile && !showMarketLogin && <span className={`demo-badge ${providerId}`} data-testid="chart-data-state">{dataStateLabel}</span>}
        <span className="toolbar-divider" aria-hidden="true" />
        <ChartDateJump key={chartContext} onLocated={setNotice} enabled={!!currentSeries && !loading && !dataError}
          onJump={date => engine.current?.jumpToDate(date) ?? { status: 'unavailable' }} />
        <button
          type="button"
          className="toolbar-button"
          aria-label="管理指標" title="管理指標"
          onClick={() => (mobile || chartFocus.isFocused ? openPanel('indicators') : toggleDock('indicators'))}
        >
          <SlidersHorizontal size={16} />
          <span>指標</span>
        </button>
        <button
          ref={drawingLauncherRef}
          type="button"
          className={`toolbar-button drawing-tools-launcher ${tool !== 'select' ? 'active' : ''}`}
          aria-label="繪圖工具"
          aria-haspopup="dialog"
          aria-expanded={drawingPickerOpen}
          aria-pressed={tool !== 'select'}
          data-active-tool={tool}
          title={`繪圖工具 · ${tool === 'select' ? '選取 / 平移' : toolNames[tool]}`}
          onClick={openDrawingPicker}
        >
          <DrawingToolGlyph tool={tool} />
          <span>繪圖</span>
        </button>
        {!mobile && (
          <div className="chart-status-quick-actions" aria-label="快速操作">
            <IconButton label="復原畫線" disabled={!history.canUndo} onClick={undoDrawing}>
              <Undo2 size={17} />
            </IconButton>
            <IconButton label="重做畫線" disabled={!history.canRedo} onClick={redoDrawing}>
              <Redo2 size={17} />
            </IconButton>
            <IconButton label="放大圖表" onClick={() => engine.current?.zoom(0.8)}>
              <ZoomIn size={17} />
            </IconButton>
            <IconButton label="縮小圖表" onClick={() => engine.current?.zoom(1.25)}>
              <ZoomOut size={17} />
            </IconButton>
          </div>
        )}
        <div className="chart-toolbar-right">
          <IconButton
            className="focus-toggle"
            label={chartFocus.isFocused ? '離開全螢幕' : '全螢幕圖表'}
            active={chartFocus.isFocused}
            onClick={() => void (chartFocus.isFocused ? chartFocus.exit() : chartFocus.enter())}
          >
            {chartFocus.isFocused ? <Minimize2 size={18} /> : <Expand size={18} />}
          </IconButton>
          {mobile || chartFocus.isFocused ? (
            <IconButton label="更多面板" onClick={() => setSheet(rightTab)}>
              <MoreHorizontal size={19} />
            </IconButton>
          ) : (
            <IconButton label={right ? '收合側欄' : '展開側欄'} onClick={() => setRight(!right)}>
              {right ? <PanelRightClose size={18} /> : <PanelRightOpen size={18} />}
            </IconButton>
          )}
        </div>
      </div>
      <div className="workspace" inert={inertBackground} aria-hidden={inertBackground}>
        <div className="main-workspace">
          {active && <StockMaSyncNotice symbol={symbol} timeframe={tf} />}
          {inactiveTaiwan?.notice && <p className="archive-availability" role="status">
            近期日線由來源標記無成交，不當成新收盤價。<a href={inactiveTaiwan.notice.url} rel="noopener noreferrer" target="_blank">櫃買中心停止買賣公告</a>
          </p>}
          {provisionalTwDay && <p className="archive-availability" role="status" data-testid="provisional-tw-daily">
            今日 K 棒暫定，尚待完整日線（開高低收）。
          </p>}
          {pendingCandleDay && <p className="archive-availability" role="status" data-testid="pending-index-candle">
            報價日 {pendingCandleDay} 的日 K 尚未顯示，圖例為較早交易日。
          </p>}
          {pendingUsDaily && <p className="archive-availability" role="status" data-testid="pending-stock-candle">
            紐約 {pendingUsDaily.quoteDay.slice(5).replace('-', '/')} 報價 {formatPrice(chosenQuote?.price ?? null)}，日 K 待同步。標頭與圖表至 {pendingUsDaily.candleDay.slice(5).replace('-', '/')}。
          </p>}
          {!pendingCandleDay && !pendingUsDaily && result?.archive?.status === 'unavailable'
            && !archiveHasLatestClose(result.archive.lastDate, market, clockNow / 1000) && <p className="archive-availability" role="status" data-testid="archive-availability">
            即時報價暫時無法取得，顯示至 {result.archive.lastDate} 收盤
          </p>}
          <div className="chart-series-status">
                  {latestSourceWarning && <span className="volume-readout-chip" role="status" data-testid="latest-candle-warning">最新量柱與同場累計不符，疑似來源異常，保留原量</span>}
                  {stockView === 'chart' && intradayCoverage && <span className="volume-readout-chip tw-candle-coverage" role="status" data-testid="tw-candle-coverage">{intradayCoverage}</span>}
                  {/* First for unverified index volume (no Taiwan coverage on that market). */}
                  {unverifiedChartVolume && (
                    <div className="volume-readout-chip muted" data-testid="rut-volume-unverified"
                      title="目前來源未能確認這是羅素 2000 專屬成交量；價格仍正常顯示，未用 ETF 或其他指數的量替代。">
                      <span className="indicator-name">量能無法驗證</span>
                    </div>
                  )}
                  {/* Verified market-wide money says more than the note that the daily source has no volume. */}
                  {indexTurnover && <StockVolumeForecastChip key={symbol} symbol={symbol} forecast={indexTurnover} />}
                  {!indexTurnover && officialTurnover && <OfficialTurnoverChip key={symbol} day={officialTurnover} />}
                  {!indexTurnover && !officialTurnover && !volumeInCompactTabs && !unverifiedChartVolume && volumeReadoutVisible && (
                    <SameTimeVolumeChip symbol={symbol} dailyClose={dailyClosingVolume} holiday={stockVolumeHoliday} ratio={sameTime} forecast={volumeResearch.forecast} postClose={postClose || (market.market === 'TW' && isIndexSymbol(symbol) && marketClosed)} indexVolume={indexVolume}
                      indexVolumeMissing={todayVolumeMissing(result, symbol)} />
                  )}
          </div>
          <div className="chart-workspace">
            <div className="chart-stage">
              {flowPaneTimeframe(tf) && showForeignFlow(stockView, active, foreignFlowSupported, foreignFlowEnabled) && (
                <ForeignFlowRegion>
                    {symbol.endsWith('.TW') ? (
                      <ListedSession status={quoteAccess.status}
                        symbol={useTaiwanQuoteFeed && catalogEntries.some(e => e.symbol === symbol && e.kind === 'stock' && e.market === 'TWSE') ? symbol : null}>
                        {listed => flowBars && engine.current
                          ? <Suspense fallback={<ListedFlowLoading />}>
                              <DailyForeignFlow key={symbol} listed={listed} symbol={symbol} timeframe={tf} bars={flowBars} onListedPane={setListedPane}
                                chart={engine.current.chart} colors={colorConvention} />
                            </Suspense>
                          : <ListedFlowLoading />}
                      </ListedSession>
                    )
                    : flowBars && engine.current
                      ? <Suspense fallback={<span>載入外資買賣超…</span>}>
                          <DailyForeignFlow key={symbol} symbol={symbol} timeframe={tf} bars={currentSeries && result ? result.bars : flowBars}
                            chart={engine.current.chart} colors={colorConvention} />
                        </Suspense>
                      : <span>外資買賣超 · 等待 K 線</span>}
                </ForeignFlowRegion>
              )}
              <div className="chart-plot-frame">
              {/* Keep the plot (including its native volume/foreign panes) flush with the compact toolbar. */}
              <div className="chart-host" ref={hostRef} tabIndex={-1} data-testid="chart" />
              <div className="chart-overlay" data-share-day={chartVolumeUnit === '股' && tf === '1D' || undefined} data-lot-day={chartVolumeUnit === '張' && market.market === 'TW' && !isIndex && tf === '1D' || undefined} data-index-day={isIndex && market.market === 'TW' && tf === '1D' || undefined}
                data-tw-intraday={market.market === 'TW' && !['1D', '1W', '1M'].includes(tf) || undefined} role="group" aria-label={`${symbol} 圖例`}>
                {!mobile && <div className="chart-heading"><b>{displayTicker(symbol)}</b><span>· {tf} · {marketLabel}</span></div>}
                {/* The chart engine owns this node; hide its loading readout without detaching the ref. */}
                <div ref={headerRef} className="ohlc-header" data-testid="ohlc-header" hidden={showMarketLogin} />
                <div className="indicator-chips" ref={legendRef}>
                  {dividendView && currentSeries && dividends?.symbol === symbol && !!dividends.count && (
                    <span className="dividend-view-tag" data-testid="dividend-view-tag"
                      title="除息前的價格已依股利比例調整，和富途的前復權相同。可在「指標」裡關閉。">還原股利</span>
                  )}
                  {chartIndicators.map((i) => {
                    const repeatedPeriod =
                      i.type !== 'Volume' &&
                      activeIndicators.some(
                        (other) =>
                          other.id !== i.id && other.type !== 'Volume' && other.period === i.period,
                      );
                    return (
                      <div
                        className={`indicator-chip ${i.visible ? '' : 'hidden-indicator'}`}
                        key={i.id}
                        data-indicator-id={i.id}
                      >
                        <span className="indicator-name" data-indicator-volume-label={i.type === 'Volume' ? volumeLabelMark : undefined}
                          title={i.type === 'Volume' ? volumeLabelNote : undefined}
                          data-short={i.type === 'Volume' ? volumeLabelShort : repeatedPeriod ? undefined : phoneAverageName(i.type, i.period)} style={{ color: i.color }}>
                          {i.type === 'Volume'
                            ? chartVolumeLabel
                            : `${i.type} ${i.period}${repeatedPeriod ? ` ${i.source.toUpperCase()}` : ''}`}
                        </span>
                        <span className="indicator-value" data-indicator-value />
                        {i.type === 'Volume' && (
                          <span className="indicator-average">
                            <span data-average-label>MA20</span>
                            <span data-volume-average />
                          </span>
                        )}
                      </div>
                    );
                  })}
                  {showsDefaultMovingAverage(s, tf) && (
                    <div className="default-ma-chip" data-default-indicator-id={defaultMovingAverage(symbol, tf).id} data-testid="default-ma-chip"
                      title="尚未設定均線時預設顯示，不會儲存為個股均線">
                      <span className="indicator-name" data-short={phoneAverageName(defaultMovingAverage(symbol, tf).type, defaultMovingAverage(symbol, tf).period)} style={{ color: defaultMovingAverage(symbol, tf).color }}>{defaultMovingAverage(symbol, tf).type} {defaultMovingAverage(symbol, tf).period}</span>

                      <span className="indicator-value" data-indicator-value />
                    </div>
                  )}
                  {showLegacyVolume && (
                    <div className="legacy-volume-chip" data-legacy-volume>
                      <span className="legacy-volume-pair"><span className="indicator-name" data-indicator-volume-label={volumeLabelMark} data-short={volumeLabelShort} title={volumeLabelNote}>{chartVolumeLabel}</span>
                        <span className="indicator-value" data-volume-value /></span>{' '}
                      <span className="indicator-average">
                        <span data-average-label>MA20</span>
                        <span data-volume-average />
                      </span>
                    </div>
                  )}
                  <button type="button" className="inspection-more" hidden />
                </div>
              {showMaReturnControl && (
                <div ref={maReturnReadoutRef} hidden={!showMaReturns} className="ma-return-readout"
                  data-testid="ma-return-readout" role="region" aria-label="均線區段極值與影線穿插明細"
                  tabIndex={0} aria-live="off" />
              )}
              </div>
              </div>
              {active && state.ready && pePaneSupported && pePaneEnabled && pePaneTimeframe(tf) && currentSeries && engine.current && (
                <Suspense fallback={null}>
                  <ChartPePane key={`${symbol}:${tf}`} symbol={symbol} timeframe={tf}
                    result={currentSeries} chart={engine.current.chart} />
                </Suspense>
              )}
              {(loading || !state.ready) && (
                <div className="chart-loading">
                  <span className="loading-ring" />
                  載入圖表…
                </div>
              )}
              {showMarketLogin && (
                <div className="chart-loading error market-login-overlay">
                  <MarketLoginPrompt timeframe={tf} />
                  {!['1D', '1W', '1M'].includes(tf) && <button className="ghost-button" type="button"
                    onClick={() => selectTimeframe('1D')}>
                    改看日 K
                  </button>}
                </div>
              )}
              {chartError && (
                <div className="chart-loading error">
                  <b>{symbolNotFound ? '查無此代號' : '行情資料暫時無法取得'}</b>
                  <p>{chartError}</p>
                  <div className="error-actions">
                    {symbolNotFound && onOpenSearch ? <button className="primary-button" type="button" onClick={onOpenSearch}>回到搜尋</button> : <button className="primary-button" type="button" onClick={() => setReloadToken((n) => n + 1)}>
                      <RefreshCw size={15} />
                      重試
                    </button>}
                    {!symbolNotFound && !['1D', '1W', '1M'].includes(tf) && <button className="ghost-button" type="button"
                      onClick={() => selectTimeframe('1D')}>
                      改看日 K
                    </button>}
                    {!symbolNotFound && providerId !== 'demo' && (
                      <button className="ghost-button" type="button" onClick={() => store.updateApp({ provider: 'demo' })}>
                        改看離線模擬資料
                      </button>
                    )}
                  </div>
                </div>
              )}
              <div className="chart-watermark" aria-hidden="true">
                {displayTicker(symbol)}
                <span>{companyName ?? 'ATLAS'}</span>
              </div>
              {tool !== 'select' && <p className="drawing-gesture-hint">{`${toolNames[tool]} · ${placementHint(tool)}`}</p>}
              {drawingControls && !modal && <DrawingQuickMenu point={drawingMenuPoint} bounds={drawingMenuBounds} host={hostRef}>{drawingControls}</DrawingQuickMenu>}
            </div>
          </div>
          {!mobile && chartStatus(true)}
        </div>
        {right && !mobile && (
          <aside className="details-panel" aria-label={panelNames[rightTab]}>
            <div className="panel-heading">
              <h2>圖表面板 <span className="small muted">· {panelNames[rightTab]}</span></h2>
              <span className="panel-symbol">{displayTicker(symbol)}</span>
            </div>
            <div className="details-content">{renderPanel(rightTab)}</div>
          </aside>
        )}
        {!mobile && (
          <nav className="dock-rail" aria-label="工作區面板">
            {dockTabs.map(({ id, icon: Icon }) => (
              <button
                key={id}
                type="button"
                className={right && rightTab === id ? 'active' : ''}
                aria-pressed={right && rightTab === id}
                aria-label={panelNames[id]}
                title={panelNames[id]}
                onClick={() => toggleDock(id)}
              >
                <Icon size={18} />
              </button>
            ))}
          </nav>
        )}
      </div>
      <input
        ref={importRef}
        className="sr-only"
        type="file"
        accept="application/json,.json"
        aria-label="圖表設定檔"
        title="匯入 Atlas 圖表的畫線、指標與偏好設定（JSON）"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void importAll(file);
          e.target.value = '';
        }}
      />
      {state.app.workspace.debug && (
        <pre className="debug-view" data-testid="debug">
          {JSON.stringify(
            {
              provider: providerId,
              symbol,
              timeframe: tf,
              bars: result?.bars.length ?? 0,
              drawings: activeDrawings.length,
              indicators: activeIndicators.length,
              storage: state.storageError ?? (state.saving ? 'saving' : 'saved'),
              errors,
            },
            null,
            2,
          )}
        </pre>
      )}
      {drawingPickerOpen && active && (
        <DrawingToolPicker
          activeTool={tool}
          canRedo={history.canRedo}
          canUndo={history.canUndo}
          magnetEnabled={s.preferences.magnet}
          mode={mobile ? 'sheet' : 'desktop'}
          onClose={closeDrawingPicker}
          onChooseTool={chooseTool}
          onRedo={redoDrawing}
          onResetView={() => engine.current?.resetView()}
          onShowFuture={() => engine.current?.futureArea()}
          onToggleMagnet={toggleMagnet}
          onUndo={undoDrawing}
          onZoomIn={() => engine.current?.zoom(0.8)}
          onZoomOut={() => engine.current?.zoom(1.25)}
        />
      )}
      {shownSheet && active && (
        <div
          className={`sheet-backdrop ${tablet ? 'tablet-context' : ''}`}
          onClick={() => setSheet(null)}
        >
          <div
            className="bottom-sheet"
            role="dialog"
            aria-modal={!tablet}
            aria-label={`${panelNames[shownSheet]}面板`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="sheet-handle" />
            <div className="sheet-heading">
              <b>圖表面板</b>
              <IconButton label="關閉面板" onClick={() => setSheet(null)}>
                <X size={19} />
              </IconButton>
            </div>
            <div className="sheet-tabs" role="tablist" aria-label="面板">
              {dockTabs.map(({ id, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-label={panelNames[id]}
                  aria-selected={shownSheet === id}
                  className={shownSheet === id ? 'active' : ''}
                  onClick={() => {
                    setSheet(id);
                    setRightTab(id);
                  }}
                >
                  <Icon size={16} />
                  <span>{id === 'settings' ? '設定' : panelNames[id]}</span>
                </button>
              ))}
            </div>
            {renderPanel(shownSheet)}
          </div>
        </div>
      )}
      {help && active && (
        <div className="sheet-backdrop" onClick={() => setHelp(false)}>
          <div
            className="help-dialog"
            role="dialog"
            aria-modal="true"
            aria-label="操作說明"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="sheet-heading">
              <b>精準畫線</b>
              <IconButton label="關閉說明" onClick={() => setHelp(false)}>
                <X size={18} />
              </IconButton>
            </div>
            <ol>
              <li>選擇趨勢線。按住、拖曳、放開設定第一點。</li>
              <li>再次按住、拖曳、放開設定第二點；過程中會顯示預覽。</li>
              <li>選取線條後可拖曳端點或整條線。</li>
              <li>手機放點／修改端點時會出現 2.75× 放大鏡。</li>
              <li>鎖定後線條固定，拖曳改為平移圖表。</li>
              <li>繪圖工具中的「未來區域」可在最後一根 K 棒右側直接畫線。</li>
            </ol>
            <p>
              Ctrl / Cmd + Z：復原
              <br />
              Ctrl / Cmd + Shift + Z：重做
              <br />
              Esc：取消手勢 · Delete：刪除未鎖定的畫線
            </p>
            <p className="muted small">匯入會以檔案內容取代所有本機設定，請先匯出備份。</p>
          </div>
        </div>
      )}
      {active && !symbolNotFound && listPickerOpen && <ListPicker key={symbol} symbol={symbol} appStore={store} onClose={closeListPicker} onManage={onManageLists} />}
      {active && quickEditing && selectedDrawing && <ConsoleDialog title="修改畫線" keepEdits onClose={() => setQuickEditing(false)}>
        <button type="button" autoFocus className="ghost-button" style={{ minHeight: 44 }} onClick={() => setQuickEditing(false)}>取消</button>
        <DrawingSettings store={store} drawing={selectedDrawing} onCancelGesture={() => engine.current?.controller?.cancel()} onSaved={() => setQuickEditing(false)} />
      </ConsoleDialog>}
      {active && (notice || state.storageError) && (
        <div className="notice" role="status">
          {state.storageError ?? notice}
          <button aria-label="關閉通知" onClick={() => setNotice('')}>
            <X size={16} />
          </button>
        </div>
      )}
    </div>
  );
}
