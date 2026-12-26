import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { contextOf, eps } from '../src/fundamentals/financialMetrics';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { StatementTable } from '../src/ui/financials/StatementTable';
import { buildView, keySummary } from '../src/ui/financials/financialsView';

const END = '2014-06-30';
/** Real quarters: 1.97 − (0.45 + 0.47 + 0.50) = 0.55, while the company reported 0.58. */
function file(yearShares: number | null, quarterly: Record<string, unknown> = {}, more: Record<string, unknown> = {}, market = 'US') {
  return {
    version: 1, symbol: market === 'US' ? 'UI' : '2330.TW', market, currency: 'USD', quality: { issues: ['q4-derived'] },
    ...(market === 'TW' ? { stockDividends: { events: [] } } : {}),
    annual: { end: [END], fy: [2014], src: ['sec'], values: { revenue: [572e6], netIncome: [176937000], epsDiluted: [1.97], dilutedShares: [yearShares] } },
    quarterly: {
      end: ['2013-09-30', '2013-12-31', '2014-03-31', END], fy: [2014, 2014, 2014, 2014], fq: [1, 2, 3, 4], src: ['sec', 'sec', 'sec', 'sec'],
      derived: [null, null, null, 1], epsQuality: [null, null, null, { epsDiluted: 'Y' }], ...quarterly,
      values: { revenue: [129e6, 138e6, 148e6, 157e6], netIncome: [40528000, 41792000, 45199000, 49418000],
        epsDiluted: [0.45, 0.47, 0.5, 0.55], dilutedShares: [89e6, 89e6, 90e6, null] },
    },
    ...more,
  };
}
function history(...args: Parameters<typeof file>) {
  const parsed = parseFinancials(file(...args));
  if (parsed.status !== 'ok') throw new Error(parsed.message);
  return parsed.data;
}
const table = (data: ReturnType<typeof history>) =>
  renderToStaticMarkup(<StatementTable history={data} view={buildView(data, 'quarterly')} />);

describe('a fourth-quarter EPS that is the year minus three quarters', () => {
  it('says so, and says when another calculation disagrees', () => {
    const plain = history(89.45e6), doubtful = history(88.35e6);
    expect(plain.quarterly.q4EpsDifference).toEqual([null, null, null, 'plain']);
    expect(doubtful.quarterly.q4EpsDifference).toEqual([null, null, null, 'doubtful']);
    expect(eps(contextOf(plain, 'quarterly'), 3)).toMatchObject({ value: 0.55, basis: 'derived' });
    expect(eps(contextOf(plain, 'quarterly'), 3).doubtful).toBeUndefined();
    expect(eps(contextOf(doubtful, 'quarterly'), 3)).toMatchObject({ value: 0.55, basis: 'derived', doubtful: true });
    expect(eps(contextOf(doubtful, 'quarterly'), 2)).toMatchObject({ value: 0.5, basis: 'reported' });
    expect(keySummary(buildView(doubtful, 'quarterly')).tiles.find((tile) => tile.id === 'eps')).toMatchObject({ doubtful: true });
    expect(table(plain)).toContain('全年減前三季推算');
    expect(table(plain)).not.toContain('可能不準');
    expect(table(doubtful).match(/fin-eps-doubt/g)).toHaveLength(1);
  });

  it('is only plain when the shares are not known', () => {
    expect(history(null).quarterly.q4EpsDifference?.[3]).toBe('plain');
    expect(history(60e6).quarterly.q4EpsDifference?.[3]).toBe('plain');
  });

  it('is not said of a value with a filed source, another value, or a Taiwan company', () => {
    const at = (value: unknown) => [null, null, null, value];
    for (const data of [
      history(88.35e6, { epsFiling: at({ filed: '2014-08-07' }) }), history(88.35e6, { epsQuality: at({ epsDiluted: 'A' }) }),
      history(88.35e6, { derived: at(null) }), history(88.35e6, { fieldSrc: at({ epsDiluted: 'yahoo' }) }),
      history(88.35e6, {}, { q4EpsSources: { [END]: {} } }), history(88.35e6, {}, { secQ4EpsFacts: { [END]: { epsDiluted: { reportedValue: 0.55 } } } }),
      history(88.35e6, {}, { quality: { issues: [], revisions: [{ kind: 'q4-eps-filed', period: 'quarterly', end: END, field: 'epsDiluted', old: 0.58, new: 0.55 }] } }),
      history(88.35e6, {}, {}, 'TW'),
    ]) {
      expect(data.quarterly.q4EpsDifference).toBeUndefined();
      expect(eps(contextOf(data, 'quarterly'), 3).basis).toBe('reported');
    }
  });
});
