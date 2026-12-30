import { dismissOutside } from '../ui/dismissOutside';

/** Keep whole indicator values on screen. Additional configured studies are
 * available through an explicit +N, never a severed number or ellipsis. */
export function fitInspectionChips(strip: HTMLElement) {
  const more = strip.querySelector<HTMLButtonElement>('.inspection-more');
  if (!more) return;
  const rows = Array.from(strip.children).filter((el): el is HTMLElement => el instanceof HTMLElement && el !== more);
  for (const row of rows) row.removeAttribute('data-inspection-folded');
  strip.removeAttribute('data-short-labels');
  more.hidden = true;
  // Phone Taiwan intraday charts flow the strip inline after the price, where it
  // has no width of its own; the legend box is then what a long value overflows.
  const box = strip.clientWidth < 1 && strip.parentElement ? strip.parentElement : strip;
  if (box.clientWidth < 1) return;
  // On a phone the legend flows inline. A third wrapped row is not horizontal
  // overflow. Reserve two readable rows for the full Taiwan weighted-index
  // label, preferring a normal wrap before ever moving a study into +N.
  const overlay = strip.parentElement, weighted = overlay?.hasAttribute('data-index-day') &&
    !!strip.querySelector('[data-indicator-volume-label="true"]') && getComputedStyle(strip).display === 'inline';
  const legendLine = weighted && overlay ? parseFloat(getComputedStyle(overlay).getPropertyValue('--legend-line')) : 0;
  const tall = () => {
    if (!legendLine || !overlay) return false;
    const top = overlay.getBoundingClientRect().top;
    const bottom = Math.max(...[...rows,more].map(el => el.getBoundingClientRect().bottom));
    return bottom - top > legendLine * 2 + 4;
  };
  if (box.scrollWidth <= box.clientWidth + 1 && !tall()) return;
  strip.setAttribute('data-short-labels', '');
  if (box.scrollWidth <= box.clientWidth + 1 && !tall()) return;
  const order = rows.sort((a,b) => Number(b.matches('.mexc-inspect-volume') || !!b.querySelector('[data-volume-average]')) - Number(a.matches('.mexc-inspect-volume') || !!a.querySelector('[data-volume-average]')));
  const gap = parseFloat(getComputedStyle(strip).columnGap) || 0;
  const overWidth = box.scrollWidth > box.clientWidth + 1;
  more.textContent = '+' + rows.length; more.hidden = false;
  let available = overWidth ? box.clientWidth - more.offsetWidth - gap : Infinity;
  const hidden: string[] = [];
  const widths = order.map(row => row.getBoundingClientRect().width);
  order.forEach((row,i) => {
    if (widths[i]! <= available + .5) available -= widths[i]! + gap;
    else {
      const values = Array.from(row.querySelectorAll<HTMLElement>('.indicator-name,[data-indicator-value],[data-volume-value],[data-volume-average]'))
        .map(el => el.title || el.textContent);
      hidden.push(values.length ? values.join(' ') : row.title || row.textContent || '');
      row.setAttribute('data-inspection-folded', '');
    }
  });
  // Use the existing keyboard/touch details rather than clipping text or
  // dropping numeric values. The volume and its average have priority.
  if (weighted) for (const row of [...order].reverse()) {
    if (!tall()) break;
    if (row.hasAttribute('data-inspection-folded') || row.querySelector('[data-volume-average]')) continue;
    const fields = Array.from(row.querySelectorAll<HTMLElement>('.indicator-name,[data-indicator-value]'));
    hidden.push(fields.map(el => el.title || el.textContent).join(' ') || row.title || row.textContent || '');
    row.setAttribute('data-inspection-folded', '');
    more.textContent = '+' + hidden.length;
  }
  more.hidden = !hidden.length;
  more.textContent = '+' + hidden.length;
  more.title = hidden.join('；');
  more.setAttribute('aria-label', `查看另外 ${hidden.length} 個指標：${more.title}`);
}

const hit = (box: DOMRect,x: number,y: number) => box.width > 0 && x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;

/** Keep the readout transparent to chart gestures. Mirror a hovered field's
 * exact title to the event-receiving canvas; long-press the same field to read
 * it on touch devices, which don't expose native hover titles. */
export function bindInspectionDetails(host: HTMLElement, header: HTMLElement) {
  const idle = { clear: () => {}, dispose: () => {} };
  const frame = host.parentElement;
  if (!frame?.classList.contains('chart-plot-frame')) return idle;
  const overlay = header.closest<HTMLElement>('.chart-overlay');
  if (!overlay) return idle;
  let hold: ReturnType<typeof setTimeout> | undefined;
  let start: { x: number; y: number; field: HTMLElement; more: boolean; pointer: number } | null = null;
  let detail: HTMLElement | null = null;
  let titled: HTMLElement | null = null;
  const clearTitle = () => { if (titled) titled.removeAttribute('title'); titled = null; };
  let release: (() => void) | undefined;
  const dismiss = () => { detail?.remove(); detail = null; release?.(); release = undefined; };
  const cancel = () => { clearTimeout(hold); hold = undefined; start = null; };
  // A tooltip/list and a pending long press belong to the current inspection,
  // even though the accessible detail is mounted beside the plot overlay.
  const clear = () => { cancel(); clearTitle(); dismiss(); };
  const show = (text: string) => {
    dismiss();
    if (!text || !host.hasAttribute('data-has-bars')) return;
    detail = document.createElement('output');
    detail.className = 'inspection-field-detail'; detail.setAttribute('role','status');
    detail.textContent = text;
    frame.append(detail);
    // A press inside the frame is handled below, where it may open another field.
    release = dismissOutside({ parts: () => [frame], close: dismiss });
  };
  const field = (event: PointerEvent) => {
    // The legend is always shown over the price pane, not only while inspecting.
    if (!host.hasAttribute('data-has-bars')) return null;
    const {clientX:x,clientY:y} = event;
    if (!hit(overlay.getBoundingClientRect(),x,y)) return null;
    // More-specific titles take priority over the full header's two-row box.
    for (const selector of ['.inspection-more:not([hidden])','[data-volume-value][title],[data-volume-average][title],[data-indicator-value][title],.mexc-inspect-volume[title],.mexc-inspect-ma[title]', '.inspection-candle-note[title]']) {
      const target = Array.from(overlay.querySelectorAll<HTMLElement>(selector)).find(el => hit(el.getBoundingClientRect(),x,y));
      if (target) return target;
    }
    return null;
  };
  const down = (e: PointerEvent) => {
    cancel(); dismiss();
    const el = field(e); if (!el) return;
    start = {x:e.clientX,y:e.clientY,field:el,more:el.classList.contains('inspection-more'),pointer:e.pointerId};
    // Read the title when the hold completes: holding the chart also moves the
    // legend to the held candle, and the detail must describe the same candle.
    if (e.pointerType !== 'mouse') hold = setTimeout(() => { if (start) show(start.field.title); },500);
  };
  const move = (e: PointerEvent) => {
    if (start && (e.pointerId !== start.pointer || Math.hypot(e.clientX-start.x,e.clientY-start.y) > 7)) cancel();
    if (e.pointerType !== 'mouse') return;
    const exact = field(e)?.title;
    if (e.target instanceof HTMLElement && exact) {
      if (titled !== e.target) clearTitle();
      titled = e.target;
      if (titled.title !== exact) titled.title = exact;
    } else clearTitle();
  };
  const up = (e: PointerEvent) => {
    if (start?.more && e.pointerId === start.pointer) show(start.field.title);
    cancel();
  };
  const keyboard = (e: KeyboardEvent) => {
    if (e.key === 'Escape') dismiss();
    if ((e.key === 'Enter' || e.key === ' ') && e.target instanceof HTMLElement && e.target.matches('.inspection-more')) {
      e.preventDefault(); show(e.target.title);
    }
  };
  frame.addEventListener('pointerdown',down,true);
  frame.addEventListener('pointermove',move,true);
  window.addEventListener('pointerup',up,true);
  window.addEventListener('pointercancel',cancel,true);
  frame.addEventListener('pointerleave',clearTitle);
  frame.addEventListener('keydown',keyboard);
  const dispose = () => {
    clear();
    frame.removeEventListener('pointerdown',down,true); frame.removeEventListener('pointermove',move,true);
    window.removeEventListener('pointerup',up,true); window.removeEventListener('pointercancel',cancel,true);
    frame.removeEventListener('pointerleave',clearTitle); frame.removeEventListener('keydown',keyboard);
  };
  return { clear, dispose };
}
