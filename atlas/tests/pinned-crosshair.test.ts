import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { PIN_HOLD_MS, PinnedCrosshairTouch, type PinSpot } from '../src/chart/PinnedCrosshair';

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

const target = {} as EventTarget;
const finger = (x: number, y: number, identifier = 1) => ({ identifier, clientX: x, clientY: y });
function setup() {
  const state = { pinned: true, plot: true, spot: { x: 200, y: 100 } as PinSpot, moves: [] as PinSpot[] };
  const touch = new PinnedCrosshairTouch({
    pinned: () => state.pinned, onPlot: () => state.plot, spot: () => state.spot,
    move: spot => { state.spot = spot; state.moves.push(spot); },
    dismiss: () => { state.pinned = false; },
  });
  const send = (type: string, ...touches: ReturnType<typeof finger>[]) => touch.handle({ type, target, touches });
  return { state, send };
}

it('drags the cursor by the finger movement and leaves it there', () => {
  const { state, send } = setup();
  expect(send('touchstart', finger(50, 300))).toBe(true);
  expect(send('touchmove', finger(52, 301))).toBe(true); // a shaky finger is not a drag
  expect(state.moves).toEqual([]);
  send('touchmove', finger(90, 280));
  send('touchmove', finger(30, 310));
  expect(send('touchend')).toBe(true);
  expect(state.moves).toEqual([{ x: 240, y: 80 }, { x: 180, y: 110 }]);
  expect(state.pinned).toBe(true);
});

it('puts the cursor away on a tap, and brings it to a finger that keeps holding', () => {
  const { state, send } = setup();
  send('touchstart', finger(50, 300));
  vi.advanceTimersByTime(PIN_HOLD_MS + 10);
  expect(state.moves).toEqual([{ x: 50, y: 300 }]);
  send('touchmove', finger(60, 300));
  send('touchend');
  expect(state.moves.at(-1)).toEqual({ x: 60, y: 300 });
  expect(state.pinned).toBe(true);
  send('touchstart', finger(50, 300));
  send('touchend');
  expect(state.pinned).toBe(false);
  expect(send('touchstart', finger(50, 300))).toBe(false); // the next swipe pans again
});

it('leaves axes and pinches to the chart, and a cancelled touch keeps the cursor', () => {
  const { state, send } = setup();
  state.plot = false;
  expect(send('touchstart', finger(380, 300))).toBe(false);
  expect(send('touchmove', finger(380, 200))).toBe(false);
  expect(send('touchend')).toBe(false);
  state.plot = true;
  expect(send('touchstart', finger(50, 300))).toBe(true);
  expect(send('touchstart', finger(50, 300), finger(150, 300, 2))).toBe(false);
  expect(send('touchmove', finger(40, 300), finger(160, 300, 2))).toBe(false);
  expect(send('touchend')).toBe(false);
  send('touchstart', finger(50, 300));
  expect(send('touchcancel')).toBe(true);
  expect(state).toMatchObject({ pinned: true, moves: [] });
});
