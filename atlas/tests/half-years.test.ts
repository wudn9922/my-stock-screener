import { describe, expect, it } from 'vitest';
import { parseFinancials, type FinancialHistory } from '../src/fundamentals/FinancialHistory';
import { halfReport, hasQuarterResults } from '../src/fundamentals/halfYears';

const file = (half: Record<string, (number | null)[]>, annual: Record<string, (number | null)[]>, src = 'sec'): FinancialHistory => {
  const parsed = parseFinancials({
    version: 1, symbol: 'RIO', market: 'US', currency: 'USD', foreignReporter: true, generatedAt: '2027-01-01T00:00:00Z',
    annual: { end: ['2024-12-31', '2025-12-31'], fy: [2024, 2025], src: [src, src], values: annual },
    quarterly: { end: ['2026-06-30'], fy: [2026], fq: [2], src: ['yahoo'], values: { totalAssets: [1] } },
    halfYear: { end: ['2024-06-30', '2024-12-31', '2025-06-30'], fy: [2024, 2024, 2025], half: [1, 2, 1], src: ['sec', 'sec', 'sec'], values: half },
  });
  if (parsed.status !== 'ok') throw new Error(parsed.status);
  return parsed.data;
};
const row = (report: ReturnType<typeof halfReport>, id: string) => [...report!.rows.income, ...report!.rows.cashflow].find((item) => item.id === id);

describe('half-year report', () => {
  it('reads the second half as the year minus the first half, with its own growth', () => {
    const history = file({ revenue: [40, null, 50], epsDiluted: [1, null, 2] }, { revenue: [100, 130], epsDiluted: [3, 5] });
    const report = halfReport(history);
    expect(report!.periods.map((period) => period.long)).toEqual(['FY2024 上半年', 'FY2024 下半年', 'FY2025 上半年', 'FY2025 下半年']);
    expect(row(report, 'revenue')).toMatchObject({ values: [40, 60, 50, 80], derived: [false, true, false, true] });
    expect(row(report, 'revenue')!.changes.map((change) => change.value && Math.round(change.value))).toEqual([null, null, 25, 33]);
    expect(row(report, 'eps')!.values).toEqual([1, null, 2, null]);
    expect(report!.latest).toBe(3);
    expect(hasQuarterResults(history)).toBe(false);
  });
  it('keeps a printed second half, and derives nothing beside one that disagrees', () => {
    const report = halfReport(file({ revenue: [40, 45, 50], netIncome: [4, null, 5] }, { revenue: [100, 130], netIncome: [9, 12] }));
    expect(row(report, 'revenue')!.values).toEqual([40, 45, 50, 80]);
    expect(row(report, 'netIncome')!.values).toEqual([4, null, 5, 7]);
  });
  it('leaves the income of a restated year and a figure of another source blank', () => {
    const restated = halfReport(file({ revenue: [90, null, 50], netIncome: [4, null, 5], operatingCashFlow: [1, null, 2], capex: [3, null, 1] },
      { revenue: [100, 130], netIncome: [9, 12], operatingCashFlow: [3, 5], capex: [2, 2] }));
    expect(row(restated, 'netIncome')!.values).toEqual([4, null, 5, 7]);
    expect(row(restated, 'operatingCashFlow')!.values).toEqual([1, 2, 2, 3]);
    expect(row(restated, 'capex')!.values).toEqual([3, null, 1, 1]);
    expect(row(restated, 'fcf')!.values).toEqual([-2, null, 1, 2]);
    expect(row(halfReport(file({ revenue: [40, null, 50] }, { revenue: [100, 130] }, 'yahoo')), 'revenue')!.values).toEqual([40, null, 50]);
  });
});
