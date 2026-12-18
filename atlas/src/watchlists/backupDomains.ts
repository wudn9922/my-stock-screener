/** Loaded counts refer only to the four actual v2 payload domains, not fixed group cards. */
export function backupAvailability(counts: readonly (number | undefined)[]) {
  return counts.some(count => count !== undefined && count > 0)
    ? 'available' : counts.every(count => count === 0) ? 'empty' : 'unknown';
}
