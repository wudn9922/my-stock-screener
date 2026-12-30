/**
 * Geometry for the financials column charts (pure, unit-tested): a zero baseline, positive bars up,
 * negative bars down, rounded only at the data end, and which bars get a value label.
 */

export interface BarBox {
  index: number;
  value: number | null;
  /** Slot (hit area) left edge and width. */
  slotX: number;
  slotWidth: number;
  /** Bar centre and width. */
  cx: number;
  width: number;
  /** Data end and baseline (SVG y grows downward). */
  yEnd: number;
  negative: boolean;
}

export interface BarLayout {
  bars: BarBox[];
  zeroY: number;
  /** Plot band (bars only), excluding the label pads. */
  top: number;
  bottom: number;
  height: number;
}

export interface LayoutOptions {
  /** Height of the bar band. */
  plot?: number;
  /** Room for value labels above positive and below negative bars. */
  labelPad?: number;
  /** Room for the period axis below everything. */
  axis?: number;
  maxBarWidth?: number;
}

export function barLayout(values: readonly (number | null)[], width: number, options: LayoutOptions = {}): BarLayout {
  const plot = options.plot ?? 120;
  const pad = options.labelPad ?? 16;
  const axis = options.axis ?? 28;
  const present = values.filter((value): value is number => value !== null);
  const max = Math.max(0, ...present);
  const min = Math.min(0, ...present);
  const hasNegative = min < 0;
  const top = pad;
  const bottom = top + plot;
  const span = max - min || 1;
  const yOf = (value: number) => top + ((max - value) / span) * plot;
  const zeroY = present.length ? yOf(0) : bottom;
  const n = Math.max(values.length, 1);
  const slotWidth = width / n;
  const barWidth = Math.max(4, Math.min(options.maxBarWidth ?? 36, slotWidth * 0.62));
  const bars = values.map((value, index) => {
    const slotX = index * slotWidth;
    return {
      index,
      value,
      slotX,
      slotWidth,
      cx: slotX + slotWidth / 2,
      width: barWidth,
      yEnd: value === null ? zeroY : yOf(value),
      negative: value !== null && value < 0,
    };
  });
  return { bars, zeroY, top, bottom, height: bottom + (hasNegative ? pad : 4) + axis };
}

/**
 * Path for one bar: square at the baseline, 4px rounded corners at the data end (up or down).
 * Bars shorter than 1px still draw a 1px sliver so a tiny value is visible.
 */
export function barPath(bar: BarBox, zeroY: number, radius = 4): string {
  if (bar.value === null) return '';
  const left = bar.cx - bar.width / 2;
  const right = bar.cx + bar.width / 2;
  const up = bar.yEnd <= zeroY;
  const length = Math.max(1, Math.abs(zeroY - bar.yEnd));
  const end = up ? zeroY - length : zeroY + length;
  const r = Math.min(radius, bar.width / 2, length);
  const f = (value: number) => Math.round(value * 10) / 10;
  if (up)
    return `M${f(left)},${f(zeroY)}V${f(end + r)}Q${f(left)},${f(end)} ${f(left + r)},${f(end)}H${f(right - r)}Q${f(right)},${f(end)} ${f(right)},${f(end + r)}V${f(zeroY)}Z`;
  return `M${f(left)},${f(zeroY)}V${f(end - r)}Q${f(left)},${f(end)} ${f(left + r)},${f(end)}H${f(right - r)}Q${f(right)},${f(end)} ${f(right)},${f(end - r)}V${f(zeroY)}Z`;
}

/** Approximate rendered width of a numeric label in the chart's monospaced numeric font. */
export function labelWidth(text: string, fontSize: number): number {
  let width = 0;
  // The chart SVG uses the monospaced numeric font (IBM Plex Mono): every Latin character, commas and points
  // included, advances 0.6em. CJK characters fall back to the UI font at about 1em.
  for (const char of text) width += /[\u3000-\u9fff\uff00-\uffef]/.test(char) ? 1 : 0.6;
  return width * fontSize;
}

/** Which labels on one line can be drawn without touching: in the given order of importance, a later one gives way. */
export function labelsThatFit(labels: readonly { x: number; width: number }[], order: readonly number[], gap = 4): Set<number> {
  const kept = new Set<number>();
  for (const index of order) {
    const label = labels[index]!;
    if ([...kept].every((other) => Math.abs(labels[other]!.x - label.x) >= (labels[other]!.width + label.width) / 2 + gap)) kept.add(index);
  }
  return kept;
}

/**
 * Right-hand % axis for the YoY line drawn over a bar chart. Its domain always contains zero, so the
 * ticks are the top, zero and bottom of the data. Null when no point can be drawn.
 */
export interface OverlayScale {
  lo: number;
  hi: number;
  yOf: (value: number) => number;
  /** Tick values, top to bottom, without duplicates. */
  ticks: number[];
}

export function overlayScale(values: readonly (number | null)[], top: number, bottom: number, cap?: number): OverlayScale | null {
  const present = values.filter((value): value is number => value !== null && Number.isFinite(value));
  if (!present.length) return null;
  const lo = Math.max(cap === undefined ? -Infinity : -cap, Math.min(0, ...present));
  const hi = Math.min(cap ?? Infinity, Math.max(0, ...present));
  const span = hi - lo || 1;
  const yOf = (value: number) => top + ((hi - Math.min(hi, Math.max(value, lo))) / span) * (bottom - top);
  // Zero always labels; a top or bottom tick that would sit on top of it is dropped.
  const ticks = [hi, 0, lo].filter((tick) => tick === 0 || Math.abs(tick) >= 0.15 * span);
  return { lo, hi, yOf, ticks: [...new Set(ticks)] };
}

/** Polyline path that lifts the pen at every null point, so a gap splits the line instead of bridging it. */
export function linePath(points: readonly ({ x: number; y: number } | null)[]): string {
  const f = (value: number) => Math.round(value * 10) / 10;
  let path = '';
  let down = false;
  for (const point of points) {
    if (point === null) {
      down = false;
      continue;
    }
    path += `${down ? 'L' : 'M'}${f(point.x)},${f(point.y)}`;
    down = true;
  }
  return path;
}

/**
 * Which bars carry a value label. `all`: every bar (annual) — falling back to the extremes when the
 * labels cannot fit their slots even at 9px; `extremes`: latest, max and min (quarterly). The selected
 * bar is always labelled. Returns the indices and the font size to use.
 */
export function labelPlan(
  texts: readonly (string | null)[],
  slotWidth: number,
  mode: 'all' | 'extremes',
  values: readonly (number | null)[],
  selected: number | null,
): { indices: Set<number>; fontSize: number } {
  const extremes = new Set<number>();
  let latest = -1;
  let maxIndex = -1;
  let minIndex = -1;
  values.forEach((value, index) => {
    if (value === null) return;
    latest = index;
    if (maxIndex < 0 || value > values[maxIndex]!) maxIndex = index;
    if (minIndex < 0 || value < values[minIndex]!) minIndex = index;
  });
  for (const index of [latest, maxIndex, minIndex]) if (index >= 0) extremes.add(index);
  const widest = Math.max(0, ...texts.map((text) => (text ? labelWidth(text, 10) : 0)));
  let fontSize = 10;
  let indices = mode === 'all' ? new Set(texts.flatMap((text, index) => (text ? [index] : []))) : extremes;
  if (mode === 'all' && widest > slotWidth - 2) {
    if (widest * 0.9 <= slotWidth - 2) fontSize = 9;
    else if (widest * 0.8 <= slotWidth - 2) fontSize = 8;
    else indices = extremes;
  }
  if (selected !== null && texts[selected]) indices = new Set([...indices, selected]);
  return { indices, fontSize };
}
