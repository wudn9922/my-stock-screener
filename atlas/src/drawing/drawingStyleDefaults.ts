import type { DrawingStyle } from './DrawingModel';

export const NEW_DRAWING_WIDTH = { lineWidth: 2, widthMode: 'pixels' } as const;
export const DRAWING_WIDTH_HELP = 'ATR 線寬＝0.02 × 14 根 K 棒 ATR 換算成 0.5–4 像素（至少 1 個實體像素）。新畫線預設使用 2px 線寬，已儲存的畫線保留原設定。預設樣式只套用於之後的新畫線。';

export function drawingWidth(style?: Partial<DrawingStyle>) {
  return { lineWidth: style?.lineWidth ?? NEW_DRAWING_WIDTH.lineWidth,
    widthMode: style?.widthMode ?? NEW_DRAWING_WIDTH.widthMode };
}
