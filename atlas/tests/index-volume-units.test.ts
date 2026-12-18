import { expect, it } from 'vitest';
import { formatMarketVolume, formatMarketVolumeDetail, marketVolumeValue } from '../src/ui/format';

it('shows the same raw TWII quantity without inventing a lot count', () => {
  expect(formatMarketVolume(4_723_000, '^TWII')).toBe('4,723,000 單位');
  expect(formatMarketVolumeDetail(4_723_000, '^TWII')).toBe('4,723,000 單位');
  expect(marketVolumeValue(4_723_000, '^TWII')).toBe(4_723_000);
});

it('continues to display verified TPEx archive shares as board lots without decimals', () => {
  expect(formatMarketVolume(991_841_000, '^TWOII')).toBe('991,841 張');
  expect(formatMarketVolumeDetail(991_841_000, '^TWOII')).toBe('991,841,000 股');
});
