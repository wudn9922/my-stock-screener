import type { CanvasRenderingTarget2D } from 'fancy-canvas';
import type { AutoscaleInfoProvider, IPanePrimitive, IPanePrimitivePaneView, IPrimitivePaneRenderer, PaneAttachedParameter } from 'lightweight-charts';
import { palette } from '../app/palette';
import { compactAxisCount } from './format';
import { isCompactForeignFlow } from './mobileForeignFlow';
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
export function belowForeignLegend(height: () => number, mayWrap: boolean,
  base: AutoscaleInfoProvider = original => original()): AutoscaleInfoProvider {
  return original => {
    const info = base(original);
    if (!info?.priceRange) return info;
    const h = height();
    const rows = mayWrap && fitsTwoRows(h) ? 2 : 1;
    const above = Math.min(LEGEND_Y + rowHeight() * rows + 4, Math.max(0, h * 0.75));
    return { ...info, margins: { above: Math.max(above, info.margins?.above ?? 0), below: info.margins?.below ?? 0 } };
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
// An unpublished latest candle may borrow a dated readout, never a new series point.
// Explicit crosshair selections (including missing days) always stay exact.
export function datedFlow(point?: { date: string; value: number }) {
  return point ? `${formatSignedLots(point.value)}（${point.date.slice(5).replace('-', '/')}）` : undefined;
}

/** Axis labels for series already plotted in lots. */
export const lotAxisFormat = { type: 'custom' as const, minMove: 1, formatter: (value: number) =>
  isCompactForeignFlow() ? compactAxisCount(Math.round(value) || 0) : plain.format(Math.round(value) || 0) };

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
