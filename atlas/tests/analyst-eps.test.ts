import { describe, expect, it } from 'vitest';
import { analystEpsFor, analystEpsNext, analystEpsRows, parseAnalystEps } from '../src/report/analystEps';

const company = {
  checkedOn: '2026-12-27',
  quarters: [
    { end: '2026-06-30', actual: 1.66, estimate: 1.61, firstSeen: '2026-08-05' },
    { end: '2026-09-30', actual: 2.09, estimate: 1.9, firstSeen: '2026-11-04' },
    { end: '2026-12-31', actual: null, estimate: 2.94 },
  ],
  next: [{ period: '+1y', end: '2027-12-31', estimate: 17.65, analysts: 49 }, { period: '0q', end: '2026-12-31', estimate: 2.94, analysts: 38 }],
};
const file = parseAnalystEps({ version: 1, asOf: '2026-12-27T00:00:00Z', items: { AMD: company, BAD: { quarters: 'x' } } });
const amd = analystEpsFor(file, 'AMD')!;

describe('analyst EPS', () => {
  it('sets each quarter next to the filed one that ends near it, newest first', () => {
    const rows = analystEpsRows(amd, [{ end: '2026-06-27', eps: 1.38 }, { end: '2026-09-26', eps: 1.46 }]);
    expect(rows.map(({ end, actual, filed }) => [end, actual, filed])).toEqual([['2026-09-30', 2.09, 1.46], ['2026-06-30', 1.66, 1.38]]);
    expect(rows[0]!.surprise).toBeCloseTo(10);
  });
  it('leaves the filed EPS blank when no quarter or more than one is near', () => {
    expect(analystEpsRows(amd, [{ end: '2026-03-28', eps: 1 }]).every((row) => row.filed === null)).toBe(true);
    expect(analystEpsRows(amd, [{ end: '2026-09-26', eps: 1 }, { end: '2026-10-03', eps: 2 }])[0]!.filed).toBeNull();
  });
  it('counts a smaller loss as better than expected and does not divide by almost nothing', () => {
    const rows = (actual: number, estimate: number) => analystEpsRows({ quarters: [{ end: '2026-09-30', actual, estimate }], next: [] }, []);
    expect(rows(-0.5, -1)[0]!.surprise).toBeCloseTo(50);
    expect(rows(0.05, 0.01)[0]!.surprise).toBeNull();
  });
  it('orders the estimates and hides only a malformed company', () => {
    expect(analystEpsNext(amd).map((item) => item.label)).toEqual(['下次公布', '下年度']);
    expect(analystEpsFor(file, 'BAD')).toBeNull();
    expect(analystEpsFor(file, 'constructor')).toBeNull();
    expect(parseAnalystEps({ version: 2 })).toBeNull();
  });
});
