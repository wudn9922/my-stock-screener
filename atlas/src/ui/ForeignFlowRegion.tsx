import { Fragment, useCallback, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { accessState, type AccessSnapshot } from '../auth/access';
import type { MarketAccessStatus } from '../market-data/marketProxyAccess';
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

export function ForeignTimeframe({ daily, children }: { daily: boolean; children: ReactNode }) {
  return daily ? children : <span>外資買賣超僅提供日線</span>;
}

export function ListedFlowLoading() {
  return <span role="status">上市外資買賣超載入中…</span>;
}

type ListedQuote = { listedFlow?: true; failed?: true } | null;
export function listedState(account: Pick<AccessSnapshot, 'settled' | 'userId' | 'revision' | 'error'>,
  status: MarketAccessStatus, quote: ListedQuote) {
  if (!account.settled || status === 'pending') return 'loading';
  if (account.error || status === 'quota' || quote?.failed) return 'unavailable';
  if (account.revision === 'unverified') return 'loading';
  if (!account.userId || status === 'signed-out') return 'denied';
  if (!quote) return 'loading';
  return quote.listedFlow ? 'request' : 'denied';
}

// Gate even the lazy fallback. Changing identity unmounts all private data and pending requests.
export function ListedSession({ quote, status, children }: {
  quote: ListedQuote; status: MarketAccessStatus; children: ReactNode;
}) {
  const account = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  switch (listedState(account, status, quote)) {
    case 'loading': return <ListedFlowLoading />;
    case 'denied': return <ListedFlowNotice />;
    case 'unavailable': return <span role="status">上市外資買賣超暫時無法讀取</span>;
    case 'request': return <Fragment key={account.epoch}>{children}</Fragment>;
  }
}
