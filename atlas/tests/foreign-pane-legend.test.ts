import { describe, expect, it, vi } from 'vitest';
import type { CanvasRenderingTarget2D } from 'fancy-canvas';
import type { IChartApi, UTCTimestamp } from 'lightweight-charts';
import { ForeignNetView, foreignNetCap } from '../src/chart/ForeignNetSeries';
import { palette } from '../src/app/palette';
import { bandAxisFormat, ForeignPaneLegend, foreignBands, inForeignBand, nothingShown } from '../src/ui/ForeignPaneLegend';
import { sparseHoldingScale } from '../src/ui/ForeignOwnershipTrend';

describe('外資副圖圖例', () => {
  it('paints opaque backgrounds for both rows on top; the blue swatch and the readable holding text are separate', () => {
    const legend = new ForeignPaneLegend(undefined, () => true, () => true);
    legend.setFlow({ text: '外資 +1,530 張', date: '2026-12-28', color: palette.red });
    legend.setHolding({ text: '持股 844,915 張（20.56%）', date: '2026-12-28', color: palette.text, swatch: palette.accent });
    const draws: { kind: string; color: string; x: number; y: number; text?: string }[] = [];
    const context = {
      fillStyle: '', save: vi.fn(), restore: vi.fn(), scale: vi.fn(), measureText: (v: string) => ({ width: v.length * 9 }),
      fillRect(x: number, y: number) { draws.push({ kind: 'rect', color: this.fillStyle, x, y }); },
      fillText(text: string, x: number, y: number) { draws.push({ kind: 'text', color: this.fillStyle, x, y, text }); },
    };
    const view = legend.paneViews()[0]!;
    expect(view.zOrder?.()).toBe('top');
    view.renderer()!.draw({ useMediaCoordinateSpace(callback: (v: unknown) => void) {
      callback({ context, mediaSize: { width: 330, height: 65 } });
    } } as CanvasRenderingTarget2D);
    expect(draws.map(v => [v.kind, v.color])).toEqual([
      ['rect', palette.bg], ['text', palette.red], ['rect', palette.bg], ['rect', palette.accent], ['text', palette.text],
    ]);
    expect(draws[2]!.y).toBeGreaterThan(draws[1]!.y);
    expect(draws[4]!.x).toBeGreaterThan(draws[3]!.x + 9);
  });

  it('reserves the two actual row heights regardless of pane height', () => {
    for (const height of [54, 86, 140]) {
      expect(foreignBands(height, 'two', false).net.above).toBe(Math.min(41, .75 * height));
      expect(foreignBands(height, 'two', true).holding.above).toBe(Math.min(41, .75 * height));
    }
    expect(foreignBands(86, 'one', false).net.above).toBe(24);
  });

  it('keeps the holding line above the net bars and gives the bars the larger band', () => {
    for (const [height, legend] of [[78, 'two'], [108, 'two'], [130, 'one'], [130, 'none']] as const) {
      const { holding, net } = foreignBands(height, legend, true);
      const line = height - holding.above - holding.below, bars = height - net.above - net.below;
      if (net.above === holding.above) continue; // Too short to split.
      expect(height - holding.below).toBeLessThan(net.above);
      expect(line).toBeGreaterThanOrEqual(12);
      expect(bars).toBeGreaterThan(line);
    }
    // Without the line the bars take the whole pane, and a collapsed pane is not split.
    expect(foreignBands(130, 'none', false).net).toEqual({ above: 6, below: 6 });
    const collapsed = foreignBands(40, 'none', true);
    expect(collapsed.net).toEqual(collapsed.holding);
  });

  it('leaves the band in the scale and keeps the other scale protections', () => {
    const original = () => ({ priceRange: { minValue: 900, maxValue: 910 } });
    const band = { above: 20, below: 60 }, shown = nothingShown();
    const scale = inForeignBand(() => band, sparseHoldingScale, shown);
    expect(scale(original)).toEqual({ ...sparseHoldingScale(original), margins: band });
    expect(shown).toEqual({ min: sparseHoldingScale(original)!.priceRange!.minValue, max: sparseHoldingScale(original)!.priceRange!.maxValue });
    expect(scale(() => null)).toBeNull();
    expect(shown).toEqual(nothingShown());
  });

  it('numbers only its own band on the axis, and never a negative holding', () => {
    const labels = (shown: { min: number; max: number }, holding: boolean, ticks: number[]) =>
      bandAxisFormat([shown], holding).tickmarksFormatter(ticks);
    expect(labels({ min: 70_000, max: 309_000 }, true, [-200_000, 0, 200_000, 300_000])).toEqual(['', '', '20 萬張', '30 萬張']);
    expect(labels({ min: -4_000, max: 5_000 }, false, [-5_000, 0, 5_000, 10_000, 15_000])).toEqual(['', '0 張', '5,000 張', '', '']);
    // A short band without a tick of its own keeps the nearest.
    expect(labels({ min: 1_140, max: 1_158 }, true, [1_000, 1_100, 1_200])).toEqual(['', '1,100 張', '']);
    expect(labels(nothingShown(), true, [0, 100])).toEqual(['', '']);
    expect(labels({ min: 10000, max: 10001 }, true, [10000, 10001])).toEqual(['1 萬張', '1.0001 萬張']);
  });
});

describe('外資買賣超的柱子', () => {
  const ordinary = Array.from({ length: 60 }, (_, i) => (i % 7 - 3) * 400);
  it('cuts only a few block trades, so ordinary days stay readable', () => {
    const cap = foreignNetCap([...ordinary, 23_000, 18_000]);
    expect(cap).toBe(1_800);
    expect(foreignNetCap(ordinary)).toBe(Infinity);
  });
  it('does not cut a stretch of generally heavy buying, or a handful of bars', () => {
    expect(foreignNetCap([...ordinary, ...Array.from({ length: 12 }, () => 9_000)])).toBe(Infinity);
    expect(foreignNetCap([100, 200, 20_000])).toBe(Infinity);
    expect(foreignNetCap(Array.from({ length: 40 }, () => 0))).toBe(Infinity);
  });
  it('scales to the visible days and follows a pan', () => {
    let range = { from: 1, to: 62 };
    const view = new ForeignNetView({ timeScale: () => ({ getVisibleRange: () => range }) } as unknown as IChartApi);
    view.setPoints([...ordinary, 23_000, -18_000, 1_000].map((value, i) => ({ time: i + 1 as UTCTimestamp, value, color: '#fff' })));
    const scale = () => view.autoscale(() => ({ priceRange: { minValue: -18_000, maxValue: 23_000 } }))?.priceRange;
    expect(scale()).toEqual({ minValue: -1_800, maxValue: 1_800 });
    range = { from: 1, to: 60 };
    expect(view.autoscale(() => ({ priceRange: { minValue: -1_200, maxValue: 1_200 } }))?.priceRange).toEqual({ minValue: -1_200, maxValue: 1_200 });
    expect(view.priceValueBuilder({ time: 1 as UTCTimestamp, value: 23_000, color: '#fff' })).toEqual([0, 23_000, 23_000]);
  });
});
