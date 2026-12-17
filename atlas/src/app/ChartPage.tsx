import { MAINLAND_UNSUPPORTED_MESSAGE, TAIWAN_SYMBOL_REGEX, unsupportedMainlandSymbol, isIndexSymbol } from '../market-data/MarketProfile';
import { PageState } from '../ui/PageState';
import { App, type ChartWorkspaceProps } from './App';
import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { ChartViewport } from '../ui/ChartViewport';
import { getChartStore } from './chartStore';
import { ChartPeHistory } from '../ui/financials/ChartPeHistory';
import { isKnownFund } from '../market-data/fundIdentity';
import { loadSymbolCatalog } from '../market-data/SymbolCatalog';

/** Lazy route entry for the chart workspace (engine, drawings, panels and their styles). */
export default function ChartPage({ listNav, ...props }: ChartWorkspaceProps & {
  /** Previous/next bar of the list the chart was opened from; it takes its height out of the chart viewport. */
  listNav?: ReactNode;
}) {
  const store = getChartStore();
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const symbol = state.app.activeSymbol;
  const unsupportedSelection = props.active !== false && !props.request && unsupportedMainlandSymbol(symbol);
  const pe = useRef<HTMLDivElement>(null);
  const [notFoundKey, setNotFoundKey] = useState<string>();
  const noteMissing = useCallback((ticker: string, provider: string, missing: boolean) => {
    const key = `${ticker}:${provider}`;
    setNotFoundKey(previous => missing ? key : previous === key ? undefined : previous);
  }, []);
  // Use the official issuer/fund catalog, never a ticker-prefix or name heuristic.
  // App's company-name lookup shares this request. Until it settles, do not mount
  // a stock EPS loader that a known fund would immediately have to cancel.
  const requestSymbol = props.request?.symbol?.trim().toUpperCase();
  const awaitingSymbol = !!requestSymbol && requestSymbol !== symbol && !symbol.startsWith(requestSymbol + '.');
  const marketTaiwan = TAIWAN_SYMBOL_REGEX.test(symbol);
  const [taiwanFunds, setTaiwanFunds] = useState<ReadonlySet<string> | null>(null);
  useEffect(() => {
    if (!marketTaiwan || props.active === false || state.app.provider === 'demo' || taiwanFunds) return;
    const abort = new AbortController();
    void loadSymbolCatalog(abort.signal).then(entries => {
      if (!abort.signal.aborted) setTaiwanFunds(new Set(entries.filter(entry => entry.kind === 'etf').map(entry => entry.symbol)));
    }, () => {
      // Keep the catalog unknown on failure. Re-entering the page or switching symbols retries.
    });
    return () => abort.abort();
  }, [marketTaiwan, props.active, state.app.provider, symbol, taiwanFunds]);
  if (unsupportedSelection)
    return <PageState kind="empty" title={`${symbol}：${MAINLAND_UNSUPPORTED_MESSAGE}`}>
      <button className="ghost-button" type="button" onClick={props.onOpenSearch}>搜尋其他代號</button>
    </PageState>;
  const knownFund = taiwanFunds?.has(symbol) === true || isKnownFund(symbol, []);
  const showPe = !awaitingSymbol && notFoundKey !== `${symbol}:${state.app.provider}` && props.active !== false && state.app.provider !== 'demo' && !isIndexSymbol(symbol) && !unsupportedMainlandSymbol(symbol);
  const showStockHistory = showPe && !knownFund && (!marketTaiwan || taiwanFunds !== null);
  return (
    <><ChartViewport active={props.active}>
      {listNav}
      <App {...props} onSymbolNotFound={noteMissing} onShowPeChart={showStockHistory ? () => {
        pe.current?.focus({ preventScroll: true });
        pe.current?.scrollIntoView({ block: 'start', behavior: 'smooth' });
      } : undefined} />
    </ChartViewport>
    {showPe && knownFund && <section className="card chart-pe-history" aria-label={`${symbol} 本益比走勢`}>
      <div className="chart-pe-heading"><h2>本益比走勢</h2></div>
      <p>ETF 不適用以單一公司歷史 EPS 計算的本益比走勢。</p>
    </section>}
    {showStockHistory && <div ref={pe} tabIndex={-1}><ChartPeHistory key={symbol} symbol={symbol} /></div>}</>
  );
}
