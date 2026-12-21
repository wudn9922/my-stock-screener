import type { ISeriesPrimitive, ISeriesPrimitiveAxisView, Time } from 'lightweight-charts';
import { palette } from '../app/palette';

export interface MaBadge { price: number; color: string }
interface PaintedBadge { y: number; text: string; color: string }
interface PhoneScale {
  height(): number;
  latestY(): number | null;
  y(price: number): number | null;
  format(price: number): string;
  fontSize(): number;
}

const NONE: readonly ISeriesPrimitiveAxisView[] = [];

/** Keep the pinned latest badge at its true price. Move an overlapping MA only
 * a short distance; if no slot remains it is better to hide just that label. */
export function maLabelSlots(anchors: readonly number[], height: number, latest: number | null, spacing: number): (number | null)[] {
  const min = spacing / 2, max = height - min;
  const slots: (number | null)[] = anchors.map(() => null);
  if (max < min) return slots;
  const used: number[] = latest === null ? [] : [latest];
  const clamp = (v: number) => Math.max(min, Math.min(max, v));
  const inPane = anchors.map((y, i) => ({ y, i })).filter(({ y }) => Number.isFinite(y) && y >= 0 && y < height);
  // Reserve naturally separated labels before moving a neighbour into their space.
  const free = (y: number) => used.every(v => Math.abs(v - y) >= spacing);
  const waiting = [];
  for (const row of inPane) {
    const y = clamp(row.y);
    if (free(y)) { slots[row.i] = y; used.push(y); }
    else waiting.push(row);
  }
  for (const row of waiting) {
    const y = clamp(row.y);
    const options = used.flatMap(v => [v - spacing, v + spacing])
      .filter(v => v >= min && v <= max && Math.abs(v - y) <= spacing * 2 && free(v))
      .sort((a, b) => Math.abs(a - y) - Math.abs(b - y));
    if (options.length) { slots[row.i] = options[0]!; used.push(options[0]!); }
  }
  return slots;
}

function ink(color: string) {
  // Indicator colour pickers store sRGB hex. Keep both light and dark tags readable.
  const hex = /^#([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(color);
  return hex && (0.299 * parseInt(hex[1]!, 16) + 0.587 * parseInt(hex[2]!, 16) + 0.114 * parseInt(hex[3]!, 16)) < 140
    ? palette.text : palette.bg;
}

/** Only the narrow Taiwan axis has a fixed-coordinate latest-price primitive.
 * LWC excludes fixed views from its normal alignment pass. Place neighbouring
 * MA tags explicitly on this pane, without drawings, autoscale or DOM overlays.
 * Re-project for the actual draw/size pass (including user pan/price zoom). */
export class CompactMaAxis implements ISeriesPrimitive<Time> {
  private labels: readonly MaBadge[] = [];
  private drawn: PaintedBadge[] = [];
  private views: readonly ISeriesPrimitiveAxisView[] = NONE;
  constructor(private readonly scale: PhoneScale) {}
  set(labels: readonly MaBadge[]) { this.labels = labels; }
  priceAxisViews(): readonly ISeriesPrimitiveAxisView[] {
    if (!this.labels.length) { this.drawn = []; return this.views = NONE; }
    const s = this.scale;
    // Native primitive tag: a 12px font, 5px native padding + 4px primitive
    // padding. One extra pixel protects device-pixel rounding.
    const slots = maLabelSlots(this.labels.map(b => s.y(b.price) ?? NaN), s.height(), s.latestY(), Math.ceil(s.fontSize() * 1.75) + 1);
    const rows = this.labels.flatMap(({ price, color }, i) =>
      slots[i] == null ? [] : [{ y: slots[i]!, color, text: s.format(price) }]);
    // LWC caches wrappers by array identity. Replace only when the projection
    // or contents change; never return stale coordinates after a scale gesture.
    if (rows.length !== this.drawn.length || rows.some((r, i) =>
      r.y !== this.drawn[i]?.y || r.color !== this.drawn[i]?.color || r.text !== this.drawn[i]?.text)) {
      this.drawn = rows;
      this.views = rows.map(r => ({
        coordinate: () => r.y, fixedCoordinate: () => r.y, text: () => r.text,
        backColor: () => r.color, textColor: () => ink(r.color), tickVisible: () => false,
      }));
    }
    return this.views;
  }
}
