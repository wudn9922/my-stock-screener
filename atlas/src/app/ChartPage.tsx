import { App, type ChartWorkspaceProps } from './App';
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { getChartStore } from './chartStore';
import { ChartPeHistory } from '../ui/financials/ChartPeHistory';
import { TAIWAN_SYMBOL_REGEX } from '../market-data/MarketProfile';
import { loadSymbolCatalog } from '../market-data/SymbolCatalog';

/** Lazy route entry for the chart workspace (engine, drawings, panels and their styles). */
export default function ChartPage({ listNav, ...props }: ChartWorkspaceProps & {
  /** Previous/next bar of the list the chart was opened from; it takes its height out of the chart viewport. */
  listNav?: ReactNode;
}) {
  const store = getChartStore();
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const symbol = state.app.activeSymbol;
  const pe = useRef<HTMLDivElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = viewport.current;
    const main = element?.closest<HTMLElement>('.site-main');
    if (!element || !main || props.active === false) return;
    const account = main.querySelector<HTMLElement>(':scope > .site-account-flow');
    const resize = () => {
      const style = getComputedStyle(main);
      const padding = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
      element.style.setProperty('--chart-viewport-height', `${Math.max(0, main.clientHeight - padding - (account?.getBoundingClientRect().height ?? 0))}px`);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(main);
    if (account) observer.observe(account);
    resize();
    return () => observer.disconnect();
  }, [props.active]);
  // Use the official issuer/fund catalog, never a ticker-prefix or name heuristic.
  // App's company-name lookup shares this request. Until it settles, do not mount
  // a stock EPS loader that a known fund would immediately have to cancel.
  const marketTaiwan = TAIWAN_SYMBOL_REGEX.test(symbol);
  const [taiwanFunds, setTaiwanFunds] = useState<ReadonlySet<string> | null>(null);
  useEffect(() => {
    if (!marketTaiwan || props.active === false || state.app.provider === 'demo' || taiwanFunds) return;
    const abort = new AbortController();
    void loadSymbolCatalog(abort.signal).then(entries => {
      if (!abort.signal.aborted) setTaiwanFunds(new Set(entries.filter(entry => entry.kind === 'etf').map(entry => entry.symbol)));
    }, () => {
      if (!abort.signal.aborted) setTaiwanFunds(new Set());
    });
    return () => abort.abort();
  }, [marketTaiwan, props.active, state.app.provider, taiwanFunds]);
  const knownFund = taiwanFunds?.has(symbol) === true;
  const showPe = props.active !== false && state.app.provider !== 'demo' && !symbol.startsWith('^');
  const showStockHistory = showPe && !knownFund && (!marketTaiwan || taiwanFunds !== null);
  return (
    <><div ref={viewport} className="chart-page-layout">
      {listNav}
      <App {...props} onShowPeChart={showStockHistory ? () => {
        pe.current?.focus({ preventScroll: true });
        pe.current?.scrollIntoView({ block: 'start', behavior: 'smooth' });
      } : undefined} />
    </div>
    {showPe && knownFund && <section className="card chart-pe-history" aria-label={`${symbol} 本益比走勢`}>
      <div className="chart-pe-heading"><h2>本益比走勢</h2></div>
      <p>ETF 不適用以單一公司歷史 EPS 計算的本益比走勢。</p>
    </section>}
    {showStockHistory && <div ref={pe} tabIndex={-1}><ChartPeHistory key={symbol} symbol={symbol} /></div>}</>
  );
}
