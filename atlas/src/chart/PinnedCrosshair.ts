/** The cursor a long press leaves on the chart (TradingView style).
 *
 * The chart library shows its cursor only while a finger is held. On lifting it
 * the engine pins the read candle here; from then on one finger on a plot
 * drags the cursor by the distance it moves, and a tap puts it away. A second
 * finger (pinch) and the axes are left to the library. This class only turns
 * touches into those intents: the engine owns the chart. */
export const PIN_MOVE_PX = 5;
export const PIN_HOLD_MS = 450;

export interface PinSpot { x: number; y: number }
export interface PinActions {
  pinned: () => boolean;
  /** Whether a touch on this element is on a plot, not an axis or a separator. */
  onPlot: (target: EventTarget | null) => boolean;
  /** Where the cursor is, in client pixels. */
  spot: () => PinSpot | null;
  move: (spot: PinSpot) => void;
  dismiss: () => void;
}
type Finger = { identifier: number; clientX: number; clientY: number };
type TouchInput = Pick<TouchEvent, 'type' | 'target'> & { touches: ArrayLike<Finger> };
interface PinDrag { id: number; from: PinSpot; origin: PinSpot; moved: boolean }

export class PinnedCrosshairTouch {
  private drag: PinDrag | null = null;
  private hold: ReturnType<typeof setTimeout> | undefined;
  constructor(private readonly actions: PinActions) {}

  /** True when the touch belongs to the pinned cursor and must not reach the chart. */
  handle(event: TouchInput): boolean {
    if (event.type === 'touchstart') {
      this.cancel();
      if (event.touches.length !== 1 || !this.actions.pinned() || !this.actions.onPlot(event.target)) return false;
      const finger = event.touches[0]!;
      const from = { x: finger.clientX, y: finger.clientY };
      const drag: PinDrag = this.drag = { id: finger.identifier, from, origin: this.actions.spot() ?? from, moved: false };
      // Holding still asks for the cursor here, like the first long press did.
      this.hold = setTimeout(() => {
        if (this.drag !== drag || drag.moved || !this.actions.pinned()) return;
        drag.moved = true;
        drag.origin = from;
        this.actions.move(from);
      }, PIN_HOLD_MS);
      return true;
    }
    const drag = this.drag;
    if (!drag) return false;
    if (event.type === 'touchmove') {
      const finger = Array.from(event.touches).find(touch => touch.identifier === drag.id);
      if (!finger) return true;
      const dx = finger.clientX - drag.from.x, dy = finger.clientY - drag.from.y;
      if (!drag.moved && Math.abs(dx) + Math.abs(dy) < PIN_MOVE_PX) return true;
      drag.moved = true;
      if (this.actions.pinned()) this.actions.move({ x: drag.origin.x + dx, y: drag.origin.y + dy });
      return true;
    }
    this.cancel();
    if (event.type === 'touchend' && !drag.moved) this.actions.dismiss();
    return true;
  }
  cancel() {
    clearTimeout(this.hold);
    this.hold = undefined;
    this.drag = null;
  }
}
