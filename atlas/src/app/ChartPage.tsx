import { MAINLAND_UNSUPPORTED_MESSAGE, unsupportedMainlandSymbol } from '../market-data/MarketProfile';
import { PageState } from '../ui/PageState';
import { App, type ChartWorkspaceProps } from './App';
import { useSyncExternalStore, type ReactNode } from 'react';
import { ChartViewport } from '../ui/ChartViewport';
import { getChartStore } from './chartStore';

/** Lazy route entry for the chart workspace (engine, drawings, panels and their styles). */
export default function ChartPage({ listNav, ...props }: ChartWorkspaceProps & {
  /** Previous/next bar of the list the chart was opened from; it takes its height out of the chart viewport. */
  listNav?: ReactNode;
}) {
  const store = getChartStore();
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const symbol = state.app.activeSymbol;
  const unsupportedSelection = props.active !== false && !props.request && unsupportedMainlandSymbol(symbol);
  if (unsupportedSelection)
    return <PageState kind="empty" title={`${symbol}：${MAINLAND_UNSUPPORTED_MESSAGE}`}>
      <button className="ghost-button" type="button" onClick={props.onOpenSearch}>搜尋其他代號</button>
    </PageState>;
  return <ChartViewport active={props.active}>
    {listNav}
    <App {...props} />
  </ChartViewport>;
}
