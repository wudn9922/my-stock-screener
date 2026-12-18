/** The two indices with legacy rounded-to-zero daily fields. */
export function watchRoundedIndex(symbol: string) {
  return symbol === '^STOXX50E' || symbol === '^BSESN';
}

export const TINY_WORLD_MOVE = 0.005;

// These published previous closes were independently verified for the reported
// 12/14 incident. They do not assert a general weekend/foreign-exchange calendar.
const checkedPrevious = {
  '^STOXX50E': { day: '2026-12-14', previousDay: '2026-12-11', close: 6075.43 },
  '^BSESN': { day: '2026-12-14', previousDay: '2026-12-11', close: 84605.19 },
} as const;

export function hasWorldDailyReference(symbol: string, day: string | null, previousDay: string | null, previous: number | null) {
  if (!day || !previousDay || previous === null || !Number.isFinite(previous) || previous <= 0) return false;
  // Both endpoint closes are from the selected source. A date gap needs
  // independent proof: never assume no holiday, no Saturday session, or no hole.
  if (Date.parse(day) - Date.parse(previousDay) === 86_400_000) return true;
  const proof = symbol === '^STOXX50E' || symbol === '^BSESN' ? checkedPrevious[symbol] : undefined;
  return !!proof && proof.day === day && proof.previousDay === previousDay && Math.abs(previous - proof.close) < 0.005;
}
