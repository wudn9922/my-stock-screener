import { SCREENER_DISPLAY_GROUPS, type ScreenerDisplayMode } from './ScreenerDisplayGroup';
import type { useScreenerViewport } from './useScreenerViewport';
import { Info } from 'lucide-react';
import type { PageProps } from './pageProps';
import { type GroupItem, type ReportGroup } from '../report/schema';
import { type PeFigures } from '../app/dataSources';
import { chartList } from '../app/listContext';
import { STATUS_VIEW_LABELS } from './screenerItems';
import { type FilterState } from './screenerFilters';
import { UNIVERSE_LABELS, type UniverseMarketKey } from '../report/universe';
import { displayTicker } from '../ui/format';
import { PageState } from '../ui/PageState';
import { foreignSteadyPill } from '../report/foreignRanking';
import { matchingPatterns } from '../report/chartPatterns';
import { StockChartList } from '../ui/StockChartList';
import { useStockParameters } from '../cloud/useStockParameters';
import type { ScreenerSource } from './ScreenerGroups';
import type { ScreenerResults } from './useScreenerResults';
import type { UniverseState } from './useScreenerSources';
import { Row } from './ScreenerResultRow';

/** Placeholder while a full-market list loads, or why it cannot be shown. */
function UniverseStatus({ state, market, onRetry }: { state: UniverseState; market: UniverseMarketKey; onRetry: () => void }) {
  if (state.status === 'idle' || state.status === 'loading') return <PageState kind="loading" title="載入全市場資料…" />;
  if (state.status === 'ok')
    return <PageState kind="empty" title={`${UNIVERSE_LABELS[market]}資料尚未產生`} message="每日報告更新後提供。你仍可使用其他群組。" />;
  return (
    <PageState
      kind={state.status === 'missing' ? 'empty' : 'error'}
      title={state.status === 'missing' ? '全市場資料尚未產生' : '全市場資料暫時無法顯示'}
      message={`${state.message}你仍可使用其他群組。`}
      onRetry={onRetry}
    />
  );
}

import type {useColumns} from '../ui/MarketColumns';
export function ScreenerResultList({columns,
  source, results, group, compact, filters, query, displayMode, universePending, charts, chartParameters,
  chartListContext, viewport, slice, pe, setExplainSymbol, setSheetOpen, navigate,
  openChart,
}: {
  columns:ReturnType<typeof useColumns>;
  source: ScreenerSource;
  results: ScreenerResults;
  group: ReportGroup;
  compact: boolean;
  filters: FilterState;
  query: string;
  displayMode: ScreenerDisplayMode;
  universePending: boolean;
  charts: boolean;
  chartParameters: ReturnType<typeof useStockParameters>;
  chartListContext: ReturnType<typeof chartList>;
  viewport: ReturnType<typeof useScreenerViewport>;
  slice: GroupItem[];
  pe: Record<string, PeFigures>;
  setExplainSymbol: (value: string) => void;
  setSheetOpen: (value: boolean) => void;
  navigate: PageProps['navigate'];
  openChart: PageProps['openChart'];
}) {
  const { listRef, start, rowHeight, cards, density } = viewport;
  const { market, manualList, isHot, hotData, hot, retryHot, hotNotes, universe, sourceMarket,
    retryUniverse, universeMarket } = source;
  const reportRoster = !manualList && !isHot && !universeMarket && group.kind !== 'scan' &&
    group.key !== 'tw_all' && group.key !== 'us_all';
  const emptyRoster = reportRoster && !group.items.length && group.configuredCount === 0;
  const { items, pills, activeView, counts, chips, growth, growthSourceFailed, fixedMAs, barScale, observationDate,
    insiderBlocked, insiderBuys, insiderSourceStatus, setInsiderAttempt, monthlyRevenueBlocked,
    monthlyRevenue, setMonthlyRevenueAttempt, growthBlocked, setGrowthAttempt, peFigures, retryPe, peRiver,
    retryPeRiver, ambushUnavailable, valuationStatus, chartPatterns, patternsBlocked, setPatternsAttempt, foreignRanking, foreignBlocked, setForeignAttempt } = results;
  const appliedCount = chips.filter((chip) => !chip.unavailable).length;
  // The header names one MA only when every shown row measures against that same period.
  const groupFirstMa = group.maList[0];
  const firstMa = groupFirstMa !== undefined && items.every(item => !item.maList.length || item.maList[0] === groupFirstMa) ? groupFirstMa : undefined;

  return (
    <>
      {!charts && (cards || density === 'compact' ? (
        <div className="screener-head" aria-hidden="true">
          <span>代號／名稱</span>
          {cards && <span className="num">收盤</span>}
          <span className="num">漲跌幅</span>
        </div>
      ) : compact ? (
        <div className="screener-head" aria-hidden="true">
          <span>代號／名稱</span>
          <span className="head-ma">{displayMode !== 'default' ? SCREENER_DISPLAY_GROUPS[displayMode] : pills.length ? '指標' : firstMa ? `距 MA${firstMa}` : '均線乖離'}</span>
          <span className="num">本益比</span>
          <span className="num">收盤／漲跌</span>
        </div>
      ) : (
        <div className="screener-head market-head" role="row">
          {columns.headers(displayMode==='default'?['symbol','ma','rs','high','ratio','month','pe','price']:['symbol',displayMode,'pe','price'])}
        </div>
      ))}
      {isHot && !hotData ? (
        <PageState kind={!hot ? 'loading' : hot.status === 'error' ? 'error' : 'empty'}
          title={hot && hot.status !== 'ok' ? hot.message : '載入美股熱門…'}
          onRetry={hot ? retryHot : undefined} />
      ) : universePending ? (
        <UniverseStatus state={universe} market={sourceMarket!} onRetry={retryUniverse} />
      ) : insiderBlocked ? (
        <PageState kind={market === 'US' && insiderBuys === undefined ? 'loading' : 'error'}
          title={insiderSourceStatus ?? ''}
          message="內部人買進條件尚未驗證，不會顯示未經篩選的結果。"
          onRetry={insiderBuys === null ? () => setInsiderAttempt(attempt => attempt + 1) : undefined} />
      ) : foreignBlocked ? (
        <PageState kind={foreignRanking === undefined ? 'loading' : 'error'} title={foreignBlocked}
          message="外資買進條件尚未驗證，不會顯示未經篩選的結果。"
          onRetry={foreignRanking === null ? () => setForeignAttempt(attempt => attempt + 1) : undefined} />
      ) : patternsBlocked ? (
        <PageState kind={chartPatterns === undefined ? 'loading' : 'error'} title={patternsBlocked}
          message="型態條件尚未驗證，不會顯示未經篩選的結果。"
          onRetry={chartPatterns === null ? () => setPatternsAttempt(attempt => attempt + 1) : undefined} />
      ) : monthlyRevenueBlocked ? (
        <PageState
          kind={monthlyRevenue === undefined ? 'loading' : 'error'}
          title={monthlyRevenue === undefined ? '載入月營收資料…' : '月營收資料尚未產生或暫時無法取得'}
          message="月營收條件尚未驗證；請等待資料、重試或移除條件。不會顯示未經篩選的結果。"
          onRetry={monthlyRevenue === null ? () => setMonthlyRevenueAttempt(attempt => attempt + 1) : undefined}
        />
      ) : growthBlocked ? (
        <PageState
          kind={growth === undefined ? 'loading' : 'error'}
          title={growth === undefined ? '載入基本面資料（財報成長）…'
            : growth === null ? '基本面資料（財報成長）尚未產生或暫時無法取得'
              : '所選財報成長條件缺少比較資料'}
          message={growth
            ? '已取得部分成長資料，但所選條件的比較欄位或群組財報品質資料無法驗證；請重試或移除條件。不會顯示未經驗證的結果。'
            : '已套用的財報成長條件尚未驗證；請等待資料、重試或移除條件。不會顯示未經篩選的結果。'}
          onRetry={growth !== undefined ? () => setGrowthAttempt(attempt => attempt + 1) : undefined}
        />
      ) : (filters.pe || filters.excludeHighNonOp) && peFigures === undefined ? (
        <PageState kind="loading" title="載入本益比資料…" />
      ) : (filters.pe || filters.excludeHighNonOp) && peFigures === null ? (
        <PageState kind="error" title="本益比資料尚未產生或暫時無法取得" message="請重新載入，或移除本益比條件；不會顯示未經篩選的結果。" onRetry={retryPe} />
      ) : filters.per && peRiver === undefined ? (
        <PageState kind="loading" title="載入本益比河流資料…" />
      ) : filters.per && peRiver === null ? (
        <PageState kind="error" title="本益比河流資料尚未產生或暫時無法取得" message="請重新載入，或移除河流分位條件；不會顯示未經篩選的結果。" onRetry={retryPeRiver} />
      ) : ambushUnavailable ? (
        <PageState kind="error" title={ambushUnavailable} message="流動性條件無法套用；請移除條件或等資料更新。" />
      ) : valuationStatus ? (
        <PageState kind="error" title="這個群組的股票沒有可用的本益比河流" message="河流分位條件尚未驗證；請移除該條件。" />
      ) : charts && items.length > 0 ? (
        <div className="screener-charts">
          {chartParameters.error && <p role="status">{chartParameters.error}</p>}
          <StockChartList key={group.key} rows={items} parameters={chartParameters.stocks} groupPeriods={group.maList}
            openChart={options => openChart({ ...options, tf: '1D', maList: items.find(item => item.symbol === options.symbol)?.maList, list: chartListContext })} />
        </div>
      ) : (
        <div className="screener-list card" ref={listRef} role="list" aria-label={`${group.name}篩選結果`}>
          {items.length ? (
            <div className="screener-rows" style={{ height: items.length * rowHeight }}>
              {slice.map((item, offset) => (
                <div role="listitem" key={item.symbol}>
                  <Row
                    item={item}
                    marketDate={observationDate}
                    pe={peFigures?.[item.symbol] ?? pe[item.symbol]}
                    pills={pills}
                    growth={growth}
                    growthSourceFailed={growthSourceFailed}
                    filters={filters}
                    fixedMAs={fixedMAs}
                    top={(start + offset) * rowHeight}
                    compact={compact}
                    cards={cards}
                    simple={density === 'compact'}
                    barScale={barScale}
                    displayMode={displayMode}
                    foreign={filters.fbuy ? foreignSteadyPill(foreignRanking, item.symbol, filters.fbuy) : undefined}
                    patterns={filters.kp ? matchingPatterns(chartPatterns, market, item.symbol, filters.kp) : undefined}
                    hot={isHot ? hotNotes.get(item.symbol) : undefined}
                    onOpen={() => openChart({ symbol: item.symbol, name: item.name, tf: '1D', maList: item.maList, list: chartListContext })}
                  />
                  <button type="button" className="screener-why" style={{ top: (start + offset) * rowHeight }}
                    aria-label={`查看 ${displayTicker(item.symbol)} 名單原因`} aria-haspopup="dialog"
                    onClick={() => setExplainSymbol(item.symbol)}>
                    <Info size={17} aria-hidden="true" />
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="list-empty">
              {emptyRoster && <div>這個群組還沒有股票，<span className="screener-roster-action">可以到「<button type="button" className="text-button"
                onClick={() => navigate({ page: 'console', view: 'lists' })}>管理自選清單</button>」加入。</span></div>}
              {manualList?.symbols.length === 0 ? (
                <>這份手動自選清單還沒有股票。<br />
                  <button type="button" className="text-button" onClick={() => navigate({ page: 'console', view: 'lists' })}>加入或移除股票</button></>
              ) : query ? (
                `沒有符合「${query}」的股票`
              ) : appliedCount ? (
                <>
                  沒有符合篩選條件的股票
                  <br />
                  <button type="button" className="text-button" onClick={() => setSheetOpen(true)}>
                    調整條件
                  </button>
                </>
              ) : emptyRoster ? null : reportRoster && !group.items.length ? (
                group.configuredCount !== undefined
                  ? `群組已設定 ${group.configuredCount} 檔股票，今日日報沒有可判定的結果。`
                  : '此群組今日沒有結果，日報未提供可核實的設定檔數。'
              ) : activeView === 'matched' && !counts.matched && counts.unmatched + counts.failed > 0 ? (
                <>此群組今日沒有符合的股票
                  {counts.unmatched > 0 && ` · 未符合 ${counts.unmatched} 檔`}
                  {counts.failed > 0 && ` · 資料無法判定 ${counts.failed} 檔`}</>
              ) : (
                activeView === 'all' ? '此群組今日沒有股票' : `此群組今日沒有${STATUS_VIEW_LABELS[activeView]}的股票`
              )}
            </div>
          )}
        </div>
      )}
    </>
  );
}
