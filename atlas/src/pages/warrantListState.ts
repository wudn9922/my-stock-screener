import type { WarrantFile } from '../report/warrants';

export type WarrantListResult = {
  symbol: string;
  attempt: number;
  file: WarrantFile | null;
  error?: string;
};

/** A completed request (including a valid empty file) belongs to one symbol and attempt. */
export function currentWarrantList(loaded: WarrantListResult | null, symbol: string, attempt: number) {
  return loaded?.symbol === symbol && loaded.attempt === attempt ? loaded : null;
}

/** Multiple clicks from the same rendered error may only start one new attempt. */
export function nextWarrantListAttempt(current: number, expected: number) {
  return current === expected ? current + 1 : current;
}
