import { customSeriesDefaultOptions, type AutoscaleInfoProvider, type CustomData, type CustomSeriesOptions,
  type CustomSeriesPricePlotValues, type CustomSeriesWhitespaceData, type IChartApi, type ICustomSeriesPaneView,
  type PaneRendererCustomData, type UTCTimestamp } from 'lightweight-charts';
import { CustomSeriesRendererBase, type BitmapCoordinatesRenderingScope, type CustomSeriesDrawArgs } from '@tradingview/lwc-toolkit/custom-series/renderer-base';
import { calculateColumnPositionsInPlace, type ColumnPositionItem } from '@tradingview/lwc-toolkit/dimensions/columns';
import { palette } from '../app/palette';

export interface ForeignNetPoint extends CustomData<UTCTimestamp> { time: UTCTimestamp; value: number; color: string }

const ENOUGH_BARS = 20;

/** Where bars are cut short, or Infinity when none is. One or two block trades may be ten times an
 * ordinary day and would flatten every other bar to a pixel. Only days far beyond what nine in ten
 * visible days reach are cut, so a stretch of generally heavy trading keeps its full height. */
export function foreignNetCap(values: readonly number[]): number {
  if (values.length < ENOUGH_BARS) return Infinity;
  const sizes = values.map(Math.abs).sort((a, b) => a - b);
  const usual = sizes[Math.ceil(sizes.length * 0.9) - 1]! * 1.5;
  return usual > 0 && sizes.at(-1)! > usual * 1.4 ? usual : Infinity;
}

const clamp = (value: number, cap: number) => Math.max(-cap, Math.min(cap, value));

class ForeignNetRenderer extends CustomSeriesRendererBase<UTCTimestamp, ForeignNetPoint> {
  constructor(private readonly cap: () => number) { super(); }
  protected drawImpl({ context, horizontalPixelRatio, verticalPixelRatio }: BitmapCoordinatesRenderingScope,
    { data, from, to, priceToCoordinate }: CustomSeriesDrawArgs<UTCTimestamp, ForeignNetPoint, CustomSeriesOptions>) {
    const zero = priceToCoordinate(0);
    if (zero === null) return;
    const cap = this.cap(), columns: ColumnPositionItem[] = data.bars.map(({ x, time }) => ({ x, time }));
    calculateColumnPositionsInPlace(columns, data.barSpacing, horizontalPixelRatio, from, to, data.conflationFactor);
    const base = Math.round(zero * verticalPixelRatio);
    for (let i = from; i < to; i++) {
      // The library lifts a point's colour out of its data; `originalData.color` is always undefined.
      const { originalData, barColor } = data.bars[i]!, column = columns[i]!.column;
      if (!originalData || !column) continue;
      const { value } = originalData, edge = priceToCoordinate(clamp(value, cap));
      if (edge === null) continue;
      const width = column.right - column.left + 1, tip = Math.round(edge * verticalPixelRatio);
      const length = Math.max(1, Math.abs(tip - base)), up = value >= 0;
      context.fillStyle = barColor;
      context.fillRect(column.left, up ? base - length : base, width, length);
      if (Math.abs(value) <= cap) continue;
      // A broken bar: its height is not to scale. The readout still has the real number.
      const gap = Math.max(1, Math.round(2 * verticalPixelRatio)), end = Math.round(3 * verticalPixelRatio);
      if (length <= gap + end) continue;
      context.fillStyle = palette.bg;
      context.fillRect(column.left, up ? base - length + end : base + length - end - gap, width, gap);
    }
  }
}

/** The daily net bars of foreign investors, on a scale that a few block trades cannot flatten. */
export class ForeignNetView implements ICustomSeriesPaneView<UTCTimestamp, ForeignNetPoint> {
  private cap = Infinity;
  private points: readonly ForeignNetPoint[] = [];
  private seen: { points: readonly ForeignNetPoint[]; from: number; to: number } | null = null;
  private readonly draw = new ForeignNetRenderer(() => this.cap);
  constructor(private readonly chart: IChartApi) {}
  renderer() { return this.draw; }
  update(data: PaneRendererCustomData<UTCTimestamp, ForeignNetPoint>, options: CustomSeriesOptions) { this.draw.update(data, options); }
  priceValueBuilder({ value }: ForeignNetPoint): CustomSeriesPricePlotValues { return [Math.min(0, value), Math.max(0, value), value]; }
  isWhitespace(data: ForeignNetPoint | CustomSeriesWhitespaceData<UTCTimestamp>): data is CustomSeriesWhitespaceData<UTCTimestamp> {
    return (data as Partial<ForeignNetPoint>).value === undefined;
  }
  defaultOptions() { return customSeriesDefaultOptions; }
  /** The same points as the series' data, in time order. */
  setPoints(points: readonly ForeignNetPoint[]) { this.points = points; }
  /** The largest amount drawn to scale among the visible days. */
  readonly autoscale: AutoscaleInfoProvider = original => {
    const info = original();
    if (!info?.priceRange) return info;
    this.measure();
    const { minValue, maxValue } = info.priceRange;
    return { ...info, priceRange: { minValue: clamp(minValue, this.cap), maxValue: clamp(maxValue, this.cap) } };
  };
  private measure() {
    const range = this.chart.timeScale().getVisibleRange();
    if (!range) return;
    const from = Number(range.from), to = Number(range.to), { points } = this;
    if (this.seen?.points === points && this.seen.from === from && this.seen.to === to) return;
    this.seen = { points, from, to };
    this.cap = foreignNetCap(points.filter(({ time }) => time >= from && time <= to).map(({ value }) => value));
  }
}
