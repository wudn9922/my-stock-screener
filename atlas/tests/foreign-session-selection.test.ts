import { describe, expect, it } from 'vitest';
import type { IChartApi } from 'lightweight-charts';
import { chartReadoutSession, foreignSessionSelection } from '../src/ui/foreignSessionSelection';
import { PressInspectionGate, TOUCH_MOUSE_QUIET_MS } from '../src/chart/PressInspection';

describe('shared candle readout', () => {
  it('notifies every pane once per change and is shared per chart', () => {
    const selection = foreignSessionSelection(), seen: (number | undefined)[] = [];
    const stop = selection.subscribe(() => seen.push(selection.get()));
    selection.select(10); selection.select(10); selection.select(undefined);
    stop(); selection.select(20);
    expect(seen).toEqual([undefined, 10, undefined]);
    const chart = {} as IChartApi;
    expect(chartReadoutSession(chart)).toBe(chartReadoutSession(chart));
    expect(chartReadoutSession({} as IChartApi)).not.toBe(chartReadoutSession(chart));
  });
});

describe('TradingView-style press inspection', () => {
  const touch = (type: string, fingers: number) => ({ type, touches: { length: fingers } });
  it('allows a cursor only while a finger is down', () => {
    let clock = 0;
    const gate = new PressInspectionGate(() => clock);
    expect(gate.allows()).toBe(false); // nothing has hovered or pressed yet
    gate.touch(touch('touchstart', 1));
    expect(gate.allows()).toBe(true);
    expect(gate.pressed).toBe(true);
    gate.touch(touch('touchmove', 1));
    expect(gate.allows()).toBe(true);
    gate.touch(touch('touchend', 0));
    expect(gate.allows()).toBe(false);
    // WebKit/Chromium compatibility mouse events after the tap are not a hover.
    clock += 300;
    gate.pointer({ type: 'mousemove' });
    gate.pointer({ type: 'pointermove', pointerType: 'mouse' });
    expect(gate.allows()).toBe(false);
    clock += TOUCH_MOUSE_QUIET_MS;
    gate.pointer({ type: 'pointermove', pointerType: 'mouse', sourceCapabilities: { firesTouchEvents: true } });
    expect(gate.allows()).toBe(false);
    gate.pointer({ type: 'pointerdown', pointerType: 'touch' });
    expect(gate.allows()).toBe(false);
  });
  it('lets a real mouse hover until it leaves or a finger takes over', () => {
    let clock = 5_000;
    const gate = new PressInspectionGate(() => clock);
    gate.pointer({ type: 'pointermove', pointerType: 'mouse' });
    expect(gate.allows()).toBe(true);
    gate.leave();
    expect(gate.allows()).toBe(false);
    gate.pointer({ type: 'mousemove' });
    expect(gate.allows()).toBe(true);
    gate.touch(touch('touchstart', 1));
    gate.touch(touch('touchend', 0));
    expect(gate.allows()).toBe(false);
    clock += TOUCH_MOUSE_QUIET_MS + 1;
    gate.pointer({ type: 'pointermove', pointerType: 'pen' });
    expect(gate.allows()).toBe(true);
  });
  it('keeps a two-finger pinch pressed until the last finger lifts', () => {
    const gate = new PressInspectionGate(() => 0);
    gate.touch(touch('touchstart', 2));
    gate.touch(touch('touchend', 1));
    expect(gate.pressed).toBe(true);
    gate.touch(touch('touchcancel', 0));
    expect(gate.pressed).toBe(false);
  });
});
