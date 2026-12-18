import { screenerCsv, screenerCsvName } from './screenerCsv';
import { ArrowDownUp, Search, SlidersHorizontal } from 'lucide-react';
import type { PageProps } from './pageProps';
import { type ReportGroup } from '../report/schema';
import { MONTH_RETURN_PERIOD } from './screenerLabels';
import { SORT_LABELS, type SortMode } from './screenerItems';
import { serializeFilters, type FilterState } from './screenerFilters';
import { UNIVERSE_GROUP_KEYS } from '../report/universe';
import { createWatchlist } from '../watchlists/model';
import type { Dispatch, RefObject, SetStateAction } from 'react';
import type { ScreenerSource } from './ScreenerGroups';
import type { ScreenerResults } from './useScreenerResults';

export function screenerToolbar({
  source, results, group, compact, actionsBlocked, charts, setCharts, savingList, setSavingList, listName,
  setListName, saveError, setSaveError, filters, query, setQuery, navigate, filterButtonRef, sheetOpen,
  setSheetOpen, groupPending, headDate, scopedResults, resultCount, setSort,
}: {
  source: ScreenerSource;
  results: ScreenerResults;
  group: ReportGroup;
  compact: boolean;
  actionsBlocked: boolean;
  charts: boolean;
  setCharts: Dispatch<SetStateAction<boolean>>;
  savingList: boolean;
  setSavingList: Dispatch<SetStateAction<boolean>>;
  listName: string;
  setListName: (value: string) => void;
  saveError: string | null;
  setSaveError: (value: string | null) => void;
  filters: FilterState;
  query: string;
  setQuery: (value: string) => void;
  navigate: PageProps['navigate'];
  filterButtonRef: RefObject<HTMLButtonElement | null>;
  sheetOpen: boolean;
  setSheetOpen: (value: boolean) => void;
  groupPending: boolean;
  headDate: string;
  scopedResults: boolean;
  resultCount: string;
  setSort: (value: SortMode) => void;
}) {
  const { store, market, manualList, isTrending, universeMarketData } = source;
  const { items, groupItems, observationDate, chips, activeSort, sortModes } = results;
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

  const tools = (
    <>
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
              <option key={mode} value={mode} title={mode === 'r21' ? MONTH_RETURN_PERIOD : undefined}>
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
        <button type="button" className="ghost-button" disabled={actionsBlocked || !items.length} title={csvTitle} onClick={exportCsv}>匯出 CSV</button>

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
    </>
  );
  const dock = compact && (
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
  );
  return { tools, dock };
}
