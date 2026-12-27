import { describe, expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { comparableValues, contextOf, metricSeries, roe, roic } from '../src/fundamentals/financialMetrics';
import { statementRows } from '../src/fundamentals/financialStatements';
import { buildEpsPeriods } from '../src/fundamentals/peRiver';
import { verifiedStockPeEps } from '../src/fundamentals/stockPeEvidence';

function financials(mark: boolean | Record<string, string>) {
  const fields = mark === true ? { revenue: 'A-recast-annual' } : mark || null;
  const end = ['2022-12-31', '2023-03-31', '2023-06-30', '2023-09-30', '2023-12-31'];
  const quarterly = {
    end, fy: [2022, 2023, 2023, 2023, 2023], fq: [4, 1, 2, 3, 4], src: end.map(() => 'sec'),
    values: {
      revenue: [4000, 4380, 4872, 4644, 4350], netIncome: end.map(() => 50),
      equity: end.map(() => 500), epsDiluted: end.map(() => 1), operatingIncome: end.map(() => 60),
      cash: end.map(() => 50), totalDebt: end.map(() => 150),
    },
    epsQuality: end.map(() => ({ epsDiluted: 'A' })),
    ...(mark ? { yearBasis: end.map((_, i) => i ? fields : null) } : {}),
  };
  const result = parseFinancials({ version: 1, symbol: 'TEST', market: 'US', currency: 'USD', quarterly,
    annual: { end: ['2023-12-31'], fy: [2023], values: { revenue: [16242], epsDiluted: [fields?.epsDiluted ? 5 : 4] },
      yearBasis: [fields] } });
  if (result.status !== 'ok') throw new Error(result.message);
  return result.data;
}

describe('incompatible filing bases', () => {
  it('retains the filed numbers without feeding chart, peer or statement YoY', () => {
    const data = financials(true);
    expect(data.annual.values.revenue).toEqual([16242]);
    expect(data.quarterly.yearBasis?.[2]?.revenue).toBe('A-recast-annual');
    const results = metricSeries(contextOf(data, 'quarterly'), 'revenue');
    expect(results[4]?.value).toBe(4350);
    expect(comparableValues(results)).toEqual([4000, null, null, null, null]);
    const row = statementRows(data, 'quarterly', 'income').find(item => item.id === 'revenue');
    expect(row?.changes[4]?.value).toBeNull();
    expect(row?.values[4]).toBe(4350);
  });

  it('preserves returns, EPS comparisons and P/E history when only sales differ', () => {
    const data = financials(true);
    const ctx = contextOf(data, 'quarterly');
    const original = financials(false);
    const base = contextOf(original, 'quarterly');
    expect(roe(ctx, 4).value).not.toBeNull();
    expect(roic(ctx, 4).value).not.toBeNull();
    for (const key of ['roe', 'roic', 'eps', 'netIncome', 'cash', 'debtToEquity'] as const)
      expect(metricSeries(ctx, key)).toEqual(metricSeries(base, key));
    for (const key of ['netMargin', 'operatingMargin'] as const) {
      expect(metricSeries(ctx, key)[4]?.value).not.toBeNull();
      expect(comparableValues(metricSeries(ctx, key))[4]).toBeNull();
    }
    expect(buildEpsPeriods(data)).toEqual(buildEpsPeriods(original));
    expect(verifiedStockPeEps(data, '2024-02-28')?.eps).toBe(4);
  });

  it.each([false, true])('separates net income from EPS, EPS blocked = %s', blocked => {
    const data = financials({ netIncome: 'quarter-versions', ...(blocked ? { epsDiluted: 'inconsistent' } : {}) });
    const ctx = contextOf(data, 'quarterly');
    const base = contextOf(financials(false), 'quarterly');
    expect(roe(ctx, 4).value).toBeNull();
    for (const key of ['netIncome', 'netMargin'] as const)
      expect(comparableValues(metricSeries(ctx, key))[4]).toBeNull();
    for (const key of ['revenue', 'operatingMargin', 'cash', 'debtToEquity', 'roic'] as const) {
      expect(comparableValues(metricSeries(ctx, key))[4]).not.toBeNull();
      expect(metricSeries(ctx, key)).toEqual(metricSeries(base, key));
    }
    expect(statementRows(data, 'quarterly', 'balance')).toEqual(statementRows(financials(false), 'quarterly', 'balance'));
    expect(comparableValues(metricSeries(ctx, 'eps'))[4]).toBe(blocked ? null : 1);
    expect(buildEpsPeriods(data).quarters.map(q => q.eps)).toEqual(blocked ? [1, null, null, null, null] : [1, 1, 1, 1, 1]);
    expect(verifiedStockPeEps(data, '2024-02-28')?.eps ?? null).toBe(blocked ? null : 4);
  });

  it('masks gross profit comparisons only when derived from marked revenue', () => {
    const data = financials(true);
    data.quarterly.values.costOfRevenue[3] = 100;
    data.quarterly.values.grossProfit[4] = 200;
    const series = metricSeries(contextOf(data, 'quarterly'), 'grossProfit');
    expect(series[3]?.value).toBe(4544);
    expect(comparableValues(series).slice(3)).toEqual([null, 200]);
  });
});
