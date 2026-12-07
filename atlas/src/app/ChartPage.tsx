import { App, type ChartWorkspaceProps } from './App';
import { useRef, useSyncExternalStore, type ReactNode } from 'react';
import { ChartViewport } from '../ui/ChartViewport';
import { getChartStore } from './chartStore';
import { ChartPeHistory } from '../ui/financials/ChartPeHistory';

/** Lazy route entry for the chart workspace (engine, drawings, panels and their styles). */
export default function ChartPage({ listNav, ...props }: ChartWorkspaceProps & {
  /** Previous/next bar of the list the chart was opened from; it takes its height out of the chart viewport. */
  listNav?: ReactNode;
}) {
  const store = getChartStore();
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const symbol = state.app.activeSymbol;
  const pe = useRef<HTMLDivElement>(null);
  const showPe = props.active !== false && state.app.provider !== 'demo' && !symbol.startsWith('^');
  return (
    <><ChartViewport active={props.active}>
      {listNav}
      <App {...props} onShowPeChart={showPe ? () => {
        pe.current?.focus({ preventScroll: true });
        pe.current?.scrollIntoView({ block: 'start', behavior: 'smooth' });
      } : undefined} />
    </ChartViewport>
    {showPe && <div ref={pe} tabIndex={-1}><ChartPeHistory key={symbol} symbol={symbol} /></div>}</>
  );
}
