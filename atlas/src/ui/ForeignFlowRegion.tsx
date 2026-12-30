import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { accessState, type AccessSnapshot } from '../auth/access';
import type { MarketAccessStatus } from '../market-data/marketProxyAccess';
import { listedFlowDenied, loadListedFlow, type ListedHistory } from '../market-data/listedForeignFlow';
import { createPortal } from 'react-dom';
import type { StockView } from './StockTabs';
import { useNarrowForeignFlow } from './mobileForeignFlow';

export function showForeignFlow(view: StockView | 'financials', active: boolean, supported: boolean, enabled: boolean) {
  return view === 'chart' && active && supported && enabled;
}

/** Keep every foreign-flow state, including the initial fallback and unavailable
 * licensed data, in the same place without putting text over candles. */
export function ForeignFlowRegion({ children }: { children: ReactNode }) {
  const narrow = useNarrowForeignFlow();
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const legend = useRef<HTMLElement>(null);
  const attach = useCallback((element: HTMLSpanElement | null) => {
    setTarget(element?.closest<HTMLElement>('.app-shell') ?? null);
  }, []);
  useLayoutEffect(() => {
    const row = legend.current;
    const viewport = row?.closest<HTMLElement>('.chart-page-layout');
    if (!narrow || !row || !viewport) return;
    const measure = () => viewport.style.setProperty('--foreign-legend-space', row.getBoundingClientRect().height + 'px');
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(row);
    return () => {
      observer.disconnect();
      viewport.style.removeProperty('--foreign-legend-space');
    };
  }, [narrow, target]);
  if (!narrow) return <section className="foreign-flow" aria-label="外資買賣超">{children}</section>;
  return <><span ref={attach} hidden />{target && createPortal(
    <section ref={legend} className="foreign-flow foreign-flow-mobile" aria-label="外資買賣超">{children}</section>, target,
  )}</>;
}

export function ListedFlowNotice() {
  return <>
    <span title="上市買賣超尚未確認可於圖表公開轉載，並非零交易。">上市買賣超：授權待確認</span>
    <a href="https://www.twse.com.tw/zh/trading/foreign/t86.html" target="_blank" rel="noreferrer">證交所日報</a>
    <a href="https://www.twse.com.tw/zh/trading/foreign/mi-qfiis.html" target="_blank" rel="noreferrer">查官方外資持股</a>
  </>;
}

export function ListedFlowLoading() {
  return <span role="status">上市外資買賣超載入中…</span>;
}

export function listedState(account: Pick<AccessSnapshot, 'settled' | 'userId' | 'revision' | 'error'>,
  status: MarketAccessStatus) {
  if (!account.settled || status === 'pending') return 'loading';
  // A rejected, expired remembered login can settle as a guest with a sign-out message.
  if (status === 'signed-out' && !account.userId && account.revision === 'guest') return 'denied';
  if (account.error || status === 'quota') return 'unavailable';
  if (account.revision === 'unverified') return 'loading';
  if (!account.userId || status === 'signed-out') return 'denied';
  return 'request';
}

export type ListedResult = { data: ListedHistory | null; retry: () => void };
type RenderListed = (result: ListedResult) => ReactNode;

// The data request belongs to the signed-in chart, not its price series or quote.
// The key destroys both the response and the pending request on account/symbol changes.
export function ListedSession({ symbol, status, children }: {
  symbol: string | null; status: MarketAccessStatus; children: RenderListed;
}) {
  const account = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  if (listedFlowDenied(account.epoch)) return <ListedFlowNotice />;
  switch (listedState(account, status)) {
    case 'loading': return <ListedFlowLoading />;
    case 'denied': return <ListedFlowNotice />;
    case 'unavailable': return <span role="status">上市外資買賣超暫時無法讀取</span>;
    case 'request': return symbol
      ? <ListedRead key={`${account.epoch}:${symbol}`} symbol={symbol} epoch={account.epoch}>{children}</ListedRead>
      : <ListedFlowLoading />;
  }
}

function ListedRead({ symbol, epoch, children }: { symbol: string; epoch: number; children: RenderListed }) {
  const [data, setData] = useState<ListedHistory | 'denied' | null>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 22000);
    let active = true;
    void loadListedFlow(symbol, epoch, controller.signal)
      .then(value => { if (active) setData(value); })
      .catch(() => { if (active) setData(null); })
      .finally(() => clearTimeout(timer));
    return () => { active = false; clearTimeout(timer); controller.abort(); };
  }, [symbol, epoch, attempt]);
  if (data === undefined) return <ListedFlowLoading />;
  if (data === 'denied') return <ListedFlowNotice />;
  return children({ data, retry: () => { setData(undefined); setAttempt(n => n + 1); } });
}
