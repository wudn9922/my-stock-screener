import { useSyncExternalStore } from 'react';
import type { IChartApi, IPaneApi, Time } from 'lightweight-charts';

const media = typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 600px)');
function subscribe(listener: () => void) {
  if (!media) return () => {};
  media.addEventListener('change', listener);
  return () => media.removeEventListener('change', listener);
}
export function useNarrowForeignFlow() {
  return useSyncExternalStore(subscribe, () => !!media && media.matches, () => false);
}

const phone = typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 480px)');
function subscribePhone(listener: () => void) {
  if (!phone) return () => {};
  phone.addEventListener('change', listener);
  return () => phone.removeEventListener('change', listener);
}
export function isCompactForeignFlow() { return !!phone && phone.matches; }
export function useCompactForeignFlow() {
  return useSyncExternalStore(subscribePhone, isCompactForeignFlow, () => false);
}

/** Reserve the extra mobile pane below the existing price plot instead of dividing
 * its original height. Leave series weights, time scale, gestures and zoom alone. */
export function reserveForeignFlowSpace(chart: IChartApi, series: { getPane(): IPaneApi<Time> }) {
  const host = chart.chartElement().closest<HTMLElement>('.chart-host');
  const viewport = host?.closest<HTMLElement>('.chart-page-layout');
  if (!host || !viewport) return;
  let paneExtra = 0;
  const measure = () => {
    const pane = series.getPane();
    const others = chart.panes().filter(p => p.paneIndex() !== pane.paneIndex());
    const otherWeight = others.reduce((n, p) => n + p.getStretchFactor(), 0);
    // Lightweight Charts draws a one-CSS-pixel separator between native panes.
    // Full screen has no surrounding scroll area; keep its ordinary auto-fit.
    const unreservedHost = host.getBoundingClientRect().height - paneExtra;
    // The native widget floors its chart height to an even number of CSS px.
    // Reserve to the nearest attainable outer height, not the nearest reserve;
    // otherwise the original price pane drifts on odd-height compact viewports.
    const unreservedChart = Math.max(0, 2 * Math.floor(unreservedHost / 2));
    const baseHeight = Math.max(0, unreservedChart - chart.timeScale().height() - Math.max(0, others.length - 1));
    const desiredHeight = otherWeight > 0 ? unreservedChart + 1 + baseHeight * pane.getStretchFactor() / otherWeight : 0;
    const next = !host.closest('.chart-focus') && otherWeight > 0
      ? Math.max(0, Math.ceil(2 * Math.round(desiredHeight / 2) - unreservedHost)) : 0;
    if (next !== paneExtra) {
      paneExtra = next;
      viewport.style.setProperty('--foreign-pane-space', next + 'px');
    }
  };
  measure();
  // The reserve changes the height of the host that is being observed. Writing it while sizes are still being
  // delivered makes the browser report a ResizeObserver loop (WebKit), so a later change waits for the next frame.
  let frame = 0;
  const schedule = () => { frame ||= requestAnimationFrame(() => { frame = 0; measure(); }); };
  const observer = new ResizeObserver(schedule);
  observer.observe(host);
  // Native indicator panes can split the price pane without resizing the host.
  // Observe both so late indicator data and pane cleanup release excess reserve.
  const pricePane = chart.panes()[0]?.getHTMLElement();
  if (pricePane && pricePane !== host) observer.observe(pricePane);
  return () => {
    cancelAnimationFrame(frame);
    observer.disconnect();
    viewport.style.removeProperty('--foreign-pane-space');
  };
}

const resizeLocks = new WeakMap<IChartApi, { previous: boolean; owners: number }>();

/** Adding histogram axis labels can change usable plot width after the native
 * pane has painted. Scale the bar spacing, not the dates visible to the user.
 * No saved snapshot is reapplied, so a pan or pinch during the change is kept. */
export function retainForeignTimeWindow(chart: IChartApi) {
  const scale = chart.timeScale(), element = chart.chartElement();
  let lock = resizeLocks.get(chart);
  if (!lock) {
    lock = { previous: scale.options().lockVisibleTimeRangeOnResize, owners: 0 };
    resizeLocks.set(chart, lock);
    if (!lock.previous) scale.applyOptions({ lockVisibleTimeRangeOnResize: true });
  }
  const owner = lock;
  owner.owners++;
  return () => {
    owner.owners--;
    // removeSeries() invalidates the axis, whose new width is laid out on RAF.
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (owner.owners || resizeLocks.get(chart) !== owner) return;
      resizeLocks.delete(chart);
      if (element.isConnected && !owner.previous) scale.applyOptions({ lockVisibleTimeRangeOnResize: false });
    }));
  };
}
