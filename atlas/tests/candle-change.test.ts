import { expect, it } from 'vitest';
import { formatCandleChange, formatPrice } from '../src/ui/format';

it.each([
  [3.5, 206, '+3.50 (+1.70%)'],
  [-3.5, 206, '-3.50 (-1.70%)'],
  [0, 206, '0.00 (0.00%)'],
  [1, 0, '+1.00 (—)'],
] as const)('formats a candle change of %s relative to %s', (change, previous, expected) => {
  expect(formatCandleChange(change, previous, n => formatPrice(n, 2))).toBe(expected);
});
