import { palette } from '../app/palette';
/**
 * Price/time axis text. Readability first: system sans faces with tabular numerals (heavier strokes than the former
 * 70%-width Atlas Narrow Axis face, which was too thin on phones), the same legible 12px on phones
 * and a brighter colour. Width is still kept small with minimumWidth 0 and trimmed trailing zeros.
 */
export const AXIS_FONT_FAMILY =
  '"Helvetica Neue", Arial, "Segoe UI", Roboto, "Noto Sans TC", sans-serif';
export const AXIS_TEXT_COLOR = palette.axis;
export const AXIS_FONT_SIZE = 12;
export const AXIS_FONT_SIZE_NARROW = 12;
const NARROW_QUERY = '(max-width: 640px)';

/** Keep the phone scale compact without shrinking the printed numerals below 12px. */
export function axisFontSize(matches: (query: string) => boolean = defaultMatches): number {
  return matches(NARROW_QUERY) ? AXIS_FONT_SIZE_NARROW : AXIS_FONT_SIZE;
}

function defaultMatches(query: string): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(query).matches;
}

/** A tick may omit fractional padding; trade/MA/crosshair labels use the
 * instrument's full formatter. Never round tiny crypto or FX prices to cents. */
export function compactAxisPrice(price: number | string): string {
  return (typeof price === 'number' ? price.toFixed(2) : price).replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1');
}
