/** TradingView-style inspection policy, shared by every candle chart.
 *
 * - A mouse (or pen) hovers: the crosshair follows it and leaving restores the latest candle.
 * - A finger's long press starts the chart library's tracking mode and a drag
 *   moves the cursor. Lifting the finger pins it (see PinnedCrosshair) until a
 *   tap on the chart. A quick tap, swipe or pinch never leaves a cursor behind.
 *
 * Mobile browsers also emit compatibility mouse events after a touch (and
 * WebKit may replay them when the page moves under its virtual cursor). Those
 * are not a hovering mouse, so a cursor that appears without a finger down,
 * a pin or a real mouse is treated as stray and removed. */
export const TOUCH_MOUSE_QUIET_MS = 1000;

type TouchLike = { type: string; touches: { length: number } };
type PointerLike = { type: string; pointerType?: string; sourceCapabilities?: { firesTouchEvents?: boolean } | null };

export class PressInspectionGate {
  private contacts = 0;
  private lastTouch = -Infinity;
  private hovering = false;
  constructor(private readonly now: () => number = () => performance.now()) {}
  /** Any touch event on the chart: the number of fingers still down. */
  touch(event: TouchLike) {
    this.contacts = event.touches.length;
    this.lastTouch = this.now();
    this.hovering = false;
  }
  /** pointermove/pointerdown/mousemove on the chart. */
  pointer(event: PointerLike) {
    const type = event.pointerType ?? (event.type.startsWith('mouse') ? 'mouse' : '');
    if (type === 'touch') {
      this.hovering = false;
      return;
    }
    if (type !== 'mouse' && type !== 'pen') return;
    if (event.sourceCapabilities?.firesTouchEvents) return;
    if (this.now() - this.lastTouch < TOUCH_MOUSE_QUIET_MS) return;
    this.hovering = true;
  }
  /** The pointer left the chart; a later stationary repaint is not a hover. */
  leave() { this.hovering = false; }
  /** A finger is currently on the chart. */
  get pressed() { return this.contacts > 0; }
  /** A real mouse or pen is over the chart. */
  get hovers() { return this.hovering; }
  /** Whether a visible crosshair is backed by a real input right now. */
  allows() { return this.contacts > 0 || this.hovering; }
}
