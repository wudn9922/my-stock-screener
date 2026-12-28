import { describe, expect, it, vi } from 'vitest';
import type { CanvasRenderingTarget2D } from 'fancy-canvas';
import { palette } from '../src/app/palette';
import { belowForeignLegend, ForeignPaneLegend } from '../src/ui/ForeignPaneLegend';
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

  it('reserves the two actual row heights regardless of pane height and preserves other scale protections', () => {
    const original = () => ({ priceRange: { minValue: 900, maxValue: 910 }, margins: { above: 2, below: 5 } });
    for (const height of [54, 86, 140])
      expect(belowForeignLegend(() => height, true)(original)?.margins).toEqual({ above: Math.min(41, .75 * height), below: 5 });
    expect(belowForeignLegend(() => 86, false)(original)?.margins?.above).toBe(24);
    expect(belowForeignLegend(() => 86, true, sparseHoldingScale)(original)?.priceRange).toEqual(sparseHoldingScale(original)?.priceRange);
    expect(belowForeignLegend(() => 86, true)(() => null)).toBeNull();
  });
});
