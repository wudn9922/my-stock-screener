import { afterEach, expect, it, vi } from 'vitest';

vi.mock('lightweight-charts', () => {
  const series = () => ({
    applyOptions: vi.fn(),
    priceScale: () => ({ applyOptions: vi.fn() }),
    setData: vi.fn(),
    attachPrimitive: vi.fn(),
    detachPrimitive: vi.fn(),
    priceToCoordinate: () => 0,
  });
  const timeScale = () => ({
    subscribeVisibleLogicalRangeChange: vi.fn(),
    unsubscribeVisibleLogicalRangeChange: vi.fn(),
    subscribeSizeChange: vi.fn(),
    unsubscribeSizeChange: vi.fn(),
  });
  return {
    CandlestickSeries: 'CandlestickSeries',
    HistogramSeries: 'HistogramSeries',
    LineSeries: 'LineSeries',
    ColorType: { Solid: 'solid' },
    CrosshairMode: { Normal: 0 },
    createChart: (target: HTMLElement) => ({
      chartElement: () => target,
      addSeries: () => series(),
      applyOptions: vi.fn(),
      removeSeries: vi.fn(),
      subscribeCrosshairMove: vi.fn(),
      unsubscribeCrosshairMove: vi.fn(),
      subscribeClick: vi.fn(),
      unsubscribeClick: vi.fn(),
      subscribeDblClick: vi.fn(),
      unsubscribeDblClick: vi.fn(),
      timeScale,
      remove: vi.fn(),
    }),
    createSeriesMarkers: () => ({ setMarkers: vi.fn() }),
  };
});

import { ChartEngine } from '../src/chart/ChartEngine';

afterEach(() => vi.unstubAllGlobals());

function pointerEvent(type: string, pointerId: number, buttons: number): Event {
  const event = new Event(type);
  Object.defineProperties(event, {
    pointerId: { value: pointerId },
    buttons: { value: buttons },
  });
  return event;
}

it('ends tracked pointers outside the chart and clears them on blur, then removes global listeners', () => {
  const frames: FrameRequestCallback[] = [];
  const requestFrame = vi.fn((callback: FrameRequestCallback) => {
    frames.push(callback);
    return frames.length;
  });
  const windowTarget = new EventTarget();
  vi.stubGlobal('window', windowTarget);
  vi.stubGlobal('requestAnimationFrame', requestFrame);
  vi.stubGlobal('cancelAnimationFrame', vi.fn());

  class ElementStub extends EventTarget {
    readonly attrs = new Set<string>();
    closest() { return null; }
    removeAttribute(name: string) { this.attrs.delete(name); }
  }
  vi.stubGlobal('Element', ElementStub);
  const element = new ElementStub();
  const host = element as unknown as HTMLElement;
  const add = vi.spyOn(host, 'addEventListener');
  const remove = vi.spyOn(host, 'removeEventListener');
  const header = { textContent: '', style: {} } as unknown as HTMLElement;
  const sourceLabel = { textContent: '', title: '' } as unknown as HTMLElement;
  const chart = new ChartEngine(host, header, sourceLabel, {
    commit: vi.fn(),
    selection: vi.fn(),
    tool: vi.fn(),
    view: vi.fn(),
  });
  (chart as unknown as { indicatorInstances: unknown[] }).indicatorInstances = [
    { type: 'SMA', widthMode: 'atr', scope: {} },
  ];
  const runFrame = () => frames.shift()?.(0);

  host.dispatchEvent(pointerEvent('pointerdown', 7, 1));
  host.dispatchEvent(pointerEvent('pointermove', 7, 1));
  expect(requestFrame).toHaveBeenCalledTimes(1);
  runFrame();

  element.attrs.add('data-inspecting');
  windowTarget.dispatchEvent(pointerEvent('pointerup', 7, 0));
  expect(element.attrs.has('data-inspecting')).toBe(false);
  expect(requestFrame).toHaveBeenCalledTimes(2);
  runFrame();
  host.dispatchEvent(pointerEvent('pointermove', 7, 0));
  expect(requestFrame).toHaveBeenCalledTimes(2);

  host.dispatchEvent(pointerEvent('pointerdown', 8, 1));
  host.dispatchEvent(pointerEvent('pointermove', 8, 1));
  expect(requestFrame).toHaveBeenCalledTimes(3);
  runFrame();
  windowTarget.dispatchEvent(new Event('blur'));
  expect(requestFrame).toHaveBeenCalledTimes(4);
  runFrame();
  host.dispatchEvent(pointerEvent('pointermove', 8, 0));
  expect(requestFrame).toHaveBeenCalledTimes(4);

  const attached = vi.mocked(chart.candles.attachPrimitive).mock.calls[0];
  expect(attached).toBeDefined();
  chart.destroy();
  expect(chart.candles.detachPrimitive).toHaveBeenCalledWith(attached[0]);
  for (const kind of ['touchstart', 'touchmove', 'touchend', 'touchcancel']) {
    const registrations = add.mock.calls.filter(([event]) => event === kind);
    expect(registrations).toHaveLength(2); // native selection and compatibility mouse guard
    for (const [, listener] of registrations) expect(remove).toHaveBeenCalledWith(kind, listener, true);
  }
  expect(chart.chart.unsubscribeClick).toHaveBeenCalledWith(vi.mocked(chart.chart.subscribeClick).mock.calls[0]![0]);
  expect(chart.chart.unsubscribeDblClick).toHaveBeenCalledWith(vi.mocked(chart.chart.subscribeDblClick).mock.calls[0]![0]);
  host.dispatchEvent(pointerEvent('pointerdown', 9, 1));
  host.dispatchEvent(pointerEvent('pointermove', 9, 1));
  windowTarget.dispatchEvent(pointerEvent('pointerup', 9, 0));
  windowTarget.dispatchEvent(new Event('blur'));
  expect(requestFrame).toHaveBeenCalledTimes(4);
});
