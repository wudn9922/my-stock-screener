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

type Coverage = { firstDate: string | null; lastDate: string | null; sessions: number };

/** Legacy snapshots contain a whole-cohort count only: reuse it only when the window contains the entire cohort. */
export function coverageCaption(months: number, anchor: string, cohort: { startDate: string; lastSignalDate: string; capturedSessions: number }, coverage?: Coverage) {
  if (!coverage) {
    const day = new Date(anchor + 'T00:00:00Z');
    const lastOfTargetMonth = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth() - months + 1, 0));
    lastOfTargetMonth.setUTCDate(Math.min(day.getUTCDate(), lastOfTargetMonth.getUTCDate()));
    const cutoff = lastOfTargetMonth.toISOString().slice(0, 10);
    if (cohort.lastSignalDate < cutoff) coverage = { firstDate: null, lastDate: null, sessions: 0 };
    else if (cohort.startDate >= cutoff && cohort.lastSignalDate <= anchor) {
      coverage = { firstDate: cohort.startDate, lastDate: cohort.lastSignalDate, sessions: cohort.capturedSessions };
    }
  }
  const prefix = '近 ' + months + ' 月：';
  if (!coverage) return prefix + '舊版報告未分列這個期間的已記錄交易日。';
  return prefix + (coverage.sessions ? coverage.firstDate + ' 至 ' + coverage.lastDate + ' · ' : '') + coverage.sessions + ' 個已記錄交易日';
}
