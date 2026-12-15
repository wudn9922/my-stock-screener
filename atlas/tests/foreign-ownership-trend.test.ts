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


it('draws the actual stock-count series through every matching trading date, including a long OTC span', () => {
  const axis = Array.from({ length: 75 }, (_, i) => new Date(Date.UTC(2026, 8, 1 + i)))
    .filter(day => day.getUTCDay() !== 0 && day.getUTCDay() !== 6).map(day => day.toISOString().slice(0, 10));
  const series = axis.map((_, i) => 155000000 + 31000 * i);
  const source = read({ count: series.at(-1), asOf: axis.at(-1), series }, axis, '6488.TWO')!;
  const bars = axis.map(day => ({ time: Date.parse(day + 'T09:00:00+08:00') / 1000 }));
  const [segment, ...extra] = ownershipSegments(bars, source, '6488.TWO');
  expect(extra).toHaveLength(0);
  expect(segment.map(point => point.date)).toEqual(axis);
  expect(segment.map(point => point.value)).toEqual(series);
});
