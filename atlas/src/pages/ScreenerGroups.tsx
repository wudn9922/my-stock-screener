import { useEffect, useMemo, useRef, useSyncExternalStore } from 'react';
import { ChevronDown, Globe2 } from 'lucide-react';
import type { PageProps } from './pageProps';
import { type GroupItem, type Report, type ReportGroup } from '../report/schema';
import { SignalOutcomesCard } from '../ui/SignalOutcomesCard';
import { LEGACY_TRENDING_GROUP_KEY, US_HOT_GROUP_KEY, usHotGroup, usHotNotes } from '../report/usHot';
import { latentCriteria } from './screenerLabels';
import { statusCounts } from './screenerItems';
import { UNIVERSE_GROUP_KEYS, UNIVERSE_LABELS, universeGroup, universeMarketOf, type UniverseMarketKey } from '../report/universe';
import { watchlistStore } from '../watchlists/store';
import { isScreenerWatchlistKey, screenerWatchlist, screenerWatchlistKey, watchlistScreenerGroup } from '../watchlists/screenerSource';
import type { Dispatch, ReactNode, SetStateAction } from 'react';
import { useUniverse, useUsHot } from './useScreenerSources';

const KIND_LABELS: Record<ReportGroup['kind'], string> = { fixed: '精選', custom: '自訂', scan: '掃描' };
const MARKETS: UniverseMarketKey[] = ['TW', 'US'];
export const EMPTY_GROUP_ITEMS: GroupItem[] = [];

export function screenerGroupLabel(group: Pick<ReportGroup, 'key' | 'name' | 'kind'>): string {
  const label = group.name.replace(/^(?:🇹🇼|🇺🇸)?\s*(?:台股|美股)\s*[-－]?\s*/u, '');
  if (group.kind === 'custom' && label === '全市場') return '我的全市場條件';
  if (group.key === 'us_all') return '標普 500 成分股潛伏';
  if (group.kind === 'fixed' && group.key === 'tw_all') return '全市場潛伏';
  return label;
}

function GroupChips({
  groups,
  reportDay,
  active,
  universeCounts,
  hotGroup,
  onChange,
  compactMarket,
}: {
  groups: readonly ReportGroup[];
  reportDay: string;
  active: string;
  universeCounts: Partial<Record<UniverseMarketKey, number>>;
  hotGroup: ReportGroup;
  onChange: (key: string) => void;
  /** Phone and tablet: only this market's row is shown (the 台股｜美股 switch picks it). */
  compactMarket?: UniverseMarketKey;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.scrollIntoView?.({ block: 'nearest', inline: 'center' });
  }, [active]);
  return (
    <div className="group-chips" ref={ref} role="group" aria-label="選股群組">
      {MARKETS.map((market) => {
        const list = groups.filter((group) => group.market === market);
        const universeKey = UNIVERSE_GROUP_KEYS[market];
        return (
          <div key={market} role="group" aria-label={market === 'TW' ? '台股選股群組' : '美股選股群組'} className={compactMarket && compactMarket !== market ? 'chip-row is-other-market' : 'chip-row'}>
            <span className="chip-row-label">{market === 'TW' ? '台股' : '美股'}</span>
            <button
              type="button"
              className={`chip universe-chip ${universeKey === active ? 'active' : ''}`}
              aria-pressed={universeKey === active}
              aria-label={UNIVERSE_LABELS[market]}
              title={`${UNIVERSE_LABELS[market]}：數字為來源名單總檔數，不是符合檔數`}
              onClick={() => onChange(universeKey)}
            >
              <Globe2 size={14} aria-hidden="true" />
              全市場篩選
              {universeCounts[market] !== undefined && <span className="chip-count">{universeCounts[market]}</span>}
            </button>
            {market === 'US' && (
              <button type="button" className={`chip ${active === US_HOT_GROUP_KEY ? 'active' : ''}`}
                aria-pressed={active === US_HOT_GROUP_KEY} onClick={() => onChange(US_HOT_GROUP_KEY)}>
                美股熱門
                {hotGroup.items.length > 0 && <span className="chip-count">{hotGroup.items.length}</span>}
              </button>
            )}
            {list.map((group) => {
              const { matched, unmatched, failed } = statusCounts(group.items);
              return (
              <button
                key={group.key}
                type="button"
                className={`chip ${group.key === active ? 'active' : ''}`}
                aria-pressed={group.key === active}
                title={group.key === 'tw_all' || (group.key === 'us_all' && group.scanRule === 'daily-scan-v2')
                  ? latentCriteria(market) : group.kind === 'fixed' ? `${group.name}：日報日期 ${reportDay}，符合 ${matched} 檔、未符合 ${unmatched} 檔、資料無法判定 ${failed} 檔` : undefined}
                onClick={() => onChange(group.key)}
              >
                {screenerGroupLabel(group)}
                <span className="chip-count">{matched}</span>
                {unmatched > 0 && <span className="chip-unmatched">未符合 {unmatched}</span>}
                {failed > 0 && <span className="chip-unavailable">資料無法判定 {failed}</span>}
                {group.kind !== 'fixed' && <span className="chip-kind">{KIND_LABELS[group.kind]}</span>}
              </button>
              );
            })}
          </div>
        );
      })}
    </div>
  );
}

export function useScreenerGroup(report: Report, routeGroup?: string, appliedFilter?: string, routeMarket?: UniverseMarketKey) {
  const groupParam = routeGroup === LEGACY_TRENDING_GROUP_KEY ? US_HOT_GROUP_KEY : routeGroup;
  const groups = report.groups;
  // Resolve the deep link before activating any group-specific data hook. A
  // known explicit group (including a private list) remains authoritative.
  const explicitGroup = groupParam && (groupParam === US_HOT_GROUP_KEY || universeMarketOf(groupParam) ||
    isScreenerWatchlistKey(groupParam) || groups.some(group => group.key === groupParam));
  // No market parameter keeps the original implicit private-list selection:
  // passing the report's first key here would silently skip the account's list.
  const requested = explicitGroup || !routeMarket ? groupParam
    : groups.find(group => group.market === routeMarket)?.key ?? UNIVERSE_GROUP_KEYS[routeMarket];
  const store = watchlistStore();
  const { document: watchlists, error: watchlistError } = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const manualLists = watchlists.lists.filter(list => list.kind === 'manual');
  const ruleLists = watchlists.lists.filter(list => list.kind === 'rules');
  const manualList = screenerWatchlist(manualLists, requested, !!appliedFilter);
  const unavailableWatchlist = isScreenerWatchlistKey(requested) && !manualList;
  const isHot = requested === US_HOT_GROUP_KEY;
  const universeMarket = universeMarketOf(requested);
  const sourceMarket = manualList ? (manualList.symbols.length ? manualList.market : null) : isHot ? 'US' : universeMarket;
  const { state: universe, retry: retryUniverse } = useUniverse(sourceMarket);
  const universeData = universe.status === 'ok' ? universe.universe : null;
  const sourceMarketData = sourceMarket ? universeData?.markets[sourceMarket] : undefined;
  const universeMarketData = universeMarket ? (universeData?.markets[universeMarket] ?? null) : null;
  const { state: hot, retry: retryHot } = useUsHot(isHot);
  const hotData = hot?.status === 'ok' ? hot.data : undefined;
  const hotGroup = useMemo(() => usHotGroup(hotData, universeData?.markets.US), [hotData, universeData]);
  const hotNotes = useMemo(() => usHotNotes(hotData), [hotData]);
  const manualSource = useMemo(() => manualList ? watchlistScreenerGroup(manualList, sourceMarketData?.items ?? EMPTY_GROUP_ITEMS) : null,
    [manualList, sourceMarketData]);
  const group: ReportGroup | undefined = manualSource?.group ?? (isHot ? hotGroup : universeMarket
    ? universeMarketData
      ? universeGroup(universeMarketData)
      : { key: UNIVERSE_GROUP_KEYS[universeMarket], name: UNIVERSE_LABELS[universeMarket], market: universeMarket, kind: 'scan', maList: [20, 50, 200], items: EMPTY_GROUP_ITEMS }
    : (groups.find((g) => g.key === requested) ?? groups[0]));
  const market = group?.market ?? 'TW';
  return {
    groups, store, watchlistError, manualLists, ruleLists, manualList, unavailableWatchlist, isHot,
    universeMarket, sourceMarket, universe, retryUniverse, universeData, sourceMarketData, universeMarketData,
    hot, retryHot, hotData, hotGroup, hotNotes, manualSource, group, market,
  };
}

export type ScreenerSource = ReturnType<typeof useScreenerGroup>;

export function ScreenerGroups({
  source, group, compact, headDate, reportDay, filterText, fixedDailyGroup, scopedResults, switchMarket,
  changeGroup, navigate, changes, tablet, moreOpen, setMoreOpen, viewControls, sourceNotes,
}: {
  source: ScreenerSource;
  group: ReportGroup;
  compact: boolean;
  headDate: string;
  reportDay: string;
  filterText: string;
  fixedDailyGroup: boolean;
  scopedResults: boolean;
  switchMarket: (next: UniverseMarketKey) => void;
  changeGroup: (key: string) => void;
  navigate: PageProps['navigate'];
  changes: ReactNode;
  /** 601–1099px: settings that are rarely changed wait behind 更多, so the list starts higher. */
  tablet: boolean;
  moreOpen: boolean;
  setMoreOpen: Dispatch<SetStateAction<boolean>>;
  viewControls: ReactNode;
  sourceNotes: ReactNode;
}) {
  const { market, groups, manualLists, manualList, ruleLists, universeData, hotGroup } =
    source;
  const universeCounts: Partial<Record<UniverseMarketKey, number>> = {};
  for (const key of MARKETS) if (universeData?.markets[key]) universeCounts[key] = universeData.markets[key]!.items.length;

  const sourceRow = (
      <div className="screener-watchlist-source">
        {manualLists.length + ruleLists.length > 0 ? <label>
          <span>篩選來源</span>
          <select aria-label="自選清單篩選來源" value={manualList ? group.key : ''} onChange={event => {
            const key = event.target.value;
            const rule = ruleLists.find(list => screenerWatchlistKey(list.id) === key);
            // A tracked list needs its canonical fresh-data evaluation, not a snapshot of its last visit.
            if (rule) navigate({ page: 'watchlist', list: rule.id });
            else if (key) changeGroup(key);
            else changeGroup(UNIVERSE_GROUP_KEYS[market]);
          }}>
            <option value="">市場／策略群組</option>
            {manualLists.length > 0 && <optgroup label="手動自選清單">
              {manualLists.map(list => <option key={list.id} value={screenerWatchlistKey(list.id)}>
                {list.market === 'TW' ? '台股' : '美股'} · {list.name}（{new Set(list.symbols).size} 檔）
              </option>)}
            </optgroup>}
            {ruleLists.length > 0 && <optgroup label="條件自選（前往追蹤）">
              {ruleLists.map(list => <option key={list.id} value={screenerWatchlistKey(list.id)}>
                {list.market === 'TW' ? '台股' : '美股'} · {list.name} · 查看追蹤
              </option>)}
            </optgroup>}
          </select>
        </label> : <span className="muted">篩選來源：市場／策略群組</span>}
        <button type="button" className="text-button" onClick={() => navigate({ page: 'console', view: 'lists' })}>管理自選清單</button>
      </div>
  );
  const about = (
    <>
      {(group.key === 'tw_all' || (group.key === 'us_all' && group.scanRule === 'daily-scan-v2')) && <p className="screener-source-caption">{latentCriteria(market)}</p>}
      {group.key === 'us_all' && group.scanRule !== 'daily-scan-v2' && <p className="screener-source-caption">這份日報仍使用舊規則；新條件只適用於改版後發布的清單。</p>}
      {scopedResults && <div className="screener-scope" role="group" aria-label="目前篩選範圍">
        <div className="screener-scope-copy">
          <b>目前範圍：{fixedDailyGroup ? `固定日報分組 · ${group.name}` : UNIVERSE_LABELS[market]}</b>
          <p>{fixedDailyGroup
            ? `日報日期 ${reportDay} · 分組主要數字為符合當日條件的檔數，範圍限於本分組。`
            : '全市場數字為來源名單總檔數，固定分組的主要數字為日報符合檔數。'}</p>
        </div>
        {fixedDailyGroup && <div className="screener-scope-action">
          <button type="button" className="text-button" onClick={() => changeGroup(UNIVERSE_GROUP_KEYS[market])}>改用{UNIVERSE_LABELS[market]}</button>
          {filterText && <span>切換後請重新套用篩選條件</span>}
        </div>}
      </div>}
    </>
  );
  // A private list has no group chips, so its picker stays in sight: it is the only way to see or change the source.
  const sourceInMore = tablet && !manualList;

  return (
    <>
      {compact && (
        <div className="screener-market-head">
          <span className="screener-head-date">資料日 {headDate}</span>
          {tablet && <button type="button" className={moreOpen ? 'screener-more-toggle open' : 'screener-more-toggle'}
            aria-expanded={moreOpen} aria-controls="screener-more" onClick={() => setMoreOpen(open => !open)}>
            更多<ChevronDown size={16} aria-hidden="true" />
          </button>}
          <div className="screener-market-switch" role="group" aria-label="市場">
            {MARKETS.map((key) => (
              <button key={key} type="button" className={key === market ? 'active' : ''} aria-pressed={key === market} onClick={() => switchMarket(key)}>
                {key === 'TW' ? '台股' : '美股'}
              </button>
            ))}
          </div>
        </div>
      )}
      {tablet && moreOpen && <div className="screener-more" id="screener-more" role="group" aria-label="更多選股設定">
        {sourceInMore && sourceRow}
        {viewControls && <div className="screener-view-tools">{viewControls}</div>}
        {about}
        <div className="screener-notes">{sourceNotes}</div>
      </div>}
      {!sourceInMore && <div className="screener-context">
      {sourceRow}
      {/* Phone and tablet keep these below the list, so the list starts higher. */}
      {!compact && changes}
      {!compact && <SignalOutcomesCard market={market} />}
      </div>}
      {!manualList && <GroupChips groups={groups} reportDay={reportDay} active={group.key} universeCounts={universeCounts} hotGroup={hotGroup} onChange={changeGroup}
        compactMarket={compact ? market : undefined} />}
      {!tablet && about}
    </>
  );
}
