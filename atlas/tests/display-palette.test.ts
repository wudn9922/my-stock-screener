import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { palette } from '../src/app/palette';
import { upDownColors } from '../src/app/sitePreferences';
import { coloredVolume, setVolumeColors } from '../src/indicators/Volume';
import type { Bar } from '../src/market-data/MarketDataProvider';

const css = readFileSync(new URL('../src/ui/base.css', import.meta.url), 'utf8');
const token = (name: string) => {
  const value = css.match(new RegExp('--' + name + ': (#[a-fA-F0-9]{6});'))?.[1];
  if (!value) throw new Error('Missing colour ' + name);
  return value;
};
const channels = (hex: string) => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
function luminance(rgb: number[]) {
  return rgb.reduce((sum, channel, i) => {
    const c = channel / 255;
    return sum + [0.2126, 0.7152, 0.0722][i]! * (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  }, 0);
}
function contrast(fg: string, bg: number[]) {
  const l = luminance(channels(fg)), r = luminance(bg);
  return (Math.max(l, r) + 0.05) / (Math.min(l, r) + 0.05);
}

describe('resolved canvas and CSS palettes', () => {
  it('preserves AA text and control contrast against all four dark surfaces', () => {
    expect(token('bg')).toBe('#0B1120');
    for (const bg of ['bg', 'surface', 'surface-2', 'surface-3']) {
      for (const fg of ['text', 'text-2', 'text-3', 'accent', 'accent-text', 'warn', 'red', 'green', 'violet']) {
        expect(contrast(token(fg), channels(token(bg))), fg + '/' + bg).toBeGreaterThanOrEqual(4.5);
      }
      expect(contrast(token('border-strong'), channels(token(bg)))).toBeGreaterThanOrEqual(3);
    }
    expect(contrast(token('bg'), channels(token('accent')))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(palette.bg, channels(palette.crosshair))).toBeGreaterThanOrEqual(4.5);
    for (const tone of ['red', 'green']) {
      const strongest = channels(token(tone)).map((c, i) => 0.36 * c + 0.64 * channels(token('surface-2'))[i]!);
      expect(contrast(token('text'), strongest)).toBeGreaterThanOrEqual(4.5);
    }
  });

  it('distinguishes trade actions from candles with either color convention', () => {
    for (const marker of [palette.entry, palette.exit]) {
      expect(contrast(marker, channels(palette.bg))).toBeGreaterThanOrEqual(4.5);
      for (const mode of ['tw', 'us'] as const) {
        for (const candle of Object.values(upDownColors(mode))) {
          // Disjoint even with ±12 channel variation on either rendered color.
          const color = channels(candle);
          expect(channels(marker).some((value, i) => Math.abs(value - color[i]!) > 24)).toBe(true);
        }
      }
    }
  });

  it('keeps axis, grid, candles and volume consistent in both conventions', () => {
    expect(palette).toMatchObject({
      bg: token('bg'), grid: token('grid'), axis: token('text-3'), border: token('border'),
      label: token('surface-3'), crosshair: token('border-strong'), red: token('red'), green: token('green'),
    });
    const bars = [2, 0.5].map((close, time) => ({ time, close, open: 1, volume: 2 }) as Bar);
    try {
      for (const mode of ['us', 'tw'] as const) {
        const { up, down } = upDownColors(mode);
        expect([up, down]).toEqual(mode === 'tw' ? [token('red'), token('green')] : [token('green'), token('red')]);
        setVolumeColors(up, down);
        expect(coloredVolume(bars).map(b => b.color)).toEqual([up + 'b3', down + 'b3']);
      }
    } finally {
      setVolumeColors(palette.red, palette.green);
    }
  });
});
