import { describe, expect, it } from 'vitest';
import { stockRs } from '../src/pages/relativeStrength';
import { parseNightlyMarketSlices } from '../src/report/nightlyMarketSlices';
import { parseUniverse } from '../src/report/universe';

const asOf = '2026-12-15';
const slice = { version: 1, asOf, breadth: {}, breakoutWarning: {}, rs: {
  benchmark: '^TWII', ranks: { '2330.TW': 80, '6488.TWO': 75 },
} };

describe('published nightly Taiwan market indicators', () => {
  it('uses only exact newer Taiwan rankings, never overrides fresher canonical or US values', () => {
    const base = parseUniverse({
      version: 1, fields: ['symbol', 'close', 'asOf', 'rsRank'],
      markets: {
        TW: { benchmark: '^TWII', scope: 'full', asOf: '2026-12-14', rows: [['2330.TW', 1900, '2026-12-14', 71]] },
        US: { benchmark: 'SPY', scope: 'full', asOf, rows: [['NVDA', 200, asOf, 60]] },
      },
    });
    if (base.status !== 'ok') throw new Error('Invalid universe fixture');
    const nightlyRs = parseNightlyMarketSlices(slice)!;
    const updated = { ...base.universe, nightlyRs };
    expect(stockRs(updated, '2330.TW')).toEqual({ rank: 80, date: asOf, benchmark: '^TWII', stale: false });
    expect(stockRs(updated, '6488.TWO')).toMatchObject({ rank: 75, date: asOf });
    expect(stockRs(updated, 'NVDA')).toMatchObject({ rank: 60, date: asOf });
    expect(stockRs({ ...updated, nightlyRs: { ...nightlyRs, asOf: '2026-12-13' } }, '2330.TW'))
      .toMatchObject({ rank: 71, date: '2026-12-14' });
  });

  it('rejects malformed or out-of-range ranking evidence', () => {
    expect(parseNightlyMarketSlices(slice)?.asOf).toBe(asOf);
    expect(parseNightlyMarketSlices({ ...slice, rs: { ...slice.rs, ranks: { '2330.TW': 100 } } })).toBeNull();
    expect(parseNightlyMarketSlices({ ...slice, asOf: '20261215' })).toBeNull();
  });
});
