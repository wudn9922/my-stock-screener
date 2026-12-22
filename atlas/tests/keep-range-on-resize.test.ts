import type { IChartApi } from 'lightweight-charts';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { keepRangeOnResize } from '../src/ui/keepRangeOnResize';

interface Range { from: number; to: number }
let frames: (() => void)[] = [];
beforeEach(() => {
  frames = [];
  vi.stubGlobal('requestAnimationFrame', (run: () => void) => frames.push(run));
  vi.stubGlobal('cancelAnimationFrame', (id: number) => { frames[id - 1] = () => undefined; });
});
afterEach(() => vi.unstubAllGlobals());
/** One animation frame, with the microtasks around it. */
const frame = async () => {
  await Promise.resolve();
  const due = frames;
  frames = [];
  due.forEach(run => run());
  await Promise.resolve();
};

/** Same order as the library: a range waits for the next frame, and a size change is announced before it is applied. */
function fakeChart(width: number, afterLock: (range: Range) => Range = range => range) {
  let range: Range | null = null;
  let resized: (next: number) => void = () => undefined;
  const applyOptions = vi.fn();
  const scale = {
    applyOptions,
    width: () => width,
    getVisibleLogicalRange: () => range,
    setVisibleLogicalRange: vi.fn((next: Range) => { requestAnimationFrame(() => { range = { ...next }; }); return undefined; }),
    subscribeSizeChange: (run: typeof resized) => { resized = run; },
    unsubscribeSizeChange: () => { resized = () => undefined; },
  };
  return {
    api: { timeScale: () => scale } as unknown as IChartApi, scale,
    range: () => range,
    drag: (next: Range) => { range = next; },
    resize: (next: number) => { width = next; resized(next); if (range) range = afterLock(range); },
  };
}

it('runs the chart\'s own range again for each new width', async () => {
  const chart = fakeChart(1000);
  const view = keepRangeOnResize(chart.api);
  view.show(() => chart.scale.setVisibleLogicalRange({ from: -4000 / chart.scale.width(), to: 99 }));
  expect(chart.scale.applyOptions).toHaveBeenCalledWith({ lockVisibleTimeRangeOnResize: true });
  await frame();
  expect(chart.range()).toEqual({ from: -4, to: 99 });
  for (const [width, from] of [[500, -8], [400, -10], [1000, -4]] as const) {
    chart.resize(width);
    await frame(); await frame();
    expect(chart.range()).toEqual({ from, to: 99 });
  }
});

it('keeps the range the reader moved to, also where the library lock drifts', async () => {
  const chart = fakeChart(500, range => ({ from: range.from + 30, to: range.to + 30 }));
  const view = keepRangeOnResize(chart.api);
  view.show(() => chart.scale.setVisibleLogicalRange({ from: 0, to: 99 }));
  await frame(); await frame();
  chart.drag({ from: 0, to: 40 });
  chart.resize(1000);
  await frame(); await frame();
  expect(chart.range()).toEqual({ from: 0, to: 40 });
  chart.resize(700);
  chart.resize(600);
  await frame(); await frame();
  expect(chart.range(), 'several sizes in one frame').toEqual({ from: 0, to: 40 });
});

it('does not touch a reader\'s range that the lock already kept', async () => {
  const chart = fakeChart(1000);
  const view = keepRangeOnResize(chart.api);
  view.move({ from: 10, to: 20 });
  await frame(); await frame();
  chart.drag({ from: 12, to: 22 });
  chart.scale.setVisibleLogicalRange.mockClear();
  chart.resize(600);
  await frame();
  expect(chart.scale.setVisibleLogicalRange).not.toHaveBeenCalled();
  expect(chart.range()).toEqual({ from: 12, to: 22 });
});

it('a size change in the same frame does not bring back the range before a new one', async () => {
  const chart = fakeChart(1000);
  const view = keepRangeOnResize(chart.api);
  view.show(() => chart.scale.setVisibleLogicalRange({ from: 0, to: 99 }));
  await frame(); await frame();
  view.move({ from: 80, to: 99 });
  chart.resize(980);
  await frame(); await frame();
  expect(chart.range()).toEqual({ from: 80, to: 99 });
  view.show(() => chart.scale.setVisibleLogicalRange({ from: 0, to: 49 }));
  chart.resize(990);
  await frame(); await frame();
  expect(chart.range()).toEqual({ from: 0, to: 49 });
});

it('shows a chart that was built while hidden, and stops with it', async () => {
  const chart = fakeChart(0);
  const view = keepRangeOnResize(chart.api);
  view.show(() => { if (chart.scale.width()) chart.scale.setVisibleLogicalRange({ from: 0, to: 9 }); });
  await frame();
  chart.resize(300);
  await frame();
  expect(chart.range()).toEqual({ from: 0, to: 9 });
  chart.scale.setVisibleLogicalRange.mockClear();
  chart.resize(200);
  view.stop();
  await frame();
  expect(chart.scale.setVisibleLogicalRange).not.toHaveBeenCalled();
});
