import { isKnownFund } from '../market-data/fundIdentity';
import { loadSymbolCatalog, type SymbolCatalogEntry } from '../market-data/SymbolCatalog';
import { MoreHorizontal } from 'lucide-react';
import { getChartStore, initializeChartStore } from '../app/chartStore';
import { PUBLIC_BASE } from '../app/HostingMode';
import { serializeRoute } from '../app/routes';
import { watchlistStore } from '../watchlists/store';
import { symbolInAnyList } from '../lists/unifiedLists';
import { ListPicker } from '../ui/ListPicker';
import { shareStockLink, StockHeaderShare, StockHeaderStar } from '../ui/StockHeaderIdentity';
import { StockStatsMenu } from '../ui/StockStatsMenu';
import { accessState } from '../auth/access';
import { getStorageContextKey, userStorage } from '../auth/storage';
import type { StockView } from '../ui/StockTabs';
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import type { PageProps } from './pageProps';
import { financialsPart, type FinancialStatement, type FinancialsDisplayMode, type FinancialsPart } from '../app/routes';
import { PageState, Skeleton } from '../ui/PageState';
import { financialsKey, loadFinancials, type FinancialsLoadResult, type PeriodKind } from '../fundamentals/FinancialHistory';
import { METRIC_GROUPS, type MetricGroupId, type MetricId } from '../fundamentals/financialMetrics';
import type { Timeframe } from '../market-data/MarketDataProvider';
import { twListingForAdr } from '../fundamentals/adrListings';
import type { Report } from '../report/schema';
import type { LocalSymbol, SearchResult } from '../ui/SymbolSearch';
import { formatDateTime } from '../ui/format';
import { FinancialsHeader } from '../ui/financials/FinancialsHeader';
import { FinancialNote } from '../ui/financials/FinancialNote';
import { KeyMetrics } from '../ui/financials/KeyMetrics';
import { MonthlyRevenueCard } from '../ui/financials/MonthlyRevenueCard';
import { MetricCard } from '../ui/financials/MetricCard';
import { QuarterStrip } from '../ui/financials/QuarterStrip';
import { SpanControl } from '../ui/financials/SpanControl';
import { EpsBasisToggle, readEpsBasis, writeEpsBasis } from '../ui/financials/EpsBasisToggle';
import { hasEpsRestatement, restatedEpsLabel, twSplitNote, type EpsDisplayBasis } from '../fundamentals/epsBasis';
import { StatementTable } from '../ui/financials/StatementTable';
import { eligibleLegacySymbol, TwLegacyIncome } from '../ui/financials/TwLegacyIncome';
import { halfReport, hasQuarterResults } from '../fundamentals/halfYears';
import { canShowUsd, halvesInUsd, historyInUsd, loadUsdRates, usdNote, type UsdRates } from '../fundamentals/usdStatement';
import { CurrencyToggle, readShowUsd, writeShowUsd } from '../ui/financials/CurrencyToggle';
import { HalfYearReport, HalfYearStrip } from '../ui/financials/HalfYearReport';
import { EarlierYearsSections } from '../ui/financials/EarlierYearsSections';
import type { StatementId } from '../fundamentals/financialStatements';
import { PeRiverCard } from '../ui/financials/PeRiverCard';
import { AnalystEpsCard } from '../ui/financials/AnalystEpsCard';
import { ConservativePeCard } from '../ui/financials/ConservativePeCard';
import { SummaryChips } from '../ui/financials/SummaryChips';
import { StockDigestBanner } from '../ui/research/StockDigestBanner';
import { CompanyOverview } from '../ui/financials/CompanyOverview';
import { PeerComparison } from '../ui/financials/PeerComparison';
import { isChipsPageSymbol } from '../report/twChips';
import { TAIWAN_SYMBOL_REGEX } from '../market-data/MarketProfile';
import { BDC_METRIC_IDS, CHART_PERIODS, addedUpNote, adrEpsNote, buildView, overviewPeriod, explainView, cardSummaryLine, depthText, provenanceText, usdView, usesOrdinaryEps, type ChartSpan } from '../ui/financials/financialsView';
import '../ui/figures.css';
import '../ui/financials.css';
import { loadStatementGaps, statementGapsFor, type StatementGapsFile } from '../report/statementGaps';
import { dataHealth, financialHistoryEntry } from '../report/dataHealth';

export interface FinancialsPageProps extends PageProps {
  /** Normalized upper-case symbol from `?symbol=`; absent when the URL names none. */
  symbol?: string;
  /** Explicit period selection; US defaults to quarters and Taiwan to annual. */
  p?: 'q' | 'a';
  /** Explicit display mode for shared links and reloads. */
  view?: FinancialsDisplayMode;
  /** Explicit statement selection for shared table links and reloads. */
  statement?: FinancialStatement;
  /** Explicit sub-page; see `financialsPart` for links without one. */
  part?: FinancialsPart;
  /** Chart timeframe the 「K線」 tab returns to (`?tf=`). */
  tf?: Timeframe;
  /** Handles the stock header's back button. */
  onExit: () => void;
  /** Chooses the chart page view (K線／籌碼／分析) the next chart navigation opens. */
  onManageLists?: () => void;
  onStockView?: (view: StockView) => void;
}

function FinancialStockActions({ symbol, name, tf, onBack, onManage }: {
  symbol: string; name: string | null; tf?: Timeframe; onBack: () => void; onManage?: () => void;
}) {
  const store = getChartStore();
  const account = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const saved = watchlistStore();
  const { document } = useSyncExternalStore(saved.subscribe, saved.getSnapshot);
  const inList = symbolInAnyList(symbol, { favorites: account.app.watchlist, watchlists: document.lists });
  const [picker, setPicker] = useState(false);
  const [notice, setNotice] = useState('');
  const close = useCallback(() => setPicker(false), []);
  useEffect(() => { void initializeChartStore(store); }, [store]);
  return <div className="ws-header-actions fin-header-actions">
    <StockHeaderStar symbol={symbol} inList={inList} open={picker} ready={account.ready} onOpen={() => setPicker(true)} />
    <StockHeaderShare onShare={() => void shareStockLink(
      `${symbol}${name ? ' ' + name : ''} · Atlas`,
      window.location.origin + PUBLIC_BASE + serializeRoute({ page: 'chart', symbol, tf: tf ?? '1D' }), setNotice)} />
    <StockStatsMenu label="更多" triggerLabel="更多操作" testId="stock-more-toggle"
      trigger={<MoreHorizontal size={22} aria-hidden="true" />}>
      <button type="button" className="ghost-button" onClick={onBack}>開啟 K 線圖表</button>
    </StockStatsMenu>
    {notice && <span className="sr-only" role="status">{notice}</span>}
    {picker && <ListPicker symbol={symbol} appStore={store} onClose={close} onManage={onManage} />}
  </div>;
}

const VIEW_KEY = 'atlas-financials-view-v1';
const readMode = (): FinancialsDisplayMode => {
  try {
    return userStorage.getItem(VIEW_KEY) === 'table' ? 'table' : 'chart';
  } catch {
    return 'chart';
  }
};
const writeMode = (mode: FinancialsDisplayMode) => {
  try {
    userStorage.setItem(VIEW_KEY, mode);
  } catch {
    /* Remembering the view is only a convenience. */
  }
};

/** Cards open at first render: growth and profitability. Every other section starts folded. */
const OPEN_GROUPS: readonly MetricGroupId[] = ['growth', 'profitability'];

/** Names the report already knows (index members, scan groups); the symbol directory is the fallback. */
function reportSymbols(report: Report | null): LocalSymbol[] {
  if (!report) return [];
  const map = new Map<string, string>();
  for (const group of report.groups) for (const item of group.items) if (item.status !== 'failed' && !map.has(item.symbol)) map.set(item.symbol, item.name);
  return [...map].map(([symbol, name]) => ({ symbol, name }));
}

/**
 * Why some cards show less for this company (bank statement format, ADR EPS, cumulative quarters).
 * foreignOrdinaryEps confirms this view actually uses ordinary-share EPS; addedNote says which figures were added up from two lines.
 */
function cardNote(group: MetricGroupId, issues: readonly string[], kind: PeriodKind, foreignOrdinaryEps: boolean, addedNote: string | null): string | null {
  const bank = issues.includes('financial-sector-format');
  if (group === 'growth') {
    const notes: string[] = addedNote ? [addedNote] : [];
    if (foreignOrdinaryEps) notes.push('外國發行人：EPS 為每普通股，非每 ADR。');
    if (kind === 'quarterly' && issues.includes('quarterly-ytd-suspected')) notes.push('季度數字疑似為年初累計值，季度長條可能逐季遞增，請以年度為主。');
    return notes.join('') || null;
  }
  if (!bank) return null;
  if (group === 'profitability') return '金融業財報沒有毛利與營業利益：毛利、毛利率、營業利益率不適用，淨利率照常計算。';
  if (group === 'nonOperating') return '金融業沒有營業利益，業外損益與業外占比不適用；有效稅率照常計算。';
  if (group === 'returns') return 'ROIC 需要營業利益，金融業不適用；請看 ROE。';
  if (group === 'strength') return '銀行的負債多為存款（營運原料），負債權益比不宜與一般公司比較；沒有營業利益，利息保障倍數不適用。';
  return null;
}

export default function FinancialsPage({ report, navigate, symbol, p, tf, view: routeView, statement: routeStatement, part: routePart, onExit, onManageLists, onStockView }: FinancialsPageProps) {
  const isTaiwanSymbol = !!symbol && (TAIWAN_SYMBOL_REGEX.test(symbol) || /^\d{4,6}[A-Z]?$/.test(symbol));
  const [twDirectory, setTwDirectory] = useState<readonly SymbolCatalogEntry[] | null>(null);
  const [directoryUnavailable, setDirectoryUnavailable] = useState(false);
  const [directoryAttempt, setDirectoryAttempt] = useState(0);
  useEffect(() => {
    if (!isTaiwanSymbol) return;
    const abort = new AbortController();
    setDirectoryUnavailable(false);
    void loadSymbolCatalog(abort.signal).then(entries => {
      if (!abort.signal.aborted) setTwDirectory(entries);
    }, () => {
      if (!abort.signal.aborted) setDirectoryUnavailable(true);
    });
    return () => abort.abort();
  }, [isTaiwanSymbol, symbol, directoryAttempt]);
  const issuer = twDirectory?.find(entry => entry.symbol === symbol || entry.ticker === symbol);
  const fund = isKnownFund(issuer?.symbol ?? symbol, twDirectory ?? []);
  const waitForIssuer = isTaiwanSymbol && twDirectory === null;
  const key = fund || waitForIssuer ? null : financialsKey(symbol);
  // Company reports exclude 00-prefixed Taiwan funds; indices do not have a financials key.
  const showTwCompanyReports = !!key && isChipsPageSymbol(symbol) && !key.startsWith('00');
  const showQuarterly = !fund && (key !== null || isTaiwanSymbol);
  const kind: PeriodKind = p === 'a' ? 'annual' : p === 'q' || !isTaiwanSymbol ? 'quarterly' : 'annual';
  const part = financialsPart({ part: routePart, p, view: routeView, statement: routeStatement });
  const [preferredMode, setPreferredMode] = useState(readMode);
  const mode = routeView ?? preferredMode;
  const navigateWithView = useCallback<PageProps['navigate']>((next, options) => {
    if (next.page !== 'financials') return navigate(next, options);
    const { part: wanted = part, ...rest } = { ...(routeView ? { view: routeView } : {}), ...(routeStatement ? { statement: routeStatement } : {}), ...next };
    navigate(financialsPart(rest) === wanted ? rest : { ...rest, part: wanted }, options);
  }, [navigate, routeView, routeStatement, part]);
  const onPart = (next: FinancialsPart) => navigateWithView({ page: 'financials', symbol, p, tf, part: next }, { replace: true });
  const [loaded, setLoaded] = useState<{ symbol: string; result: FinancialsLoadResult } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const pendingRetry = useRef<string | null>(null);
  const [directoryName, setDirectoryName] = useState<{ symbol: string; name: string } | null>(null);
  const [metricOf, setMetricOf] = useState<Partial<Record<MetricGroupId, MetricId>>>({});
  const [spans, setSpans] = useState<Record<PeriodKind, ChartSpan>>({ ...CHART_PERIODS });
  const [epsBasisChoice, setEpsBasisChoice] = useState<EpsDisplayBasis>(readEpsBasis);
  const localSymbols = useMemo(() => reportSymbols(report.status === 'ok' ? report.report : null), [report]);

  useEffect(() => {
    // Only the click that requested this exact symbol may bypass its provider cache.
    const refresh = pendingRetry.current === symbol;
    pendingRetry.current = null;
    if (!symbol || fund || waitForIssuer) return;
    let active = true;
    void loadFinancials(symbol, refresh).then((result) => {
      if (active) setLoaded({ symbol, result });
    });
    return () => {
      active = false;
    };
  }, [symbol, attempt, fund, waitForIssuer]);

  // A bare Taiwan code (`?symbol=2330`) is resolved through the symbol directory once.
  useEffect(() => {
    if (!symbol || key || !/^\d{4,6}[A-Z]?$/.test(symbol)) return;
    let active = true;
    void import('../app/dataSources')
      .then((module) => module.searchStocks(symbol, 10))
      .then((entries) => {
        const match = entries.find((entry) => entry.symbol.startsWith(`${symbol}.`));
        if (active && match) navigateWithView({ page: 'financials', symbol: match.symbol, p, tf }, { replace: true });
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [symbol, key, p, tf, navigateWithView]);

  const reportName = symbol ? (localSymbols.find((item) => item.symbol === symbol)?.name ?? null) : null;
  useEffect(() => {
    if (!symbol || reportName || !key) return;
    let active = true;
    void import('../app/dataSources')
      .then((module) => module.searchStocks(symbol, 5))
      .then((entries) => {
        const match = entries.find((entry) => entry.symbol === symbol);
        if (active && match) setDirectoryName({ symbol, name: match.name });
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [symbol, reportName, key]);
  const name = issuer?.name ?? reportName ?? (directoryName && directoryName.symbol === symbol ? directoryName.name : null);

  const result = loaded && loaded.symbol === symbol ? loaded.result : null;
  const history = result && 'data' in result ? result.data : null;
  useEffect(() => {
    if (!symbol || !result) return;
    dataHealth.record('data' in result
      ? financialHistoryEntry(result.data, result.status === 'stale' ? result.message : undefined)
      : { id: 'financials', label: `${symbol} 財報`, status: result.status, detail: result.message });
  }, [symbol, result]);
  // Preserve each source's quarterly periods; missing quarters are never filled from annual EPS.
  // Half-years of an issuer that reports twice a year: in place of the quarters it never publishes, else beside them.
  // The rest of such a page (overview, valuation) reads the years.
  const halves = useMemo(() => (history ? halfReport(history) : null), [history]);
  const halvesOnly = !!halves && !!history && !hasQuarterResults(history);
  const showHalves = halvesOnly && kind === 'quarterly';
  const effectiveKind: PeriodKind = halvesOnly ? 'annual' : history && showQuarterly && !history[kind].end.length ? (kind === 'annual' ? 'quarterly' : 'annual') : kind;
  const displayHistory = useMemo(() => {
    if (!history) return null;
    const maskSummedAnnualEps = history.market === 'US' && history.quality.issues.includes('eps-annual-summed');
    const annual = maskSummedAnnualEps
      ? {
          ...history.annual,
          values: {
            ...history.annual.values,
            epsDiluted: history.annual.end.map(() => null),
            epsBasic: history.annual.end.map(() => null),
          },
        }
      : history.annual;
    return { ...history, annual };
  }, [history]);
  const span = spans[effectiveKind];
  // 公告／還原: offered only when a 配股 or split changes some period's EPS; otherwise both are the same figures.
  const restating = useMemo(() => (displayHistory ? hasEpsRestatement(displayHistory) : false), [displayHistory]);
  const epsBasis: EpsDisplayBasis = restating ? epsBasisChoice : 'restated';
  const [gapsFile, setGapsFile] = useState<StatementGapsFile | null>(null);
  const wantsGaps = history?.market === 'US' || (!!key && !isTaiwanSymbol && result?.status === 'missing');
  useEffect(() => {
    if (!wantsGaps) return;
    let active = true;
    void loadStatementGaps().then((file) => {
      if (active) setGapsFile(file);
    });
    return () => {
      active = false;
    };
  }, [wantsGaps]);
  const gaps = useMemo(() => (wantsGaps && key ? statementGapsFor(gapsFile, key) : null), [wantsGaps, gapsFile, key]);
  // 原幣／美元: offered only for a foreign issuer's file with official rates; valuation always reads the filed currency.
  const [usdRates, setUsdRates] = useState<UsdRates | null>(null);
  const [usdChoice, setUsdChoice] = useState(false);
  // The choice belongs to the account, whose storage may open only after the page is up.
  const storageContext = useSyncExternalStore(accessState.subscribe, getStorageContextKey);
  useEffect(() => setUsdChoice(readShowUsd()), [storageContext]);
  const wantsUsd = history?.market === 'US' && history.currency !== 'USD';
  useEffect(() => {
    if (!wantsUsd) return;
    let active = true;
    void loadUsdRates().then((file) => {
      if (active) setUsdRates(file);
    });
    return () => {
      active = false;
    };
  }, [wantsUsd]);
  const usdOffered = canShowUsd(displayHistory, usdRates);
  const usdHistory = useMemo(() => (usdOffered && usdChoice && displayHistory && usdRates ? historyInUsd(displayHistory, usdRates) : null), [usdOffered, usdChoice, displayHistory, usdRates]);
  const shownHistory = usdHistory ?? displayHistory;
  const shownHalves = useMemo(() => (halves && history && usdHistory && usdRates ? halvesInUsd(halves, history.currency, usdRates) : halves), [halves, history, usdHistory, usdRates]);
  const makeView = useCallback((of: PeriodKind, range?: ChartSpan) => {
    if (!displayHistory) return null;
    const filed = buildView(displayHistory, of, range, epsBasis);
    return explainView(usdHistory ? usdView(filed, buildView(usdHistory, of, range, epsBasis), displayHistory.currency) : filed, gaps);
  }, [displayHistory, usdHistory, epsBasis, gaps]);
  const annualView = useMemo(() => makeView('annual'), [makeView]);
  const quarterlyView = useMemo(() => (showQuarterly ? makeView('quarterly') : null), [makeView, showQuarterly]);
  // The chart range applies to the period type on screen; the summary tiles keep the default annual window.
  const view = useMemo(() => makeView(effectiveKind, span), [makeView, effectiveKind, span]);

  useEffect(() => {
    if (showQuarterly || p !== 'q') return;
    navigateWithView({ page: 'financials', symbol, tf }, { replace: true });
  }, [showQuarterly, p, navigateWithView, symbol, tf]);

  const onKind = useCallback(
    (next: PeriodKind) =>
      navigateWithView(
        {
          page: 'financials',
          ...(symbol ? { symbol } : {}),
          ...(tf ? { tf } : {}),
          p: next === 'quarterly' ? 'q' : 'a',
        },
        { replace: true },
      ),
    [navigateWithView, symbol, tf],
  );
  const onMode = (next: FinancialsDisplayMode) => {
    navigateWithView({ page: 'financials', symbol, p, tf, view: next }, { replace: true });
    setPreferredMode(next);
    writeMode(next);
  };
  const onStatement = (next: StatementId) => {
    navigateWithView({ page: 'financials', symbol, p, tf, view: 'table', statement: next === 'income' ? undefined : next }, { replace: true });
  };
  // Changing the stock keeps the period type but not the chart timeframe, which belonged to the previous symbol.
  const onSymbol = (picked: SearchResult) => navigateWithView({
    page: 'financials',
    symbol: picked.symbol,
    p: showHalves || effectiveKind === 'quarterly' ? 'q' : 'a',
  });
  const homeListing = twListingForAdr(symbol);
  const onHomeListing = (listing: { tw: string }) => navigateWithView({ page: 'financials', symbol: listing.tw, p });
  const onBack = (view: StockView = 'chart') => {
    if (onStockView) { onStockView(view); return; }
    navigate(symbol ? { page: 'chart', symbol, ...(tf ? { tf } : {}) } : { page: 'chart' });
  };

  const retry = () => {
    if (!symbol) return;
    pendingRetry.current = symbol;
    setLoaded(null);
    setAttempt((n) => n + 1);
  };

  let body;
  if (!symbol) body = <PageState kind="empty" title="選擇一檔股票" message="用上方搜尋輸入代號或名稱，或從圖表頁按「財務」開啟。" />;
  else if (waitForIssuer && directoryUnavailable)
    body = <PageState kind="error" title="證券分類暫無法確認" message="無法確認是否為公司，暫不查詢公司財報。" onRetry={() => setDirectoryAttempt(n => n + 1)} />;
  else if (waitForIssuer)
    body = <div className="fin-loading" role="status">載入證券分類中…</div>;
  else if (fund) body = <PageState kind="empty" title="ETF 不適用公司財報" message="ETF 不適用單一公司的財報與本益比；請由 K 線查看基金價格。" />;
  else if (!key && !/^\d{4,6}[A-Z]?$/.test(symbol))
    body = <PageState kind="empty" title="沒有個股財報" message={`${symbol} 是指數或不支援的代號，指數沒有財報。`} />;
  else if (!result)
    body = (
      <div className="fin-loading" role="status" aria-label="載入財報中">
        <Skeleton height={64} />
        <Skeleton height={240} />
        <Skeleton height={240} />
      </div>
    );
  else if (result.status === 'missing')
    body = (
      <PageState kind="empty" title="財報資料尚未產生" message={gaps?.missingFile ?? `${result.message}排程每天更新，新加入的股票約需一兩天；指數、ETF 沒有財報。`} />
    );
  else if (!('data' in result))
    body = <PageState kind="error" title={result.status === 'invalid' ? '財報資料無法辨識' : '財報資料載入失敗'} message={result.message} onRetry={retry} />;
  else if (history && displayHistory && shownHistory && view && annualView && (!showQuarterly || quarterlyView)) {
    const overview = overviewPeriod(shownHistory, view, annualView);
    const issues = history.quality.issues;
    const splitEvents = history.split.events;
    const adrNote = adrEpsNote(history);
    const foreignOrdinaryEps = (history.foreignReporter || issues.includes('foreign-filer')) && usesOrdinaryEps(history, effectiveKind);
    const metricCard = (group: (typeof METRIC_GROUPS)[number]) => (
      <MetricCard
        key={group.id}
        group={group}
        history={shownHistory}
        view={view}
        metric={metricOf[group.id] ?? group.metrics.find((id) => view.metrics[id].window.some((i) => view.metrics[id].values[i] !== null)) ?? group.metrics[0]!}
        onMetric={(id) => setMetricOf((current) => ({ ...current, [group.id]: id }))}
        note={cardNote(group.id, issues, effectiveKind, foreignOrdinaryEps, addedUpNote(history, effectiveKind))}
        defaultOpen={OPEN_GROUPS.includes(group.id)}
        summary={cardSummaryLine(view, group.metrics, shownHistory.currency)}
      />
    );
    // An investment company files no sales, margins or cash-flow lines: one chart card, not five empty ones.
    const chartGroups = view.bdc ? [{ ...METRIC_GROUPS[0]!, title: '投資營運', metrics: [...BDC_METRIC_IDS] }] : METRIC_GROUPS;
    const leading = chartGroups.filter((group) => OPEN_GROUPS.includes(group.id));
    const folded = chartGroups.filter((group) => !OPEN_GROUPS.includes(group.id));
    const basisToggle = restating && (
      <EpsBasisToggle
            basis={epsBasis}
            label={restatedEpsLabel(displayHistory)}
            onBasis={(next) => {
              setEpsBasisChoice(next);
              writeEpsBasis(next);
            }}
          />
    );
    const currencyToggle = usdOffered && usdRates && (
      <CurrencyToggle
        currency={history.currency}
        usd={!!usdHistory}
        note={usdHistory ? usdNote(displayHistory, usdRates) : null}
        onUsd={(next) => {
          setUsdChoice(next);
          writeShowUsd(next);
        }}
      />
    );
    body = part === 'overview' ? (
      <>
        {currencyToggle}
        {halvesOnly ? <HalfYearStrip history={shownHistory} report={shownHalves!} /> : showQuarterly && quarterlyView && <QuarterStrip history={shownHistory} quarterly={quarterlyView} gaps={gaps} />}
        {basisToggle}
        <div className="fin-folds fin-folds-wide">
          <KeyMetrics history={shownHistory} view={overview} />
          {!view.bdc && <SummaryChips history={shownHistory} annual={annualView} current={overview} />}
        </div>
      </>
    ) : part === 'valuation' ? (
      <>
        <div className="fin-folds fin-folds-wide">
          <ConservativePeCard history={displayHistory} />
          <PeRiverCard history={displayHistory} defaultOpen />
        </div>
        <AnalystEpsCard key={`analyst-${displayHistory.symbol}`} history={displayHistory} />
      </>
    ) : showHalves ? (
      <>
        {currencyToggle}
        <HalfYearReport key={displayHistory.symbol} history={shownHistory} report={shownHalves!} mode={mode} statement={routeStatement} onStatement={onStatement} />
      </>
    ) : (
      <>
        {currencyToggle}
        {basisToggle}
        {mode === 'table' ? (
          <StatementTable history={shownHistory} filed={displayHistory} view={view} gaps={gaps} epsBasis={epsBasis} statement={routeStatement} onStatement={onStatement} />
        ) : (
          <>
            <SpanControl
              kind={effectiveKind}
              count={displayHistory[effectiveKind].end.length}
              span={span}
              onSpan={(next) => setSpans((current) => ({ ...current, [effectiveKind]: next }))}
            />
            <div className="fin-cards">{leading.map(metricCard)}</div>
          </>
        )}
        {effectiveKind === 'annual' && <EarlierYearsSections history={shownHistory} mode={mode} statement={routeStatement} onStatement={onStatement} />}
        {shownHalves && effectiveKind === 'quarterly' && <>
          <h2 className="fin-half-title">半年報 FY{shownHalves.periods[0]!.fy}–{shownHalves.periods.at(-1)!.fy}</h2>
          <HalfYearReport key={displayHistory.symbol} history={shownHistory} report={shownHalves} mode={mode} statement={routeStatement} onStatement={onStatement} />
        </>}
        {displayHistory.market === 'TW' && !displayHistory.foreignReporter && eligibleLegacySymbol(displayHistory.symbol, name) &&
          <TwLegacyIncome key={displayHistory.symbol} symbol={displayHistory.symbol} />}
        {mode === 'table' ? null : <div className="fin-folds">{folded.map(metricCard)}</div>}
        <FinancialNote className="fin-notes" label="資料來源與備註">
          <p className="fin-depth">{depthText(displayHistory, effectiveKind)}</p>
          <p>
            {provenanceText(displayHistory, effectiveKind)}
            {history.checkedAt ? ` · 資料更新日 ${formatDateTime(history.checkedAt, false)}` : ''}
            {' · 金額單位：'}<span data-testid="financials-currency">財報幣別：{history.currency}{usdHistory && '，目前換算成美元顯示'}</span>
          </p>
          {effectiveKind !== kind && !showHalves && <p className="fin-warn">這檔股票沒有{kind === 'annual' ? '年度' : '季度'}資料，先顯示{effectiveKind === 'annual' ? '年度' : '季度'}。</p>}
          {history.split.adjusted && splitEvents.length > 0 && (
            <p>
              已依股票分割還原 EPS 與股數：
              {splitEvents.map((event) => `${formatDateTime(event.date, false)}（${splitText(event.ratio)}）`).join('、')}
            </p>
          )}
          {twSplitNote(history) && <p>{twSplitNote(history)}</p>}
          {adrNote && <p>{adrNote}</p>}
          {foreignOrdinaryEps && <p>外國發行人：EPS 為每普通股，非每 ADR。</p>}
        </FinancialNote>
      </>
    );
  }

  return (
    <div className="financials-page">
      <FinancialsHeader
        key={symbol ?? ''}
        symbol={symbol}
        name={name}
        commonActions={symbol && <FinancialStockActions symbol={symbol} name={name} tf={tf} onBack={() => onBack()} onManage={onManageLists} />}
        history={history}
        kind={showHalves ? 'quarterly' : effectiveKind}
        halfYearly={halvesOnly}
        showQuarterly={showQuarterly}
        futuSymbol={symbol && key && !isTaiwanSymbol ? symbol.replace(/^([A-Z]+)-([A-Z])$/, '$1.$2') : null}
        mode={mode}
        part={symbol && !fund && (key || isTaiwanSymbol) ? part : null}
        onPart={onPart}
        localSymbols={localSymbols}
        homeListing={homeListing}
        onBack={onBack}
        onExit={onExit}
        stockViews={!!onStockView}
        onKind={onKind}
        onMode={onMode}
        onSymbol={onSymbol}
        onHomeListing={onHomeListing}
      />
      <div className="page financials-page-body">
        {result?.status === 'stale' && (
          <div className="fin-warn card" role="alert">
            <strong>財報更新失敗，沿用舊資料（{symbol}）。</strong> {result.message}
            <p>
              {result.data.generatedAt && `檔案產生時間：${formatDateTime(result.data.generatedAt)} · `}
              {result.data.checkedAt && `資料更新日：${formatDateTime(result.data.checkedAt, false)} · `}
              上次成功讀取：{formatDateTime(result.loadedAt / 1000)}
            </p>
            <button type="button" className="ghost-button" onClick={retry}>重試載入財報</button>
          </div>
        )}
        {symbol && key && part === 'overview' && <div className="fin-intro">
          <CompanyOverview key={`overview-${symbol}`} symbol={symbol} market={isTaiwanSymbol ? 'TW' : 'US'} />
          <StockDigestBanner symbol={symbol} />
        </div>}
        {body}
        {symbol && showTwCompanyReports && part === 'overview' && <MonthlyRevenueCard key={symbol} symbol={symbol} />}
        {history && displayHistory && part === 'valuation' && <PeerComparison key={`peers-${history.symbol}`} history={displayHistory} kind={effectiveKind} navigate={navigateWithView} />}
        <footer className="page-foot fin-foot">
          <FinancialNote label="資料限制與研究說明">
            <p>
              {showQuarterly
                ? '限制：Yahoo 只提供約 4 年年度、5–8 季季度財報，本站逐季累積、無法往回補（部分美股另以 SEC 申報補歷史，台股另以 FinMind〔源自公開資訊觀測站〕回溯至 2015 年）；比率由本頁依公式計算，可能與公司公告口徑不同；有息負債可能含租賃負債。'
                : '限制：缺少的財報欄位以「—」呈現；比率由本頁依所選期間計算，可能與公司公告口徑不同。'}
            </p>
            <p>僅供研究參考，非投資建議。</p>
          </FinancialNote>
        </footer>
      </div>
    </div>
  );
}

const trim = (value: number) => (Number.isInteger(value) ? String(value) : value.toFixed(2));
/** 4 → 「1 拆 4」; a reverse split 0.1 → 「10 併 1」. */
const splitText = (ratio: number) => (ratio >= 1 ? `1 拆 ${trim(ratio)}` : `${trim(1 / ratio)} 併 1`);
