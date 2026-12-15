import type { IChartApi, MouseEventParams } from 'lightweight-charts';

/** A historical readout is a session chosen by the reader, not the most recent
 * pixel the chart happened to reproject. Shared by both legends, outside React. */
export function foreignSessionSelection() {
  let time: number | undefined;
  const readers = new Set<() => void>();
  return {
    get: () => time,
    select(next: number | undefined) {
      if (next === time) return;
      time = next;
      readers.forEach(read => read());
    },
    subscribe(read: () => void) {
      readers.add(read);
      read();
      return () => { readers.delete(read); };
    },
  };
}
export type ForeignSession = ReturnType<typeof foreignSessionSelection>;

export function followForeignSession(chart: IChartApi, selection: ForeignSession, now = () => performance.now()) {
  const element = chart.chartElement();
  const scope = element.closest?.('.app-shell') ?? element;
  let input: Event | undefined;
  let touchStart: Touch | undefined;
  let mouseAt: { x: number; y: number } | undefined;
  let mouseHover = false;
  let lastPointer: { x: number; y: number } | undefined;
  let lastMousePosition: { x: number; y: number } | undefined;
  let touchCompatibilityUntil = -Infinity;
  const quietTouchCompatibility = () => {
    // WebKit emits mouse and pointer events while reacting to a touch or
    // the resulting scroll, even when the gesture was on the adjacent control.
    // Native touch selections and real clicks remain immediate.
    touchCompatibilityUntil = now() + 650;
    mouseAt = undefined;
    mouseHover = false;
    lastPointer = undefined;
  };
  const pointerMove = (event: PointerEvent) => {
    const touchMouse = (event as PointerEvent & { sourceCapabilities?: { firesTouchEvents?: boolean } }).sourceCapabilities?.firesTouchEvents;
    if (event.pointerType === 'mouse' && (touchMouse || now() < touchCompatibilityUntil)) return;
    if (event.pointerType === 'mouse' || event.pointerType === 'pen') {
      const point = { x: event.clientX, y: event.clientY };
      const moved = lastPointer ? lastPointer.x !== point.x || lastPointer.y !== point.y
        : event.movementX || event.movementY;
      lastPointer = point;
      if (moved) { mouseAt = point; mouseHover = true; }
    }
  };
  const remember = (event: MouseEvent) => {
    // WebKit can emit compatibility mouseenter/mousemove when the chart moves
    // under a stationary virtual cursor. Require its companion mouse/pen pointer.
    if (event.type === 'mousemove' && mouseAt && Math.abs(mouseAt.x - event.clientX) < 1 && Math.abs(mouseAt.y - event.clientY) < 1) {
      input = event;
      mouseAt = undefined;
      lastMousePosition = { x: event.clientX, y: event.clientY };
    } else if (event.type === 'mouseleave' && mouseHover && lastMousePosition && (
      Math.abs(lastMousePosition.x - event.clientX) >= 1 || Math.abs(lastMousePosition.y - event.clientY) >= 1
    )) {
      // Moving the page under a stationary mouse (such as focusing the
      // holding toggle with the keyboard) is not abandoning a session.
      input = event;
    }
  };
  const touch = (event: TouchEvent) => {
    input = event;
    if (event.type === 'touchend' && touchStart && !event.touches.length && event.target instanceof Element &&
        chart.panes().some(pane => pane.getHTMLElement()?.contains(event.target as Element))) {
      // v5 can consume the second of two rapid, distant taps without emitting a
      // chart click. An unmoved single finger in a plot still selected a session.
      const scale = chart.timeScale();
      const x = touchStart.clientX - element.getBoundingClientRect().left - chart.priceScale('left').width();
      if (x >= 0 && x < scale.width()) {
        const time = scale.coordinateToTime(x);
        if (typeof time === 'number') selection.select(time);
      }
    }
    touchStart = event.type === 'touchstart' && event.touches.length === 1 ? event.touches[0] : undefined;
  };
  const mouseEvents = ['mousemove', 'mouseleave'] as const;
  const touchEvents = ['touchstart', 'touchmove', 'touchend', 'touchcancel'] as const;
  for (const name of touchEvents) scope.addEventListener(name, quietTouchCompatibility, { capture: true, passive: true });
  element.addEventListener('pointermove', pointerMove, true);
  for (const name of mouseEvents) element.addEventListener(name, remember, true);
  for (const name of touchEvents) element.addEventListener(name, touch, { capture: true, passive: true });

  const click = (e: MouseEventParams) => {
    if (typeof e.time === 'number') selection.select(e.time);
  };
  const move = (e: MouseEventParams) => {
    // A layout/series redraw may carry the previous sourceEvent, so its mere
    // presence cannot establish intent. Only accept a live native dispatch (or
    // the library's deferred long-press at the still-held finger).
    if (input && input.eventPhase !== Event.NONE) {
      if (typeof e.time === 'number') selection.select(e.time);
      else if (!input.type.startsWith('touch')) selection.select(undefined);
    } else if (touchStart && e.sourceEvent?.clientX === touchStart.clientX && e.sourceEvent.clientY === touchStart.clientY) {
      click(e);
    }
  };
  chart.subscribeCrosshairMove(move);
  chart.subscribeClick(click);
  chart.subscribeDblClick(click);
  return () => {
    chart.unsubscribeCrosshairMove(move);
    chart.unsubscribeClick(click);
    chart.unsubscribeDblClick(click);
    for (const name of touchEvents) scope.removeEventListener(name, quietTouchCompatibility, true);
    element.removeEventListener('pointermove', pointerMove, true);
    for (const name of mouseEvents) element.removeEventListener(name, remember, true);
    for (const name of touchEvents) element.removeEventListener(name, touch, true);
  };
}
