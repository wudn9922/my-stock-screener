import { describe, expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { adrEpsNote, epsUnitText } from '../src/ui/financials/financialsView';

const history = (symbol: string, epsDiluted: (number | null)[], dilutedShares: (number | null)[], more: Record<string, unknown> = {}) => {
  const result = parseFinancials({
    version: 1, symbol, market: 'US', currency: 'USD', fyEndMonth: 12, split: { adjusted: false, events: [] },
    annual: {
      end: ['2023-12-31', '2024-12-31', '2025-12-31'], fy: [2023, 2024, 2025], src: ['sec', 'sec', 'sec'],
      values: { netIncome: [-334_620_000, -257_103_000, 286_933_000], epsDiluted, epsBasic: epsDiluted, dilutedShares },
    },
    quarterly: { end: [], fy: [], fq: [], values: {} },
    ...more,
  });
  if (result.status !== 'ok') throw new Error(result.status);
  return result.data;
};

describe('US-listed ADSs of companies that file 10-K/10-Q', () => {
  it('puts EPS and share counts on the basis of the quote and says so', () => {
    const data = history('ONC', [-0.65, -0.47, 0.19], [1_357_034_547, 1_368_746_793, 1_474_983_000]);
    expect(data.annual.values.epsDiluted).toEqual([-8.45, -6.11, 2.47]);
    expect(data.annual.values.epsBasic).toEqual([-8.45, -6.11, 2.47]);
    expect(data.annual.values.dilutedShares[2]).toBeCloseTo(113_460_230.8, 0);
    expect(data.annual.values.netIncome[2]).toBe(286_933_000);
    expect(adrEpsNote(data)).toContain('1 ADR ＝ 13 股普通股');
    expect(epsUnitText(data, 'annual', 2)).toBe('美元／ADR');
  });

  it('keeps the periods Zai Lab filed per ADS, by the share count or by net income over EPS', () => {
    const data = history('ZLAB', [-3.03, -0.26, null], [null, 989_000_000, null]);
    expect(data.annual.values.epsDiluted).toEqual([-3.03, -2.6, null]);
    expect(data.annual.values.dilutedShares).toEqual([null, 98_900_000, null]);
  });

  it('keeps a figure that came from Yahoo, which states it per ADS', () => {
    const data = history('ONC', [-0.65, -0.47, 2.47], [1_357_034_547, 1_368_746_793, 113_000_000], {
      annual: {
        end: ['2025-12-31'], fy: [2025], src: ['yahoo'],
        values: { netIncome: [286_933_000], epsDiluted: [2.47], epsBasic: [2.6], dilutedShares: [113_000_000] },
      },
    });
    expect(data.annual.values.epsDiluted).toEqual([2.47]);
    expect(data.annual.values.dilutedShares).toEqual([113_000_000]);
  });

  it('leaves other companies and files already on the ADR basis alone', () => {
    const eps = [-0.65, -0.47, 0.19], shares = [1, 2, 3];
    expect(history('AAPL', eps, shares)).toMatchObject({ adrRatio: null, annual: { values: { epsDiluted: eps } } });
    expect(history('ONC', eps, shares, { adrRatio: { epsFactor: 13 } }).annual.values.epsDiluted).toEqual(eps);
    expect(history('ONC', eps, shares, { foreignReporter: true }).annual.values.epsDiluted).toEqual(eps);
  });
});
