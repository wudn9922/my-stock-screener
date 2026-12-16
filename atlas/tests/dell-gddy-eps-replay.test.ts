import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { buildEpsPeriods, buildPeRiver, dateToSec, DAY_SECONDS, epsAt } from '../src/fundamentals/peRiver';
import { verifiedStockPeEps } from '../src/fundamentals/stockPeEvidence';

// e46d6fd8, docs/report/financials. For the full replay set ATLAS_EPS_REPLAY_DIR
// to the directory containing the two unmodified files from that revision.
// The TSV records disclosed columns, including components. It is never a list of fills.
const directory = process.env.ATLAS_EPS_REPLAY_DIR;
const lines = readFileSync(new URL('./fixtures/financials/dell-gddy-eps.tsv', import.meta.url), 'utf8').trimEnd().split('\n');
const headers = lines[0].split('\t');
const evidence = lines.slice(1).map(line => {
  const cells = line.split('\t');
  if (cells.length !== headers.length) throw Error('Incomplete review');
  return Object.fromEntries(headers.map((key, i) => [key, cells[i]]));
});
const end = '2024-03-31';
const available = Date.parse('2025-05-03T05:00:00Z') / 1000;
const reported = { revenue: 1_108_500_000, netIncome: 401_500_000, dilutedShares: 145_676_000, epsBasic: 2.82, epsDiluted: 2.76 };

it('keeps class allocations, recasts and discontinued components out of the one-quarter replay', () => {
  expect(evidence.filter(r => r.decision !== 'hold')).toEqual([expect.objectContaining({
    symbol: 'GDDY', period: 'FY2024Q1', end, decision: 'replay-only', scope: 'Class A',
    basic: '2.82', diluted: '2.76', comparison: '2.82 / 2.76', dilutedSharesK: '145676',
    filed: '2024-05-03', checkedFiled: '2025-05-02',
  })]);
  for (const [symbol, count] of [['DELL', 19], ['GDDY', 30]] as const) {
    const rows = evidence.filter(r => r.symbol === symbol);
    expect(rows).toHaveLength(count);
    expect(new Set(rows.map(r => r.period)).size).toBe(count);
    for (const r of rows) {
      const prefix = 'https://www.sec.gov/Archives/edgar/data/' + (symbol === 'DELL' ? '1571996/' : '1609711/');
      expect([r.source, r.checkSource].every(url => url.startsWith(prefix))).toBe(true);
      expect(r.reason).toBeTruthy();
    }
    if (directory) {
      const doc = JSON.parse(readFileSync(join(directory, symbol + '.json'), 'utf8'));
      const gaps = ['annual', 'quarterly'].flatMap(kind => {
        const block = doc[kind];
        return block.end.flatMap((day: string, i: number) => {
          const { epsBasic, epsDiluted, netIncome } = block.values;
          if (epsBasic[i] !== null && epsDiluted[i] !== null) return [];
          expect([block.src[i], epsBasic[i], epsDiluted[i]]).toEqual(['sec', null, null]);
          const period = 'FY' + block.fy[i] + (kind === 'annual' ? '' : 'Q' + block.fq[i]);
          return [[period, day, netIncome[i] / 1e6]];
        });
      });
      expect(gaps).toEqual(rows.map(r => [r.period, r.end, Number(r.storedNetUSDm)]));
    }
  }
});

// Minimal fixed valuation window for CI. The next Q1 supersedes the replay on May 15.
function windowFixture() {
  const ends = ['2023-12-31', end, '2024-06-30', '2024-09-30', '2024-12-31', '2025-03-31'];
  return {
    symbol: 'GDDY', market: 'US', currency: 'USD', foreignReporter: false, split: { adjusted: false, events: [] },
    annual: { end: ['2022-12-31', '2023-12-31', '2024-12-31'], fy: [2022, 2023, 2024], src: ['sec', 'sec', 'sec'],
      values: { epsDiluted: [2.19, 9.08, 6.45] } },
    quarterly: {
      end: ends, fq: [4, 1, 2, 3, 4, 1], fy: [2023, 2024, 2024, 2024, 2024, 2025], src: ends.map(() => 'sec'),
      values: {
        revenue: [null, 1_108_500_000, null, null, null, null], netIncome: [1_113_900_000, 401_500_000, 146_300_000, 190_500_000, 198_600_000, 219_500_000],
        dilutedShares: [null, null, 144_644_000, 144_138_000, null, 145_173_000],
        epsBasic: [null, null, 1.04, 1.36, 1.40, 1.55], epsDiluted: [null, null, 1.01, 1.32, 1.36, 1.51],
      },
      epsQuality: ends.map(day => day === '2024-12-31' ? { epsDiluted: 'A', epsDilutedFiled: '2025-02-13' } : null),
    },
  };
}

function parse(raw: unknown) {
  const response = parseFinancials(raw);
  if (response.status !== 'ok') throw Error(response.status);
  return response.data;
}

it('replays only post-DNC GDDY Q1 in memory and preserves both valuation paths through confirmation day', () => {
  const original = directory ? JSON.parse(readFileSync(join(directory, 'GDDY.json'), 'utf8')) : windowFixture();
  const before = parse(original);
  const copy = structuredClone(original);
  const q = copy.quarterly;
  const i = q.end.indexOf(end);
  expect([copy.symbol, copy.market, copy.currency, copy.foreignReporter, copy.split]).toEqual(
    ['GDDY', 'US', 'USD', false, { adjusted: false, events: [] }]);
  expect([q.src[i], q.fy[i], q.fq[i], q.values.revenue[i], q.values.netIncome[i]]).toEqual(
    ['sec', 2024, 1, reported.revenue, reported.netIncome]);
  expect(q.end.filter((day: string) => day === end)).toHaveLength(1);
  expect(q.epsQuality[i]).toBeNull();
  expect(q.epsFiling).toBeUndefined();
  // Both 10-Qs tag the EPS and shares CommonClassAMember. Note 1 and Income Per Share
  // confirm wholly owned DNC, no Class B economic rights or dilution, no NCI allocation.
  // Simulate the missing shares only here. The normal writer requires an existing anchor.
  for (const field of ['epsBasic', 'epsDiluted', 'dilutedShares'] as const) {
    expect(q.values[field][i]).toBeNull();
    q.values[field][i] = reported[field];
  }
  const row = evidence.find(r => r.decision === 'replay-only')!;
  q.epsQuality[i] = { epsBasic: 'A', epsDiluted: 'A', epsBasicFiled: row.checkedFiled, epsDilutedFiled: row.checkedFiled };
  q.epsFiling = Array(q.end.length).fill(null);
  q.epsFiling[i] = {
    scope: 'historical-sec-statement', method: '10-Q', grade: 'A', symbol: 'GDDY', market: 'US', currency: 'USD',
    cik: '0001609711', start: '2024-01-01', reportedEnd: end, reported,
    accession: '0001609711-24-000072', filingDate: row.filed, url: row.source,
    confirmedBy: { accession: '0001609711-25-000077', filingDate: row.checkedFiled, url: row.checkSource },
  };
  const after = parse(copy);
  // Reversing just the three null cells and their receipts must recover the entire input.
  const restored = structuredClone(copy);
  for (const field of ['epsBasic', 'epsDiluted', 'dilutedShares']) restored.quarterly.values[field][i] = null;
  restored.quarterly.epsQuality[i] = null;
  delete restored.quarterly.epsFiling;
  expect(restored).toStrictEqual(original);
  const baseline = buildEpsPeriods(before), staged = buildEpsPeriods(after);
  expect(staged.quarters.find(p => p.end === end)).toMatchObject({
    eps: 2.76, availSec: available, blankFromSec: dateToSec(end) + 45 * DAY_SECONDS,
  });
  const bars = [];
  for (let t = dateToSec('2023-01-01'); t < available; t += DAY_SECONDS) {
    const day = new Date(t * 1000).toISOString().slice(0, 10);
    expect(epsAt(t, staged), day).toEqual(epsAt(t, baseline));
    expect(verifiedStockPeEps(after, day), day).toEqual(verifiedStockPeEps(before, day));
    bars.push({ time: t, close: 100 });
  }
  const options = { priceBasis: 'split-adjusted', asOfSec: available - 1 };
  const prior = buildPeRiver(before, bars, options);
  expect(prior.status).toBe('ok');
  expect(buildPeRiver(after, bars, options)).toEqual(prior);
  expect(epsAt(available - 1, staged)).toEqual(epsAt(available - 1, baseline));
  expect(epsAt(available, baseline)).toMatchObject({ basis: 'annual', eps: 6.45 });
  expect(epsAt(available, staged)).toMatchObject({ basis: 'ttm', eps: expect.closeTo(6.45, 8), usedBasic: false });
  const next = dateToSec('2025-05-15');
  expect(epsAt(next, staged)).toEqual(epsAt(next, baseline));
  expect(epsAt(next, staged)?.periodEnd).toBe('2025-03-31');
});
