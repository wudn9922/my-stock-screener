import { backupAvailability } from '../watchlists/backupDomains';
import {categories,downloadBackup,parseBackup,restoreBackup,type Category} from '../watchlists/backup';
import { MarketReportDates } from '../ui/PreviousReportDate';
import { loadChartPatterns } from '../report/chartPatterns';
import { loadForeignRanking } from '../report/foreignRanking';
import { loadInsiderBuys } from '../report/insiderBuys';
import { loadMonthlyRevenue } from '../report/monthlyRevenue';
import { DataFacts, DisplaySettings } from '../ui/DisplaySettings';
import { rememberConsoleListScroll } from '../app/consoleListScroll';
import { InstallPanel } from '../pwa/InstallPanel';
import { PushPanel } from '../push/PushPanel';
import { webPushEnabled } from '../push/pushConfig';
import { AppUpdate } from '../pwa/AppUpdate';
import { DataHealthPanel } from '../ui/DataHealthPanel';
import { StorageModeNotice } from '../ui/StorageModeNotice';
import { MeColorRow, MeGroup, MeRow, MeSubview, CONSOLE_VIEW_TITLES } from '../ui/MeHome';
import { useCompactLayout } from '../ui/useCompactLayout';
import { serializeRoute, type ConsoleView, type Route } from '../app/routes';
import { DataStatusPanel } from '../ui/DataStatusPanel';
import { WatchlistBoard, type BoardTab } from '../ui/WatchlistBoard';
import { UpcomingEventsCard } from '../ui/UpcomingEventsCard';
import { WatchlistChanges } from '../ui/WatchlistChanges';
import { explainWatchlistChanges, type WatchlistChangeReasons } from '../watchlists/reasons';
import { HelpDisclosure } from '../ui/HelpDisclosure';
import { lazy, Suspense, useEffect, useRef, useState, useSyncExternalStore, type FormEvent } from 'react';
import type { PageProps } from './pageProps';
import { SecRadar } from '../ui/research/SecRadar';
import { ParameterConsole } from '../ui/ParameterConsole';
import { symbolMarket } from '../lists/unifiedLists';
import { useKnownCustomGroupCount } from '../lists/listActions';
import { getChartStore } from '../app/chartStore';
import { ListManager } from '../ui/ListManager';
import { watchlistStore } from '../watchlists/store';
import { createWatchlist, evaluateWatchlist, visitWatchlist, watchlistSchema, type WatchlistDocument, type WatchlistVisit } from '../watchlists/model';
import { refreshCloudWatchlist, type CloudWatchlist } from '../watchlists/cloud';
import { cloudRestoreSession, cloudRowName, importCloudWatchlists } from '../watchlists/restore';
import { watchlistCloudSync } from '../watchlists/sync';
import { activeChips, countFilters, needsGrowth, parseFilters } from './screenerFilters';
import { loadUniverse, UNIVERSE_GROUP_KEYS, universeMarketOf } from '../report/universe';

import {
  FIXED_PARAMETER_GROUPS,
  parameterStorageMessage,
  parseMovingAverages,
  settingsApi,
  type ParameterGroup,
  type ParameterStock,
} from '../cloud/settingsApi';
import { FixedStockParameters } from '../ui/FixedStockParameters';
import { formatDateTime, displayTicker } from '../ui/format';
import type { GroupItem } from '../report/schema';
import '../ui/research.css';
import { accessState } from '../auth/access';
import { canPersist } from '../auth/storage';

import { getDailyBars, getScreenerPeFigures, resolveTaiwanCodes } from '../app/dataSources';
import { loadScreenerFixedMAs } from './screenerFixedMAs';
import { HoldingsPanel } from '../holdings/HoldingsPanel';
import { getStorageContextKey } from '../auth/storage';
import { useDialogFocus } from '../ui/useDialogFocus';
import { useStockParameters } from '../cloud/useStockParameters';
import { parameterTickerKey, stockParameterMap, stockParameterConsoleRows } from '../cloud/stockParameters';
import { loadPeRiverFile } from '../fundamentals/peRiverRank';
import { usePageActive, useWhileActive } from '../app/pageActivity';
import { chartList } from '../app/listContext';
import { watchlistActionsRequest } from '../app/watchlistActionsRequest';

const StorageAdminPanel = lazy(() => import('../ui/StorageAdminPanel').then(module => ({ default: module.StorageAdminPanel })));
function StorageAdminSection() {
  return <Suspense fallback={<p role="status">正在載入管理設定…</p>}><StorageAdminPanel /></Suspense>;
}

type CloudList = CloudWatchlist;

function useBackupFavorites(enabled: boolean) {
  // Initializing the chart also starts cloud drawing sync. Read only the
  // local copy on a cold open; a live store always wins once ready.
  const chart = getChartStore();
  const snapshot = useSyncExternalStore(chart.subscribe, chart.getSnapshot);
  const [local, setLocal] = useState<{ chart: typeof chart; count: number }>();
  useEffect(() => {
    if (!enabled || snapshot.ready) return;
    let current = true;
    void chart.storage.load().then(({ app }) => {
      if (current) setLocal({ chart, count: app.watchlist.length });
    }).catch(() => { /* Unknown is not an empty watchlist. */ });
    return () => { current = false; };
  }, [chart, enabled, snapshot.ready]);
  return snapshot.ready ? (snapshot.storageError ? undefined : snapshot.app.watchlist.length)
    : local?.chart === chart ? local.count : undefined;
}

function BackupCounts({ document: { lists }, favorites, custom, stocks, compact = false }: {
  document: WatchlistDocument; favorites?: number; custom?: number; stocks?: number; compact?: boolean;
}) {
  // As in buildUnifiedLists, the favourites card itself counts as one list.
  const total = custom === undefined || favorites === undefined ? undefined
    : lists.length + Object.keys(FIXED_PARAMETER_GROUPS).length + custom + 1;
  const manual = lists.filter(list => list.kind === 'manual').length;
  const conditions = lists.reduce((sum, list) => sum + countFilters(parseFilters(list.filters)), 0);
  if (compact) return <>{total === undefined ? `備份清單 ${lists.length}` : `清單 ${total}`}・收藏 {favorites ?? '—'}・條件 {conditions}</>;
  return <>
    <p>{total !== undefined && `清單頁共 ${total} 份。`}圖表收藏 {favorites ?? '—'} 檔、分組與個股均線都包含在備份中。</p>
    <ul aria-label="匯出備份內容">
      <li>備份清單 {lists.length} 份（手動 {manual} 份、條件清單 {lists.length - manual} 份）</li>
      <li>篩選條件 {conditions} 個</li>
      <li>圖表收藏 {favorites ?? '—'} 檔</li>
      <li>自訂分組 {custom ?? '—'} 組</li>
      <li>個股均線記錄 {stocks ?? '—'} 筆</li>
    </ul>
  </>;
}

export default function ConsolePage({ report, navigate, openChart, list: requested, section = 'settings', view }: PageProps & {
  list?: string;
  section?: 'lists' | 'settings';
  /** Validated 我的 sub-view, shared by compact links and desktop tabs. */
  view?: ConsoleView;
}) {
  const active = usePageActive();
  const compact = useCompactLayout();
  const me = section === 'settings' && compact;
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const cloudAllowed = access.storageMode === 'cloud';
  const store = watchlistStore();
  const sync = watchlistCloudSync(store);
  const { document, error: storageError } = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const selected = document.lists.find((entry) => entry.id === requested) ?? document.lists[0];
  const cachedGroupCount = useKnownCustomGroupCount();
  const backupActive = active && section === 'settings' && (!view || view === 'backup');
  const favoriteCount = useBackupFavorites(backupActive);
  const [boardSource, setBoardSource] = useState<BoardTab>();
  const [listsView, setListsView] = useState<'lists' | 'holdings'>('lists');
  // Desktop and compact layouts share the existing sub-view URLs. Do not shadow
  // browser history in component state: a reload, shared link and Back must agree.
  const settingsTab = view === 'lists' ? 'manage'
    : view === 'app' || view === 'notifications' ? 'display'
    : view === 'status' || view === 'backup' || (view === 'admin' && access.isAdmin) ? view : 'parameters';
  const tab = section === 'lists' ? listsView : settingsTab;
  const [visit, setVisit] = useState<(WatchlistVisit & { reasons?: WatchlistChangeReasons }) | null>(null);
  const [error, setError] = useState<string | null>(null);
  const blockedAdmin = section === 'settings' && view === 'admin' && !access.isAdmin;
  const [adminNotice, setAdminNotice] = useState(false);
  useEffect(() => {
    if (!active || !blockedAdmin || !access.settled) return;
    setAdminNotice(true);
    navigate({ page: 'console' }, { replace: true });
  }, [access.settled, active, blockedAdmin, navigate]);
  const [loading, setLoading] = useState(false);
  const [visibleCount, setVisibleCount] = useState(100);
  const [attempt, setAttempt] = useState(0);
  const [cloudBusy, setCloudBusy] = useState(false);
  const [cloudMessage, setCloudMessage] = useState('');
  const context = getStorageContextKey();
  const [backupGroups, setBackupGroups] = useState<{ context: string; count?: number; failed?: true }>();
  const [loadedCloud, setLoadedCloud] = useState<{ context: string; rows: CloudList[] } | null>(null);
  const cloudLists = loadedCloud?.context === context ? loadedCloud.rows : [];
  const [creating, setCreating] = useState(false);
  const [actionsOpen, setActionsOpen] = useState(false);
  const pendingActions = useSyncExternalStore(watchlistActionsRequest.subscribe, watchlistActionsRequest.getSnapshot);
  useDialogFocus(actionsOpen, 'watchlist-actions');
  useEffect(() => {
    if (!actionsOpen) return;
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') { event.preventDefault(); setActionsOpen(false); } };
    globalThis.document.addEventListener('keydown', close);
    return () => globalThis.document.removeEventListener('keydown', close);
  }, [actionsOpen]);
  useEffect(() => {
    if (section !== 'lists' || !pendingActions) return;
    setActionsOpen(true);
    watchlistActionsRequest.consume();
  }, [section, pendingActions]);
  const [name, setName] = useState('');
  const [manual, setManual] = useState('');
  const [market, setMarket] = useState<'TW' | 'US'>('TW');
  const [renaming, setRenaming] = useState('');
  const imported = useRef<HTMLInputElement>(null);
  const [editingStock, setEditingStock] = useState<string | null>(null);
  // The app may render temporarily as a guest while the cloud account is resolving.
  const stockParameters = useStockParameters(access.settled);
  useEffect(() => {
    // Opening the backup itself shows actual payload sizes; the Me summary remains passive.
    if (!backupActive || view !== 'backup' || !access.settled || !canPersist() || cachedGroupCount !== undefined) return;
    const cancel = new AbortController();
    void settingsApi<ParameterGroup[]>('groups.list', {}, cancel.signal).then(
      rows => { if (!cancel.signal.aborted && context === getStorageContextKey()) setBackupGroups({ context, count: rows.length }); },
      () => { if (!cancel.signal.aborted && context === getStorageContextKey()) setBackupGroups({ context, failed: true }); },
    );
    return () => cancel.abort();
  }, [access.settled, backupActive, cachedGroupCount, context, view]);
  const groupCount = cachedGroupCount ?? (backupGroups?.context === context ? backupGroups.count : undefined);
  const stockCount = stockParameters.ready ? stockParameters.stocks.length : undefined;
  const backupStatus = backupAvailability([document.lists.length, favoriteCount, groupCount, stockCount]);
  const backupUnknown = backupGroups?.context === context && backupGroups.failed || stockParameters.error;
  const countProps = { document, favorites: favoriteCount, custom: groupCount, stocks: stockCount };

  const fixedParameters = stockParameterMap(stockParameters.stocks);
  const [syncCount, setSyncCount] = useState(0);
  const seenSettings = useRef(new Map<string, string>());
  const settingsKey = selected
    ? JSON.stringify([
        selected.id,
        selected.updatedAt,
        selected.name,
        selected.group,
        selected.filters,
        selected.symbols,
        selected.maList,
        selected.monitorBreakouts,
      ])
    : '';
  // A hidden kept page does not sync or re-open lists; a change made meanwhile is handled once on return.
  const syncKey = useWhileActive(settingsKey);
  const syncCloud = useWhileActive(cloudAllowed);
  useEffect(() => {
    if (!selected) return;
    if (!cloudAllowed) {
      setCloudMessage(parameterStorageMessage('清單'));
      return;
    }
    const previous = seenSettings.current.get(selected.id);
    seenSettings.current.set(selected.id, settingsKey);
    // Opening a linked list must read the daily collector before writing anything.
    if (previous === settingsKey || (previous === undefined && selected.cloud)) return;
    let active = true;
    setSyncCount((count) => count + 1);
    void sync
      .sync(selected.id)
      .then((saved) => {
        if (active) setCloudMessage(saved ? '清單設定已自動同步到你的 Supabase 帳號。' : parameterStorageMessage('清單'));
      })
      .catch((caught) => {
        if (active)
          setCloudMessage(
            `設定已保存在本機，自動同步未完成：${caught instanceof Error ? caught.message : '雲端讀寫失敗'}。可按「重試同步」再次儲存。`,
          );
      })
      .finally(() => {
        setSyncCount((count) => count - 1);
      });
    return () => {
      active = false;
    };
  }, [syncKey, sync, syncCloud]);
  useEffect(() => {
    setRenaming(selected?.name ?? '');
  }, [selected?.id, selected?.name]);
  const reportKey = report.status === 'ok' ? (report.report.generatedAt ?? report.report.reportDate) : report.status;
  const openKey = useWhileActive(`${selected?.id ?? ''}|${reportKey}|${attempt}|${tab}`);
  useEffect(() => {
    if (!selected || tab !== 'lists') return;
    let active = true;
    setLoading(true);
    setError(null);
    setVisit(null);
    setVisibleCount(100);
    void (async () => {
      let base = selected;
      try {
        base = await refreshCloudWatchlist(selected);
      } catch (caught) {
        if (active) setCloudMessage(`雲端暫時無法更新，改用本機清單：${caught instanceof Error ? caught.message : '同步失敗'}`);
      }
      let items: GroupItem[], dataDate: string | null;
      if (universeMarketOf(selected.group) || selected.kind === 'manual') {
        const result = await loadUniverse(attempt > 0);
        if (result.status !== 'ok') throw new Error(result.message);
        const source = result.universe.markets[selected.market];
        if (!source) throw new Error('此市場的全市場資料尚未產生。');
        items = source.items;
        dataDate = source.asOf;
      } else {
        if (report.status !== 'ok') throw new Error(report.status === 'loading' ? '每日報告載入中，完成後會重新計算。' : report.message);
        const group = report.report.groups.find((entry) => entry.key === selected.group);
        if (!group) throw new Error('原選股群組不在本次報告中；沒有改動上次名單。');
        items = group.items;
        dataDate = group.items.find((entry) => entry.asOf)?.asOf ?? report.report.reportDate;
      }
      if (!dataDate) throw new Error('來源缺少資料日期；沒有改動上次名單。');
      const growth = needsGrowth(parseFilters(selected.filters)) ? await (await import('../fundamentals/GrowthProvider')).loadMarketGrowth(selected.market, attempt > 0) : undefined;
      const fixedMAs = parseFilters(selected.filters).ema20
        ? await loadScreenerFixedMAs(items, await settingsApi<ParameterStock[]>('stocks.list'), getDailyBars)
        : undefined;
      const selectedFilters = parseFilters(selected.filters);
      const pe = selectedFilters.pe || selectedFilters.excludeHighNonOp ? await getScreenerPeFigures(items, selected.market) : undefined;
      const peRiver = parseFilters(selected.filters).per ? await loadPeRiverFile(selected.market) : undefined;
      const filters = selectedFilters;
      const monthlyRevenue = selected.market === 'TW' && (filters.mrev || filters.mrev3 != null) ? await loadMonthlyRevenue() : undefined;
      const insiderBuys = selected.market === 'US' && filters.insider ? await loadInsiderBuys() : undefined;
      const foreign = selected.market === 'TW' && filters.fbuy ? await loadForeignRanking() : undefined;
      const foreignRanking = foreign && (foreign.status === 'ok' ? foreign.file : null);
      const chartPatterns = filters.kp ? await loadChartPatterns() : undefined;
      const members = evaluateWatchlist(selected, items, growth, fixedMAs, pe, peRiver, monthlyRevenue, insiderBuys, chartPatterns, foreignRanking);
      if (!active) return;
      const latest = store.getSnapshot().document.lists.find((entry) => entry.id === selected.id);
      if (!latest || latest.filters !== selected.filters || latest.group !== selected.group) return;
      const baseline = (latest.lastOpenedAt ?? 0) > (base.lastOpenedAt ?? 0) ? latest : base;
      const history = [...new Map([...base.history, ...latest.history].map((row) => [row.date, row])).values()]
        .sort((a, b) => a.date.localeCompare(b.date))
        .slice(-90);
      const result = visitWatchlist(
        {
          ...latest,
          history,
          lastViewed: baseline.lastViewed,
          lastOpenedAt: baseline.lastOpenedAt,
          cloud: latest.cloud?.version === selected.cloud?.version ? base.cloud : latest.cloud,
        },
        members,
        dataDate.slice(0, 10),
      );
      const reasons = explainWatchlistChanges(result, latest, items, { market: selected.market, growth, fixedMAs, pe, monthlyRevenue, insiderBuys, chartPatterns, foreignRanking });
      store.save(result.list);
      setVisit({ ...result, reasons });
      try {
        // Also queue an observation behind a not-yet-finished first cloud create.
        await sync.sync(result.list.id);
      } catch (caught) {
        if (active)
          setCloudMessage(
            `自動同步未完成：${caught instanceof Error ? caught.message : '同步失敗'}。本機清單仍保留，已完成的比較結果未變。`,
          );
      }
    })()
      .catch((caught) => {
        if (active) setError(caught instanceof Error ? caught.message : '清單讀取失敗');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
    // An opening is selected-id / explicit refresh / new report, never a storage-notification loop.
  }, [openKey]);

  const action = (fn: () => void) => {
    try {
      fn();
      setError(null);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '清單操作失敗');
    }
  };
  const cloud = async (fn: () => Promise<void>) => {
    setCloudBusy(true);
    setCloudMessage('');
    try {
      await fn();
    } catch (caught) {
      setCloudMessage(`${caught instanceof Error ? caught.message : '雲端同步失敗'} 本機清單仍保留。`);
    } finally {
      setCloudBusy(false);
    }
  };
  const saveCloud = () =>
    void cloud(async () => {
      if (!selected) return;
      const saved = await sync.sync(selected.id);
      setCloudMessage(
        saved
          ? '此清單與突破監控選項已同步到 Supabase；服務端監控需啟用新版突破提醒部署。'
          : '請從 LINE 開啟 Atlas 並登入後同步。本機清單仍保留。',
      );
    });
  const importCloud = (row: CloudList) =>
    void cloud(async () => {
      const result = await importCloudWatchlists(store, [row], true);
      if (!result.restored.length) throw new Error(result.skipped.length
        ? `格式無法辨識，已跳過：${result.skipped.join('、')}`
        : `本機儲存失敗：${result.failed.join('、')}`);
      if (context !== getStorageContextKey()) return;
      navigate({ page: 'watchlist', list: row.id });
      setAttempt((value) => value + 1);
      setCloudMessage('雲端清單已匯入；之後開啟會先讀取每日紀錄，再比較上次開啟時的名單。');
    });
  const [resolving, setResolving] = useState(false);
  const manualName = useRef<HTMLInputElement>(null);
  const startManual = () => {
    setActionsOpen(false);
    setListsView('lists');
    setCreating(true);
    requestAnimationFrame(() => manualName.current?.focus());
  };
  const [preview,setPreview]=useState<ReturnType<typeof parseBackup>>();
  const [selectedCategories,setCategories]=useState<Category[]>([]);
  const [busy,setBusy]=useState(false);
  const perform=async(fn:()=>Promise<unknown>)=>{
    setError(null); setBusy(true);
    try{await fn()}catch(e){setError(e instanceof Error? e.message:'無法讀取備份')}finally{setBusy(false)}
  };
  const download=()=>void perform(()=>downloadBackup(context));
  const importFile=(file?:File)=>{
    if(file) void perform(async()=>{
      setPreview(undefined);
      const data=parseBackup(await file.text());
      if(context!==getStorageContextKey())return;
      setCategories(data.version===1?['lists']:Object.keys(categories) as Category[]);
      setPreview(data);
    });
  };
  const restore=preview && <fieldset className="console-card restore-preview" disabled={busy}>
    <legend>還原預覽</legend>
    {(Object.keys(categories) as Category[]).map(key=>{
      if(preview.version===1 && key!=='lists')return null;
      const count=preview.version===1?preview.lists.length:preview[key].length;
      return <label key={key}><input type="checkbox" checked={selectedCategories.includes(key)}
        onChange={e=>setCategories(e.target.checked?[...selectedCategories,key]:selectedCategories.filter(k=>k!==key))}/>
        {categories[key]}（{count}）</label>;
    })}
    <p>還原前會先下載目前備份。勾選的清單與收藏會被取代，分組與均線依組名和代號合併。</p>
    <button className="primary-button" disabled={!selectedCategories.length} onClick={()=>void perform(async()=>{
      await restoreBackup(context,preview,selectedCategories);
      setAttempt(value=>value+1);setPreview(undefined);
    })}>確認還原</button>
    <button className="ghost-button" onClick={()=>setPreview(undefined)}>取消</button>
  </fieldset>;
  const create = async (event: FormEvent) => {
    event.preventDefault();
    let symbols = manual.split(/[\s,，、]+/).filter(Boolean).map((symbol) => symbol.toUpperCase());
    // Bare Taiwan codes (2330) get their market suffix from the directory; an unknown code is named, never guessed.
    const bare = market === 'TW' ? symbols.filter((symbol) => /^\d[0-9A-Z]*$/.test(symbol)) : [];
    if (bare.length) {
      setResolving(true);
      try {
        const resolved = await resolveTaiwanCodes(bare);
        symbols = symbols.map((symbol) => resolved.get(symbol) ?? symbol);
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : '股票代號讀取失敗，請加上 .TW 或 .TWO 再試。');
        return;
      } finally {
        setResolving(false);
      }
      if (context !== getStorageContextKey()) return;
    }
    symbols = [...new Set(symbols)];
    action(() => {
      if (!symbols.length) throw new Error('請至少輸入一個代號，例如 2330 或 NVDA。');
      if (symbols.some((symbol) => symbolMarket(symbol) !== market))
        throw new Error('請使用所選市場的完整代號；台股股票代號包含 .TW 或 .TWO。');
      const next = createWatchlist({
        name,
        market,
        group: UNIVERSE_GROUP_KEYS[market],
        kind: 'manual',
        filters: '',
        symbols,
      });
      store.save(next);
      navigate({ page: 'watchlist', list: next.id });
      setCreating(false);
      setName('');
      setManual('');
      // The form sits below the list, so without this the new list opens above the visible area.
      requestAnimationFrame(() => window.document.getElementById('main')?.scrollTo?.({ top: 0 }));
    });
  };
  const activeVisit = visit?.list.id === selected?.id ? visit : null;
  const sourceName = selected
    ? universeMarketOf(selected.group)
      ? `${selected.market === 'TW' ? '台股' : '美股'}全市場`
      : report.status === 'ok'
        ? (report.report.groups.find((group) => group.key === selected.group)?.name ?? '已儲存的選股群組')
        : '已儲存的選股群組'
    : '';

  const cloudManagement = cloudAllowed && (
            <details className="research-disclosure console-cloud-disclosure">
              <summary>載入與管理雲端清單</summary>
              <div className="research-disclosure-body">
                <button
                  type="button"
                  className="ghost-button"
                  disabled={cloudBusy}
                  onClick={() =>
                    void cloud(async () => {
                      const rows = await settingsApi<CloudList[]>('watchlists.list');
                      if (context !== getStorageContextKey()) return;
                      setLoadedCloud({ context, rows });
                    })
                  }
                >
                  載入雲端清單
                </button>
                {loadedCloud?.context === context && <p role="status" className="console-message">
                  {cloudLists.length ? '已載入 ' + cloudLists.length + ' 組雲端清單；選擇匯入後才會更新本機。' : '雲端沒有清單'}
                </p>}
                {cloudLists.map((row) => {
                  const parsed = watchlistSchema.safeParse(row.definition);
                  return (
                    <div className="console-actions" key={row.id}>
                      <span>{parsed.success ? parsed.data.name : `格式無法辨識：${cloudRowName(row)}`}</span>
                      <button
                        type="button"
                        className="ghost-button"
                        disabled={!parsed.success || cloudBusy}
                        onClick={() => {
                          if (parsed.success && confirm('匯入會更新本機同 ID 的清單，是否繼續？'))
                            action(() => {
                              importCloud(row);
                            });
                        }}
                      >
                        匯入本機
                      </button>
                      <button
                        type="button"
                        className="text-button"
                        disabled={cloudBusy}
                        onClick={() => {
                          if (confirm('確定刪除這組清單並停止其突破監控？同 ID 的本機清單也會刪除，個股固定參數會保留。'))
                            void cloud(async () => {
                              const local = store.getSnapshot().document.lists.find((entry) => entry.id === row.id);
                              if (local?.cloud) await sync.remove(row.id);
                              else {
                                await settingsApi('watchlists.delete', {
                                  id: row.id,
                                  expectedUpdatedAt: row.updated_at,
                                });
                                if (local) store.remove(row.id);
                              }
                              if (access.userId) cloudRestoreSession.forget(access.userId, row.id);
                              if (context === getStorageContextKey()) setLoadedCloud({ context, rows: cloudLists.filter(entry => entry.id !== row.id) });
                            });
                        }}
                      >
                        刪除雲端清單
                      </button>
                    </div>
                  );
                })}
              </div>
            </details>
          );

  const backupHref = serializeRoute({ page: 'console', view: 'backup' });
  const backupLink = (close = false) => <a href={backupHref} className="text-button" onClick={event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (close) setActionsOpen(false);
    navigate({ page: 'console', view: 'backup' });
  }}>備份與還原</a>;
  const backupContent = (
            <>
            <section className="console-card me-backup" aria-label="清單備份">
              {(error || storageError) && <p role="alert" className="console-message">{error || storageError}</p>}
              <p className="muted">匯入時可選擇要還原的類別。{!canPersist() && '目前僅暫存，未獲保存授權；登入後可匯出。'}</p>
              {canPersist() && !storageError && <BackupCounts {...countProps} />}
              {canPersist() && !storageError && backupStatus === 'empty' && <p className="muted">目前沒有可匯出的清單、收藏、分組或均線參數。</p>}
              {canPersist() && !storageError && backupStatus === 'unknown' && <p role="status" className="muted">
                {backupUnknown ? '部分備份資料無法讀取，請重新開啟後再試。' : '正在確認可備份的資料…'}
              </p>}
              <div className="console-actions">
                <button type="button" className="ghost-button" disabled={!canPersist() || backupStatus !== 'available' || !!storageError} onClick={download}
                  title={!canPersist() ? '目前僅暫存，未獲保存授權' : undefined}>匯出備份</button>
                <button type="button" className="ghost-button" onClick={() => imported.current?.click()}>匯入備份</button>
                <input type="file" ref={imported} accept="application/json,.json" hidden
                  onChange={(event) => { importFile(event.target.files?.[0]); event.target.value = ''; }} />
              </div>
            {restore}
            </section>
            {cloudManagement}
            {cloudAllowed && cloudMessage && <p role="status" className="console-message">{cloudMessage}</p>}
            </>
          );
  const adminStatus = adminNotice && !view
    ? <p role="status" className="console-message">此帳號沒有管理員權限，已返回我的。</p>
    : null;
  if (blockedAdmin) return <div className="page console-page"><p role="status">正在確認帳號權限…</p></div>;

  if (me) {
    const reportDate = report.status === 'ok' ? report.report.reportDate : null;
    // A sub-view entry the list pushed marks itself, so Back can pop to the list; a deep link, reload of an older
    // entry or a return through the tab bar has no list before it and opens the list in place instead.
    const go = (route: Route) => {
      if (route.page === 'console') rememberConsoleListScroll();
      navigate(route, route.page === 'console' ? { state: { consoleFromList: true } } : undefined);
    };
    const back = () => {
      if ((window.history.state as { consoleFromList?: boolean } | null)?.consoleFromList === true) window.history.back();
      else navigate({ page: 'console' }, { replace: true });
    };
    const content = (shown: ConsoleView) => {
      switch (shown) {
        case 'parameters':
          return <ParameterConsole key={stockParameters.context} part="stocks" stockParameters={stockParameters} />;
        case 'lists':
          return <ListManager openChart={openChart} navigate={navigate} monitored={access.breakoutMonitoring === true} />;
        case 'notifications':
          return <div className="console-card me-app"><PushPanel /></div>;
        case 'app':
          return <div className="console-card me-app"><InstallPanel /><AppUpdate /></div>;
        case 'status':
          return (
            <div className="me-stack">
              <DataStatusPanel navigate={navigate} />
              <section className="console-card me-facts" aria-label="報告與行情說明">
                {report.status === 'ok' && <p><MarketReportDates report={report.report} /></p>}
                <DataFacts reportDate={reportDate} generatedAt={report.status === 'ok' ? report.report.generatedAt : null} />
                <p className="muted me-live-note">行情：收盤後顯示收盤價，盤中每分鐘查詢；資料以各市場來源為準。</p>
              </section>
              <StorageModeNotice />
              <DataHealthPanel report={report} />
            </div>
          );
        case 'backup':
          return backupContent;
        case 'admin':
          return <StorageAdminSection />;
      }
    };
    return (
      <div className={`page console-page console-me${view ? ' console-sub' : ''}`}>
        {view ? (
          <MeSubview title={CONSOLE_VIEW_TITLES[view]} onBack={back}>{content(view)}</MeSubview>
        ) : (
          <>
            {/* The top bar already names the page; the heading stays in the document for assistive technology and tests. */}
            <div className="page-head"><div><h2 className="page-title">我的</h2></div></div>
            {adminStatus}
            <UpcomingEventsCard lists={document.lists} />
            <MeGroup label="個人化">
              {/* One place for 自選清單, 分組 and 圖表收藏 (the old 自訂分組 row and ?view=groups open it). */}
              <MeRow label="清單" route={{ page: 'console', view: 'lists' }} navigate={go}
                value="自選・分組・收藏" />
              <MeRow label="個股均線參數" route={{ page: 'console', view: 'parameters' }} navigate={go}
                value={stockParameters.ready ? <><span className="num">{stockParameterConsoleRows(stockParameters.stocks).length}</span> 檔</>
                  : stockParameters.error ? '無法讀取' : '…'} />
              {(webPushEnabled() || cloudAllowed) && <MeRow label="手機通知" route={{ page: 'console', view: 'notifications' }} navigate={go} />}
            </MeGroup>
            <MeGroup label="顯示">
              <MeColorRow />
              <MeRow label="安裝到主畫面" route={{ page: 'console', view: 'app' }} navigate={go} />
            </MeGroup>
            <MeGroup label="資料">
              <MeRow label="資料狀態" route={{ page: 'console', view: 'status' }} navigate={go}
                value={report.status === 'ok' ? <MarketReportDates report={report.report} /> : undefined} />
              <MeRow label="備份與還原" route={{ page: 'console', view: 'backup' }} navigate={go}
                value={!canPersist() ? '登入後可匯出' : storageError ? '無法讀取清單' : <BackupCounts {...countProps} compact />} />
              {access.isAdmin && <MeRow label="管理員儲存權限" route={{ page: 'console', view: 'admin' }} navigate={go} />}
            </MeGroup>
          </>
        )}
      </div>
    );
  }

  const viewSwitch = <div className="segmented console-tabs wb-view-switch" role="group" aria-label="自選檢視">
    <button type="button" className={listsView === 'lists' ? 'active' : ''} aria-pressed={listsView === 'lists'} onClick={() => setListsView('lists')}>清單</button>
    <button type="button" className={listsView === 'holdings' ? 'active' : ''} aria-pressed={listsView === 'holdings'} onClick={() => setListsView('holdings')}>持股</button>
  </div>;
  return (
    <div className={`page console-page ${section === 'lists' ? 'watchlist-page' : ''}`}>
      <div className={`page-head ${section === 'lists' ? 'watchlist-heading' : ''}`}>
        <div>
          <h2 className="page-title">{section === 'lists' ? '自選' : '我的'}</h2>
        </div>
      </div>
      {adminStatus}
      {section === 'lists' && actionsOpen && <div className="wb-action-backdrop" onClick={() => setActionsOpen(false)}>
        <section className="wb-action-sheet" role="dialog" aria-modal="true" aria-label="清單操作" data-dialog-focus="watchlist-actions" onClick={event => event.stopPropagation()}>
          <div className="wb-action-sheet-title"><b>清單操作</b><button type="button" aria-label="關閉清單操作" onClick={() => setActionsOpen(false)}>關閉</button></div>
          <button type="button" onClick={() => { setActionsOpen(false); navigate({ page: 'screener', group: 'universe-tw' }); }}>以篩選條件建立清單</button>
          <button type="button" onClick={startManual}>建立手動清單</button>
          {backupLink(true)}
        </section>
      </div>}
      {section === 'lists' && (
        <WatchlistBoard actionsOpen={actionsOpen} onCreate={startManual} viewSwitch={viewSwitch} holdingsActive={listsView === 'holdings'} onShowLists={() => setListsView('lists')} onSourceChange={setBoardSource} list={selected} lists={document.lists} parameters={stockParameters.stocks} parametersReady={stockParameters.ready} parameterError={stockParameters.error}
          onSelectList={id => navigate({ page: 'watchlist', list: id })} openChart={openChart} navigate={navigate} />
      )}
      {/* 清單 tab: below the list (in 持股 the panel renders later and must stay first on phones).
          Desktop 我的 is the settings section; the compact 我的 overview renders its own card above. */}
      {section === 'lists' && listsView === 'lists' && <UpcomingEventsCard lists={document.lists} />}
      {section === 'settings' && <div className="console-overview">
        {!compact && <UpcomingEventsCard lists={document.lists} />}
        <a className="console-card console-watchlist-link" href="?page=watchlist" onClick={event => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault(); navigate({ page: 'watchlist' });
        }}>自選清單 →</a>
      </div>}
      {section === 'settings' && <div className="segmented console-tabs" role="group" aria-label="控制台分頁">
        <button
          type="button"
          aria-pressed={tab === 'parameters'}
          className={tab === 'parameters' ? 'active' : ''}
          onClick={() => navigate({ page: 'console', view: 'parameters' })}
        >
          均線參數
        </button>
        <button type="button" aria-pressed={tab === 'manage'} className={tab === 'manage' ? 'active' : ''} onClick={() => navigate({ page: 'console', view: 'lists' })}>
          清單
        </button>
        {access.isAdmin && (
          <button type="button" aria-pressed={tab === 'admin'} className={tab === 'admin' ? 'active' : ''} onClick={() => navigate({ page: 'console', view: 'admin' })}>
            管理員
          </button>
        )}
        <button type="button" aria-pressed={tab === 'display'} className={tab === 'display' ? 'active' : ''} onClick={() => navigate({ page: 'console', view: 'app' })}>
          顯示與App
        </button>
        <button type="button" aria-pressed={tab === 'backup'} className={tab === 'backup' ? 'active' : ''} onClick={() => navigate({ page: 'console', view: 'backup' })}>
          備份與還原
        </button>
        <button type="button" aria-pressed={tab === 'status'} className={tab === 'status' ? 'active' : ''} onClick={() => navigate({ page: 'console', view: 'status' })}>
          資料狀態
        </button>
      </div>}
      {section === 'lists' && listsView === 'holdings' ? <HoldingsPanel key={getStorageContextKey()} openChart={openChart} navigate={navigate} /> : tab === 'status' ? (
        <>
          {report.status === 'ok' && <p className="muted"><MarketReportDates report={report.report} /></p>}
          <DataStatusPanel navigate={navigate} />
        </>
      ) : tab === 'backup' ? backupContent : tab === 'display' ? (
        <section className="console-card" aria-label="顯示與App"><DisplaySettings
          reportDate={report.status === 'ok' ? report.report.reportDate : null}
          generatedAt={report.status === 'ok' ? report.report.generatedAt : null} /><PushPanel /></section>
      ) : tab === 'admin'  && access.isAdmin ? (
        <StorageAdminSection />
      ) : tab === 'manage' ? (
        <ListManager openChart={openChart} navigate={navigate} monitored={access.breakoutMonitoring === true} />
      ) : tab === 'parameters' ? (
        <ParameterConsole key={stockParameters.context} stockParameters={stockParameters} />
      ) : (
        <>
          {(error || storageError) && (
            <p role="alert" className="console-message">
              {error || storageError}
            </p>
          )}
          {selected?.market === 'US' && (
            <SecRadar key={selected.id} symbols={activeVisit?.members.map((m) => m.symbol) ?? selected.symbols} />
          )}
          <div className="console-actions wb-legacy-actions">
            <button type="button" className="primary-button" onClick={() => navigate({ page: 'screener', group: 'universe-tw' })}>
              以篩選條件建立清單
            </button>
            <button type="button" className="ghost-button manual-action" onClick={startManual}>
              建立手動清單
            </button>
            {backupLink()}
          </div>
          {creating && (
            <form className="console-form console-card" onSubmit={(event) => void create(event)}>
              <label>
                清單名稱
                <input ref={manualName} aria-label="手動清單名稱" value={name} onChange={(event) => setName(event.target.value)} maxLength={40} required />
              </label>
              <label>
                市場
                <select aria-label="手動清單市場" value={market} onChange={(event) => setMarket(event.target.value as 'TW' | 'US')}>
                  <option value="TW">台股</option>
                  <option value="US">美股</option>
                </select>
              </label>
              <label className="wide">
                股票代號
                <textarea
                  aria-label="手動清單股票"
                  value={manual}
                  onChange={(event) => setManual(event.target.value)}
                  required
                  placeholder={market === 'TW' ? '2330, 6488' : 'NVDA, AAPL'}
                />
              </label>
              <button type="submit" className="primary-button" disabled={resolving}>
                {access.storageMode === 'none' ? '套用手動清單' : '儲存手動清單'}
              </button>
            </form>
          )}
          {!selected && section === 'lists' && listsView === 'lists' ? null : !selected ? (
            <div className="page-state empty">
              <b>還沒有條件清單</b>
              <p>到選股頁套用技術或財務條件後，按「存成自選清單」；可以保存多組不同策略。</p>
            </div>
          ) : (
            <section className="console-card" aria-label="清單追蹤結果">
              <div className="console-actions">
                <h2>{selected.name}</h2>
                <button type="button" className="ghost-button" disabled={loading} onClick={() => setAttempt((value) => value + 1)}>
                  重新開啟並比較
                </button>
                <button
                  type="button"
                  className="text-button"
                  disabled={cloudBusy}
                  onClick={() => {
                    if (confirm(`確定刪除清單「${selected.name}」？已連結的 Supabase 清單也會一起刪除；個股固定參數會保留。`))
                      void cloud(async () => {
                        await sync.remove(selected.id);
                        if (access.userId) cloudRestoreSession.forget(access.userId, selected.id);
                        navigate({ page: 'watchlist' });
                        setCloudMessage('清單已刪除；個股固定參數仍保留。');
                      });
                  }}
                >
                  刪除清單
                </button>
              </div>
              <p className="muted">
                {selected.kind === 'manual'
                  ? `手動固定 ${selected.symbols.length} 檔`
                  : `來源：${sourceName} · ${
                      activeChips(parseFilters(selected.filters), undefined, selected.market, !!activeVisit?.members.some(member => fixedParameters[parameterTickerKey(member.symbol)]?.length))
                        .map((chip) => chip.label)
                        .join('、') || '不限制條件'
                    }`}
              </p>
              {cloudAllowed && access.breakoutMonitoring === true && (
                <div className="console-actions">
                  <label className="console-check">
                    <input
                      type="checkbox"
                      role="switch"
                      aria-label="監控此清單的突破提醒"
                      checked={selected.monitorBreakouts}
                      onChange={(event) =>
                        action(() => {
                          store.save({
                            ...selected,
                            monitorBreakouts: event.target.checked,
                            updatedAt: Date.now(),
                          });
                        })
                      }
                    />
                    監控此清單的突破提醒
                  </label>
                  <label>
                    監控均線
                    <input
                      aria-label="清單突破監控均線"
                      defaultValue={selected.maList.join(', ')}
                      key={`${selected.id}-${selected.maList.join(',')}`}
                      onBlur={(event) =>
                        action(() => {
                          const values = parseMovingAverages(event.target.value);
                          store.save(
                            watchlistSchema.parse({
                              ...selected,
                              maList: values,
                              updatedAt: Date.now(),
                            }),
                          );
                        })
                      }
                    />
                  </label>
                </div>
              )}
              {loading && <p role="status">正在以固定條件重新計算名單…</p>}
              {!loading && error && !activeVisit && !!selected.history.length && (
                <div>
                  <h3>上次成功名單（{selected.history.at(-1)?.date}）</h3>
                  <p className="muted">本次沒有取得完整資料，未判定新入選或出榜。</p>
                  <ul className="saved-member-list">
                    {selected.history
                      .at(-1)
                      ?.members.slice(0, 100)
                      .map((entry) => (
                        <li key={entry.symbol}>
                          <button
                            type="button"
                            onClick={() =>
                              openChart({
                                symbol: entry.symbol,
                                name: entry.name,
                                list: chartList(selected.name, selected.history.at(-1)?.members.slice(0, 100) ?? []),
                              })
                            }
                          >
                            {displayTicker(entry.symbol)} {entry.name}
                          </button>
                        </li>
                      ))}
                  </ul>
                </div>
              )}
              {activeVisit && (
                <>
                  <p className="muted">
                    資料日 {activeVisit.list.history.at(-1)?.date} ·{' '}
                    {activeVisit.firstVisit
                      ? '首次開啟，已建立比較基準。'
                      : `相較上次開啟 ${formatDateTime(new Date(activeVisit.previousOpenedAt!).toISOString())}（資料日 ${activeVisit.previousDate}）`}
                  </p>
                  <div className="watchlist-counts" aria-live="polite">
                    <div>
                      <b>{activeVisit.entered.length}</b>
                      <span>今天新入選</span>
                    </div>
                    <div>
                      <b>{activeVisit.exited.length}</b>
                      <span>今天出榜</span>
                    </div>
                    <div>
                      <b>{activeVisit.members.length}</b>
                      <span>目前入選</span>
                    </div>
                  </div>
                  <WatchlistChanges key={`${activeVisit.list.id}:${activeVisit.previousDate}:${activeVisit.list.history.at(-1)?.date}`} visit={activeVisit} reasons={activeVisit.reasons}
                    onOpen={(entry, kind) => openChart({ symbol: entry.symbol, name: entry.name, maList: fixedParameters[parameterTickerKey(entry.symbol)] ?? selected.maList,
                      list: chartList(`${selected.name} · ${kind === 'entered' ? '新入選' : '出榜'}`, activeVisit[kind]) })} />
                  <ul className="saved-member-list">
                    {activeVisit.members.slice(0, visibleCount).map((entry) => (
                      <li key={entry.symbol}>
                        <button
                          type="button"
                          className="member-chart-button"
                          onClick={() =>
                            openChart({
                              symbol: entry.symbol,
                              name: entry.name,
                              tf: '1D',
                              maList: fixedParameters[parameterTickerKey(entry.symbol)] ?? selected.maList,
                              list: chartList(selected.name, activeVisit.members.map((member) => ({
                                symbol: member.symbol, name: member.name, maList: fixedParameters[parameterTickerKey(member.symbol)] ?? selected.maList,
                              }))),
                            })
                          }
                        >
                          <span>
                            <b>{displayTicker(entry.symbol)}</b> {entry.name}
                          </span>
                          <small>連續入選 {entry.streak} 個已確認交易日</small>
                        </button>
                        <button
                          type="button"
                          className="text-button member-parameter-button"
                          onClick={() => setEditingStock(entry.symbol)}
                          aria-label={`設定 ${entry.symbol} 個股均線（所有清單共用）`}
                        >
                          {fixedParameters[parameterTickerKey(entry.symbol)] ? `個股均線 ${fixedParameters[parameterTickerKey(entry.symbol)].join(' / ')}` : '設定個股均線'}
                        </button>
                      </li>
                    ))}
                  </ul>
                  {activeVisit.members.length > visibleCount && (
                    <button type="button" className="ghost-button" onClick={() => setVisibleCount((value) => value + 100)}>
                      再顯示 100 檔（尚有 {activeVisit.members.length - visibleCount} 檔）
                    </button>
                  )}
                  {!activeVisit.members.length && <p>目前沒有符合這組條件的股票。</p>}
                </>
              )}
              <HelpDisclosure label="入選追蹤與比較說明">
                比較基準是上次開啟此清單的結果。同一資料日重開不增加天數；已同步且啟用每日收集時，會累計每日實際入選紀錄。本機模式只計算已觀察的連續資料日；沒有紀錄的期間不推算，遇資料缺漏保留原基準。
              </HelpDisclosure>
              <details className="research-disclosure">
                <summary>{cloudAllowed ? '清單設定與 Supabase 同步' : '清單名稱與設定'}</summary>
                <div className="research-disclosure-body">
                  <form
                    className="console-actions"
                    onSubmit={(event) => {
                      event.preventDefault();
                      action(() =>
                        store.save({
                          ...selected,
                          name: renaming,
                          updatedAt: Date.now(),
                        }),
                      );
                    }}
                  >
                    <input
                      aria-label="重新命名清單"
                      value={renaming}
                      onChange={(event) => setRenaming(event.target.value)}
                      required
                      maxLength={40}
                    />
                    <button type="submit" className="ghost-button">
                      {access.storageMode === 'none' ? '套用名稱' : '儲存名稱'}
                    </button>
                  </form>
                  {cloudAllowed && (
                    <>
                      <button type="button" className="primary-button" disabled={cloudBusy} onClick={saveCloud}>
                        重試同步
                      </button>
                      <p className="muted">
                        已獲管理員允許雲端保存時，建立清單、儲存名稱與修改監控設定會自動同步；刪除時一併刪除雲端清單。雲端清單需先部署資料表與新版
                        user-settings 函式；失敗時保留本機並顯示重試提示。
                      </p>
                    </>
                  )}
                </div>
              </details>
            </section>
          )}
          {(section !== "lists" || boardSource === "list") && cloudManagement}
          {syncCount > 0 && <p role="status">正在自動同步清單設定…</p>}
          {editingStock && selected && (
            <FixedStockParameters
              ticker={editingStock}
              defaults={fixedParameters[parameterTickerKey(editingStock)] ?? selected.maList}
              onClose={() => setEditingStock(null)}
              onSaved={() => {
                setEditingStock(null);
                setCloudMessage(parameterStorageMessage(`${editingStock} 個股均線`));
              }}
            />
          )}
          {cloudMessage && (section !== 'lists' || boardSource === 'list') && <p role="status" className="console-message">{cloudMessage}</p>}
        </>
      )}
    </div>
  );
}
