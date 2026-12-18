import { readFileSync } from 'node:fs';
import { listedTailRange } from '../src/chart/ChartPreferences';
import { afterEach, expect, it, vi } from 'vitest';
import type { IChartApi, ISeriesApi } from 'lightweight-charts';
import { reserveForeignFlowSpace, retainForeignTimeWindow } from '../src/ui/mobileForeignFlow';

afterEach(() => vi.unstubAllGlobals());

function setup(otherWeights: number[] = [1], axis = 20) {
  let resize = () => {};
  const disconnect = vi.fn();
  const observe = vi.fn();
  const pricePane = {};
  vi.stubGlobal('ResizeObserver', class {
    constructor(update: () => void) { resize = update; }
    observe = observe;
    disconnect = disconnect;
  });
  let paneSpace = 0, baseline = 420, focus = false;
  const viewport = { style: {
    setProperty(name: string, value: string) {
      expect(name).toBe('--foreign-pane-space');
      paneSpace = Number.parseFloat(value);
    },
    removeProperty() { paneSpace = 0; },
  } };
  const host = {
    getBoundingClientRect: () => ({ height: baseline + paneSpace }),
    closest: (selector: string) => selector === '.chart-page-layout' ? viewport : focus ? {} : null,
  };
  const pane = (weight: number, index: number) => ({
    getStretchFactor: () => weight, paneIndex: () => index, getHTMLElement: () => index === 0 ? pricePane : null,
  });
  let panes = [...otherWeights, 0.27].map(pane);
  const chart = { chartElement: () => ({ closest: () => host }), panes: () => panes,
    timeScale: () => ({ height: () => axis }) } as unknown as IChartApi;
  const series = { getPane: () => panes.at(-1) } as unknown as ISeriesApi<'Histogram'>;
  const cleanup = reserveForeignFlowSpace(chart, series);
  return { resize: () => resize(), setBase: (n: number) => { baseline = n; }, setFocus: (v: boolean) => { focus = v; },
    size: () => paneSpace, cleanup, disconnect, host, observe, pricePane,
    setExtraPane: (on: boolean) => { panes = [1, ...(on ? [0.3] : []), 0.27].map(pane); } };
}

it('adds only the new pane and its separator, without compounding on resize; cleanup restores the initial height', () => {
  const view = setup();
  expect(view.size()).toBe(110); // 529px desired outer height targets the native 530px grid point.
  view.resize();
  expect(view.size()).toBe(110);
  view.setBase(520); view.resize();
  expect(view.size()).toBe(136);
  view.cleanup?.();
  expect(view.size()).toBe(0);
  expect(view.disconnect).toHaveBeenCalledOnce();
});

it('preserves the existing distribution with another pane and does not extend a fixed full-screen viewport', () => {
  const view = setup([1, 0.5]);
  // Previous separator and time axis are not part of the drawable area.
  expect(view.size()).toBe(72); // 492.82px desired outer height uses native 492px, not 494px.
  view.setFocus(true); view.resize();
  expect(view.size()).toBe(0);
  view.setFocus(false); view.resize(); view.resize();
  expect(view.size()).toBe(72);
});

it('remeasures when a native indicator pane changes the price pane without resizing the host', () => {
  const view = setup();
  expect(view.observe.mock.calls).toEqual([[view.host], [view.pricePane]]);
  expect(view.size()).toBe(110);
  view.setExtraPane(true);
  view.resize(); // Only the observed price pane changed; the host did not.
  expect(view.size()).toBe(84);
  view.setExtraPane(false);
  view.resize();
  expect(view.size()).toBe(110);
  view.cleanup?.();
  expect(view.disconnect).toHaveBeenCalledOnce();
});

it('preserves an odd-height mobile price pane on the native even-pixel chart grid', () => {
  const view = setup([1], 30);
  view.setBase(495); view.resize();
  expect(view.size()).toBe(125);
  // The browser trace had a 494px native chart in a 495px host and a 30px time
  // axis. The nearest even outer height retains the initial price space.
  const nativeOuter = 2 * Math.floor((495 + view.size()) / 2);
  expect(nativeOuter).toBe(620);
  view.resize();
  expect(view.size()).toBe(125);
  view.cleanup?.();
  expect(view.size()).toBe(0);
});

it('holds only width-to-spacing protection through the deferred native redraw and does not replay an older zoom', () => {
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { frames.push(cb); });
  let locked = false;
  const apply = vi.fn(({ lockVisibleTimeRangeOnResize }: { lockVisibleTimeRangeOnResize: boolean }) => {
    locked = lockVisibleTimeRangeOnResize;
  });
  const scale = { options: () => ({ lockVisibleTimeRangeOnResize: locked }), applyOptions: apply,
    setVisibleLogicalRange: vi.fn() };
  const chart = { timeScale: () => scale, chartElement: () => ({ isConnected: true }) } as unknown as IChartApi;
  const first = retainForeignTimeWindow(chart);
  first();
  const next = retainForeignTimeWindow(chart);
  while (frames.length) frames.shift()!(100);
  expect(locked).toBe(true);
  next();
  frames.shift()!(110);
  expect(locked).toBe(true);
  frames.shift()!(120);
  expect(locked).toBe(false);
  expect(apply.mock.calls).toEqual([[{ lockVisibleTimeRangeOnResize: true }], [{ lockVisibleTimeRangeOnResize: false }]]);
  expect(scale.setVisibleLogicalRange).not.toHaveBeenCalled();
});

it('does not undo a preexisting range lock or touch a detached chart after it is disposed', () => {
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => { frames.push(cb); });
  for (const preexisting of [true, false]) {
    const element = { isConnected: true };
    const apply = vi.fn();
    const chart = { chartElement: () => element, timeScale: () => ({
      options: () => ({ lockVisibleTimeRangeOnResize: preexisting }), applyOptions: apply,
    }) } as unknown as IChartApi;
    retainForeignTimeWindow(chart)();
    element.isConnected = false;
    while (frames.length) frames.shift()!(100);
    expect(apply).toHaveBeenCalledTimes(preexisting ? 0 : 1);
  }
});

it('only adds chart overflow on short phones, with first-paint space reserved for the dock and safe area', () => {
  const flowStyles = readFileSync(new URL('../src/ui/foreignFlow.css', import.meta.url), 'utf8');
  const [reserve] = [...flowStyles.matchAll(/@media ([^\n]+) \{\s+[^{}]+\{[^{}]*--foreign-pane-space/g)];
  expect(reserve?.[1]).toBe('(max-width: 480px) and (height < 900px)');
  const shellStyles = readFileSync(new URL('../src/ui/shell.css', import.meta.url), 'utf8');
  expect(shellStyles).toContain('--chart-viewport-height: calc(100dvh - var(--safe-top) - var(--tabbar) - var(--safe-bottom));');
});

it('reclaims only a majority-empty initial listed viewport, keeping zoom, historical views and active pans', () => {
  const saved = { from: 585, to: 619 };
  const repaired = listedTailRange(saved, saved, 600)!;
  expect(repaired.to - repaired.from).toBeCloseTo(34);
  expect(repaired.to - 599).toBeCloseTo(4.08);
  expect(listedTailRange(saved, { from: 588, to: 622 }, 600)).toBeUndefined();
  expect(listedTailRange({ ...saved, anchor: { time: 1, index: 585 } }, saved, 600)).toBeUndefined();
  for (const range of [{ from: 550, to: 605 }, { from: 200, to: 240 }, { from: 610, to: 640 }]) {
    expect(listedTailRange(range, range, 600)).toBeUndefined();
  }
});

it('gives the mobile foreign-flow info button a 32px tap height while keeping the 20px dot', () => {
  const flowStyles = readFileSync(new URL('../src/ui/foreignFlow.css', import.meta.url), 'utf8');
  const disclosure = flowStyles.match(/\.foreign-flow-mobile:has\(\.foreign-pane-readout\[data-native-pane\]\) \.foreign-flow-disclosure \{([^}]*)\}/);
  expect(disclosure?.[1]).toContain('min-height: 32px;');
  const dot = flowStyles.match(/\.foreign-flow-mobile:has\(\.foreign-pane-readout\[data-native-pane\]\) \.foreign-flow-native-info \{([^}]*)\}/);
  expect(dot?.[1]).toContain('width: 20px;');
  expect(dot?.[1]).toContain('height: 20px;');
});

it('shows the listed report date in compact mode when the latest bar has no foreign-flow value', () => {
  const source = readFileSync(new URL('../src/ui/DailyForeignFlow.tsx', import.meta.url), 'utf8');
  expect(source).toContain('{listed && unpublished && <span className="listed-report-date">');
  expect(source).not.toContain('unpublished && !compact');
});
