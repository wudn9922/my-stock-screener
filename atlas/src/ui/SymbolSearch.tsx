import { bareTaiwanCode, normalizedRecent, recentNeedsName } from '../app/recentSearch';
import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { listSnapshot } from '../watchlists/listSnapshot';
import { watchlistStore } from '../watchlists/store';
import { matchTaiwanEnglishNames, taiwanAdrs } from '../market-data/taiwanAdrs';
import { INITIAL_IPOS } from '../ipo/initial';
import { loadIpos, matchIpos, type IpoCompany } from '../ipo/ipoWatch';
import { IpoDetails } from './IpoDetails';
import { useEffect, useEffectEvent, useId, useMemo, useRef, useState, useSyncExternalStore, type KeyboardEvent } from 'react';
import { ArrowUpRight, Clock, Search, Star, X } from 'lucide-react';
import { sitePreferences } from '../app/sitePreferences';
import { isCanonicalSymbol, isIndexSymbol, MAINLAND_UNSUPPORTED_MESSAGE, unsupportedMainlandSymbol } from '../market-data/MarketProfile';
import { displayTicker, stockDisplayName } from './format';
import { worldAssetFor } from '../market-data/worldAssets';
import { idleSearchGroups, matchLocalSymbols, type LocalSymbol } from './searchRanking';

export type { LocalSymbol } from './searchRanking';

// The data layer (directory, providers) loads on first use, keeping it off the shell's critical path.
const dataSources = () => import('../app/dataSources');

export interface SearchResult {
  symbol: string;
  name: string;
  /** Short badge, e.g. 上市 / 上櫃 / NASDAQ / 指數. */
  badge: string;
  ipo?: IpoCompany;
  kind: 'stock' | 'index' | 'recent' | 'list' | 'direct' | 'ipo';
}

const resultKey = (result: SearchResult) => `${result.kind}:${result.ipo?.id ?? result.symbol}`;
/** An IPO filing without a proposed ticker carries only an internal id. */
const unlistedIpo = (result: SearchResult) => result.kind === 'ipo' && !result.ipo?.symbol;
/** Numeric (Taiwan) codes share their first digits, so those rows use the first character of the name. */
function resultGlyph(result: SearchResult) {
  const ticker = displayTicker(result.symbol).replace('^', '');
  const initial = [...result.name.trim()][0];
  return (/^\d/.test(ticker) || unlistedIpo(result)) && initial ? initial.toUpperCase() : ticker.slice(0, 2);
}

function exchangeBadge(exchange: string, market: 'TW' | 'US') {
  const value = exchange.toUpperCase();
  if (market === 'TW') return value === 'TPEX' || value === 'OTC' ? '上櫃' : value === 'TWSE' ? '上市' : '台股';
  return value || '美股';
}
function localBadge(symbol: string) {
  const asset = worldAssetFor(symbol);
  if (asset) return asset.kind === 'fx' ? '匯率' : asset.id === 'btcusdt' ? '加密現貨' : '原物料';
  return isIndexSymbol(symbol) ? '指數' : symbol.match(/\.TWO?$/) ? '台股' : '美股';
}

/**
 * Global stock search (Chinese name, ticker or bare Taiwan digits) with keyboard navigation and
 * recent searches. Renders as an inline dropdown (desktop top bar) or a full sheet (mobile).
 */
export function SymbolSearch({
  mode,
  localSymbols,
  onSelect,
  onClose,
  autoFocus = false,
  inputLabel = '搜尋股票',
  includeTaiwanFunds = false,
  inputPlaceholder = '股票／IPO：2330、NVDA、ANT',
  showShortcut = true,
}: {
  mode: 'dropdown' | 'sheet';
  localSymbols: readonly LocalSymbol[];
  onSelect: (result: SearchResult) => void;
  onClose?: () => void;
  autoFocus?: boolean;
  inputLabel?: string;
  includeTaiwanFunds?: boolean;
  inputPlaceholder?: string;
  showShortcut?: boolean;
}) {
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(mode === 'sheet');
  const [ipoExpanded, setIpoExpanded] = useState(false);
  const [selection, setSelection] = useState<string | null>(null);
  const queuedEnter = useRef<string | null>(null);
  const [remote, setRemote] = useState<{
    query: string; results: SearchResult[]; failed: boolean; complete: boolean;
  } | null>(null);
  const context = useSyncExternalStore(accessState.subscribe, getStorageContextKey, getStorageContextKey);
  const recent = useSyncExternalStore(sitePreferences.subscribe, sitePreferences.get, sitePreferences.get).recent;
  useEffect(() => {
    if (autoFocus) inputRef.current?.focus({ preventScroll: true });
  }, [autoFocus]);
  const [ipos, setIpos] = useState<{ companies: IpoCompany[]; reason?: string }>({ companies: INITIAL_IPOS, reason: '已核對的申報紀錄；正在查詢 IPO 更新檔。' });
  const [selectedIpo, setSelectedIpo] = useState<IpoCompany | null>(null);
  const [listedUs, setListedUs] = useState<ReadonlySet<string>>(() => new Set());
  const [favoriteNames, setFavoriteNames] = useState<ReadonlyMap<string, string>>(() => new Map());
  useEffect(() => {
    if (!open) return;
    const abort = new AbortController();
    void loadIpos(abort.signal).then(value => { if (!abort.signal.aborted) setIpos(value); });
    // Once a filing's ticker trades, the directory row replaces the IPO entry.
    void dataSources().then(module => module.listedUsSymbols())
      .then(symbols => { if (!abort.signal.aborted) setListedUs(symbols); }, () => undefined);
    return () => abort.abort();
  }, [open]);
  useEffect(() => {
    if (!open || !recent.some(row => bareTaiwanCode(row.symbol) || recentNeedsName(row))) return;
    let active = true;
    // Use this picker's catalog: the financial stock/peer pickers must not load Taiwan funds.
    const needsFunds = includeTaiwanFunds && recent.some(row => bareTaiwanCode(row.symbol.split('.')[0]!));
    void dataSources().then(module => module.recentSearchDirectory(needsFunds)).then(rows => {
      if (active && getStorageContextKey() === context) sitePreferences.reconcileRecent(rows);
    }, () => undefined);
    return () => { active = false; };
  }, [open, recent, includeTaiwanFunds, context]);
  const trimmed = query.trim();
  useEffect(() => {
    if (!trimmed || unsupportedMainlandSymbol(trimmed)) return;
    let active = true;
    const display = (entries: { symbol: string; name: string; exchange: string; market: 'TW' | 'US' }[], complete: boolean) => {
      if (active) setRemote({
        query: trimmed, failed: false, complete,
        results: entries.map((entry) => ({
          symbol: entry.symbol,
          name: entry.name,
          badge: exchangeBadge(entry.exchange, entry.market),
          kind: 'stock' as const,
        })),
      });
    };
    const timer = setTimeout(() => {
      void dataSources()
        .then((module) => module.searchStocks(trimmed, 20, {
          includeTaiwanFunds, onDirectory: entries => display(entries, false),
        }))
        .then(entries => display(entries, true))
        .catch(() => {
          if (active) setRemote({ query: trimmed, results: [], failed: true, complete: true });
        });
    }, 90);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [includeTaiwanFunds, trimmed]);
  const store = watchlistStore();
  const lists = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot).document.lists;
  const ipoResults = useMemo<SearchResult[]>(() => matchIpos(ipos.companies, trimmed, listedUs).map(ipo => ({
    symbol: ipo.symbol || ipo.id, name: ipo.name, badge: ipo.status === '已上市' ? 'IPO 已上市' : 'IPO 申報', kind: 'ipo', ipo,
  })), [ipos, trimmed, listedUs]);
  const idle = useMemo(() => {
    const members = lists.map(list =>
      (list.kind === 'manual' ? list.symbols : (listSnapshot(list)?.members.map(row => row.symbol) ?? []))
        .filter(symbol => !unsupportedMainlandSymbol(symbol)));
    // Repair visible legacy rows immediately from the known directory; never infer .TW for an ambiguous code.
    const recents = normalizedRecent(recent.filter(row => !unsupportedMainlandSymbol(row.symbol)), localSymbols);
    const groups = idleSearchGroups(recents, members, localSymbols);
    // Only allocate membership labels for the five suggestions, not entire rule-list snapshots.
    const names = new Map(groups.favorites.map(row => [row.symbol, new Set<string>()] as const));
    members.forEach((symbols, index) => {
      for (const symbol of symbols) names.get(symbol)?.add(lists[index]!.name);
    });
    return { ...groups, names };
  }, [recent, lists, localSymbols]);
  const missingUsFavoriteNames = idle.favorites
    .filter(row => recentNeedsName(row) && !favoriteNames.has(row.symbol)
      && !bareTaiwanCode(row.symbol) && localBadge(row.symbol) === '美股')
    .map(row => row.symbol).join(',');
  useEffect(() => {
    if (!open || trimmed || !missingUsFavoriteNames) return;
    let active = true;
    const symbols = new Set(missingUsFavoriteNames.split(','));
    // Reuse the stock directory already requested for IPO reconciliation. The
    // report's small local symbol set does not include every US watchlist ticker.
    void dataSources().then(module => module.recentSearchDirectory(false)).then(rows => {
      if (!active) return;
      const matches = rows.filter(row => row.market === 'US' && symbols.has(row.symbol) && !recentNeedsName(row));
      if (matches.length) setFavoriteNames(previous => new Map([...previous, ...matches.map(row => [row.symbol, row.name] as const)]));
    }, () => undefined);
    return () => { active = false; };
  }, [open, trimmed, missingUsFavoriteNames]);
  const results = useMemo<SearchResult[]>(() => {
    if (unsupportedMainlandSymbol(trimmed)) return [];
    if (!trimmed) {
      const rows = (items: LocalSymbol[], kind: 'recent' | 'list') => items.map(row => ({
        ...row, name: stockDisplayName(row.symbol, kind === 'list' && recentNeedsName(row) ? favoriteNames.get(row.symbol) ?? row.name : row.name), kind,
        badge: kind === 'recent' ? '最近' : [...(idle.names.get(row.symbol) ?? [])].join('、'),
      }));
      return [...rows(idle.recent, 'recent'), ...rows(idle.favorites, 'list'), ...(ipoExpanded ? ipoResults.slice(0, 3) : [])];
    }
    const aliases = taiwanAdrs.filter(a=>a.name.includes(trimmed)||a.symbol===trimmed.toUpperCase()).flatMap(a=>[
      ...(a.name.includes(trimmed)?[{symbol:a.ticker+'.TW',name:a.name,kind:'stock' as const,badge:'台股'}]:[]),
      {symbol:a.symbol,name:a.name,badge:'ADR · '+a.ticker,kind:'stock' as const}
    ]);
    const english = matchTaiwanEnglishNames(trimmed).flatMap(row => {
      const adr = taiwanAdrs.find(item => item.ticker === row.ticker);
      const tw = { symbol: row.ticker + '.TW', name: row.name, badge: '上市', kind: 'stock' as const };
      if (!adr) return [tw];
      const us = { symbol: adr.symbol, name: row.name, badge: 'ADR · ' + row.ticker, kind: 'stock' as const };
      return adr.symbol === trimmed.toUpperCase() ? [us, tw] : [tw, us];
    });
    const local = matchLocalSymbols(trimmed, localSymbols).map((item) => ({
      symbol: item.symbol,
      name: item.name,
      badge: localBadge(item.symbol),
      kind: isIndexSymbol(item.symbol) ? ('index' as const) : ('stock' as const),
    }));
    const seen = new Set<string>();
    const merged: SearchResult[] = [...ipoResults];
    const remoteResults = remote?.query === trimmed ? remote.results : [];
    // Indices from the report first, then the full stock directory.
    for (const item of [...local.filter((r) => r.kind === 'index'), ...english, ...aliases, ...remoteResults, ...local])
      if (!unsupportedMainlandSymbol(item.symbol) && !seen.has(item.symbol)) {
        seen.add(item.symbol);
        merged.push({ ...item, name: stockDisplayName(item.symbol, item.name) });
      }
    const upper = trimmed.toUpperCase();
    if (!ipoResults.some(item => item.symbol.toUpperCase() === upper) && !seen.has(upper) && isCanonicalSymbol(upper) && !/^\d+$/.test(upper))
      merged.push({ symbol: upper, name: '直接開啟代號', badge: isIndexSymbol(upper) ? '指數' : '代號', kind: 'direct' });
    return merged.slice(0, 20);
  }, [trimmed, idle, localSymbols, remote, ipoResults, ipoExpanded, favoriteNames]);
  const currentRemote = remote?.query === trimmed ? remote : null;
  const pending = !!trimmed && !unsupportedMainlandSymbol(trimmed) && !currentRemote?.complete;
  const mayAutoSelect = (result: SearchResult) => result.kind !== 'direct';
  const selectedIndex = selection === null ? -1 : results.findIndex((result) => resultKey(result) === selection);
  const activeIndex = selectedIndex >= 0 ? selectedIndex : results.findIndex(mayAutoSelect);
  const activeResult = results[activeIndex];
  // Only an explicit click/highlight can open an unverified spelling. Enter
  // while the directory is loading queues the verified lookup instead.
  const enterTarget = activeResult && (activeResult.kind !== 'direct' || (!pending && selectedIndex >= 0))
    ? activeResult : undefined;
  const moveSelection = (direction: 1 | -1) => {
    queuedEnter.current = null;
    if (!results.length) return;
    const index = activeIndex < 0
      ? (direction === 1 ? 0 : results.length - 1)
      : (activeIndex + direction + results.length) % results.length;
    setSelection(resultKey(results[index]!));
  };
  const clearQuery = () => {
    queuedEnter.current = null;
    setRemote(null);
    setIpoExpanded(false);
    setQuery('');
    setSelection(null);
  };
  useEffect(() => {
    if (activeIndex < 0) return;
    rootRef.current
      ?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`)
      ?.scrollIntoView?.({ block: 'nearest' });
  }, [activeIndex]);
  useEffect(() => {
    if (mode !== 'dropdown' || !open) return;
    const outside = (event: Event) => {
      if (!rootRef.current?.contains(event.target as Node)) {
        queuedEnter.current = null;
        setOpen(false);
        setIpoExpanded(false);
      }
    };
    document.addEventListener('pointerdown', outside);
    // Observe the new focus target, not input blur: clear/IPO controls stay inside,
    // and a touch selection may briefly blur the input before its click.
    document.addEventListener('focusin', outside, true);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('focusin', outside, true);
    };
  }, [mode, open]);
  const choose = (result: SearchResult | undefined) => {
    queuedEnter.current = null;
    if (!result) return;
    if (result.kind === 'ipo' && result.ipo) { setSelectedIpo(result.ipo); return; }
    if (result.kind !== 'direct') sitePreferences.addRecent({ symbol: result.symbol, name: result.name });
    clearQuery();
    if (mode === 'dropdown') {
      setOpen(false);
      inputRef.current?.blur();
    }
    onSelect(result);
  };
  const showList = mode === 'sheet' || open;
  const finishQueuedEnter = useEffectEvent(() => choose(enterTarget));
  useEffect(() => {
    if (showList && queuedEnter.current === trimmed && (enterTarget || !pending)) finishQueuedEnter();
  }, [showList, trimmed, enterTarget, pending]);
  const keyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (selectedIpo) {
      if (event.key === 'Escape') { event.preventDefault(); setSelectedIpo(null); }
      return;
    }
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setOpen(true);
      moveSelection(1);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      moveSelection(-1);
    } else if (event.key === 'Enter') {
      // Enter that confirms a Chinese IME composition must not pick a result.
      if (event.nativeEvent.isComposing) return;
      event.preventDefault();
      if (!showList) return;
      if (enterTarget || !pending) choose(enterTarget);
      else {
        // Even if explicitly highlighted, a lone speculative ticker must yield to a verified match.
        setSelection(null);
        queuedEnter.current = trimmed;
      }
    } else if (event.key === 'Escape') {
      event.preventDefault();
      if (query) clearQuery();
      else {
        setOpen(false);
        setIpoExpanded(false);
        inputRef.current?.blur();
        onClose?.();
      }
    }
  };
  const option = (result: SearchResult, index: number) => (
    <li
      key={resultKey(result)}
      id={`${listId}-${index}`}
      data-index={index}
      role="option"
      aria-selected={index === activeIndex}
      className={index === activeIndex ? 'active' : ''}
      onPointerDown={(event) => {
        // Keep input focus on mouse/pen selection. WebKit needs the
        // touch pointer's default action to deliver the tap's click.
        if (event.pointerType !== 'touch') event.preventDefault();
      }}
      onPointerEnter={() => { if (mayAutoSelect(result)) setSelection(resultKey(result)); }}
      onClick={() => choose(result)}
    >
      <span className="result-icon" aria-hidden="true">
        {result.kind === 'recent' ? <Clock size={15} /> : result.kind === 'list' ? <Star size={15} /> : result.kind === 'direct' ? <ArrowUpRight size={15} /> : resultGlyph(result)}
      </span>
      <span className="result-text">
        <b>{unlistedIpo(result) ? result.name : displayTicker(result.symbol)}</b>
        {!(result.kind === 'list' && recentNeedsName(result)) && <small>{unlistedIpo(result) ? '代號未定' : result.name}</small>}
      </span>
      <span className={result.kind === 'list' ? 'result-badge result-list-name' : 'result-badge'} title={result.kind === 'list' ? result.badge : undefined}>{result.badge}</span>
    </li>
  );
  return (
    <div ref={rootRef} className={`symbol-search-box ${mode}`}>
      <div className="search-field">
        <Search size={17} aria-hidden="true" />
        <input
          ref={inputRef}
          type="search"
          role="combobox"
          aria-label={inputLabel}
          aria-expanded={showList && !selectedIpo}
          aria-controls={[listId, ...(!trimmed && idle.favorites.length ? [listId + '-favorites'] : []), ...(!trimmed && ipoExpanded && ipoResults.length ? [listId + '-ipo'] : [])].join(' ')}
          aria-autocomplete="list"
          aria-activedescendant={showList && !selectedIpo && activeIndex >= 0 ? `${listId}-${activeIndex}` : undefined}
          placeholder={inputPlaceholder}
          autoComplete="off"
          autoCorrect="off"
          autoCapitalize="characters"
          spellCheck={false}
          enterKeyHint="search"
          value={query}
          onFocus={() => setOpen(true)}
          onChange={(event) => {
            queuedEnter.current = null;
            setSelectedIpo(null);
            if (event.target.value.trim() !== trimmed) setRemote(null);
            setIpoExpanded(false);
            setQuery(event.target.value);
            setSelection(null);
            setOpen(true);
          }}
          onKeyDown={keyDown}
        />
        {query && (
          <button type="button" className="search-clear" aria-label="清除搜尋" onClick={clearQuery}>
            <X size={16} />
          </button>
        )}
        {mode === 'dropdown' && showShortcut && !query && <kbd aria-hidden="true">/</kbd>}
      </div>
      {showList && (
        <div className="search-results" role="presentation">
          {selectedIpo ? <IpoDetails company={selectedIpo} onBack={() => { setSelectedIpo(null); inputRef.current?.focus(); }} /> : <>
          {!trimmed && !!idle.recent.length &&
            <div className="search-section-title"><span>最近開過</span><button type="button" onClick={() => sitePreferences.clearRecent()}>清除</button></div>}
          <ul id={listId} role="listbox" aria-label="搜尋結果">
            {(trimmed ? results : results.slice(0, idle.recent.length)).map(option)}
          </ul>
          {!trimmed && !!idle.favorites.length && <>
            <div className="search-section-title">
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}><Star size={14} aria-hidden="true" /><span>自選</span></span>
            </div>
            <ul id={listId + '-favorites'} role="listbox" aria-label="自選股票">
              {results.slice(idle.recent.length, idle.recent.length + idle.favorites.length)
                .map((row, i) => option(row, idle.recent.length + i))}
            </ul>
          </>}
          {!trimmed && ipoResults.length > 0 && <>
            <div className="search-section-title"><button type="button" aria-expanded={ipoExpanded}
              aria-controls={listId + '-ipo'} onClick={() => setIpoExpanded(value => !value)}>
              <span>近期 IPO</span><span aria-hidden="true">{ipoExpanded ? ' ▴' : ' ▾'}</span>
            </button></div>
            <ul id={listId + '-ipo'} role="listbox" aria-label="近期 IPO" hidden={!ipoExpanded}>
              {results.slice(idle.recent.length + idle.favorites.length).map((row, i) => option(row, idle.recent.length + idle.favorites.length + i))}
            </ul>
          </>}
          {trimmed && !results.length && !pending && (
            <p className="search-empty">
              {unsupportedMainlandSymbol(trimmed) ? MAINLAND_UNSUPPORTED_MESSAGE : currentRemote?.failed ? '股票清單暫時無法載入，請輸入完整代號（例如 2330.TW、NVDA）。' : `找不到「${trimmed}」相關的股票`}
            </p>
          )}
          {pending && !results.some(mayAutoSelect) && <p className="search-empty" role="status">搜尋中…</p>}
          {results.some(item => item.kind === 'ipo') && <p className="search-empty">{ipos?.reason ?? 'IPO 包含申報與近期掛牌資料，請以官方公告為準。'}</p>}
          </>}
        </div>
      )}
    </div>
  );
}
