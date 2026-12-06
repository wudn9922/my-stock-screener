/** Keep one clock per displayed series, including time spent away from the kept chart.
 * The owner stops this on route/symbol change; focus events alone never bypass the cadence. */
export function watchIntradayRefresh(clock: { lastAttempt: number }, interval: number, refresh: () => Promise<void>) {
  let timer: ReturnType<typeof setTimeout> | undefined, stopped = false, pending = false;
  function schedule() {
    clearTimeout(timer);
    if (stopped || pending || document.hidden) return;
    const delay = Math.max(0, clock.lastAttempt + interval - Date.now());
    if (delay) timer = setTimeout(schedule, delay);
    else {
      clock.lastAttempt = Date.now();
      pending = true;
      void refresh().catch(() => undefined).finally(() => {
        pending = false;
        schedule();
      });
    }
  }
  function restore(event: PageTransitionEvent) { if (event.persisted) schedule(); }
  document.addEventListener('visibilitychange', schedule);
  window.addEventListener('pageshow', restore);
  schedule();
  return () => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener('visibilitychange', schedule);
    window.removeEventListener('pageshow', restore);
  };
}
