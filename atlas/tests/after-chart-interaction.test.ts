import { afterEach, expect, it, vi } from 'vitest';
import { afterChartInteraction } from '../src/chart/afterInteraction';

afterEach(() => vi.unstubAllGlobals());
it('waits for the current pointer interaction and applies only once', () => {
  let busy = true;
  const frames: FrameRequestCallback[] = [];
  const target = new EventTarget();
  vi.stubGlobal('window', target);
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => (frames.push(cb), frames.length));
  const call = vi.fn();
  afterChartInteraction(() => busy, new AbortController().signal, call);
  frames.shift()!(0);
  expect(call).not.toHaveBeenCalled();
  busy = false;
  target.dispatchEvent(new Event('pointerup'));
  frames.shift()!(1);
  expect(call).toHaveBeenCalledOnce();
  target.dispatchEvent(new Event('pointerup'));
  expect(frames).toHaveLength(0);
});
