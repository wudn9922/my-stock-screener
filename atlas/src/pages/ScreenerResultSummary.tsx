import { sitePreferences, type ScreenerDensity } from '../app/sitePreferences';
import { ScreenerDisplaySelector, type ScreenerDisplayMode } from './ScreenerDisplayGroup';
import { X } from 'lucide-react';
import type { PageProps } from './pageProps';
import { LEVEL_TEXT } from '../ui/financials/qualityLabels';
import { US_HOT_DISCLAIMER } from '../report/usHot';
import { STATUS_VIEWS, STATUS_VIEW_LABELS, isGrowthPill, type StatusView } from './screenerItems';
import { growthRecordFor, needsMonthlyRevenue, parseFilters, removeFilter, type ChipId, type FilterState } from './screenerFilters';
import { formatDateTime } from '../ui/format';
import type { Dispatch, SetStateAction } from 'react';
import type { ScreenerSource } from './ScreenerGroups';
import type { ScreenerResults } from './useScreenerResults';

type SourceData = ScreenerSource['universeMarketData'];

/** 精簡／詳細 and 欄位: beside the result count, or in the tablet's 更多 panel. */
export function ScreenerViewControls({ density, displayMode, setDisplayMode }: {
  density: ScreenerDensity;
  displayMode: ScreenerDisplayMode;
  setDisplayMode: (value: ScreenerDisplayMode) => void;
}) {
  return (
    <>
    <div className="segmented screener-density" role="group" aria-label="選股結果顯示方式">
      {(['compact', 'detail'] as const).map(value => (
        <button type="button" key={value} aria-pressed={value === density} className={value === density ? 'active' : ''}
          onClick={() => sitePreferences.setScreenerDensity(value)}>{value === 'compact' ? '精簡' : '詳細'}</button>
      ))}
    </div>
    {density === 'detail' && <ScreenerDisplaySelector mode={displayMode} onSelect={setDisplayMode} />}
    </>
  );
}

/** Where the full-market list comes from and how many stocks it holds. */
export function ScreenerSourceMeta({ data }: { data: SourceData }) {
  if (!data) return null;
  return (
    <p className="screener-meta" title={data.universe}>
      {data.rosterCounts
        ? <>原始名單 {data.rosterCounts.listed.toLocaleString('en-US')} 檔 · 有資料 {data.rosterCounts.rows.toLocaleString('en-US')} 檔（含指標異常 {data.rosterCounts.anomalies.toLocaleString('en-US')} 檔） · 篩選前可用 {data.items.length.toLocaleString('en-US')} 檔</>
        : <>{data.items.length.toLocaleString('en-US')} 檔</>}
      {data.asOf ? ` · 資料日 ${formatDateTime(data.asOf, false)}` : ''} · 相對強弱基準{' '}
      {data.benchmark === '^TWII' ? '加權指數' : data.benchmark} · {data.universe}
    </p>
  );
}

export function ScreenerSourceNote({ data, open, setOpen }: { data: SourceData; open: boolean; setOpen: Dispatch<SetStateAction<boolean>> }) {
  if (!data?.note) return null;
  return (
    <button
      type="button"
      className={`screener-note ${open ? 'open' : ''}`}
      aria-expanded={open}
      aria-label={`名單範圍說明：${data.note}`}
      onClick={() => setOpen((value) => !value)}
    >
      名單範圍說明{open && <span>{data.rosterCounts && '來源所稱「列出」是有資料的列數，不是套用條件後的結果。'}{data.note}</span>}
    </button>
  );
}

export function ScreenerResultSummary({
  tablet, density, source, results, compact, filters, setFilters, setView, charts, displayMode, setDisplayMode, scopedResults,
  fixedDailyGroup, reportDay, resultCount, groupDateText, universePending, noteOpen,
  setNoteOpen, openChart,
}: {
  /** 601–1099px: the view controls and the notes about the source sit in the 更多 panel instead. */
  tablet: boolean;
  density: ScreenerDensity;
  source: ScreenerSource;
  results: ScreenerResults;
  compact: boolean;
  filters: FilterState;
  setFilters: (value: FilterState) => void;
  setView: (value: StatusView) => void;
  charts: boolean;
  displayMode: ScreenerDisplayMode;
  setDisplayMode: (value: ScreenerDisplayMode) => void;
  scopedResults: boolean;
  fixedDailyGroup: boolean;
  reportDay: string;
  resultCount: string;
  groupDateText: string | null;
  universePending: boolean;
  noteOpen: boolean;
  setNoteOpen: Dispatch<SetStateAction<boolean>>;
  openChart: PageProps['openChart'];
}) {
  const { market, manualList, manualSource, hotData, isHot, universeMarketData } = source;
  const { groupItems, viewItems, items, chips, counts, showStatusViews, activeView, monthlyMissingReasons,
    growthKeepMissing, resultsBlocked, insiderBlocked, foreignBlocked, monthlyRevenueBlocked, growthBlocked,
    ambushUnavailable, monthlyRevenue, growth, observationDate, pills } = results;
  return (
    <>
      {isHot && hotData && <p className="screener-meta us-hot-meta">
        資料日 {formatDateTime(hotData.asOf, false)} · {US_HOT_DISCLAIMER}
      </p>}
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
      {!charts && !tablet && <ScreenerViewControls density={density} displayMode={displayMode} setDisplayMode={setDisplayMode} />}
      </div>
      {chips.length > 0 && (
        <div className="active-filters" role="group" aria-label="已套用的篩選條件">
          <span className="active-filters-count" aria-live="polite">
            {resultsBlocked ? (insiderBlocked ? '內部人買進條件尚未驗證' : foreignBlocked ? '外資買進條件尚未驗證' : monthlyRevenueBlocked ? '月營收條件尚未驗證' : growthBlocked ? '財報成長條件尚未驗證' : ambushUnavailable ? '潛伏流動性條件尚未驗證' : '估值條件尚未驗證') : monthlyMissingReasons.length && filters.keepMissing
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
      <div className="screener-notes">
      {!tablet && <ScreenerSourceMeta data={universeMarketData} />}
      {/* Phone and tablet show this date in the page head instead. */}
      {compact && !universeMarketData && groupDateText && (
        <p className="screener-meta is-in-head">資料日 {groupDateText}</p>
      )}
      {observationDate && groupItems.some(item => item.asOf !== observationDate) && (
        <p className="screener-date-notice" role="status">
          不同資料日分組排序；成交量、量比與 RS 條件只比較 {observationDate}，各列另標示不同日期。
        </p>
      )}
      {!tablet && <ScreenerSourceNote data={universeMarketData} open={noteOpen} setOpen={setNoteOpen} />}
      </div>
      {!charts && density === 'detail' && displayMode === 'default' && growth && pills.some(isGrowthPill) && (
        <p className="screener-growth-legend">推＝含推算第 4 季，低＝低信心 EPS 排除，{LEVEL_TEXT.partial}／{LEVEL_TEXT.limited}＝財報品質。點成長率查看來源。</p>
      )}
    </>
  );
}
