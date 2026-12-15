/**
 * Compare completed native regular buckets to Yahoo's independent cumulative snapshot.
 * The snapshot does not carry a bucket revision ID. Allow at most 1% AND 250,000
 * shares of publication skew for large liquid snapshots. Below 100,000 shares,
 * the evidence remains exact. This is an integrity bound, not a volume adjustment.
 */
export function exceedsYahooCumulativeVolume(completedShares: number, cumulativeShares: number): boolean {
  const allowance = cumulativeShares >= 100_000 ? Math.min(Math.floor(cumulativeShares / 100), 250_000) : 0;
  return completedShares - cumulativeShares > allowance;
}
