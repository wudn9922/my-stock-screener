import type { CanvasRenderingTarget2D } from 'fancy-canvas';
import type { AutoscaleInfoProvider, IPanePrimitive, IPanePrimitivePaneView, IPrimitivePaneRenderer, PaneAttachedParameter } from 'lightweight-charts';
import { palette } from '../app/palette';
import { AXIS_FONT_FAMILY, axisFontSize } from '../chart/AxisAppearance';

export type LegendPart = { text: string; color: string; swatch?: string; date?: string; isDataDate?: boolean;
  /** A week's Monday or a month, shown instead of `date` (then only the last session inside it). */
  period?: string };

export const FOREIGN_INFO_SPACE = 52;
const LEGEND_Y = 3;
const swatchWidth = 10, swatchGap = 4;
const rowHeight = () => axisFontSize() + 5;
const fitsTwoRows = (height: number) => height >= LEGEND_Y + rowHeight() * 2 + 12;

/** Reserve CSS pixels, not a percentage of the pane: a second line takes the same space on
 * a short phone pane as on a tall one. Leave a plot on a manually collapsed pane. */
const legendSpace = (height: number, mayWrap: boolean) =>
  Math.min(LEGEND_Y + rowHeight() * (mayWrap && fitsTwoRows(height) ? 2 : 1) + 4, Math.max(0, height * 0.75));

const EDGE = 6, BAND_GAP = 6, SPLIT_FROM = 34;
/** Where each series may draw, in CSS pixels from the pane's edges. The holding line keeps to a band above
 * the net bars: over them it hides exactly the small days it runs along. A collapsed pane is not split. */
export function foreignBands(height: number, legend: 'none' | 'one' | 'two', withHolding: boolean) {
  const above = legend === 'none' ? Math.min(EDGE, height * 0.1) : legendSpace(height, legend === 'two');
  const below = Math.min(EDGE, height * 0.1), room = height - above - below;
  const whole = { above, below };
  if (!withHolding || room < SPLIT_FROM) return { holding: whole, net: whole };
  const line = Math.max(12, (room - BAND_GAP) * 0.36);
  return { holding: { above, below: height - above - line }, net: { above: above + line + BAND_GAP, below } };
}

/** The values a band shows now; empty (Infinity, -Infinity) without any on screen. */
export type Shown = { min: number; max: number };
export const nothingShown = (): Shown => ({ min: Infinity, max: -Infinity });

/** Keep a series inside its band; the same whatever the crosshair shows, so moving it never shifts the data. */
export function inForeignBand(band: () => { above: number; below: number }, base: AutoscaleInfoProvider = original => original(),
  shown?: Shown): AutoscaleInfoProvider {
  return original => {
    const info = base(original);
    if (shown) { shown.min = info?.priceRange?.minValue ?? Infinity; shown.max = info?.priceRange?.maxValue ?? -Infinity; }
    if (!info?.priceRange) return info;
    return { ...info, margins: band() };
  };
}
const fullDate = (date: string) => date.replaceAll('-', '/');

const lot = 1000;
const signed = new Intl.NumberFormat('zh-TW', { signDisplay: 'exceptZero', maximumFractionDigits: 0 });
const plain = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });

/** Exchange data is in shares; the chart reads in board lots (張, 1,000 shares) with no decimals. */
export const toLots = (shares: number) => shares / lot;
export const formatSignedLots = (shares: number) => signed.format(Math.round(toLots(shares)) || 0) + ' 張';
export const formatLots = (shares: number | null) =>
  shares === null || !Number.isFinite(shares) ? '—' : plain.format(Math.round(toLots(shares)) || 0) + ' 張';
const tenThousand = 10_000;
const overviewLots = new Intl.NumberFormat('zh-TW', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const axisLots = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 1 });
const preciseAxisLots = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 4 });
// A holding is stored in shares; the series/axis already uses lots. Only shorten the legend;
// the expandable detail retains its original lot precision, including small day-to-day changes.
export const holdingLegendLots = (shares: number) => Math.abs(toLots(shares)) >= tenThousand
  ? overviewLots.format(toLots(shares) / tenThousand) + ' 萬張' : formatLots(shares);
// An unpublished latest candle may borrow a dated readout, never a new series point.
// Explicit crosshair selections (including missing days) always stay exact.
export function datedFlow(point?: { date: string; value: number }) {
  return point ? `${formatSignedLots(point.value)}（${point.date.slice(5).replace('-', '/')}）` : undefined;
}

/** Axis labels for series already plotted in lots. */
export const lotAxisFormat = { type: 'custom' as const, minMove: 1, formatter: (value: number) => {
  const lots = Math.round(value) || 0;
  return Math.abs(lots) >= tenThousand ? axisLots.format(lots / tenThousand) + ' 萬張' : plain.format(lots) + ' 張';
} };

/** An axis spans the whole pane, so it would also number the other series' band. Blank those labels.
 * A band can be too short to hold a tick: then its nearest one stays, never a negative holding. */
export function bandAxisFormat(shown: readonly Shown[], holding: boolean) {
  const { formatter } = lotAxisFormat;
  return { ...lotAxisFormat, formatter: (value: number) => holding && value < 0 ? '' : formatter(value),
    tickmarksFormatter: (values: readonly number[]) => {
      const min = Math.min(...shown.map(range => range.min)), max = Math.max(...shown.map(range => range.max));
      const slack = Math.max(0, max - min) * 0.1;
      const away = (value: number) => holding && value < 0 ? Infinity : Math.max(0, min - value, value - max);
      const nearest = Math.min(...values.map(away));
      const visible = values.filter(value => away(value) <= Math.max(slack, nearest) && away(value) < Infinity);
      const labels = visible.map(formatter);
      const collide = new Set(labels).size < labels.length;
      return values.map(value => !visible.includes(value) ? '' : collide && Math.abs(value) >= tenThousand
        ? preciseAxisLots.format(Math.round(value) / tenThousand) + ' 萬張' : formatter(value));
    } };
}

/** A legend drawn inside the foreign pane, so the amount under the crosshair is visible on a
 * phone without a DOM row that could reflow the chart. `onText` mirrors it for assistive tech. */
export class ForeignPaneLegend implements IPanePrimitive {
  private attachedTo?: PaneAttachedParameter;
  private flow: LegendPart | null = null;
  private holding: LegendPart | null = null;
  private readonly views: readonly IPanePrimitivePaneView[];
  private text = '';
  private drawn = '';
  private frame = 0;
  constructor(private readonly onText?: (text: string) => void, private readonly visible = () => true,
    private readonly hasInfo = () => false) {
    const renderer: IPrimitivePaneRenderer = { draw: target => this.draw(target) };
    this.views = [{ zOrder: () => 'top', renderer: () => renderer }];
  }
  attached(param: PaneAttachedParameter) { this.attachedTo = param; param.requestUpdate(); }
  detached() {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
    this.attachedTo = undefined;
  }
  paneViews() { return this.views; }
  setFlow(part: LegendPart | null) { this.flow = part; this.changed(); }
  setHolding(part: LegendPart | null) { this.holding = part; this.changed(); }
  private parts() {
    const flow = this.flow?.period ? { ...this.flow, text: fullDate(this.flow.period) + ' ' + this.flow.text } : this.flow?.date ? { ...this.flow,
      text: (this.flow.isDataDate ? '資料日 ' : '') + fullDate(this.flow.date) + ' ' + this.flow.text } : this.flow;
    const holding = this.holding?.date && this.holding.date !== this.flow?.date
      ? { ...this.holding, text: this.holding.text + '（' + fullDate(this.holding.date) + '）' } : this.holding;
    return [flow, holding].filter((part): part is LegendPart => !!part);
  }
  private changed() {
    const text = this.parts().map(part => part.text).join(' · ');
    if (text === this.text) return;
    this.text = text;
    this.onText?.(text);
    if (!this.attachedTo || this.frame) return;
    // A crosshair move already repaints the pane's top layer, where this legend is drawn.
    // requestUpdate() is a full chart update that re-lays out every pane and axis, so
    // calling it on each move can shift the candles under a still pointer. Only ask for it
    // when nothing has drawn the new text, e.g. a keyboard choice or newly loaded data.
    this.frame = requestAnimationFrame(() => {
      this.frame = requestAnimationFrame(() => {
        this.frame = 0;
        if (this.attachedTo && this.drawn !== this.text) this.attachedTo.requestUpdate();
      });
    });
  }
  private draw(target: CanvasRenderingTarget2D) {
    const parts = this.parts();
    this.drawn = this.text;
    if (!parts.length || !this.visible()) return;
    target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      const size = axisFontSize() - 1;
      context.save();
      context.font = `600 ${size}px ${AXIS_FONT_FAMILY}`;
      context.textBaseline = 'middle';
      const gap = context.measureText(' · ').width, padX = 5, height = rowHeight(), x = 4, y = LEGEND_Y;
      const rowWidth = (row: readonly LegendPart[]) => row.reduce((width, part) =>
        width + context.measureText(part.text).width + (part.swatch ? swatchWidth + swatchGap : 0), padX * 2 + gap * (row.length - 1));
      const available = mediaSize.width - (this.hasInfo() ? FOREIGN_INFO_SPACE : 2);
      // A lagged flow can carry a different holding date, and a week or month its
      // coverage. If there is room vertically, keep both legible instead of squeezing them.
      const rows = this.hasInfo() && parts.length > 1
        && rowWidth(parts) + x > available && fitsTwoRows(mediaSize.height)
        ? parts.map(part => [part]) : [parts];
      rows.forEach((row, n) => {
        context.save();
        const width = rowWidth(row);
        const top = y + n * height;
        context.scale(Math.max(0, Math.min(1, available / (width + x))), 1);
        // The top-layer caption must hide even a high-contrast histogram and grid.
        context.fillStyle = palette.bg;
        context.fillRect(x, top, width, height);
        let left = x + padX;
        row.forEach((part, i) => {
          if (part.swatch) {
            context.fillStyle = part.swatch;
            context.fillRect(left, Math.round(top + height / 2) - 1, swatchWidth, 2);
            left += swatchWidth + swatchGap;
          }
          context.fillStyle = part.color;
          context.fillText(part.text, left, top + height / 2);
          left += context.measureText(part.text).width;
          if (i < row.length - 1) {
            context.fillStyle = palette.secondary;
            context.fillText(' · ', left, top + height / 2);
            left += gap;
          }
        });
        context.restore();
      });
      context.restore();
    });
  }
}
