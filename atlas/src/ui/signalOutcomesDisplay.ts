/** Display gates apply equally to win rate, returns and the paired benchmark. */
export function signalSampleSufficient(horizon: { mature: number; insufficient: boolean } | undefined, minSample: number): boolean {
  return !!horizon && !horizon.insufficient && horizon.mature >= minSample;
}

export function formatSignalPercent(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(1) + '%' : '—';
}

/** Unknown or older non-window-specific counts are not collapsed into a zero note. */
export function sharedZeroPending(counts: readonly (number | undefined)[]): boolean {
  return counts.filter(count => count === 0).length > 1;
}
