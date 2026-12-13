import { it, expect } from 'vitest';
import type { IChartApi, ISeriesApi } from 'lightweight-charts';
import { ChartTransform } from '../src/chart/ChartTransform';
import { TimeMapper } from '../src/chart/TimeMapper';
const bars = Array.from({ length: 100 }, (_, i) => ({
  time: 1700000000 + i * 86400,
  open: 100,
  high: 110,
  low: 90,
  close: 105,
  volume: 1,
}));
it('public-API projection round trips anchors, and persisted points stay invariant through pan/zoom/resize', () => {
  let spacing = 6,
    offset = 20,
    priceScale = 2,
    width = 1000,
    height = 600;
  const chart = {
    timeScale: () => ({
      logicalToCoordinate: (l: number) => (l - offset) * spacing,
      coordinateToLogical: (x: number) => x / spacing + offset,
    }),
    paneSize: () => ({ width, height }),
  } as unknown as IChartApi;
  const series = {
    priceToCoordinate: (p: number) => height - p * priceScale,
    coordinateToPrice: (y: number) => (height - y) / priceScale,
  } as unknown as ISeriesApi<'Candlestick'>;
  const mapper = new TimeMapper(bars, '1D'),
    t = new ChartTransform(chart, series, mapper),
    anchor = mapper.anchor(129.5, 105),
    copy = structuredClone(anchor);
  for (const view of [
    { spacing: 6, offset: 20, priceScale: 2, width: 1000, height: 600 },
    { spacing: 12, offset: 90, priceScale: 3, width: 390, height: 650 },
    { spacing: 2, offset: 120, priceScale: 1, width: 1200, height: 800 },
  ]) {
    ({ spacing, offset, priceScale, width, height } = view);
    const point = t.toPoint(anchor)!;
    expect(t.toAnchor(point)?.time).toBeCloseTo(anchor.time, 5);
    expect(t.toAnchor(point)?.price).toBeCloseTo(anchor.price);
    expect(anchor).toEqual(copy);
    expect(t.width()).toBe(width);
    expect(t.height()).toBe(height);
  }
});
it('null conversion cannot create an invalid anchor or drawing', () => {
  const chart = {
      timeScale: () => ({ logicalToCoordinate: () => null, coordinateToLogical: () => null }),
      paneSize: () => ({ width: 0, height: 0 }),
    } as unknown as IChartApi,
    series = {
      priceToCoordinate: () => null,
      coordinateToPrice: () => null,
    } as unknown as ISeriesApi<'Candlestick'>;
  const t = new ChartTransform(chart, series, new TimeMapper(bars, '1D'));
  expect(t.toPoint(t.mapper.anchor(10, 100))).toBeNull();
  expect(t.toAnchor({ x: 10, y: 10 })).toBeNull();
});

import { captureViewRange, latestViewRange, restoreViewRange } from '../src/chart/ChartPreferences';
it('restores tail-relative view when switching providers with shorter history', () => {
  expect(restoreViewRange({ from: 2350, to: 2539, barCount: 2500 }, 1254)).toEqual({
    from: 1104,
    to: 1293,
  });
  expect(restoreViewRange({ from: 2350, to: 2539 }, 1254)).toEqual({ from: 1103, to: 1258 });
  expect(restoreViewRange({ from: 2300, to: 2400, barCount: 2500 }, 2500)).toEqual({
    from: 2300,
    to: 2400,
  });
});

it('keeps the same historical candles on append, prepend, and a rolling fixed-size provider window', () => {
  const bars = Array.from({ length: 1000 }, (_, time) => ({ time }));
  const range = captureViewRange({ from: 320.25, to: 400.75 }, bars);
  for (const [next, shift] of [
    [[...bars, { time: 1000 }], 0],
    [[{ time: -2 }, { time: -1 }, ...bars], 2],
    [[{ time: -1 }, ...bars, { time: 1000 }], 1],
    [[...bars.slice(30), ...Array.from({ length: 30 }, (_, n) => ({ time: 1000 + n }))], -30],
  ] as const) {
    expect(restoreViewRange(range, next.length, next)).toEqual({ from: 320.25 + shift, to: 400.75 + shift });
  }
  expect(restoreViewRange(captureViewRange({ from: 920, to: 1010 }, bars), 1001, [...bars, { time: 1000 }]))
    .toEqual({ from: 921, to: 1011 });
});
it('returns to the last real candle without resetting a narrow or wide zoom', () => {
  for (const span of [7, 80.5, 360]) {
    const view = latestViewRange({ from: 10, to: 10 + span }, 1000);
    expect(view.to - view.from).toBeCloseTo(span);
    expect(view.from).toBeLessThan(999);
    expect(view.to).toBeGreaterThanOrEqual(999);
  }
});

it('when the anchored session is entirely missing, shows real bars at the nearest edge, not an empty historical view', () => {
  const bars = Array.from({ length: 120 }, (_, time) => ({ time }));
  const view = captureViewRange({ from: 10, to: 42 }, bars);
  expect(restoreViewRange(view, 60, bars.slice(60))).toEqual({ from: 0, to: 32 });
  expect(restoreViewRange(view, 60, bars.slice(60).map(({ time }) => ({ time: time - 200 }))))
    .toEqual(latestViewRange(view, 60));
});

it('only reserves five future bars by default; never squeezes a saved drawing viewport', () => {
  expect(restoreViewRange(undefined, 1254)).toEqual({ from: 1103, to: 1258 });
  expect(restoreViewRange({ from: 1173, to: 1343, barCount: 1254 }, 1254)).toEqual({ from: 1173, to: 1343 });
});
