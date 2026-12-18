/** Keep the native viewport and drawing in control until the interaction ends.
 * Observe only while one completed history read awaits application. */
export function afterChartInteraction(isBusy: () => boolean, signal: AbortSignal, apply: () => void) {
  if (signal.aborted) return;
  if (!isBusy()) { apply(); return; }
  let frame = 0;
  const events = ['pointerup', 'pointercancel', 'keyup', 'click', 'blur'] as const;
  const stop = () => {
    for (const type of events) window.removeEventListener(type, schedule);
    if (frame) cancelAnimationFrame(frame);
    signal.removeEventListener('abort', stop);
  };
  function schedule() {
    if (frame || signal.aborted) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (signal.aborted || isBusy()) return;
      stop();
      apply();
    });
  }
  for (const type of events) window.addEventListener(type, schedule, { passive: true });
  signal.addEventListener('abort', stop, { once: true });
  schedule();
}
