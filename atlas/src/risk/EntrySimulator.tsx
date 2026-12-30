import { useCallback, useEffect, useSyncExternalStore } from 'react';
import { getChartStore, initializeChartStore } from '../app/chartStore';
import { getDailyBarResult } from '../app/dataSources';
import { showsDefaultMovingAverage } from '../app/defaultMovingAverage';
import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import type { MarketDataProvider } from '../market-data/MarketDataProvider';
import { useLiveQuote } from '../ui/useLiveQuote';
import { EntryForm } from './EntryForm';
import type { HeldPosition, Side, TickRule } from './entrySizing';
import { EntryWindow } from './EntryWindow';
import { useMexcEntry, type MexcEntryInput } from './mexcEntry';
import { useStockEntry, type StockEntryInput } from './stockEntry';

type StockProps = Omit<StockEntryInput, 'loadDaily'> & { provider: MarketDataProvider };
/** Stock page: uses the chart that is already open there. */
export function EntrySimulator(props: StockProps) {
  const context = useSyncExternalStore(accessState.subscribe, getStorageContextKey);
  return <EntryWindow subject={props.symbol}><StockEntry key={props.symbol + ':' + context} {...props} /></EntryWindow>;
}
function StockEntry({ provider, ...input }: StockProps) {
  const { symbol } = input;
  const loadDaily = useCallback((signal: AbortSignal) => provider.getBars(symbol, '1D', undefined, signal), [provider, symbol]);
  return <EntryForm source={useStockEntry({ ...input, loadDaily })} />;
}

/** A stock position on the holdings page, with the lines and averages saved for its chart. */
export function HoldingEntry({ symbol, tickRule, held }: { symbol: string; tickRule: TickRule; held?: HeldPosition }) {
  const store = getChartStore();
  useEffect(() => { void initializeChartStore(store); }, [store]);
  useSyncExternalStore(store.subscribe, store.getSnapshot);
  const chart = store.symbol(symbol), quote = useLiveQuote(symbol)?.quote ?? null;
  const loadDaily = useCallback(() => getDailyBarResult(symbol), [symbol]);
  return <EntryForm held={held} onHoldingsPage source={useStockEntry({
    symbol, daily: null, loadDaily, quote, tickRule, indicators: chart.indicators, drawings: chart.drawings, defaultDailyMA: showsDefaultMovingAverage(chart, '1D'),
  })} />;
}

/** A MEXC coin or contract position. */
export function MexcEntry({ held, side, ...input }: MexcEntryInput & { held?: HeldPosition; side?: Side }) {
  return <EntryForm held={held} defaultSide={side} onHoldingsPage source={useMexcEntry(input)} />;
}
