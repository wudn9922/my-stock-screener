import { useCallback, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useNarrowForeignFlow } from './mobileForeignFlow';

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
