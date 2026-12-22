import { expect, it } from 'vitest';
import { sameLines, type ChartLine } from '../src/ui/rates/TimeChart';

const line = (value: number | null = 2): ChartLine => ({ id: '指數', color: 'red', scale: 'left',
  points: [{ time: '2026-07-01', value: 1 }, { time: '2026-07-02', value }] });

it('treats rebuilt but equal lines as the same drawing', () => {
  expect(sameLines([line()], [line()])).toBe(true);
  expect(sameLines([line(null)], [line(null)])).toBe(true);
});
it('redraws for new points, a new line or a new look', () => {
  expect(sameLines([line()], [line(3)])).toBe(false);
  expect(sameLines([line()], [line(null)])).toBe(false);
  expect(sameLines([line()], [line(), line()])).toBe(false);
  expect(sameLines([line()], [{ ...line(), color: 'blue' }])).toBe(false);
  expect(sameLines([line()], [{ ...line(), points: line().points.slice(1) }])).toBe(false);
});
