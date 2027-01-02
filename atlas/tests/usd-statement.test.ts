import { describe, expect, it } from 'vitest';
import { parseFinancials, type FinancialHistory } from '../src/fundamentals/FinancialHistory';
import { halfReport } from '../src/fundamentals/halfYears';
import { canShowUsd, halvesInUsd, historyInUsd, parseUsdRates, usdNote, type UsdRates } from '../src/fundamentals/usdStatement';
import { buildView, quarterSumGaps, usdView } from '../src/ui/financials/financialsView';

const months = (from: number, to: number, rate: (year: number, month: number) => number) => Object.fromEntries(
  Array.from({ length: (to - from + 1) * 12 }, (_, i) => [from + Math.floor(i / 12), (i % 12) + 1] as const)
    .map(([year, month]) => [`${year}-${String(month).padStart(2, '0')}`, rate(year, month)]));
const quarterEnds = (rates: Record<string, number>) => Object.fromEntries(Object.entries(rates).filter(([key]) => Number(key.slice(5)) % 3 === 0));
const rates: UsdRates = parseUsdRates({
  version: 1, generatedAt: '2027-01-02T00:00:00Z',
  currencies: {
    // Average: 0.01 × month within the year; closing: 0.2 in 2024, 0.25 in 2025.
    CNY: { source: '測試來源', sourceUrl: 'https://example.org', method: 'monthly', average: months(2024, 2025, (_, month) => month / 100), end: months(2024, 2025, (year) => (year === 2024 ? 0.2 : 0.25)) },
    CLP: { source: '測試來源', method: 'quarterly', average: {}, end: quarterEnds(months(2023, 2025, (_, month) => month / 1000)) },
    ARS: { source: '測試來源', method: 'quarterly', average: {}, end: quarterEnds(months(2023, 2025, (_, month) => month / 1000)) },
  },
})!;
const file = (changes: object = {}): FinancialHistory => {
  const parsed = parseFinancials({
    version: 1, symbol: 'TEST', market: 'US', currency: 'CNY', foreignReporter: true,
    annual: { end: ['2023-12-31', '2024-12-31', '2025-12-31'], fy: [2023, 2024, 2025], src: ['sec', 'sec', 'sec'],
      values: { revenue: [800, 1000, 2000], netIncome: [80, 100, 200], epsDiluted: [1, 2, 4], equity: [400, 500, 800], dilutedShares: [50, 50, 50] },
      firstReported: [null, { revenue: 1100, netIncome: 100 }, null] },
    quarterly: { end: ['2025-03-31', '2025-06-30', '2025-09-30', '2026-01-03'], fy: [2025, 2025, 2025, 2025], fq: [1, 2, 3, 4], src: ['sec', 'sec', 'sec', 'sec'],
      values: { revenue: [500, 500, 500, 500], equity: [600, 650, 700, 800] } },
    quality: { level: 'good', issues: [] },
    ...changes,
  });
  if (!('data' in parsed)) throw new Error(parsed.message);
  return parsed.data;
};

describe('a foreign statement in US dollars', () => {
  it('takes the average rate for a period, the closing rate for a balance, and leaves share counts alone', () => {
    const usd = historyInUsd(file(), rates);
    expect(usd.currency).toBe('USD');
    expect(usd.translatedFrom).toBe('CNY');
    expect(usd.annual.values.revenue[2]).toBeCloseTo(2000 * 0.065);
    expect(usd.annual.values.epsDiluted[2]).toBeCloseTo(4 * 0.065);
    expect(usd.annual.values.equity[2]).toBeCloseTo(800 * 0.25);
    expect(usd.annual.values.dilutedShares).toEqual([50, 50, 50]);
    expect(usd.quarterly.values.revenue[0]).toBeCloseTo(500 * 0.02);
    // A 53-week quarter that ends on 3 January belongs to December.
    expect(usd.quarterly.values.revenue[3]).toBeCloseTo(500 * 0.11);
    expect(usd.quarterly.values.equity[3]).toBeCloseTo(200);
  });

  it('leaves a year without an official rate blank and says so', () => {
    const history = file(), usd = historyInUsd(history, rates);
    expect(usd.annual.values.revenue[0]).toBeNull();
    expect(usdNote(history, rates)).toContain('有 1 年沒有官方匯率，留白');
    const view = usdView(buildView(history, 'annual'), buildView(usd, 'annual'), 'CNY');
    expect(view.metrics.revenue.results[0]!.reason).toBe('沒有這段期間的官方匯率');
  });

  it('keeps ratios as filed, with the amounts of their formula in the filing currency', () => {
    const history = file(), filed = buildView(history, 'annual');
    const view = usdView(filed, buildView(historyInUsd(history, rates), 'annual'), 'CNY');
    expect(view.metrics.roe.values).toEqual(filed.metrics.roe.values);
    expect(view.metrics.roe.currency).toBe('CNY');
    expect(view.metrics.revenue.values[2]).toBeCloseTo(130);
    expect(view.metrics.revenue.currency).toBeUndefined();
  });

  it('averages quarter ends where no monthly average is published, and uses the closing rate under hyperinflation', () => {
    const chile = historyInUsd(file({ currency: 'CLP' }), rates), argentina = historyInUsd(file({ currency: 'ARS' }), rates);
    expect(chile.annual.values.revenue[2]).toBeCloseTo(2000 * (0.012 + 0.003 + 0.006 + 0.009 + 0.012) / 5);
    expect(chile.quarterly.values.revenue[0]).toBeCloseTo(500 * (0.012 + 0.003) / 2);
    expect(argentina.annual.values.revenue[2]).toBeCloseTo(2000 * 0.012);
    expect(usdNote(file({ currency: 'ARS' }), rates)).toContain('高通膨');
  });

  it('is offered only where every amount can be translated', () => {
    expect(canShowUsd(file(), rates)).toBe(true);
    expect(canShowUsd(file(), null)).toBe(false);
    expect(canShowUsd(file({ currency: 'USD' }), rates)).toBe(false);
    expect(canShowUsd(file({ currency: 'KZT' }), rates)).toBe(false);
    expect(canShowUsd(file({ quality: { issues: ['currency-changed'] } }), rates)).toBe(false);
  });

  it('translates half-years after the second half was worked out', () => {
    const history = file({ reportingCadence: 'half-year', halfYear: { end: ['2025-06-30'], fy: [2025], half: [1], src: ['sec'], values: { revenue: [900], equity: [700] } } });
    const report = halvesInUsd(halfReport(history)!, 'CNY', rates);
    const revenue = report.rows.income.find((row) => row.id === 'revenue')!;
    expect(revenue.values[0]).toBeCloseTo(900 * 0.035);
    expect(revenue.values[1]).toBeCloseTo(1100 * 0.095);
    expect(revenue.derived).toEqual([false, true]);
    expect(report.rows.balance.find((row) => row.id === 'equity')!.values[0]).toBeCloseTo(175);
  });

  it('keeps an exact revenue comparison pair usable', () => {
    const proof = { end: '2025-12-31', baseEnd: '2024-12-31', value: 2000, stored: 1000, comparable: 1600 };
    const history = file({ annual: { end: ['2024-12-31', '2025-12-31'], fy: [2024, 2025], src: ['sec', 'sec'], values: { revenue: [1000, 2000] }, revenueComparison: [null, proof] } });
    const change = buildView(historyInUsd(history, rates), 'annual').metrics.revenue.changes[1]!;
    expect(change.value).toBeCloseTo(25);
  });
});

describe('a year restated after it was first filed', () => {
  it('keeps only the fields that changed and names them beside the quarters', () => {
    const history = file({
      annual: { end: ['2024-12-31'], fy: [2024], src: ['sec'], values: { revenue: [1000e8], netIncome: [100e8] }, firstReported: [{ revenue: 1100e8, netIncome: 100e8 }] },
      quarterly: { end: ['2024-03-31', '2024-06-30', '2024-09-30', '2024-12-31'], fy: [2024, 2024, 2024, 2024], fq: [1, 2, 3, 4], src: ['sec', 'sec', 'sec', 'sec'], values: { revenue: [275e8, 275e8, 275e8, 275e8] } },
    });
    expect(history.annual.firstReported).toEqual([{ revenue: 1100e8 }]);
    expect(quarterSumGaps(history)[0]!.text).toBe('營收四季共 1,100億、全年 1,000億（當年原本申報 1,100億，之後重編）');
  });
});
