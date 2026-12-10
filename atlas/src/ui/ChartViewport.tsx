import { useLayoutEffect, useRef, type ReactNode } from 'react';
import './chartViewport.css';

/** Reserve the actual available chart area, including the current site's login/status notices. */
export function ChartViewport({ children, active = true }: { children: ReactNode; active?: boolean }) {
  const viewport = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = viewport.current;
    const main = element?.closest<HTMLElement>('.site-main');
    if (!element || !main || active === false) return;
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
  }, [active]);
  return <div ref={viewport} className="chart-page-layout">{children}</div>;
}
