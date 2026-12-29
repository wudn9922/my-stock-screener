import { it, expect } from 'vitest';
import { RightEdgeTicks } from '../src/chart/RightEdgeTicks';

it('never prints a partial right-edge year, and restores the exact label when panned or resized', () => {
  let x = 494, width = 500;
  const mask = new RightEdgeTicks<number>(() => x, () => width, () => 28);
  expect(mask.format(2027, '2027')).toBe('');
  expect(mask.needsRefresh()).toBe(false);
  x = 480;
  expect(mask.needsRefresh()).toBe(true);
  mask.clear();
  expect(mask.format(2027, '2027')).toBe('2027');
  width = 485;
  expect(mask.needsRefresh()).toBe(true);
  expect(mask.format(2027, '2027')).toBe('');
  width = 1440;
  expect(mask.needsRefresh()).toBe(true);
  expect(mask.format(2027, '2027')).toBe('2027');
});
