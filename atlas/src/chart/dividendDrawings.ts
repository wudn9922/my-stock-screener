import type { Drawing, ToolKind } from '../drawing/DrawingModel';

type FactorAt = (time: number) => number;
/** A price level (or a date) belongs to today's price and its alert, not to the candle it was drawn on. */
const LEVELS: ReadonlySet<ToolKind> = new Set(['horizontal', 'ray', 'vertical']);

/** Saved shapes keep traded prices. In the restored view each corner moves with the candle it was placed on. */
export function restoredDrawing(drawing: Drawing, factorAt: FactorAt | null): Drawing {
  if (!factorAt || LEVELS.has(drawing.type)) return drawing;
  return { ...drawing, points: drawing.points.map(point => ({ ...point, price: point.price * factorAt(point.time) })) };
}

/** Back to traded prices before saving. A corner that did not move keeps its saved number exactly. */
export function tradedDrawing(shown: Drawing, factorAt: FactorAt | null, saved?: { raw: Drawing; view: Drawing }): Drawing {
  if (saved && shown === saved.view) return saved.raw;
  if (!factorAt || LEVELS.has(shown.type)) return shown;
  return { ...shown, points: shown.points.map((point, i) => {
    const before = saved?.view.points[i];
    return before && before.time === point.time && before.price === point.price ? saved!.raw.points[i]!
      : { ...point, price: point.price / factorAt(point.time) };
  }) };
}
