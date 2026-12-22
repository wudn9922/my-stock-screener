import { expect, it } from 'vitest';
import { compactAxisCount, formatVolumeAxis } from '../src/ui/format';

it('keeps phone axis counts short enough not to widen the price axis', () => {
  expect([0, 0.25, 203, 9999, 12_500, 1_234_000, 17_489_871, 340_000_000, -25_000].map(compactAxisCount))
    .toEqual(['0', '0.25', '203', '9,999', '1.25萬', '123.4萬', '1749萬', '3.4億', '-2.5萬']);
  expect(compactAxisCount(NaN)).toBe('');
});

it('shortens volume ticks on phones only', () => {
  expect(formatVolumeAxis(37_534_000, '2330.TW', true)).toBe('3.75萬');
  expect(formatVolumeAxis(37_534_000, '2330.TW', false)).toMatch(/^37,534\S* 張$/);
});
