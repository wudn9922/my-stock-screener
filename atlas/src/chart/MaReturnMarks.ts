import { PluginBase } from '@tradingview/lwc-toolkit/plugin-base';
import type { CanvasRenderingTarget2D } from 'fancy-canvas';
import type { IPrimitivePaneView, UTCTimestamp } from 'lightweight-charts';

export interface ReturnMark {
  time: number; price: number; distance: number; color: string; text: string;
  kind: 'close' | 'wick'; side: 'above' | 'below';
}

export function returnMarkStyle(spacing: number) {
  const scale = Math.min(1, Math.max(0, spacing / 18));
  return { radius: 0.9 + 2.5 * scale, font: Math.round(7 + 5 * scale),
    opacity: 0.42 + 0.58 * scale, labelRows: spacing < 4 ? 0 : spacing < 12 ? 2 : 6 };
}

interface Point { x: number; y: number }
interface MarkAnchor extends Point { mark: ReturnMark; labelWidth: number }
interface MarkPlacement { mark: ReturnMark; glyph: Point | null; label: Point | null }
interface Rect { left: number; right: number; top: number; bottom: number }

const rectAt = (x: number, y: number, halfWidth: number, halfHeight: number): Rect =>
  ({ left: x - halfWidth, right: x + halfWidth, top: y - halfHeight, bottom: y + halfHeight });

/** Pack in screen space, not by date or by just a horizontal lane. In particular,
 * two nearby anchors can share X but still have room for separately stacked labels. */
export function layoutReturnMarks(
  anchors: readonly MarkAnchor[],
  style: ReturnType<typeof returnMarkStyle>,
  width: number,
  height: number,
): MarkPlacement[] {
  const grid = new Map<string, Rect[]>();
  const cellSize = 32;
  const cells = (rect: Rect) => {
    const keys: string[] = [];
    for (let x = Math.floor(rect.left / cellSize); x <= Math.floor(rect.right / cellSize); x++)
      for (let y = Math.floor(rect.top / cellSize); y <= Math.floor(rect.bottom / cellSize); y++)
        keys.push(`${x}:${y}`);
    return keys;
  };
  const overlaps = (rect: Rect) => cells(rect).some(key => grid.get(key)?.some(other =>
    rect.left < other.right && rect.right > other.left && rect.top < other.bottom && rect.bottom > other.top));
  const reserve = (rect: Rect) => {
    for (const key of cells(rect)) {
      const bucket = grid.get(key);
      if (bucket) bucket.push(rect); else grid.set(key, [rect]);
    }
  };
  const fits = (rect: Rect) => rect.left >= 0 && rect.right <= width && rect.top >= 0 && rect.bottom <= height;
  const r = style.radius;
  const placements = anchors.map(({ mark, x, y }): MarkPlacement => {
    const direction = mark.side === 'above' ? -1 : 1;
    // Reserve glyph space before placing any labels so they cannot cover a nearby mark.
    for (let lane = 0; lane < 6; lane++) {
      const cy = y + direction * (2 + r + lane * (2 * r + 2));
      const rect = rectAt(x, cy, r + 1, r + 1);
      if (!fits(rect) || overlaps(rect)) continue;
      reserve(rect);
      return { mark, glyph: { x, y: cy }, label: null };
    }
    return { mark, glyph: null, label: null };
  });
  for (let lane = 0; lane < style.labelRows; lane++) {
    for (let j = 0; j < placements.length; j++) {
      const placement = placements[j];
      if (!placement.glyph || placement.label) continue;
      const halfWidth = anchors[j].labelWidth / 2 + 2, halfHeight = style.font / 2 + 2;
      if (2 * halfWidth > width) continue;
      const { x, y } = placement.glyph;
      const direction = placement.mark.side === 'above' ? -1 : 1;
      const cx = Math.max(halfWidth, Math.min(x, width - halfWidth));
      const cy = y + direction * (r + halfHeight + 2 + lane * (2 * halfHeight));
      const rect = rectAt(cx, cy, halfWidth, halfHeight);
      if (!fits(rect) || overlaps(rect)) continue;
      reserve(rect);
      placement.label = { x: cx, y: cy };
    }
  }
  // Near the top or bottom edge there may be horizontal space even when no
  // further outward row fits. Offset text only, leaving each glyph on its side.
  if (style.labelRows >= 6) {
    for (let j = 0; j < placements.length; j++) {
      const placement = placements[j];
      if (!placement.glyph || placement.label) continue;
      const halfWidth = anchors[j].labelWidth / 2 + 2, halfHeight = style.font / 2 + 2;
      const { x, y } = placement.glyph;
      const labelY = Math.max(halfHeight, Math.min(y, height - halfHeight));
      const inward = x < width / 2 ? 1 : -1;
      for (const direction of [inward, -inward]) {
        const labelX = x + direction * (r + halfWidth + 3);
        const rect = rectAt(labelX, labelY, halfWidth, halfHeight);
        if (!fits(rect) || overlaps(rect)) continue;
        reserve(rect);
        placement.label = { x: labelX, y: labelY };
        break;
      }
    }
  }
  return placements;
}

/** Chart-local primitive: the chart readout still exposes every mark, even in dense views. */
export class MaReturnMarks extends PluginBase {
  private marks: ReturnMark[] = [];
  private views: IPrimitivePaneView[] = [{ renderer: () => this }];
  paneViews() { return this.views; }
  set(marks: ReturnMark[]) { this.marks = marks; this.requestUpdate(); }
  get count() { return this.marks.length; }
  draw(target: CanvasRenderingTarget2D) {
    if (!this.marks.length) return;
    const ts = this.chart.timeScale(), range = ts.getVisibleRange();
    if (!range || typeof range.from !== 'number' || typeof range.to !== 'number') return;
    const style = returnMarkStyle(ts.options().barSpacing);
    let lo = 0, hi = this.marks.length;
    while (lo < hi) {
      const m = (lo + hi) >>> 1;
      if (this.marks[m].time < range.from) lo = m + 1; else hi = m;
    }
    const end = range.to;
    target.useMediaCoordinateSpace(({ context: c, mediaSize }) => {
      c.save();
      c.font = style.font + 'px sans-serif';
      c.textAlign = 'center'; c.textBaseline = 'middle';
      c.globalAlpha = style.opacity;
      const anchors: MarkAnchor[] = [];
      const widths = new Map<string, number>();
      for (let j = lo; j < this.marks.length && this.marks[j].time <= end; j++) {
        const mark = this.marks[j];
        const x = ts.timeToCoordinate(mark.time as UTCTimestamp), y = this.series.priceToCoordinate(mark.price);
        if (x === null || y === null || !Number.isFinite(x) || !Number.isFinite(y)) continue;
        let labelWidth = widths.get(mark.text) ?? 0;
        if (style.labelRows && !widths.has(mark.text)) {
          labelWidth = c.measureText(mark.text).width;
          widths.set(mark.text, labelWidth);
        }
        anchors.push({ mark, x, y, labelWidth });
      }
      for (const { mark, glyph, label } of layoutReturnMarks(anchors, style, mediaSize.width, mediaSize.height)) {
        if (!glyph) continue;
        const { x, y } = glyph, r = style.radius;
        c.fillStyle = mark.color;
        c.beginPath();
        if (mark.kind === 'wick') c.arc(x, y, r, 0, Math.PI * 2);
        else {
          c.moveTo(x, y - r); c.lineTo(x + r, y);
          c.lineTo(x, y + r); c.lineTo(x - r, y); c.closePath();
        }
        c.fill();
        if (label) c.fillText(mark.text, label.x, label.y);
      }
      c.restore();
    });
  }
}
