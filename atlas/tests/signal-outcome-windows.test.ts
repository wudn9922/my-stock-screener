import { describe, expect, it } from 'vitest';
import { coverageCaption } from '../src/ui/signalOutcomesDisplay';
import { parseSignalOutcomes } from '../src/report/signalOutcomes';

const horizon = { mature: 0, pending: 0, mean: null, median: null, winRate: null,
  benchmarkMean: null, insufficient: true };
const emptyWindow = { samples: 0, horizons: { '1': horizon, '5': horizon, '20': horizon }, mfe: null, mae: null };
const pending = (count: number) => ({ count, symbols: count ? ['AAPL'] : [], reasons: count ? { archiveAdjustmentBlocked: 1 } : {} });

describe('signal verification window metadata', () => {
  const document = (windows: Record<string, object>, cohort?: object) => ({
    version: 1, generatedAt: '2026-12-04T23:00:00Z', minSample: 20,
    markets: { US: { observedThrough: '2026-12-04', asOf: '2026-12-04', benchmark: '^GSPC',
      signals: { 'daily-scan-v1': { startDate: '2026-06-04', lastSignalDate: '2026-12-04',
        capturedSessions: 6, pendingVerification: cohort, windows } } } },
  });
  it('preserves each window, including an explicit zero distinct from missing metadata', () => {
    const windows = { '1': { ...emptyWindow, pendingVerification: pending(0) },
      '3': { ...emptyWindow, pendingVerification: pending(2) }, '6': { ...emptyWindow, pendingVerification: pending(5) } };
    const cohort = parseSignalOutcomes(document(windows, pending(5)))?.markets.US?.signals['daily-scan-v1'];
    expect(cohort?.windows).toEqual(windows);
    expect(cohort?.pendingVerification?.count).toBe(5);
  });
  it('keeps failed comparisons distinct from pending and scored signals', () => {
    const w = { ...emptyWindow, pendingVerification: pending(1), unverifiable: pending(2) };
    const data = parseSignalOutcomes(document({ '1': w, '3': w, '6': w }));
    expect(data?.markets.US?.signals['daily-scan-v1']?.windows['1']).toEqual(w);
  });
  it('reads old snapshots without fabricating a one- or three-month summary', () => {
    const windows = { '1': emptyWindow, '3': emptyWindow, '6': emptyWindow };
    for (const legacy of [pending(5), undefined]) {
      const cohort = parseSignalOutcomes(document(windows, legacy))?.markets.US?.signals['daily-scan-v1'];
      expect(cohort?.windows).toEqual(windows);
      expect(cohort?.pendingVerification).toEqual(legacy);
    }
  });
});

it('uses the selected recorded dates; old overlapping reports do not invent a count', () => {
  const group = { startDate: '2026-08-01', lastSignalDate: '2026-12-29', capturedSessions: 29 };
  expect(coverageCaption(1, '2026-12-29', group, { firstDate: '2026-12-04', lastDate: '2026-12-28', sessions: 9 })).toBe('近 1 月：2026-12-04 至 2026-12-28 · 9 個已記錄交易日');
  expect(coverageCaption(1, '2026-12-29', group)).toContain('舊版報告未分列');
  expect(coverageCaption(6, '2026-12-29', group)).toBe('近 6 月：2026-08-01 至 2026-12-29 · 29 個已記錄交易日');
  expect(coverageCaption(1, '2027-03-31', { ...group, lastSignalDate: '2027-02-26' })).toBe('近 1 月：0 個已記錄交易日');
});
