import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { watchIntradayRefresh } from '../src/market-data/intradayRefresh';

const minute = 60_000;
let doc: EventTarget & { hidden: boolean };
beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(0);
  doc = Object.assign(new EventTarget(), { hidden: false });
  vi.stubGlobal('document', doc);
  vi.stubGlobal('window', new EventTarget());
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
function visible(value: boolean) {
  doc.hidden = !value;
  doc.dispatchEvent(new Event('visibilitychange'));
}

it('resumes an overdue chart once and does not refresh again for a brief tab switch', async () => {
  const fetch = vi.fn(async () => {});
  const stop = watchIntradayRefresh({ lastAttempt: 0 }, minute, fetch);
  await vi.advanceTimersByTimeAsync(20_000);
  visible(false);
  await vi.advanceTimersByTimeAsync(200_000);
  expect(fetch).not.toHaveBeenCalled();
  visible(true);
  visible(true);
  await vi.advanceTimersByTimeAsync(10_000);
  visible(false); visible(true);
  expect(fetch).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(50_000);
  expect(fetch).toHaveBeenCalledTimes(2);
  stop();
});

it('holds the cadence across route changes and cannot schedule a disposed in-flight poll', async () => {
  let finish!: () => void;
  const fetch = vi.fn(() => new Promise<void>(resolve => { finish = resolve; }));
  const clock = { lastAttempt: 0 };
  const stop = watchIntradayRefresh(clock, minute, fetch);
  await vi.advanceTimersByTimeAsync(minute);
  visible(false); visible(true);
  await vi.advanceTimersByTimeAsync(minute);
  expect(fetch).toHaveBeenCalledTimes(1);
  stop(); finish();
  await vi.advanceTimersByTimeAsync(5 * minute);
  expect(fetch).toHaveBeenCalledTimes(1);
  const stopAgain = watchIntradayRefresh(clock, minute, fetch);
  expect(fetch).toHaveBeenCalledTimes(2);
  stopAgain(); finish();
  visible(false); visible(true);
  await vi.advanceTimersByTimeAsync(minute);
  expect(fetch).toHaveBeenCalledTimes(2);
});
