import { describe, expect, it } from 'vitest';
import { foreignShareChipsForSymbol, parseTwChips } from '../src/report/twChips';
import { ownershipSegments } from '../src/ui/ForeignOwnershipTrend';

const dates = ['2026-12-07', '2026-12-08', '2026-12-09'];
const snapshot = { count: 1040103, asOf: '2026-12-09', series: [0, null, 1040103] };
function read(raw: unknown = snapshot, axis: string[] = dates, symbol = '2745.TWO') {
  const result = parseTwChips({ axes: { foreignShares: axis }, stocks: { [symbol]: { foreignShares: raw } } });
  if (result.status !== 'ok') throw new Error(result.status);
  return foreignShareChipsForSymbol(result.data, symbol);
}

describe('public TPEx share observations', () => {
  it('uses exact stock and date, retains true zero and cuts the trend at a missing day', () => {
    const holding = read()!;
    expect(holding.asOf).toBe('2026-12-09');
    const bars = dates.map(date => ({ time: Date.parse(date) / 1000 }));
    expect(ownershipSegments(bars, holding, '2745.TWO').map(segment => segment.map(point => point.value)))
      .toEqual([[0], [1040103]]);
    expect(read(snapshot, dates, '2745.TW')).toBeNull();
  });

  it('does not invent trends for older file formats, wrong axis lengths or inconsistent latest values', () => {
    for (const raw of [undefined, { count: 1 }, { ...snapshot, count: 1 },
      { ...snapshot, series: [1040103] }, { ...snapshot, series: [1.5, null, 1040103] }]) {
      if (raw !== undefined) expect(read(raw)).toBeNull();
    }
    expect(read(snapshot, ['2026-12-07', '2026-12-08', '2026-12-08'])).toBeNull();
    expect(read(snapshot, ['2026-11-31', '2026-12-08', '2026-12-09'])).toBeNull();
    expect(read(snapshot, [])).toBeNull();
    expect(read({ asOf: '2026-12-09', count: 0, series: [null, null, 0] })?.count).toBe(0);
  });
});
