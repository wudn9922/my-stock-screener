import { useSyncExternalStore } from 'react';
import type { IChartApi, ISeriesApi } from 'lightweight-charts';

const media = typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 600px)');
function subscribe(listener: () => void) {
  if (!media) return () => {};
  media.addEventListener('change', listener);
  return () => media.removeEventListener('change', listener);
}
export function useNarrowForeignFlow() {
  return useSyncExternalStore(subscribe, () => !!media && media.matches, () => false);
}

/** Reserve the extra mobile pane below the existing price plot instead of dividing
 * its original height. Leave series weights, time scale, gestures and zoom alone. */
export function reserveForeignFlowSpace(chart: IChartApi, series: ISeriesApi<'Histogram'>) {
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
    const baseHeight = host.clientHeight - paneExtra - chart.timeScale().height() - Math.max(0, others.length - 1);
    const next = !host.closest('.chart-focus') && otherWeight > 0
      ? 1 + Math.round(Math.max(0, baseHeight) * pane.getStretchFactor() / otherWeight) : 0;
    if (next !== paneExtra) {
      paneExtra = next;
      viewport.style.setProperty('--foreign-pane-space', next + 'px');
    }
  };
  measure();
  const observer = new ResizeObserver(measure);
  observer.observe(host);
  // Native indicator panes can split the price pane without resizing the host.
  // Observe both so late indicator data and pane cleanup release excess reserve.
  const pricePane = chart.panes()[0]?.getHTMLElement();
  if (pricePane && pricePane !== host) observer.observe(pricePane);
  return () => {
    observer.disconnect();
    viewport.style.removeProperty('--foreign-pane-space');
  };
}

const resizeLocks = new WeakMap<IChartApi, { previous: boolean; owners: number; stop: () => void }>();

/** Adding histogram axis labels can change usable plot width after the native
 * pane has painted. Scale the bar spacing, not the dates visible to the user.
 * No saved snapshot is reapplied, so a pan or pinch during the change is kept. */
export function retainForeignTimeWindow(chart: IChartApi) {
  const scale = chart.timeScale(), element = chart.chartElement();
  let lock = resizeLocks.get(chart);
  if (!lock) {
    let lastWidth = scale.width();
    const resized = (width: number) => {
      const oldWidth = lastWidth;
      lastWidth = width;
      const range = scale.getVisibleLogicalRange();
      if (!range || !oldWidth || !width || oldWidth === width) return;
      // Lightweight Charts maps x to the plot's last pixel (width - 1),
      // while its resize lock scales bar spacing by the full width. Match
      // that single-pixel origin without replaying any pre-toggle pan/zoom.
      const bars = range.to - range.from + 1;
      scale.scrollToPosition(scale.scrollPosition() + bars * (1 / oldWidth - 1 / width), false);
    };
    scale.subscribeSizeChange(resized);
    lock = { previous: scale.options().lockVisibleTimeRangeOnResize, owners: 0,
      stop: () => scale.unsubscribeSizeChange(resized) };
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
      if (element.isConnected) owner.stop();
      if (element.isConnected && !owner.previous) scale.applyOptions({ lockVisibleTimeRangeOnResize: false });
    }));
  };
}
