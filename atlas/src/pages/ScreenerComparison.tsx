import { nearMaEvidence } from './screenerContext';
import type { PageProps } from './pageProps';
import { type ReportGroup } from '../report/schema';
import { ConsoleDialog } from '../ui/ConsoleDialog';
import { ScreenerChanges } from '../ui/ScreenerChanges';
import { type FilterState } from './screenerFilters';
import { displayTicker } from '../ui/format';
import type { ScreenerSource } from './ScreenerGroups';
import type { ScreenerResults } from './useScreenerResults';

export function ScreenerComparison({
  source, results, group, filters, query, explainSymbol, setExplainSymbol, openChart,
}: {
  source: ScreenerSource;
  results: ScreenerResults;
  group: ReportGroup;
  filters: FilterState;
  query: string;
  explainSymbol: string;
  setExplainSymbol: (value: string) => void;
  openChart: PageProps['openChart'];
}) {
  const { market, manualList, isTrending } = source;
  const { items, chips, activeView, resultsBlocked } = results;
  const selected = explainSymbol ? items.find(item => item.symbol === explainSymbol) : undefined;
  const maEvidence = selected?.note ? nearMaEvidence(selected.note) : [];
  const explain = (history: string) => selected && (
    <ConsoleDialog title={`${displayTicker(selected.symbol)} ${selected.name} · 名單原因`} onClose={() => setExplainSymbol('')}>
      <p>{group.name} · {selected.asOf ?? '資料日不明'}</p>
      <p>{selected.status === 'failed' ? '缺少有效行情，無法判定。' : selected.status === 'unmatched'
        ? '未符合分組條件，目前檢視包含未符合股票。' : group.kind === 'scan' ? '入選當日掃描名單。' : '列於目前選取的名單。'}</p>
      {selected.note && (maEvidence.length > 0 ? <>
        <p>接近 {maEvidence.join('、')}</p>
        <details className="research-disclosure">
          <summary>完整判定資料</summary>
          <p>{selected.note}</p>
        </details>
      </> : <p>{selected.note}</p>)}
      {chips.length > 0 && <p>目前條件：{chips.map(chip => chip.label + (chip.unavailable ? '（未套用）' : '')).join('、')}</p>}
      <p>{history}</p>
      <button type="button" className="ghost-button" onClick={() => setExplainSymbol('')}>關閉</button>
    </ConsoleDialog>
  );
  const changes = !isTrending && !manualList && !resultsBlocked && !filters.insiderCluster
    ? <ScreenerChanges market={market} group={group.key} filters={filters} query={query} view={activeView}
        openChart={openChart} selected={selected} explain={explain} />
    : explain('這份清單或條件不支援歷史名單比較。');
  return changes;
}
