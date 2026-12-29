import { stockDisplayName } from './format';
import {metric,orderRows,useColumns,MetricCell} from './MarketColumns';
import {useCompactLayout} from './useCompactLayout';
import {loadUniverse} from '../report/universe';
import type {GroupItem} from '../report/schema';
import {getPeFigures,screenerPeValue} from '../fundamentals/peFigures';
import { listSnapshot } from '../watchlists/listSnapshot';
import { useEffect, useId, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import type { OpenChartOptions } from '../app/Site';
import type { Route } from '../app/routes';
import { getLegacyDailyResult, getWatchlistDailyResult, searchStocks } from '../app/dataSources';
import { mergeArchiveDaily } from '../market-data/KlineArchive';
import type { Bar, Quote } from '../market-data/MarketDataProvider';
import { inRegularSession, isLiveSymbol, liveQuotes, mergeDailyBars } from '../market-data/LiveQuotes';
import { defaultMarketProxyUrl } from '../market-data/EdgeYahooProvider';
import { useLiveExtendedQuote } from './useLiveExtendedQuote';
import { ExtendedQuoteLine } from './ExtendedQuotes';
import { extendedWindowAt } from '../market-data/extendedMarketHours';
import { calendarDate, getMarketProfile, isIndexSymbol, sessionDate, unsupportedMainlandSymbol } from '../market-data/MarketProfile';
import { marketCalendar } from '../market-data/MarketCalendar';
import { indexZone } from '../market-data/foreignIndex';
import { worldAssetFor } from '../market-data/worldAssets';
import { watchlistDailyIsStale, watchlistMarketCutoff, watchlistQuoteStatus, type WatchlistMarketCutoff } from '../market-data/watchlistQuotePolicy';
import { fetchTrendingStocks, type TrendingStocksResult } from '../report/trendingStocks';
import { CloudRestoreNotice } from '../watchlists/CloudRestoreNotice';
import type { SavedWatchlist } from '../watchlists/model';
import { displayTicker, formatDateTime, formatPercent, formatPrice, toneClass } from './format';
import './watchlistBoard.css';
import { MonitorSignals } from './MonitorSignals';
import { monitorMembership } from '../report/monitorSignals';
import { loadFailureReason } from '../market-data/loadFailureReason';
import { isMarketLoginRequired, marketProxyAccess, type MarketAccessSnapshot } from '../market-data/marketProxyAccess';
import { MarketLoginPrompt } from './MarketLogin';
import { WatchlistDetailTable } from './WatchlistDetailTable';
import { WatchlistSessionSpark } from './WatchlistSessionSpark';
import { StockChartList } from './StockChartList';
import type { ParameterStock } from '../cloud/settingsApi';
import { usePageActive } from '../app/pageActivity';
import { chartList } from '../app/listContext';

export type BoardTab = 'list' | 'trending' | 'signals';
interface BoardRow {
  symbol: string;
  name: string;
  item?:GroupItem; pe?:number|null; mode?:string; shares?:boolean;
}

const FIRST_ROWS = 20;
const SPARK_BARS = 126;

// Static markup and the first hydration pass have no browser account. Never
// reuse a process-global client token or quota status when rendering a row.
const INITIAL_MARKET_ACCESS: Readonly<MarketAccessSnapshot> = Object.freeze({ status: 'pending' });
const serverMarketAccess = () => INITIAL_MARKET_ACCESS;

/**
 * Read-only rows of a saved list: the last recorded result (manual lists keep their own order).
 * Never evaluates or visits the list, so the 新入選／出榜 baseline below is untouched.
 */
export function savedListRows(list: SavedWatchlist | undefined): BoardRow[] {
  if (!list) return [];
  const members = listSnapshot(list)?.members ?? [];
  if (list.kind !== 'manual') return members;
  const names = new Map(members.map((member) => [member.symbol, member.name]));
  return list.symbols.map((symbol) => ({ symbol, name: names.get(symbol) ?? symbol }));
}

/** Last close, change vs the previous session and a short closing-price path. */
export function rowQuote(bars: readonly Bar[]) {
  const last = bars.at(-1),
    previous = bars.at(-2);
  const changePct = last && previous && previous.close > 0 ? (last.close / previous.close - 1) * 100 : null;
  const closes = bars.slice(-SPARK_BARS).map((bar) => bar.close);
  const low = Math.min(...closes),
    high = Math.max(...closes);
  const points = closes.length > 1
    ? closes.map((close, i) => `${((i / (closes.length - 1)) * 72).toFixed(1)},${(22 - (high > low ? (close - low) / (high - low) : 0.5) * 20).toFixed(1)}`).join(' ')
    : '';
  return { close: last?.close ?? null, changePct, time: last?.time ?? null, points, trend: closes.length > 1 ? closes.at(-1)! - closes[0]! : null };
}

/**
 * `near`: the row has come near the viewport once (starts the bar request; long lists stay cheap).
 * `visible`: it is near the viewport now (only those rows take part in the live refresh).
 */
function useNear<T extends Element>() {
  const ref = useRef<T>(null);
  const [near, setNear] = useState(false);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    if (typeof IntersectionObserver === 'undefined') {
      setNear(true);
      setVisible(true);
      return;
    }
    const nearObserver = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { setNear(true); nearObserver.disconnect(); }
    }, { rootMargin: '200px' });
    const visibleObserver = new IntersectionObserver(entries => setVisible(entries.some(entry => entry.isIntersecting)));
    nearObserver.observe(element);
    visibleObserver.observe(element);
    return () => { nearObserver.disconnect(); visibleObserver.disconnect(); };
  }, []);
  return { ref, near, visible };
}

function supportsBoardExtended(symbol: string) {
  return getMarketProfile(symbol).market === 'US' && !isIndexSymbol(symbol) && !worldAssetFor(symbol) && isLiveSymbol(symbol);
}

type QuoteRowProps = { extendedLoginNote: string | null; row: BoardRow; onOpen: (row: BoardRow) => void; onLoginRequired?: () => void;
  calendarPending: boolean; cutoff?: WatchlistMarketCutoff };
function QuoteRow(props: QuoteRowProps) {
  if (unsupportedMainlandSymbol(props.row.symbol)) return <li><span className="wb-row">
    <span className="wb-name"><b>{props.row.symbol}</b><small>陸股個股不支援</small></span>
  </span></li>;
  return <SupportedQuoteRow {...props} />;
}
function SupportedQuoteRow({ row, onOpen, onLoginRequired, calendarPending, cutoff, extendedLoginNote }: QuoteRowProps) {
  const { ref, near, visible } = useNear<HTMLLIElement>();
  const [bars, setBars] = useState<readonly Bar[] | null>(null);
  const barsRef = useRef<readonly Bar[] | null>(null);
  const alive = useRef(true), replacementPending = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const fromArchive = useRef(false);
  const archivedThrough = useRef<string | undefined>(undefined);
  const [historyNote, setHistoryNote] = useState('近 6 個月');
  const replaceSplitHistory = () => {
    fromArchive.current = false;
    setHistoryNote('近 6 個月 · 封存價格差異超過 2%，整段改用 Yahoo');
    if (replacementPending.current) return;
    replacementPending.current = true;
    void getLegacyDailyResult(row.symbol).then(result => {
      if (!alive.current) return;
      const next = mergeDailyBars(result.bars, barsRef.current ?? []).slice(-126);
      barsRef.current = next; setBars(next);
    }).catch(() => { if (alive.current) setHistoryNote('封存價格差異超過 2%，暫顯示較短的 Yahoo 範圍；較長歷史暫時無法取得'); });
  };
  const [regularQuote, setRegularQuote] = useState<Quote>();
  // Until the first live price arrives, the row shows the report's last close faded, not as current.
  const [liveSettled, setLiveSettled] = useState(false);
  const [dailyBar, setDailyBar] = useState<Pick<Bar, 'time' | 'close'>>();
  const [historyQuote, setHistoryQuote] = useState<Quote>();
  const [resolvedName, setResolvedName] = useState<{ symbol: string; name: string }>();
  useEffect(() => {
    if (!near || row.name !== row.symbol) return;
    let live = true;
    void searchStocks(row.symbol, 20, { includeTaiwanFunds: true }).then(entries => {
      const entry = entries.find(item => item.symbol === row.symbol);
      if (live && entry) setResolvedName({ symbol: row.symbol, name: entry.name });
    }).catch(() => undefined);
    return () => { live = false; };
  }, [near, row.symbol, row.name]);
  const [failure, setFailure] = useState<string | null>(null);
  useEffect(() => {
    if (!near) return;
    let live = true;
    getWatchlistDailyResult(row.symbol).then(
      (result) => { if (live) {
        fromArchive.current = !!result.archive;
        setHistoryQuote(result.quote);
        archivedThrough.current = result.archive?.lastDate;
        const current = barsRef.current;
        const merged = result.archive && current ? mergeArchiveDaily(result.bars, current.slice(-30), row.symbol) : null;
        const next = merged?.bars ?? (current ? mergeDailyBars(result.bars, current.slice(-30)) : result.bars);
        barsRef.current = next; setBars(next);
        setHistoryNote(result.archive ? '近 6 個月 · GitHub 永久封存' : '近 6 個月 · Yahoo／原資料來源');
        if (merged?.splitMismatch) replaceSplitHistory();
        setFailure(result.bars.length ? null : '來源沒有有效的日 K 資料');
      } },
      (error: unknown) => { if (live) {
        setFailure(loadFailureReason(error));
        if (isMarketLoginRequired(error)) onLoginRequired?.();
      } },
    );
    return () => {
      live = false;
    };
  }, [near, row.symbol]);
  // While on screen: a fresh price right away, then once a minute during the session.
  // A hidden kept page takes no part in the live refresh.
  const pageActive = usePageActive();
  const live = visible && pageActive;
  useEffect(() => {
    if (!live) return;
    return liveQuotes().subscribe(row.symbol, (value) =>
      { setFailure(null); setLiveSettled(true); setRegularQuote(value.quote); setDailyBar(value.bars.at(-1));
        const current = barsRef.current;
        const merged = current && fromArchive.current ? mergeArchiveDaily(current, value.bars, row.symbol, archivedThrough.current) : null;
        const next = (merged?.bars ?? (current ? mergeDailyBars(current, value.bars) : value.bars)).slice(-126);
        barsRef.current = next; setBars(next);
        if (merged?.splitMismatch) replaceSplitHistory();
      });
  }, [live, row.symbol]);
  useEffect(() => {
    if (!live || liveSettled) return;
    const timer = setTimeout(() => setLiveSettled(true), 8000);
    return () => clearTimeout(timer);
  }, [live, liveSettled]);
  const awaitingLive = live && !liveSettled && !failure;
  const cachedQuote = Array.isArray(bars) ? rowQuote(bars) : null;
  const profile = getMarketProfile(row.symbol);
  const supportsExtended = supportsBoardExtended(row.symbol);
  const access = useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot, serverMarketAccess);
  const extended = useLiveExtendedQuote(row.symbol, live && supportsExtended && access.status === 'ready' && !!defaultMarketProxyUrl(), 'board');
  const cachedDay = cachedQuote?.time == null ? null : calendarDate(cachedQuote.time, profile);
  const hidingOldDaily = calendarPending || watchlistDailyIsStale(cachedDay, cutoff);
  const quote = hidingOldDaily ? null : cachedQuote;
  const quoteDay = hidingOldDaily ? null : cachedDay;
  const waitingForQuote = awaitingLive || (hidingOldDaily && !failure);
  const quoteDayId = useId(), sparkId = useId();
  const ticker = displayTicker(row.symbol);
  const rawName = row.name !== row.symbol ? row.name : resolvedName?.symbol === row.symbol ? resolvedName.name : null;
  const fullName = rawName ? stockDisplayName(row.symbol, rawName) : null;
  const tone = toneClass(quote?.changePct);
  return (
    <li ref={ref}>
      <a
        className="wb-row"
        title={'日漲跌比對：' + historyNote}
        data-quote-history-window="6mo"
        href={`?page=chart&symbol=${encodeURIComponent(row.symbol)}`}
        aria-describedby={quoteDay ? `${quoteDayId} ${sparkId}` : sparkId}
        aria-label={`${fullName ? `${fullName} ${ticker}` : ticker} 行情，開啟個股${supportsExtended && extendedLoginNote ? `；${extendedLoginNote}` : ''}`}
        onClick={(event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          onOpen(row);
        }}
      >
        <span className="wb-name">
          <b>{ticker}</b>
          {fullName && <small title={fullName}>{fullName}</small>}
        </span>
        <WatchlistSessionSpark symbol={row.symbol} active={live} history={quote} quote={regularQuote} dailyBar={dailyBar} descriptionId={sparkId} change={quote?.changePct}/>
        <span className={waitingForQuote ? 'wb-quote wb-quote-pending' : 'wb-quote'} aria-busy={waitingForQuote || undefined}
          title={hidingOldDaily ? '等待較新的日線資料' : awaitingLive ? '更新最新報價中，暫時顯示上一筆日線' : undefined}>
          {hidingOldDaily ? <b className="wb-quote-skeleton" aria-label="等待較新的日線資料">—</b> : <b>{formatPrice(quote?.close)}</b>}
          <span className="wb-quote-detail">
            {quoteDay && <time id={quoteDayId} className="wb-quote-date" dateTime={quoteDay} title={`日線日期 ${quoteDay}`}>日線 {quoteDay.slice(5).replace('-', '/')}</time>}
            <small className={`wb-change ${tone}`}>
              {failure && !bars ? '載入失敗' : quote?.changePct == null ? '…' : `${tone === 'up' ? '▲ ' : tone === 'down' ? '▼ ' : ''}${formatPercent(quote.changePct).replace(/^[+-]/, '')}`}
            </small>
          </span>
          {supportsExtended && !calendarPending && <ExtendedQuoteLine symbol={row.symbol} live={extended} signedOut={access.status === 'signed-out'} quote={regularQuote} dailyDate={quoteDay} closeQuotes={[historyQuote]} notBefore={cutoff?.lastCompletedClose} active={live} compact />}
          {failure && <small className="wb-error" role="status">{failure}</small>}
        </span>
        {row.mode && <>
          <MetricCell item={row.item} column="volume" shares={row.shares}/>
          {row.mode!=='fundamental' && <><MetricCell item={row.item} column="ratio"/><MetricCell item={row.item} column="ma"/></>}
          {row.mode!=='technical' && <span className="market-number">{row.pe?.toFixed(2)??'—'}</span>}
        </>}
      </a>
    </li>
  );
}

/** Choose a print only from the visible board source; an empty board cannot borrow another market's status. */
export function latestBoardQuote(quotes: readonly (Quote | undefined)[]): Quote | undefined {
  return quotes.reduce<Quote | undefined>((latest, quote) =>
    quote && (!latest || quote.asOf > latest.asOf) ? quote : latest, undefined);
}

/** Receive time of the latest live batch, while this board is mounted. */
function useLiveUpdatedAt(): number {
  const [at, setAt] = useState(() => liveQuotes().lastUpdatedAt);
  useEffect(() => liveQuotes().onUpdate(setAt), []);
  return at;
}

function useTrending(wanted: boolean) {
  const [state, setState] = useState<TrendingStocksResult>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!wanted) return;
    const abort = new AbortController();
    setState(undefined);
    void fetchTrendingStocks(abort.signal).then((result) => !abort.signal.aborted && setState(result));
    return () => abort.abort();
  }, [wanted, attempt]);
  return { state, retry: () => setAttempt((n) => n + 1) };
}

/**
 * 自選 home: a quote board (saved list / LINE 熱門 / monitor signals with daily change and a
 * short path) above list management. Quotes never write to storage; cloud restore is an explicit action.
 */
export function WatchlistBoard({ actionsOpen, onCreate, viewSwitch, holdingsActive = false, onShowLists, onSourceChange, list, lists, parameters, parametersReady, parameterError, onSelectList, openChart, navigate }: {
  actionsOpen?: boolean;
  holdingsActive?: boolean;
  onShowLists?: () => void;
  onCreate: () => void;
  onSourceChange?: (source: BoardTab) => void;
  viewSwitch?: ReactNode;
  parameters: readonly ParameterStock[];
  parametersReady: boolean;
  parameterError?: string | null;
  list: SavedWatchlist | undefined;
  lists: readonly SavedWatchlist[];
  onSelectList: (id: string) => void;
  openChart: (options: OpenChartOptions) => void;
  navigate: (route: Route) => void;
}) {
  const hasLists = lists.length > 0;
  const [tab, setTab] = useState<BoardTab>(hasLists ? 'list' : 'trending');
  useEffect(() => { onSourceChange?.(tab); }, [tab, onSourceChange]);
  const [expanded, setExpanded] = useState(false);
  const [charts, setCharts] = useState(false);
  const [details, setDetails] = useState(false);
  // A row without static data needs a LINE login; one prompt for the board (rows are links).
  const [loginRequired, setLoginRequired] = useState(false);
  const chooseTab = (key: BoardTab) => { onShowLists?.(); setTab(key); };
  const { state: trending, retry } = useTrending(!holdingsActive && tab === 'trending');
  const liveAt = useLiveUpdatedAt();
  // The shared gate handles both a guest blocked before any request and a
  // previously valid token rejected by the live batch (401). Archives can still succeed.
  const access = useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot, serverMarketAccess);
  const pageActive = usePageActive();
  const [checkedCalendar, setCheckedCalendar] = useState<string>();
  const [extendedMode, setExtendedMode] = useState(() => extendedWindowAt(Date.now() / 1000)?.mode);
  const now = Date.now();
  useEffect(() => {
    if (!pageActive || holdingsActive || tab === 'signals') return;
    let mounted = true;
    let validatedKey: string | undefined;
    const refresh = () => {
      if (document.hidden) return;
      const time = Date.now();
      setExtendedMode(extendedWindowAt(time / 1000)?.mode);
      const key = [getMarketProfile('2330.TW'), getMarketProfile()].map(profile => sessionDate(time / 1000, profile)).join('|');
      if (validatedKey === key && marketCalendar.validThrough) return;
      void marketCalendar.ensure(time).then(() => {
        if (mounted) { validatedKey = key; setCheckedCalendar(key); setExtendedMode(extendedWindowAt(Date.now() / 1000)?.mode); }
      });
    };
    refresh();
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    const timer = setInterval(refresh, 60_000);
    return () => {
      mounted = false;
      clearInterval(timer);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [pageActive, holdingsActive, tab]);
  // A date boundary must not discard an already rendered row while the calendar refreshes.
  const calendarPending = !checkedCalendar;
  const cutoffs = {
    TW: watchlistMarketCutoff('TW', now),
    US: watchlistMarketCutoff('US', now),
  };
  useEffect(() => { setExpanded(false); setCharts(false); setDetails(false); setLoginRequired(false); }, [tab, list?.id]);
  // The first saved list becomes the default source.
  useEffect(() => {
    if (hasLists) setTab('list');
  }, [hasLists]);

  const rows: BoardRow[] = tab === 'list'
    ? savedListRows(list)
    : trending?.status === 'ok'
        ? trending.data.symbols.map((symbol) => ({ symbol, name: symbol }))
        : [];
  const compact=useCompactLayout();
  const [mode,setMode]=useState('default');
  const columns=useColumns();
  const [facts,setFacts]=useState(new Map<string,{item:GroupItem,pe:number|null}>());
  const symbols=compact||charts||details?'':rows.map(r=>r.symbol).join(',');
  useEffect(()=>{
    if(!symbols)return;
    let active=true;
    void loadUniverse().then(async data=>{
      if(!active||data.status!=='ok')return;
      const wanted=new Set(symbols.split(','));
      const items=Object.values(data.universe.markets).flatMap(m=>m?.items??[]).filter(i=>wanted.has(i.symbol));
      const entries=await Promise.all(items.map(async item=>[item.symbol,{item,pe:screenerPeValue(await getPeFigures(item.symbol,item.close))}] as const));
      if(active)setFacts(new Map(entries));
    });
    return ()=>{active=false};
  },[symbols]);
  const shares=rows.some(r=>getMarketProfile(r.symbol).market==='US');
  const ordered=compact?rows:orderRows(rows.map(r=>({...r,mode,shares,...facts.get(r.symbol)})),columns.sort,(r,k)=>
    k==='price'?liveQuotes().latest(r.symbol)?.quote?.price??r.item?.close:metric(r.item,k,r.pe));
  const shown = expanded ? ordered : ordered.slice(0, FIRST_ROWS);
  const extendedLoginNote = access.status === 'signed-out' && !calendarPending && extendedMode && shown.some(row => supportsBoardExtended(row.symbol))
    ? `${extendedMode === 'pre' ? '盤前' : '盤後'}價需登入才會即時更新` : null;
  const latestQuote = latestBoardQuote(shown.map(row => liveQuotes().latest(row.symbol)?.quote));
  const statusSymbol = latestQuote?.symbol ?? shown[0]?.symbol;
  const inSession = !!statusSymbol && inRegularSession(getMarketProfile(statusSymbol), now, 0);
  const liveNeedsLogin = inSession && access.status === 'signed-out' && !!defaultMarketProxyUrl() && isLiveSymbol(statusSymbol);
  const quoteUpdatedAt = latestQuote?.retrievedAt ? latestQuote.retrievedAt * 1000 : liveAt;
  const lastDailyBar = statusSymbol ? liveQuotes().latest(statusSymbol)?.bars.at(-1) : undefined;
  const inlineRestore = tab === 'list' && !hasLists;
  const listDate = list && tab === 'list' ? listSnapshot(list)?.date : undefined;
  // The chart's previous/next walks every row of this source (not only the first 20 shown).
  const sourceName = tab === 'list' ? list?.name ?? '我的清單' : 'LINE 熱門美股';
  const listContext = chartList(sourceName, ordered);
  const openFromList = (options: OpenChartOptions) => openChart({ ...options, list: listContext });
  const open = (row: BoardRow) => openFromList({ symbol: row.symbol, ...(row.name !== row.symbol ? { name: row.name } : {}) });

  let empty: ReactNode = null;
  if (!rows.length)
    empty = tab === 'list'
      ? hasLists
        ? <p>這份清單還沒有入選股票；下方「清單追蹤結果」載入後會自動更新。</p>
        : <EmptyWatchlist onCreate={onCreate} navigate={navigate}/>
      : trending?.status === 'error'
          ? <><p>{trending.message}</p><button type="button" className="ghost-button" onClick={retry}>重試</button></>
          : <p>載入 LINE 熱門美股…</p>;

  return (<>
    {!holdingsActive && tab !== 'signals' && !inlineRestore && <CloudRestoreNotice />}
    <section inert={actionsOpen} aria-hidden={actionsOpen || undefined} className="watchlist-board" data-holdings-active={holdingsActive || undefined} aria-label="自選行情">
      <div className="wb-toolbar">{!holdingsActive && <div className="wb-tabs" role="group" aria-label="行情來源">
        {([['list', '我的清單'], ['trending', 'LINE 熱門'], ['signals', '突破訊號']] as const).map(([key, label]) => (
          <button key={key} type="button" aria-pressed={!holdingsActive && tab === key} className={!holdingsActive && tab === key ? 'active' : ''} onClick={() => {
            chooseTab(key);
            if (key === 'list' && lists[0] && list?.id !== lists[0].id) onSelectList(lists[0].id);
          }}>{label}</button>
        ))}
      </div>}{viewSwitch}
      </div>
      {!holdingsActive && (tab === 'signals' ? <MonitorSignals openChart={openChart} navigate={navigate} membership={monitorMembership(parameters, parametersReady, parameterError)} /> : <>
      <div className="wb-list-toolbar">
      {tab === 'list' && hasLists && <div className="wb-list-picker" role="group" aria-label="我的自選清單">
        <label><span className="sr-only">自選清單</span><select aria-label="選擇自選清單" value={list?.id ?? lists[0]!.id} onChange={event => onSelectList(event.target.value)}>
          {lists.map(entry => <option key={entry.id} value={entry.id}>{entry.name}（{entry.market === 'TW' ? '台股' : '美股'}）</option>)}
        </select></label>
      </div>}
      {!compact && !charts && !details && rows.length > 0 && <label className="wb-columns">欄位 <select aria-label="自選欄位" value={mode} onChange={e=>{setMode(e.target.value);columns.reset()}}>
              <option value="default">預設</option><option value="technical">技術</option><option value="fundamental">基本面</option></select></label>}
      {rows.length > 0 && <button type="button" className="ghost-button wb-detail-toggle" aria-label={details ? '返回簡易行情' : '開啟行情明細'} aria-pressed={details} onClick={() => {setCharts(false); setDetails(v=>!v);}}>{details ? '簡易' : '明細'}</button>}
      {rows.length > 0 && <button type="button" className="ghost-button wb-chart-toggle" aria-label={charts ? '返回行情清單' : `連續看全部股票圖表（${rows.length} 檔）`} title={charts ? '返回行情清單' : `連續看全部股票圖表（${rows.length} 檔）`} aria-pressed={charts} onClick={() => {setDetails(false); setCharts(value => !value);}}>
        {charts ? '清單' : '圖表'}
      </button>}
      {statusSymbol && quoteUpdatedAt > 0 && <time className="wb-live-time" data-testid="board-live-time" dateTime={new Date(quoteUpdatedAt).toISOString()}>{watchlistQuoteStatus(statusSymbol, latestQuote, lastDailyBar, quoteUpdatedAt, now)}</time>}
      </div>
      <p className="wb-caption">
        <span>{tab === 'list' ? list ? `清單：${list.name}` : '我的清單' : 'LINE 熱門美股'}</span>
        <span>{listDate ? `名單日 ${formatDateTime(listDate, false)} · ` : ''}{statusSymbol ? (inSession ? (liveNeedsLogin ? '登入後盤中每分鐘更新' : '盤中每分鐘更新') : '收盤後顯示收盤價') : '依清單市場顯示行情'}</span>
      </p>
      {charts && parameterError && <p role="status">{parameterError}</p>}
      {!charts && !empty && (liveNeedsLogin || (loginRequired && access.status === 'signed-out')) && <div className="wb-login"><MarketLoginPrompt compact /></div>}
      {empty ? <div className="wb-empty"><div role="status">{empty}</div>{inlineRestore && <CloudRestoreNotice inline />}</div> : charts ? <StockChartList key={`${tab}:${list?.id ?? ''}`} rows={rows}
        parameters={parameters} groupPeriods={tab === 'list' ? list?.maList : undefined} openChart={openFromList} /> : details ? <WatchlistDetailTable rows={shown} onOpen={open} /> : (
        <div className={compact?undefined:'wb-grid '+mode}>
          <small className="wb-list-notes">預設走勢：近半年日線{extendedLoginNote && ` · ${extendedLoginNote}`}</small>
          {!compact && <>
            <div className="market-head" role="row">{columns.headers(mode==='default'?['symbol','trend','price','volume','ratio','ma','pe']:mode==='technical'?['symbol','trend','price','volume','ratio','ma']:['symbol','trend','price','volume','pe'],shares)}</div>
          </>}
        <ul className="wb-rows" aria-label="自選行情列表">
          {shown.map((row) => <QuoteRow key={row.symbol} row={row} extendedLoginNote={extendedLoginNote} onOpen={open} calendarPending={calendarPending} cutoff={indexZone(row.symbol) || worldAssetFor(row.symbol) ? undefined : cutoffs[getMarketProfile(row.symbol).market]} onLoginRequired={() => setLoginRequired(true)} />)}
        </ul></div>
      )}
      {!charts && rows.length > shown.length && (
        <button type="button" className="text-button wb-more" onClick={() => setExpanded(true)}>顯示全部 {rows.length} 檔</button>
      )}
      </>)}
    </section>
  </>);
}

export function EmptyWatchlist({onCreate,navigate}:{onCreate:()=>void;navigate:(route:Route)=>void}){
  return <><p>這台裝置還沒有自選清單。可以到選股頁用篩選條件建立，或建立手動清單。</p>
          <button type="button" className="ghost-button" onClick={() => navigate({ page: 'screener' })}>到選股建立清單</button> <button type="button" className="primary-button" onClick={onCreate}>建立手動清單</button></>;
}
