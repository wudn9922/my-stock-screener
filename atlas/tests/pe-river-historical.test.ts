import { describe, expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { buildEpsPeriods, dateToSec, DAY_SECONDS, epsAt } from '../src/fundamentals/peRiver';

// Minimal SEC periods around the blank Q4. Include the prior Q4: if the blank
// disappears there can be an older, still recent enough, four-quarter TTM.
const cases = [
  {
    accession: '0000002488-23-000007', comparator: '0000002488-24-000009',
    cik: '0000002488', revenue: 5_599_000_000, netIncome: 21_000_000,
    symbol: 'AMD', end: '2022-12-31', filingDate: '2023-01-31', confirmed: '2024-01-30',
    ends: ['2021-12-25', '2022-03-26', '2022-06-25', '2022-09-24', '2022-12-31', '2023-04-01', '2023-07-01', '2023-09-30'],
    diluted: [0.79, 0.56, 0.27, 0.04, 0.01, -0.09, 0.02, 0.18], basic: 0.01, annual: 0.84, nextTtm: 0.12,
  },
  {
    accession: '0000950170-25-007765', comparator: '0001193125-26-019438',
    cik: '0001675149', revenue: 3_486_000_000, netIncome: 202_000_000,
    symbol: 'AA', end: '2024-12-31', filingDate: '2025-01-22', confirmed: '2026-01-22',
    ends: ['2023-12-31', '2024-03-31', '2024-06-30', '2024-09-30', '2024-12-31', '2025-03-31', '2025-06-30', '2025-09-30'],
    diluted: [-0.84, -1.41, 0.11, 0.38, 0.76, 2.07, 0.62, 0.88], basic: 0.77, annual: 0.26, nextTtm: 4.33,
  },
  {
    accession: '0001463101-23-000015', comparator: '0001463101-24-000013',
    cik: '0001463101', revenue: 724_652_000, netIncome: 153_753_000,
    symbol: 'ENPH', end: '2022-12-31', filingDate: '2023-02-07', confirmed: '2024-02-06',
    ends: ['2021-12-31', '2022-03-31', '2022-06-30', '2022-09-30', '2022-12-31', '2023-03-31', '2023-06-30', '2023-09-30'],
    diluted: [0.37, null, 0.54, 0.8, 1.06, 1.02, 1.09, 0.8], basic: 1.13, annual: 2.77, nextTtm: 3.97,
  },
];

function sample(c: typeof cases[number], filled = true) {
  const { symbol, ends, end, basic, diluted, confirmed, filingDate } = c;
  const documentUrl = (id: string) => `https://www.sec.gov/Archives/edgar/data/${Number(c.cik)}/${id.replaceAll('-', '')}/release.htm`;
  const q4 = {
    epsDiluted: 'A', epsDilutedFiled: confirmed, epsBasic: 'A', epsBasicFiled: confirmed,
    epsDilutedSource: 'SEC 8-K EX-99.1', epsDilutedEnd: end,
  };
  return {
    symbol, market: 'US', currency: 'USD',
    annual: { end: [end], values: { epsDiluted: [c.annual] } },
    quarterly: {
      end: ends, fq: [4, 1, 2, 3, 4, 1, 2, 3], src: ends.map(() => 'sec'),
      values: {
        revenue: ends.map((_, i) => i === 4 ? c.revenue : null),
        netIncome: ends.map((_, i) => i === 4 ? c.netIncome : null),
        epsDiluted: diluted.map((v, i) => i === 4 && !filled ? null : v),
        epsBasic: ends.map((_, i) => i === 4 && filled ? basic : null),
      },
      epsQuality: ends.map((_, i) => i === 4 && filled ? q4 : null),
    },
    q4EpsSources: filled ? { [end]: {
      scope: 'historical-sec-q4', grade: 'A', method: '8-K EX-99.1', currency: 'USD', reportedEnd: end, filingDate,
      symbol, cik: c.cik, accession: c.accession, url: documentUrl(c.accession),
      confirmedBy: { accession: c.comparator, filingDate: confirmed, url: documentUrl(c.comparator) },
      reported: { revenue: c.revenue, netIncome: c.netIncome, epsBasic: basic, epsDiluted: diluted[4] },
    } } : {},
  };
}

function periods(raw: unknown) {
  const response = parseFinancials(raw);
  if (response.status !== 'ok') throw new Error(response.status);
  return buildEpsPeriods(response.data);
}

describe('historical Q4 confirmation is not retroactive', () => {
  it.each(cases)('$symbol preserves the blank slot until corroboration, then uses diluted EPS', (c) => {
    const prior = periods(sample(c, false));
    const staged = periods(sample(c));
    const first = dateToSec(c.end);
    const confirmed = dateToSec(c.confirmed);
    expect(staged.quarters[4]!.availSec).toBe(confirmed);
    expect(epsAt(first + 90 * DAY_SECONDS, staged)).toMatchObject({ basis: 'annual', eps: c.annual });
    for (let at = first; at < confirmed; at += DAY_SECONDS) {
      expect(epsAt(at, staged)).toEqual(epsAt(at, prior));
    }
    expect(epsAt(confirmed - 1, staged)).toEqual(epsAt(confirmed - 1, prior));
    expect(epsAt(confirmed, staged)).toMatchObject({ basis: 'ttm', usedBasic: false, eps: expect.closeTo(c.nextTtm, 8) });
  });

  it('does not substitute the older TTM when the original slot had no annual fallback', () => {
    const raw = sample(cases[0]!);
    expect(epsAt(dateToSec('2023-04-14'), periods({ ...raw, annual: {} }))).toBeNull();
  });

  it('normal late filings, unmatched receipts, different field dates and Taiwan retain their exact prior timing', () => {
    const c = cases[0]!;
    const raw = sample(c);
    const claim = raw.q4EpsSources[c.end]!;
    const ordinary = periods({ ...raw, q4EpsSources: {} });
    expect(epsAt(dateToSec('2023-04-14'), ordinary)?.eps).toBeCloseTo(1.66);
    for (const change of [
      { scope: 'other' }, { reportedEnd: '2021-12-31' }, { confirmedBy: null }, { reported: {} },
      { accession: c.comparator }, { accession: '' }, { grade: 'C' }, { currency: 'TWD' },
      { symbol: undefined }, { symbol: 'AA' }, { cik: '0001675149' }, { url: claim.confirmedBy.url },
      { filingDate: '2023-02-29' }, { confirmedBy: { ...claim.confirmedBy, filingDate: '2024-02-31' } },
      { reportedEnd: '2022-12-32' }, { filingDate: c.confirmed }, { filingDate: c.end },
      ...(['revenue', 'netIncome', 'epsBasic', 'epsDiluted'] as const).map((k) => ({ reported: { ...claim.reported, [k]: 123 } })),
    ]) {
      expect(periods({ ...raw, q4EpsSources: { [c.end]: { ...claim, ...change } } })).toEqual(ordinary);
    }
    for (const field of ['epsBasicFiled', 'epsDilutedFiled'] as const) {
      const mixed = sample(c);
      mixed.quarterly.epsQuality[4]![field] = '2023-11-30';
      expect(periods(mixed)).toEqual(periods({ ...mixed, q4EpsSources: {} }));
    }
    for (const field of ['epsBasic', 'epsDiluted'] as const) {
      const partial = sample(c);
      partial.quarterly.values[field][4] = null;
      const normal = periods({ ...partial, q4EpsSources: {} });
      expect(periods(partial)).toEqual(normal);
      expect(epsAt(dateToSec(c.confirmed), normal)?.usedBasic).toBe(field === 'epsDiluted');
    }
    const tw = { ...raw, symbol: '2330.TW', market: 'TW', currency: 'TWD' };
    expect(periods(tw)).toEqual(periods({ ...tw, q4EpsSources: {} }));
  });
});
