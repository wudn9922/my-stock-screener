/** v5.2.1 caches tick text by time, not by viewport. Keep only candidates from this
 * formatter cache and clear it if pan/resize actually moves one across the edge.
 * No range, bar spacing, scrolling or drawing state is changed. */
export class RightEdgeTicks<T> {
  private readonly ticks = new Map<T, { half: number; hidden: boolean }>();
  constructor(private coordinate: (time: T) => number | null, private width: () => number,
    private measure: (label: string) => number) {}

  private clipped(time: T, half: number) {
    const x = this.coordinate(time), width = this.width();
    return x !== null && width > 0 && x - half < width && x + half > width;
  }
  format(time: T, label: string) {
    const half = this.measure(label) / 2 + 1; // one CSS pixel for fractional DPR rounding
    const hidden = this.clipped(time, half);
    this.ticks.set(time, { half, hidden });
    return hidden ? '' : label;
  }
  needsRefresh() {
    if (this.ticks.size > 128) return true; // bounded even after long history pans
    for (const [time, tick] of this.ticks)
      if (tick.hidden !== this.clipped(time, tick.half)) return true;
    return false;
  }
  clear() { this.ticks.clear(); }
}
