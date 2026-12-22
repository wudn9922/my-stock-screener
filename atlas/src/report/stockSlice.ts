import { reportUrl } from './loadReport';

/**
 * Small copy of a full-market file holding the stocks whose code has the same 3rd and 4th digits. Pages
 * assembly writes them from the published full file (scripts/generated_branch.py `write_stock_slices`).
 * A deployment without them answers 404, so callers fall back to the full file.
 */
export function stockSliceUrl(file: 'tw-chips' | 'tw-monthly-revenue', symbol: string): string | null {
  const digits = /^\d\d(\d\d)/.exec(symbol.trim())?.[1];
  return digits ? new URL(`${file}/${digits}.json`, reportUrl()).href : null;
}
