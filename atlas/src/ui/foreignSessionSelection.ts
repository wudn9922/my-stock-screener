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

const chartReadouts = new WeakMap<IChartApi, ForeignSession>();
export function chartReadoutSession(chart: IChartApi) {
  let current = chartReadouts.get(chart);
  if (!current) { current = foreignSessionSelection(); chartReadouts.set(chart, current); }
  return current;
}

/** Project against the price plot already on screen; LWC can apply new axis
 * options before mounting the corresponding widget when a pane is resized. */
export function releasedPlotPoint(bounds: Pick<DOMRect, 'left'|'right'|'top'|'bottom'> | undefined, x: number, y: number) {
  if (!bounds || x < bounds.left || x >= bounds.right || y < bounds.top || y >= bounds.bottom) return null;
  return { x:x-bounds.left, y:y-bounds.top };
}

export function followForeignSession(chart: IChartApi, selection: ForeignSession, now = () => performance.now(),
  compactTouch?: { active: () => boolean; hasBar: (time: number) => boolean; clear: () => void;
    pinTap?: (time: number, y: number) => void; cancelTap?: () => void }) {
  const element = chart.chartElement();
  const scope = element.closest?.('.app-shell') ?? element;
  let input: Event | undefined;
  let touchStart: Touch | undefined;
  let heldTouch = false;
  let movedTouch = false;
  let lastTracked: { time: number; y: number } | undefined;
  let touchStartedAt = 0;
  let ignoredTouchClick = false;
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
  const clear = () => {
    selection.select(undefined);
    compactTouch?.clear();
  };
  const touch = (event: TouchEvent) => {
    input = event;
    const compact = compactTouch?.active();
    if (event.type === 'touchstart') {
      compactTouch?.cancelTap?.();
      touchStart = event.touches.length === 1 ? event.touches[0] : undefined;
      movedTouch = event.touches.length !== 1;
      heldTouch = false;
      lastTracked = undefined;
      touchStartedAt = now();
      ignoredTouchClick = movedTouch;
      if (movedTouch) clear(); // pinching navigates; it does not select a candle
      return;
    }
    if (event.type === 'touchmove') {
      const contact = event.touches[0];
      if (!heldTouch && !movedTouch && touchStart && contact &&
          Math.abs(touchStart.clientX - contact.clientX) + Math.abs(touchStart.clientY - contact.clientY) >= 5) {
        movedTouch = true; // v5's native tap-cancellation distance
        ignoredTouchClick = true;
        clear();
      }
      return;
    }
    if (event.touches.length) return;
    if (event.type === 'touchcancel' || (compact && (heldTouch || (touchStart && now() - touchStartedAt >= 250)))) {
      touchStart = undefined;
      ignoredTouchClick = true;
      clear();
      return;
    }
    if (event.type === 'touchend' && heldTouch && lastTracked && !compact) {
      // Keep the inspected overseas candle, not v5's ACTIVE drag mode. A
      // subsequent ordinary swipe must be available for native chart panning.
      ignoredTouchClick = true;
      compactTouch?.pinTap?.(lastTracked.time, lastTracked.y);
    }
    if (event.type === 'touchend' && !movedTouch && !heldTouch && touchStart &&
        typeof Element !== 'undefined' && event.target instanceof Element) {
      // A short tap (including the second of two rapid taps) selects at the
      // released coordinate. Foreign tracking drags must stay at the last
      // inspected candle, not the candle where the finger first touched.
      const pane = chart.panes().find(p => p.getHTMLElement()?.contains(event.target as Element));
      if (pane) {
        const scale = chart.timeScale();
        const plot = pane.getHTMLElement()?.querySelector(':scope > td:nth-child(2)')?.getBoundingClientRect();
        const point = releasedPlotPoint(plot, touchStart.clientX, touchStart.clientY);
        const time = point ? scale.coordinateToTime(point.x) : null;
        if (point && typeof time === 'number' && (!compactTouch || compactTouch.hasBar(time))) {
          selection.select(time);
          if (pane.paneIndex() === 0) compactTouch?.pinTap?.(time, point.y);
        } else { ignoredTouchClick = true; clear(); }
      }
    }
    touchStart = undefined;
  };
  const mouseEvents = ['mousemove', 'mouseleave'] as const;
  const touchEvents = ['touchstart', 'touchmove', 'touchend', 'touchcancel'] as const;
  for (const name of touchEvents) scope.addEventListener(name, quietTouchCompatibility, { capture: true, passive: true });
  element.addEventListener('pointermove', pointerMove, true);
  for (const name of mouseEvents) element.addEventListener(name, remember, true);
  for (const name of touchEvents) element.addEventListener(name, touch, { capture: true, passive: true });

  const click = (e: MouseEventParams) => {
    const compact = compactTouch?.active();
    // Compatibility click after a touch release is not a new selection.
    if (ignoredTouchClick && now() < touchCompatibilityUntil) return;
    if (typeof e.time === 'number' && (!compact || compactTouch?.hasBar(e.time))) selection.select(e.time);
    else if (compact) clear();
  };
  const move = (e: MouseEventParams) => {
    // A layout/series redraw may carry the previous sourceEvent, so its mere
    // presence cannot establish intent. Only accept a live native dispatch (or
    // the library's deferred long-press at the still-held finger).
    if (input && input.eventPhase !== Event.NONE) {
      if (typeof e.time === 'number') selection.select(e.time);
      else if (!input.type.startsWith('touch')) selection.select(undefined);
    } else if (touchStart && e.sourceEvent?.clientX === touchStart.clientX && e.sourceEvent.clientY === touchStart.clientY) {
      heldTouch = true;
      click(e);
    }
    if (heldTouch && e.point && typeof e.time === 'number' && e.paneIndex === 0 && compactTouch?.hasBar(e.time)) {
      lastTracked = { time: e.time, y: e.point.y };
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
