/**
 * The current ^RUT feeds do not establish index-specific traded volume.
 * Zero and positive fields are both unverified; keep source bars intact.
 * Do not generalize to other indices or replace the series with an ETF.
 */
export function hasUnverifiedChartVolume(symbol: string): boolean {
  return symbol.toUpperCase() === '^RUT';
}
