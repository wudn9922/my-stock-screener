import { PluginBase } from '@tradingview/lwc-toolkit/plugin-base';
import type { CanvasRenderingTarget2D } from 'fancy-canvas';
import type { IPrimitivePaneView, UTCTimestamp } from 'lightweight-charts';

export interface ReturnMark { time: number; price: number; distance: number; color: string; text: string }

export function returnMarkStyle(spacing: number) {
  const scale = Math.min(1, Math.max(0, spacing / 18));
  return { radius: 0.9 + 2.5 * scale, font: Math.round(7 + 5 * scale),
    opacity: 0.42 + 0.58 * scale, labels: spacing >= 4 };
}

/** Chart-local primitive: independent from strategy, dividend and filing markers.
 * Keeps every dot and its exact crosshair detail even when neighboring labels collide. */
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
      const lastRight = [-Infinity, -Infinity];
      let lastTime = -1;
      let offsets = [0, 0];
      for (let j = lo; j < this.marks.length && this.marks[j].time <= end; j++) {
        const mark = this.marks[j];
        const x = ts.timeToCoordinate(mark.time as UTCTimestamp), anchor = this.series.priceToCoordinate(mark.price);
        if (x === null || anchor === null) continue;
        if (lastTime !== mark.time) { lastTime = mark.time; offsets = [0, 0]; }
        const above = mark.distance > 0, lane = above ? 1 : 0, sign = above ? -1 : 1;
        const y = anchor + sign * (2 + style.radius + offsets[lane]++ * (2 * style.radius + 1));
        c.fillStyle = mark.color; c.beginPath(); c.arc(x, y, style.radius, 0, Math.PI * 2); c.fill();
        const labelY = y + sign * (style.radius + style.font / 2 + 1);
        if (!style.labels || labelY < 0 || labelY > mediaSize.height) continue;
        const halfWidth = c.measureText(mark.text).width / 2;
        if (x - halfWidth < lastRight[lane] + 2 || x - halfWidth < 0 || x + halfWidth > mediaSize.width) continue;
        c.fillText(mark.text, x, labelY); lastRight[lane] = x + halfWidth;
      }
      c.restore();
    });
  }
}
