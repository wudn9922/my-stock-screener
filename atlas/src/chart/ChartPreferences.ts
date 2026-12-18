export interface ViewRange {
  from: number;
  to: number;
  barCount?: number;
  /** Only historical viewports pin a real candle. Live/forecast views follow the tail. */
  anchor?: { time: number; index: number };
}

export const DEFAULT_RIGHT_BARS = 5;

/** Fix only an unchanged restored tail that is mostly drawing space. Do not
 * recenter a user pan, an anchored history view, or an intentional drawing. */
export function listedTailRange(saved: ViewRange | undefined, live: ViewRange | null, count: number) {
  if (!saved || saved.anchor || !live || !count || Math.abs(live.from - saved.from) > 0.1
    || Math.abs(live.to - saved.to) > 0.1 || live.from >= count) return;
  if (live.to - count + 1 > (live.to - live.from + 1) / 2) return latestViewRange(live, count);
}

type Timed = { time: number };
export function captureViewRange(range: ViewRange, bars: readonly Timed[]): ViewRange {
  const { from, to } = range;
  const index = Math.max(0, Math.floor(to));
  const bar = to < bars.length - 1 ? bars[index] : undefined;
  return { from, to, barCount: bars.length, ...(bar ? { anchor: { time: bar.time, index } } : {}) };
}

/** Anchor history by its candle time, not by the number of new bars. Keep legacy unanchored views tail-relative. */
export function restoreViewRange(range: ViewRange | undefined, barCount: number, bars?: readonly Timed[]): ViewRange {
  const n = barCount - 1,
    defaultRange = { from: Math.max(0, n - 150), to: n + DEFAULT_RIGHT_BARS };
  if (!range) return defaultRange;
  let offset = range.barCount === undefined ? 0 : barCount - range.barCount;
  if (range.anchor && bars?.length) {
    const { time, index } = range.anchor;
    // If the whole period rolled off the feed, stay at the nearest edge with a usable viewport.
    const span = range.to - range.from;
    if (time < bars[0]!.time) return { from: 0, to: span };
    if (time > bars[n]!.time) return latestViewRange(range, barCount);
    const next = bars.findIndex(bar => bar.time >= time);
    // If the provider dropped our anchor, show the nearest available period instead of silently jumping to today.
    offset = next - index;
  }
  const from = range.from + offset,
    to = range.to + offset;
  if (to < 0 || (range.barCount === undefined && from > n + 500)) return defaultRange;
  return { from, to };
}

/** Translate without resetting zoom or manual price scale; leave a small amount of breathing room. */
export function latestViewRange(range: ViewRange, barCount: number): ViewRange {
  const span = range.to - range.from;
  const to = barCount - 1 + Math.min(40, span * .12);
  return { from: to - span, to };
}
