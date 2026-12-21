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
    TrackingModeExitMode: { OnTouchEnd: 0, OnNextTap: 1 },
    createChart: (target: HTMLElement) => ({
      chartElement: () => target,
      addSeries: () => series(),
      applyOptions: vi.fn(),
      removeSeries: vi.fn(),
      clearCrosshairPosition: vi.fn(),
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
    className = '';
    textContent = '';
    children: ElementStub[] = [];
    closest() { return null; }
    querySelector(selector: string) { return this.children.find(el => '.' + el.className === selector) ?? null; }
    replaceChildren(...children: ElementStub[]) { this.children = children; }
    removeAttribute(name: string) { this.attrs.delete(name); }
    hasAttribute(name: string) { return this.attrs.has(name); }
    toggleAttribute(name: string, show: boolean) { if (show) this.attrs.add(name); else this.attrs.delete(name); }
  }
  vi.stubGlobal('Element', ElementStub);
  vi.stubGlobal('document', { createElement: () => new ElementStub(), createTextNode: () => new ElementStub() });
  const element = new ElementStub();
  const host = element as unknown as HTMLElement;
  const add = vi.spyOn(host, 'addEventListener');
  const remove = vi.spyOn(host, 'removeEventListener');
  const header = Object.assign(new ElementStub(), { textContent: '', style: {}, setAttribute: vi.fn() }) as unknown as HTMLElement;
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

  const chosen = { time: 100, open: 10, high: 12, low: 9, close: 11, volume: 5 };
  const current = { ...chosen, time: 200 };
  const move = vi.mocked(chart.chart.subscribeCrosshairMove).mock.calls.at(-1)![0];
  const detail = vi.spyOn((chart as unknown as { inspectionDetails: { clear(): void } }).inspectionDetails, 'clear');
  Object.assign(chart, { bars: [chosen, current], barIndices: new Map([[100, 0], [200, 1]]) });
  // The library reports a real candle before release; pointerup alone is
  // not a crosshair move. Retain its exact OHLC rather than the latest bar.
  move({ time: 100, point: { x: 1, y: 2 }, seriesData: new Map([[chart.candles, chosen]]) } as unknown as Parameters<typeof move>[0]);
  expect(element.attrs.has('data-inspecting')).toBe(true);
  windowTarget.dispatchEvent(pointerEvent('pointerup', 7, 0));
  expect(element.attrs.has('data-inspecting')).toBe(true);
  expect((chart as unknown as { ohlcBar: typeof chosen }).ohlcBar).toEqual(chosen);
  expect(detail).not.toHaveBeenCalled(); // pinning retains visible detail on finger release
  expect(requestFrame).toHaveBeenCalledTimes(2);
  runFrame();
  host.dispatchEvent(pointerEvent('pointermove', 7, 0));
  expect(requestFrame).toHaveBeenCalledTimes(2);

  host.dispatchEvent(pointerEvent('pointerdown', 8, 1));
  host.dispatchEvent(pointerEvent('pointermove', 8, 1));
  expect(requestFrame).toHaveBeenCalledTimes(3);
  runFrame();
  windowTarget.dispatchEvent(new Event('blur'));
  expect(element.attrs.has('data-inspecting')).toBe(false);
  expect(chart.chart.clearCrosshairPosition).toHaveBeenCalled();
  expect(detail).toHaveBeenCalled(); // clear accessible output and outstanding holds as well as the frame
  expect((chart as unknown as { ohlcBar: typeof current }).ohlcBar).toEqual(current);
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

it.each([['2330.TW', true], ['AMZN', false], ['BTC_USDT', false]] as const)(
  '%s: only compact Taiwan ends a held inspection on release',
  (symbol, clearsOnRelease) => {
    let clock = 0;
    const now = vi.spyOn(performance, 'now').mockImplementation(() => clock);
    const win = Object.assign(new EventTarget(), { matchMedia: () => ({ matches: true }) });
    vi.stubGlobal('window', win);
    vi.stubGlobal('requestAnimationFrame', () => 1);
    vi.stubGlobal('cancelAnimationFrame', () => {});
    class Host extends EventTarget {
      attrs = new Set<string>();
      closest() { return null; }
      removeAttribute(n: string) { this.attrs.delete(n); }
      hasAttribute(n: string) { return this.attrs.has(n); }
      toggleAttribute(n: string, on: boolean) { if (on) this.attrs.add(n); else this.attrs.delete(n); }
    }
    const el = new Host();
    const text = { textContent: '', style: {} } as unknown as HTMLElement;
    const engine = new ChartEngine(el as unknown as HTMLElement, text, text, {
      commit: vi.fn(), selection: vi.fn(), tool: vi.fn(), view: vi.fn(),
    });
    const chosen = { time: 100, open: 10, high: 12, low: 9, close: 11, volume: 5 };
    Object.assign(engine, { symbol, bars: [chosen], barIndices: new Map([[100, 0]]) });
    const listeners = vi.mocked(engine.chart.subscribeCrosshairMove).mock.calls.map(([fn]) => fn);
    const contact = {clientX: 30, clientY: 40};
    el.dispatchEvent(Object.assign(new Event('touchstart'), { touches: [contact] }));
    clock=300;
    const e = { time: 100, point:{x:30,y:40}, sourceEvent:contact,
      seriesData:new Map([[engine.candles,chosen]]) } as unknown as Parameters<typeof listeners[number]>[0];
    listeners.forEach(fn=>fn(e));
    expect(el.hasAttribute('data-inspecting')).toBe(true);
    el.dispatchEvent(Object.assign(new Event('touchend'), {touches:[]}));
    expect(el.hasAttribute('data-inspecting')).toBe(!clearsOnRelease);
    expect(vi.mocked(engine.chart.clearCrosshairPosition)).toHaveBeenCalledTimes(clearsOnRelease?1:0);
    now.mockRestore();
  });
