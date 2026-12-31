import { describe, expect, it } from 'vitest';
import { restoredDrawing, tradedDrawing } from '../src/chart/dividendDrawings';
import { dividendFactorAt, restoreDividends } from '../src/chart/dividendView';
import { restoresDividends } from '../src/app/sitePreferences';
import type { Drawing, ToolKind } from '../src/drawing/DrawingModel';
import { getMarketProfile } from '../src/market-data/MarketProfile';

const us = getMarketProfile('KO');
const at = (date: string) => Date.parse(date + 'T14:30:00Z') / 1000;
const bars = ['2026-09-10', '2026-09-11', '2026-09-14', '2026-09-15'].map((date, i) => ({ time: at(date), open: 100 + i, high: 101 + i, low: 99 + i, close: 100 + i, volume: 1 }));
const actions = [{ type: 'dividend' as const, time: at('2026-09-14'), value: 10.1, currency: 'USD' }];
const factor = dividendFactorAt(bars, actions, '1D', us)!;
const drawing = (type: ToolKind, points: [string, number][]): Drawing => ({ id: type, symbol: 'KO', type, locked: false, visible: true,
  scope: { timeframes: 'all' }, style: { color: '#fff', lineWidth: 1 }, points: points.map(([date, price]) => ({ time: at(date), price, logical: 0, timeframe: '1D' })) });

describe('drawings on a dividend-restored chart', () => {
  it('moves each corner with the candle it was placed on', () => {
    const shown = restoreDividends(bars, actions, '1D', us);
    const trend = restoredDrawing(drawing('trend', [['2026-09-10', 100], ['2026-09-15', 103]]), factor);
    expect(trend.points.map(p => p.price)).toEqual([shown[0]!.close, shown[3]!.close]);
    expect(trend.points[0]!.price).toBeCloseTo(90, 10);
  });
  it('saves traded prices, and leaves an untouched corner exactly as it was', () => {
    const raw = drawing('trend', [['2026-09-10', 100.07], ['2026-09-15', 103]]), view = restoredDrawing(raw, factor), saved = { raw, view };
    expect(tradedDrawing(view, factor, saved)).toBe(raw);
    const moved = { ...view, points: [view.points[0]!, { ...view.points[1]!, price: 110 }] };
    expect(tradedDrawing(moved, factor, saved).points.map(p => p.price)).toEqual([100.07, 110]);
    const placed = drawing('rectangle', [['2026-09-10', 90], ['2026-09-15', 103]]);
    expect(tradedDrawing(placed, factor).points[0]!.price).toBeCloseTo(100, 10);
  });
  it('keeps a price level at its price, because its alert compares today\'s price', () => {
    for (const type of ['horizontal', 'ray'] as const) {
      const level = drawing(type, [['2026-09-10', 95]]);
      expect(restoredDrawing(level, factor)).toBe(level);
      expect(tradedDrawing(level, factor)).toBe(level);
    }
  });
  it('restores US charts unless the reader chose otherwise', () => {
    expect([restoresDividends('US', undefined), restoresDividends('TW', undefined), restoresDividends('US', { US: false }), restoresDividends('TW', { TW: true })])
      .toEqual([true, false, false, true]);
  });
});
