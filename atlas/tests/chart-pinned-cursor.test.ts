import { afterEach, expect, it, vi } from 'vitest';

// 10px per candle, 1px per price unit from the top, one 400px price pane.
const fake = vi.hoisted(() => ({ cell: {} as HTMLElement, range: { from: 0, to: 40 }, offset: 0 }));
vi.mock('lightweight-charts', () => {
  const series = () => ({
    applyOptions: vi.fn(), options: () => ({}), setData: vi.fn(), attachPrimitive: vi.fn(), detachPrimitive: vi.fn(),
    priceScale: () => ({ applyOptions: vi.fn() }),
    priceToCoordinate: (price: number) => price, coordinateToPrice: (y: number) => y,
  });
  const scale = {
    subscribeVisibleLogicalRangeChange: vi.fn(), subscribeSizeChange: vi.fn(),
    width: () => 400, options: () => ({ barSpacing: 10 }),
    timeToCoordinate: (time: number) => time * 10 - fake.offset, coordinateToLogical: (x: number) => (x + fake.offset) / 10,
    getVisibleLogicalRange: () => fake.range, setVisibleLogicalRange: vi.fn(),
  };
  return {
    CandlestickSeries: 'c', HistogramSeries: 'h', LineSeries: 'l', ColorType: {}, CrosshairMode: {}, LineStyle: {},
    TrackingModeExitMode: { OnTouchEnd: 0 },
    createChart: () => ({
      addSeries: series, applyOptions: vi.fn(), setCrosshairPosition: vi.fn(), clearCrosshairPosition: vi.fn(),
      subscribeCrosshairMove: vi.fn(), timeScale: () => scale,
      panes: () => [{ getHeight: () => 400, getSeries: () => [], getHTMLElement: () => ({ tagName: 'TR', cells: [null, fake.cell] }) }],
    }),
    createSeriesMarkers: () => ({ setMarkers: vi.fn() }),
  };
});
import { ChartEngine } from '../src/chart/ChartEngine';
import { chartReadoutSession } from '../src/ui/foreignSessionSelection';

afterEach(() => vi.unstubAllGlobals());

const bars = Array.from({ length: 40 }, (_, time) => ({ time, open: 100, high: 120, low: 90, close: 110, volume: 1 }));
function setup() {
  fake.offset = 0;
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal('window', Object.assign(new EventTarget(), { matchMedia: () => ({ matches: true }) }));
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => frames.push(callback));
  vi.stubGlobal('cancelAnimationFrame', () => {});
  class Host extends EventTarget {
    attrs = new Set<string>();
    closest() { return null; }
    contains(node: unknown) { return node === this; }
    getBoundingClientRect() { return { left: 0, top: 0, right: 400, bottom: 400, width: 400, height: 400 }; }
    removeAttribute(n: string) { this.attrs.delete(n); }
    hasAttribute(n: string) { return this.attrs.has(n); }
    toggleAttribute(n: string, on: boolean) { if (on) this.attrs.add(n); else this.attrs.delete(n); }
  }
  vi.stubGlobal('Node', Host);
  const el = new Host();
  fake.cell = el as unknown as HTMLElement;
  const text = { textContent: '', style: {} } as unknown as HTMLElement;
  const engine = new ChartEngine(el as unknown as HTMLElement, text, text,
    { commit: vi.fn(), selection: vi.fn(), tool: vi.fn(), view: vi.fn() });
  Object.assign(engine, { symbol: '1618.TW', bars, barIndices: new Map(bars.map((bar, i) => [bar.time, i])) });
  (engine as unknown as { renderHeader(): void }).renderHeader = vi.fn();
  const [report] = vi.mocked(engine.chart.subscribeCrosshairMove).mock.calls.map(([fn]) => fn);
  const move = (param: object) => report!({ seriesData: new Map(), ...param } as never);
  const touch = (type: string, ...touches: [number, number][]) => {
    const event = Object.assign(new Event(type, { cancelable: true }), {
      touches: touches.map(([clientX, clientY], identifier) => ({ identifier, clientX, clientY })),
    });
    const native = vi.fn();
    el.addEventListener(type, native, { once: true });
    el.dispatchEvent(event);
    el.removeEventListener(type, native);
    return native.mock.calls.length > 0; // whether the chart library saw it
  };
  const settle = async () => { await Promise.resolve(); frames.splice(0).forEach(frame => frame(0)); await Promise.resolve(); };
  const press = async (time: number, y: number) => {
    touch('touchstart', [time * 10, y]);
    move({ time, paneIndex: 0, point: { x: time * 10, y }, seriesData: new Map([[engine.candles, bars[time]]]) });
    touch('touchend');
    move({}); // the library ends its own tracking
    await settle();
  };
  return { engine, el, move, touch, settle, press, session: chartReadoutSession(engine.chart), drawn: vi.mocked(engine.chart.setCrosshairPosition) };
}

it('keeps the long-pressed cursor after release, drags it, and a tap puts it away', async () => {
  const { el, touch, settle, press, session, drawn, engine } = setup();
  await press(12, 130);
  expect(el.hasAttribute('data-inspecting')).toBe(true);
  expect(session.get()).toBe(12);
  expect(drawn).toHaveBeenLastCalledWith(130, 12, engine.candles);

  expect(touch('touchstart', [300, 300])).toBe(false);
  expect(touch('touchmove', [340, 280])).toBe(false);
  expect(session.get()).toBe(16);
  expect(drawn).toHaveBeenLastCalledWith(110, 16, engine.candles);
  touch('touchend');
  await settle();
  expect(session.get()).toBe(16);

  touch('touchstart', [40, 350]);
  touch('touchend');
  await settle();
  expect(el.hasAttribute('data-inspecting')).toBe(false);
  expect(session.get()).toBeUndefined();
  expect(touch('touchstart', [40, 350])).toBe(true); // the next swipe pans the chart
});

it('stays on its candle while the chart zooms, and goes once that candle is out of view', async () => {
  const { engine, el, move, settle, press, session, drawn } = setup();
  await press(12, 130);
  drawn.mockClear();
  move({ time: 14, paneIndex: 0, point: { x: 120, y: 130 }, seriesData: new Map([[engine.candles, bars[14]]]) });
  await settle();
  expect(session.get()).toBe(12);
  expect(drawn).toHaveBeenCalledWith(130, 12, engine.candles);
  fake.offset = 200;
  move({});
  await settle();
  expect(el.hasAttribute('data-inspecting')).toBe(false);
});

it('reports the range just asked for until the chart has drawn it', async () => {
  const { engine, settle } = setup();
  const scale = engine.chart.timeScale();
  engine.resetView();
  expect(scale.getVisibleLogicalRange()).toEqual({ from: 0, to: 40 }); // still the previous view
  engine.zoom(1);
  expect(scale.setVisibleLogicalRange).toHaveBeenLastCalledWith({ from: 0, to: 44 });
  await settle();
  engine.zoom(1);
  expect(scale.setVisibleLogicalRange).toHaveBeenLastCalledWith({ from: 0, to: 40 });
  engine.flushView();
});
