import { useEffect, useRef } from 'react';

type Panel = {
  /** The panel and the button that opens it. */
  parts: () => readonly (Element | null | undefined)[];
  close: () => void;
  /** The panel takes room in the page: close once the tap is over, so the tapped button does not move away from the finger. */
  inFlow?: boolean;
};

const panels = new Set<Panel>();
const PRESS = ['pointerdown', 'pointermove', 'pointerup', 'pointercancel', 'touchstart', 'touchmove', 'touchend', 'touchcancel',
  'mousedown', 'mousemove', 'mouseup', 'click', 'dblclick'] as const;
const CONTROL = 'button,a[href],input,select,textarea,label,summary,[role="button"]';
let endPress: (() => void) | null = null;

const holds = (panel: Panel, node: Node) => panel.parts().some(part => part?.contains(node));
/** A modal opened over or from the panel belongs to neither side: using it leaves the panel as it was. */
const under = (panel: Panel, modal: Element | null) => !!modal && !panel.parts().some(part => part && modal.contains(part));
const closeAll = (list: readonly Panel[]) => { for (const panel of list) if (panels.has(panel)) panel.close(); };

/** The press that closes a panel over the chart does nothing else there: no drawing picked, no cursor moved, no pan. */
function swallow(plot: Element, done: () => void) {
  let timer = 0;
  const finish = () => {
    window.clearTimeout(timer);
    for (const type of PRESS) window.removeEventListener(type, stop, true);
    if (endPress === finish) endPress = null;
    done();
  };
  function stop(event: Event) {
    if (event.type === 'pointerdown' && (event as PointerEvent).isPrimary !== false) { finish(); return; }
    if (!(event.target instanceof Node) || !plot.contains(event.target)) return;
    event.stopImmediatePropagation();
    // Without its compatibility mouse events, a finished touch cannot reach the chart as a click.
    if (event.type === 'touchend' && event.cancelable) event.preventDefault();
    if (event.type === 'click' || event.type === 'pointercancel') finish();
    else if (event.type === 'pointerup') { window.clearTimeout(timer); timer = window.setTimeout(finish, 400); }
  }
  for (const type of PRESS) window.addEventListener(type, stop, { capture: true, passive: false });
  endPress = finish;
}

/** Closes panels after an ordinary tap has acted; a scroll or a drag leaves them open. */
function afterTap(down: PointerEvent, list: readonly Panel[]) {
  let timer = 0;
  const end = () => {
    window.clearTimeout(timer);
    window.removeEventListener('pointerup', up, true);
    window.removeEventListener('pointercancel', end, true);
    window.removeEventListener('click', tapped, true);
    if (endPress === end) endPress = null;
  };
  const close = () => { end(); closeAll(list); };
  function tapped() { window.clearTimeout(timer); timer = window.setTimeout(close, 0); }
  function up(event: PointerEvent) {
    if (Math.hypot(event.clientX - down.clientX, event.clientY - down.clientY) > 10) end();
    // iOS sends no click for a tap on plain text or empty space.
    else timer = window.setTimeout(close, 100);
  }
  window.addEventListener('pointerup', up, true);
  window.addEventListener('pointercancel', end, true);
  window.addEventListener('click', tapped, true);
  endPress = end;
}

function press(event: PointerEvent) {
  const target = event.target;
  if (event.isPrimary === false || !(target instanceof Element)) return;
  endPress?.();
  const modal = target.closest('dialog,[aria-modal="true"]');
  const outside = [...panels].filter(panel => !holds(panel, target) && !under(panel, modal));
  if (!outside.length) return;
  const later = outside.filter(panel => panel.inFlow);
  const plot = target.closest(CONTROL) ? null : target.closest('.chart-plot-frame');
  if (plot) {
    event.stopImmediatePropagation();
    swallow(plot, () => closeAll(later));
  } else if (later.length) afterTap(event, later);
  closeAll(outside.filter(panel => !panel.inFlow));
}

function escape(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.defaultPrevented) return;
  const panel = [...panels].at(-1);
  if (!panel || [...document.querySelectorAll('dialog[open],[aria-modal="true"]')].some(modal => under(panel, modal))) return;
  // One Escape closes one thing: the panel, not also the full-screen chart or the chosen drawing tool.
  event.preventDefault();
  event.stopPropagation();
  panel.close();
}

/** Every opened panel on the site closes the same way: its own button, a tap anywhere else, or Escape. */
export function dismissOutside(panel: Panel) {
  if (!panels.size) {
    document.addEventListener('pointerdown', press, true);
    document.addEventListener('keydown', escape, true);
  }
  panels.add(panel);
  return () => {
    if (!panels.delete(panel) || panels.size) return;
    document.removeEventListener('pointerdown', press, true);
    document.removeEventListener('keydown', escape, true);
  };
}

export function useDismissOutside(open: boolean, parts: Panel['parts'], close: () => void, inFlow = false) {
  const latest = useRef({ parts, close });
  useEffect(() => { latest.current = { parts, close }; });
  useEffect(() => open ? dismissOutside({ parts: () => latest.current.parts(), close: () => latest.current.close(), inFlow }) : undefined, [open, inFlow]);
}
