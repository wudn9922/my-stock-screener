import { describe, expect, it } from 'vitest';
import type { IChartApi, MouseEventParams } from 'lightweight-charts';
import { followForeignSession, foreignSessionSelection, releasedPlotPoint } from '../src/ui/foreignSessionSelection';

function harness(compact = false) {
  const element = new EventTarget();
  let move: ((e: MouseEventParams) => void) | undefined, click: typeof move, double: typeof move;
  const selection = foreignSessionSelection();
  let clock = 0;
  let clears = 0;
  const setup = followForeignSession({
    chartElement: () => element,
    subscribeCrosshairMove: (fn: typeof move) => { move = fn; },
    unsubscribeCrosshairMove: () => { move = undefined; },
    subscribeClick: (fn: typeof move) => { click = fn; }, unsubscribeClick: () => { click = undefined; },
    subscribeDblClick: (fn: typeof move) => { double = fn; }, unsubscribeDblClick: () => { double = undefined; },
  } as unknown as IChartApi, selection, () => clock, {
    active: () => compact, hasBar: time => time < 900, clear: () => { clears++; },
  });
  const sample = (time?: number, source = false) => ({ time, ...(source ? { sourceEvent: { clientX: 30, clientY: 40 } } : {}) }) as MouseEventParams;
  const dispatch = (type: string, action: () => void, x?: number) => {
    const event = Object.assign(new Event(type), { pointerType: 'mouse', movementX: type === 'pointermove' ? 2 : 0, clientX: x ?? (type === 'pointermove' ? 30.75 : 30), clientY: 40, touches: type === 'touchend' ? [] : [{ clientX: 30, clientY: 40 }] });
    // Node EventTarget has no DOM ancestor/target phases. Model the browser's
    // single native dispatch while the library handles the descendant event.
    Object.defineProperty(event, 'eventPhase', { configurable: true, value: Event.CAPTURING_PHASE });
    element.addEventListener(type, action, { once: true });
    element.dispatchEvent(event);
    Object.defineProperty(event, 'eventPhase', { value: Event.NONE });
  };
  return { selection, setup, dispatch, advance: (ms: number) => { clock += ms; }, move: (time?: number, source?: boolean) => move?.(sample(time, source)),
    clears: () => clears, tap: (time?: number) => click?.(sample(time, true)), double: (time: number) => double?.(sample(time, true)) };
}

describe('foreign session readouts', () => {
  it('ignores passive projections with or without a saved source event, including after the keyboard moves', () => {
    const h = harness(), samples: (number | undefined)[] = [];
    h.dispatch('touchend', () => h.tap(101));
    const unsubscribe = h.selection.subscribe(() => samples.push(h.selection.get()));
    h.move(202); h.move(202, true);
    h.selection.select(303);
    h.move(undefined); h.move(202, true);
    expect(samples).toEqual([101, 303]);
    unsubscribe(); h.setup();
    h.tap(404);
    expect(h.selection.get()).toBe(303);
  });
  it('follows an actual long press and drag, preserving the last touch until a real mouse hover or exit on the same device', () => {
    const h = harness();
    h.dispatch('touchstart', () => {});
    h.move(10, true); // long-press callback arrives after the original touchstart dispatch
    expect(h.selection.get()).toBe(10);
    h.dispatch('touchmove', () => h.move(20, true));
    h.dispatch('touchend', () => h.move(undefined));
    h.move(40, true);
    expect(h.selection.get()).toBe(20);
    h.dispatch('mousemove', () => h.move(35, true)); // compatibility mouse event alone is not user input
    h.dispatch('pointermove', () => {}); // WebKit can also generate a companion pointer event.
    h.dispatch('mousemove', () => h.move(35, true));
    expect(h.selection.get()).toBe(20);
    h.advance(651);
    h.dispatch('pointermove', () => {});
    h.dispatch('mousemove', () => h.move(30, true));
    expect(h.selection.get()).toBe(30);
    h.dispatch('mouseleave', () => h.move()); // Scroll/focus moved the chart, not the mouse.
    expect(h.selection.get()).toBe(30);
    h.dispatch('mouseleave', () => h.move(), 3);
    expect(h.selection.get()).toBeUndefined();
    h.dispatch('touchend', () => h.double(40));
    expect(h.selection.get()).toBe(40);
    h.setup();
  });

  it('restores the latest on compact touch release and empty taps, not on a short selection', () => {
    const h = harness(true);
    h.dispatch('touchstart', () => {});
    h.advance(260);
    h.move(10, true);
    expect(h.selection.get()).toBe(10);
    h.dispatch('touchend', () => h.move(undefined));
    expect(h.selection.get()).toBeUndefined();
    h.tap(10); // synthetic compatibility click, not a fresh finger down
    expect(h.selection.get()).toBeUndefined();
    h.dispatch('touchstart', () => h.tap(20));
    h.dispatch('touchend', () => {});
    expect(h.selection.get()).toBe(20);
    h.dispatch('touchstart', () => h.tap(999)); // preserved future horizon, no candle
    h.dispatch('touchend', () => {});
    expect(h.selection.get()).toBeUndefined();
    expect(h.clears()).toBe(2);
    h.setup();
  });
});

it('projects a released touch into the mounted price plot, not a hidden/pending axis widget', () => {
  const rect = {left:35, right:330, top:80, bottom:480};
  expect(releasedPlotPoint(rect, 35, 80)).toEqual({x:0,y:0});
  expect(releasedPlotPoint(rect, 135, 200)).toEqual({x:100,y:120});
  for (const [x,y] of [[34,100],[330,100],[100,79],[100,480]] as const)
    expect(releasedPlotPoint(rect, x,y)).toBeNull();
  expect(releasedPlotPoint(undefined,135,200)).toBeNull();
});
