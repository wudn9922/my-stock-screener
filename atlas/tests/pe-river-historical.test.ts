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

  it('rejects unmatched receipts or dates and keeps Taiwan timing; ordinary US date-only evidence waits until after that day', () => {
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
      const available = dateToSec(c.confirmed) + DAY_SECONDS + 5 * 3600;
      expect(epsAt(available - 1, normal)).toMatchObject({ basis: 'annual' });
      expect(epsAt(available, normal)?.usedBasic).toBe(field === 'epsDiluted');
    }
    const tw = { ...raw, symbol: '2330.TW', market: 'TW', currency: 'TWD' };
    expect(periods(tw)).toEqual(periods({ ...tw, q4EpsSources: {} }));
  });
});


const REVIEWED_AVAILABLE = dateToSec('2024-03-19') + 5 * 3600;
const receipt = (annual: boolean, end: string) => ({
  symbol: 'FEIM', cik: '0000039020', scope: 'historical-sec-statement', method: annual ? '10-K' : '10-Q',
  grade: 'A', currency: 'USD', market: 'US',
  start: annual ? '2022-05-01' : '2022-11-01', reportedEnd: end, filingDate: '2023-06-30',
  accession: '0001185185-23-000229', url: 'https://www.sec.gov/Archives/edgar/data/39020/000118518523000229/primary.htm',
  confirmedBy: { accession: '0001185185-24-000269', filingDate: '2024-03-18',
    url: 'https://www.sec.gov/Archives/edgar/data/39020/000118518524000269/comparative.htm' },
  reported: { revenue: 10_620_000, netIncome: -316_000, dilutedShares: 9_349_198, epsBasic: -0.03, epsDiluted: -0.03 },
});

function reviewedStatement(annual: boolean, filled: boolean) {
  const end = annual ? '2023-04-30' : '2023-01-31';
  const proof = receipt(annual, end);
  const ends = annual ? ['2022-04-30', end] : ['2022-04-30', '2022-07-31', '2022-10-31', end];
  const base = ends.length - 1;
  const nullable = (x: number) => ends.map((_date, i) => i === base ? x : null);
  const section = {
    end: ends, fq: annual ? [] : [4, 1, 2, 3], src: ends.map(() => 'sec'),
    values: {
      revenue: nullable(proof.reported.revenue), netIncome: nullable(proof.reported.netIncome),
      dilutedShares: nullable(proof.reported.dilutedShares),
      epsBasic: ends.map((_date, i) => i === base ? filled ? -0.03 : null : 0.30),
      epsDiluted: ends.map((_date, i) => i === base ? filled ? -0.03 : null : 0.30),
    },
    epsQuality: ends.map((_date, i) => i === base && filled
      ? { epsBasic: 'A', epsDiluted: 'A', epsBasicFiled: '2024-03-18', epsDilutedFiled: '2024-03-18' } : null),
    epsFiling: ends.map((_date, i) => i === base && filled ? proof : null),
  };
  return { symbol: 'FEIM', market: 'US', currency: 'USD', annual: annual ? section : undefined, quarterly: annual ? undefined : section };
}

describe('reviewed SEC statement EPS uses only disclosed completed periods', () => {
  it.each([true, false])('preserves pre-confirmation blank slots (annual: %s), including the filing day', (annual) => {
    const prior = periods(reviewedStatement(annual, false));
    const staged = periods(reviewedStatement(annual, true));
    const period = (annual ? staged.annuals : staged.quarters).at(-1)!;
    expect(period.availSec).toBe(REVIEWED_AVAILABLE);
    expect(period.eps).toBe(-0.03);
    for (let at = dateToSec('2022-04-30'); at < REVIEWED_AVAILABLE; at += DAY_SECONDS) {
      expect(epsAt(at, staged)).toEqual(epsAt(at, prior));
    }
    expect(epsAt(REVIEWED_AVAILABLE - 1, staged)).toEqual(epsAt(REVIEWED_AVAILABLE - 1, prior));
    if (annual) expect(epsAt(REVIEWED_AVAILABLE, staged)).toMatchObject({ basis: 'annual', eps: -0.03 });
  });

  it('rejects inconsistent source, share basis and issuer before marking a historical slot', () => {
    const raw = reviewedStatement(true, true);
    const a = raw.annual!;
    const proof = a.epsFiling.at(-1)!;
    for (const change of [
      { symbol: 'FLGT' }, { method: '10-Q' }, { reported: { ...proof.reported, dilutedShares: 9_349_199 } },
      { confirmedBy: { ...proof.confirmedBy, url: 'https://example.com/invalid.htm' } },
      { filingDate: '2023-07-32' }, { start: '2023-03-31' }, { scope: 'other' },
    ]) {
      const parsed = periods({ ...raw, annual: { ...a, epsFiling: [null, { ...proof, ...change }] } });
      expect(parsed.annuals.at(-1)?.blankFromSec).toBeUndefined();
      expect(parsed.annuals.at(-1)?.availSec).toBe(REVIEWED_AVAILABLE);
    }
  });

  it('uses the conservative time guard only on the reviewed production Q4 receipt', () => {
    const c = cases[0]!;
    const raw = sample(c);
    const proof = { ...raw.q4EpsSources[c.end], dateOnlyPublicationGuard: true };
    const live = periods({ ...raw, q4EpsSources: { [c.end]: proof } });
    const avail = dateToSec(c.confirmed) + DAY_SECONDS + 5 * 3600;
    expect(live.quarters[4]?.availSec).toBe(avail);
    expect(epsAt(avail - 1, live)).toEqual(epsAt(avail - 1, periods(sample(c, false))));
  });
});

describe('Q4 from a reviewed quarterly note', () => {
  it.each(['10-K', '8-K Item 2.02 EX-99.1'])('keeps the blank through the confirmation day for %s', (method) => {
    const c = cases[0]!;
    const baseline = periods(sample(c, false));
    const raw = sample(c);
    const receipt = raw.q4EpsSources[c.end]!;
    const proof = {
      ...receipt, method, market: 'US', scope: 'historical-sec-quarter-note', start: '2022-09-25',
      confirmedBy: { ...receipt.confirmedBy, method: '10-K' },
      reported: { ...receipt.reported, basicShares: 1600000000, dilutedShares: 1610000000 },
    };
    const read = (entry: unknown) => periods({
      ...raw, q4EpsSources: undefined,
      quarterly: {
        ...raw.quarterly,
        epsQuality: c.ends.map((_, i) => i === 4 ? {
          epsBasic: 'A', epsDiluted: 'A', epsBasicFiled: c.confirmed, epsDilutedFiled: c.confirmed,
        } : null),
        epsFiling: c.ends.map((_, i) => i === 4 ? entry : null),
      },
    });
    const staged = read(proof);
    const available = dateToSec(c.confirmed) + DAY_SECONDS + 5 * 3600;
    expect(staged.quarters[4]?.availSec).toBe(available);
    for (let t = dateToSec(c.end); t < available; t += DAY_SECONDS) {
      expect(epsAt(t, staged)).toEqual(epsAt(t, baseline));
    }
    expect(epsAt(available - 1, staged)).toEqual(epsAt(available - 1, baseline));
    expect(epsAt(available, staged)?.eps).toBeCloseTo(c.nextTtm);
    for (const change of [
      { method: '10-Q' }, { accession: c.comparator }, { confirmedBy: receipt.confirmedBy },
      { reported: { ...proof.reported, dilutedShares: 1 } }, { symbol: 'AA' },
    ]) {
      expect(read({ ...proof, ...change }).quarters[4]?.blankFromSec).toBeUndefined();
    }
  });
});
