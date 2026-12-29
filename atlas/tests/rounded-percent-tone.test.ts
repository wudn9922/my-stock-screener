import { describe, expect, it } from 'vitest';
import { formatPercent, toneClass } from '../src/ui/format';

describe('percent label and its directional color use the same precision', () => {
  it.each([
    { value: -0.049, text: '0.0%', tone: 'flat' },
    { value: 0.049, text: '0.0%', tone: 'flat' },
    { value: -0.05, text: '-0.1%', tone: 'down' },
    { value: 0.05, text: '+0.1%', tone: 'up' },
    { value: -0, text: '0.0%', tone: 'flat' },
    { value: null, text: '—', tone: 'flat' },
    { value: Number.NaN, text: '—', tone: 'flat' },
  ])('displays $value as $text with $tone tone', ({ value, text, tone }) => {
    expect(formatPercent(value, 1)).toBe(text);
    expect(toneClass(value, 1)).toBe(tone);
  });

  it('keeps visible two-decimal changes and raw price tones directional', () => {
    expect(formatPercent(-0.049, 2)).toBe('-0.05%');
    expect(toneClass(-0.049, 2)).toBe('down');
    expect(toneClass(0.001)).toBe('up');
  });
});
