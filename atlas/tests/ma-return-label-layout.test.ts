import { expect, it } from 'vitest';
import { layoutReturnMarks, returnMarkStyle, type ReturnMark } from '../src/chart/MaReturnMarks';

const anchor = (x: number, y: number, details: Partial<ReturnMark> = {}) => ({
  x, y, labelWidth: 42,
  mark: {
    time: 1, price: 100, distance: 2.28, color: '#b784ee', text: '+2.28%', side: 'above', kind: 'wick',
    ...details,
  } satisfies ReturnMark,
});

it('keeps two same-bar indicator values plus a nearby marker readable at maximum zoom on an iPhone pane', () => {
  const anchors = [
    anchor(105, 108),
    anchor(105, 108, { kind: 'close', color: '#eab308', distance: 4.12, text: '+4.12%' }),
    anchor(123, 105, { time: 2, color: '#eab308', distance: 2.49, text: '+2.49%' }),
  ];
  // Approximate plot area after the price scale on a 390 CSS pixel screen.
  const style = returnMarkStyle(30);
  const marks = layoutReturnMarks(anchors, style, 330, 180);
  expect(marks.map(({ mark, label }) => [mark.kind, mark.color, mark.text, label?.x])).toEqual([
    ['wick', '#b784ee', '+2.28%', 105],
    ['close', '#eab308', '+4.12%', 105],
    ['wick', '#eab308', '+2.49%', 123],
  ]);
  expect(new Set(marks.map(m => m.glyph!.y)).size).toBe(3);
  const regions = marks.flatMap(({ glyph, label }, j) => [
    { ...glyph!, hw: style.radius, hh: style.radius },
    { ...label!, hw: anchors[j].labelWidth / 2, hh: style.font / 2 },
  ]);
  for (const [i, a] of regions.entries()) {
    for (const b of regions.slice(i + 1)) {
      expect(Math.abs(a.x - b.x) >= a.hw + b.hw || Math.abs(a.y - b.y) >= a.hh + b.hh).toBe(true);
    }
  }
});

it('keeps the actual side and values when clamping edge labels inside the pane', () => {
  const upper = anchor(9, 105);
  const lower = anchor(321, 105, { side: 'below', distance: -5.6, text: '-5.60%' });
  const [above, below] = layoutReturnMarks([upper, lower], returnMarkStyle(26), 330, 200);
  expect(above.glyph).toEqual({ x: 9, y: expect.any(Number) });
  expect(below.glyph).toEqual({ x: 321, y: expect.any(Number) });
  expect(above.label!.x).toBe(23);
  expect(below.label!.x).toBe(307);
  expect(above.label!.y).toBeLessThan(above.glyph!.y);
  expect(above.glyph!.y).toBeLessThan(upper.y);
  expect(below.label!.y).toBeGreaterThan(below.glyph!.y);
  expect(below.glyph!.y).toBeGreaterThan(lower.y);
});

it('makes cramped labels compact, preserving all input events for the readout', () => {
  const anchors = Array.from({ length: 3 }, (_, i) => anchor(88 + i * 2, 70, { time: i + 10 }));
  const wide = returnMarkStyle(22), compact = returnMarkStyle(2);
  expect(compact.radius).toBeLessThan(wide.radius);
  expect(compact.font).toBeLessThan(wide.font);
  expect(compact.opacity).toBeLessThan(wide.opacity);
  const marks = layoutReturnMarks(anchors, compact, 330, 160);
  expect(marks.map(({ mark }) => mark.time)).toEqual([10, 11, 12]);
  expect(marks.every(({ glyph, label }) => glyph && !label)).toBe(true);
});

it('keeps bounded lanes in tight space rather than flipping a marker to the wrong side', () => {
  const upper = anchor(27, 12);
  const lower = anchor(27, 14, { side: 'below' });
  const marks = layoutReturnMarks([upper, lower], returnMarkStyle(25), 54, 26);
  expect(marks.map(({ glyph, label }) => [glyph !== null, label])).toEqual([[true, null], [true, null]]);
  expect(marks[0].glyph!.y).toBeLessThan(upper.y);
  expect(marks[1].glyph!.y).toBeGreaterThan(lower.y);
});


it('uses available horizontal space for both values when vertical rows are clipped', () => {
  const close = anchor(155, 21, { kind: 'close', color: '#eab308' });
  const wick = anchor(155, 21, { distance: 8.17, text: '+8.17%' });
  const [first, second] = layoutReturnMarks([close, wick], returnMarkStyle(25), 330, 82);
  expect(first.glyph!.x).toBe(155);
  expect(second.glyph!.x).toBe(155);
  expect(first.label!.x).toBeGreaterThan(155);
  expect(second.label!.x).toBeLessThan(155);
});
