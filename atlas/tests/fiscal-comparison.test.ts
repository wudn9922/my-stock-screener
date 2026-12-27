import { describe, expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { comparableValues, contextOf, metricSeries, roe, roic } from '../src/fundamentals/financialMetrics';
import { statementRows } from '../src/fundamentals/financialStatements';
import { buildEpsPeriods } from '../src/fundamentals/peRiver';
import { verifiedStockPeEps } from '../src/fundamentals/stockPeEvidence';

function financials(mark: boolean) {
  const end = ['2022-12-31', '2023-03-31', '2023-06-30', '2023-09-30', '2023-12-31'];
  const quarterly = {
    end, fy: [2022, 2023, 2023, 2023, 2023], fq: [4, 1, 2, 3, 4], src: end.map(() => 'sec'),
    values: {
      revenue: [4000, 4380, 4872, 4644, 4350], netIncome: end.map(() => 50),
      equity: end.map(() => 500), epsDiluted: end.map(() => 1), operatingIncome: end.map(() => 60),
      cash: end.map(() => 50), totalDebt: end.map(() => 150),
    },
    epsQuality: end.map(() => ({ epsDiluted: 'A' })),
    ...(mark ? { yearBasis: end.map((_, i) => i ? { revenue: 'A-recast-annual' } : null) } : {}),
  };
  const result = parseFinancials({ version: 1, symbol: 'TEST', market: 'US', currency: 'USD', quarterly,
    annual: { end: ['2023-12-31'], fy: [2023], values: { revenue: [16242] },
      yearBasis: [mark ? { revenue: 'A-recast-annual' } : null] } });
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

  it('keeps the time slots, but blocks mixed TTM returns and EPS', () => {
    const data = financials(true);
    const ctx = contextOf(data, 'quarterly');
    expect(roe(ctx, 4).value).toBeNull();
    expect(roic(ctx, 4).value).toBeNull();
    expect(roe(contextOf(financials(false), 'quarterly'), 4).value).not.toBeNull();
    expect(buildEpsPeriods(data).quarters.map(q => q.eps)).toEqual([1, null, null, null, null]);
    expect(verifiedStockPeEps(data, '2024-02-28')).toBeNull();
  });
});
