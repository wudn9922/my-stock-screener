import type { IChartApi } from 'lightweight-charts';

interface Range { from: number; to: number }
const same = (a: Range, b: Range) => Math.abs(a.from - b.from) < 0.1 && Math.abs(a.to - b.to) < 0.1;

/**
 * Keeps the same dates on screen when the chart changes width (a resized window, a rotated iPad).
 * Without this the library keeps the bar spacing, so a narrower chart loses its oldest dates.
 *
 * `show` sets the chart's own range and runs again for a new width, until the reader moves the chart;
 * from then on the reader's range is kept. Send every programmatic range through `show` or `move`.
 */
export function keepRangeOnResize(chart: IChartApi) {
  const scale = chart.timeScale();
  // Covers the frame in which the size changes; its edge rules can still shift a chart pinned to its first bar.
  scale.applyOptions({ lockVisibleTimeRangeOnResize: true });
  let width = scale.width();
  let fit: (() => void) | null = null;
  let fitted: Range | null = null;
  let moved: Range | null = null;
  let frame = 0;
  let queued = false;
  let stopped = false;
  const apply = () => {
    if (moved) scale.setVisibleLogicalRange(moved);
    else fit?.();
    // The library applies a range in its next frame. Until then the chart still reports the old one.
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (!moved) fitted = scale.getVisibleLogicalRange();
    });
  };
  const resize = (next: number) => {
    if (!next || next === width) return;
    // Fired before the new width reaches the time scale, so this is still the range of the old width.
    if (width && !frame && !queued) {
      const range = scale.getVisibleLogicalRange();
      moved = range && !(fitted && same(range, fitted)) ? range : null;
    }
    width = next;
    if (queued) return;
    queued = true;
    queueMicrotask(() => {
      queued = false;
      if (stopped) return;
      const range = moved && scale.getVisibleLogicalRange();
      if (!range || !same(range, moved!)) apply();
    });
  };
  scale.subscribeSizeChange(resize);
  return {
    show(next: () => void) { fit = next; moved = null; apply(); },
    move(range: Range) { moved = range; apply(); },
    stop() {
      stopped = true;
      cancelAnimationFrame(frame);
      scale.unsubscribeSizeChange(resize);
    },
  };
}
export type RangeKeeper = ReturnType<typeof keepRangeOnResize>;
