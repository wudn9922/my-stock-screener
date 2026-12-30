import type { IChartApi, UTCTimestamp } from "lightweight-charts";
import {
  calendarDate,
  calendarPeriodStart,
  type MarketProfile,
} from "../market-data/MarketProfile";
import type {
  CorporateEvent,
  Timeframe,
} from "../market-data/MarketDataProvider";
import { formatPrice } from "../ui/format";
import { dismissOutside } from "../ui/dismissOutside";
import "./corporateEventRail.css";

export type ChartAction = Pick<
  CorporateEvent,
  "type" | "time" | "value" | "currency"
> & Partial<Pick<CorporateEvent, "symbol">>;
export function locateCorporateEvents(
  events: readonly ChartAction[],
  bars: readonly { time: number }[],
  tf: Timeframe,
  market: MarketProfile,
) {
  const key = (time: number) =>
    tf === "1W" || tf === "1M"
      ? calendarPeriodStart(time, tf, market)
      : calendarDate(time, market);
  const firstBar = new Map<string | number, number>();
  for (const bar of bars) {
    const period = key(bar.time);
    if (!firstBar.has(period)) firstBar.set(period, bar.time);
  }
  return events.flatMap((event) => {
    const time = firstBar.get(key(event.time));
    return time === undefined
      ? []
      : [{ time, event, date: calendarDate(event.time, market) }];
  });
}
type Located = { x: number; event: ChartAction };
type Group = {
  x: number;
  entries: ChartAction[];
  width: number;
  mode: "full" | "short" | "dot";
};
const TARGET = 26;

/** CSS-pixel layout: one finger target per cluster, without throwing away any source events. */
export function eventGroups(locations: Located[], width: number, compact = false): Group[] {
  if (width < TARGET) return [];
  const groups: Group[] = [];
  for (const item of locations
    .filter(({ x }) => x >= 0 && x <= width)
    .sort((a, b) => a.x - b.x || a.event.time - b.event.time)) {
    const x = Math.max(TARGET / 2, Math.min(width - TARGET / 2, item.x));
    const last = groups.at(-1);
    if (last && x - last.x < TARGET + 2) last.entries.push(item.event);
    else groups.push({ x, entries: [item.event], width: 0, mode: "dot" });
  }
  if (compact) return groups.map(group => ({ ...group, mode: "dot", width: TARGET }));
  for (const [i, group] of groups.entries()) {
    const left = groups[i - 1],
      right = groups[i + 1];
    group.width = Math.min(
      120,
      left ? group.x - left.x - 2 : 2 * group.x,
      right ? right.x - group.x - 2 : 2 * (width - group.x),
    );
    group.mode =
      group.width >= 80 ? "full" : group.width >= 42 ? "short" : "dot";
  }
  const first = groups[0];
  if (first && first.entries.length === 1 && first.x < 30 && first.mode !== "full") {
    const next = groups[1];
    const room = next ? next.x - next.width / 2 - 2 : width;
    if (room >= 42) {
      first.width = Math.min(room, 80);
      first.x = first.width / 2;
      first.mode = first.width >= 80 ? "full" : "short";
    }
  }
  const last = groups.at(-1);
  if (last && last.mode !== "full") {
    const previous = groups.at(-2);
    const leftEdge = previous ? previous.x + previous.width / 2 + 2 : 0;
    // Right-align the last label when its date is against the edge. Its
    // accessible text still exposes the exact date and full amount.
    const room = width - leftEdge;
    if (room >= 42 && width - last.x < 30) {
      last.width = Math.min(room, 80);
      last.x = width - last.width / 2;
      last.mode = last.width >= 80 ? "full" : "short";
    }
  }
  return groups;
}
const fraction = (maximumFractionDigits: number) =>
  new Intl.NumberFormat("zh-TW", { maximumFractionDigits, useGrouping: false });
const dividendShortNumber = new Intl.NumberFormat("zh-TW", { maximumFractionDigits: 2 });
const splitNumber = fraction(2);
const allocationNumber = fraction(1);

/** Presentation only: preserve the provider's split action and exact ratio for price math. */
export function corporateEventLabel(event: ChartAction, mode: "full" | "short" = "full") {
  if (event.type === "dividend") {
    return mode === "short"
      ? "息 " + dividendShortNumber.format(event.value)
      : "除息 " + formatPrice(event.value, 2);
  }
  // A reverse split has a ratio below one; it must remain a split.
  if (/\.(TW|TWO)$/i.test(event.symbol ?? "") && event.value > 1 && event.value < 1.5) {
    const sharePct = allocationNumber.format((event.value - 1) * 100) + "%";
    return mode === "short" ? "權 " + sharePct : "除權 配股約 " + sharePct;
  }
  const ratio = splitNumber.format(event.value);
  return (mode === "short" ? "拆 ×" : "分割 ×") + (ratio === "0" && event.value > 0 ? "<0.01" : ratio);
}

function label(group: Group) {
  if (group.mode === "dot") return "";
  if (group.entries.length > 1) return `${group.entries.length} 筆`;
  return corporateEventLabel(group.entries[0]!, group.mode);
}
function detail(event: ChartAction, date: string) {
  // Source timestamps, not the date of the enclosing monthly candle / first marker in a cluster.
  return (
    date.replaceAll("-", "/") + " " + corporateEventLabel(event) +
    (event.currency && event.type === "dividend" ? " " + event.currency : "")
  );
}

/** Overlay the bottom of the actual price pane, never the time axis or a separate volume/foreign pane. */
export class CorporateEventRail {
  private readonly rail = document.createElement("div");
  private readonly buttons = new Map<string, HTMLButtonElement>();
  private readonly tip = document.createElement("div");
  private pinned: HTMLButtonElement | null = null;
  private release: (() => void) | null = null;
  private frame = 0;
  private observer?: ResizeObserver;
  private items: ReturnType<typeof locateCorporateEvents> = [];
  private dates = new Map<number, string>();
  constructor(
    private chart: IChartApi,
    host: HTMLElement,
    private compactRail = () => false,
  ) {
    this.rail.className = "corporate-event-rail";
    this.rail.setAttribute("role", "group");
    this.rail.setAttribute("aria-label", "除息與分割事件時間軸");
    this.rail.hidden = true;
    this.tip.className = "corporate-event-detail";
    this.tip.setAttribute("role", "status");
    this.tip.hidden = true;
    this.rail.append(this.tip);
    // Keep controls in the plot but outside the chart input target: native pan /
    // drawing handlers use pointer capture and must never intercept a marker.
    if (host.parentElement?.classList.contains('chart-plot-frame')) host.after(this.rail);
    else host.append(this.rail);
    const pane = chart.panes()[0]?.getHTMLElement();
    if (pane && typeof ResizeObserver === 'function') {
      this.observer = new ResizeObserver(this.schedule);
      this.observer.observe(pane);
    }
    this.chart.timeScale().subscribeVisibleLogicalRangeChange(this.schedule);
    this.chart.timeScale().subscribeSizeChange(this.schedule);
    this.rail.addEventListener("keydown", this.keydown);
  }
  set(items: ReturnType<typeof locateCorporateEvents>) {
    this.items = items;
    this.dates = new Map(items.map((item) => [item.event.time, item.date]));
    this.close();
    if (!items.length) this.rail.hidden = true;
    this.schedule();
  }
  private schedule = () => {
    if (!this.frame)
      this.frame = requestAnimationFrame(() => {
        this.frame = 0;
        this.paint();
      });
  };
  private keydown = (event: KeyboardEvent) => {
    if (event.key === "Escape") this.close();
  };
  private close = () => {
    this.release?.();
    this.release = null;
    this.pinned = null;
    this.tip.hidden = true;
  };
  private pin(button: HTMLButtonElement) {
    this.pinned = button;
    // iOS never focuses a tapped button, so losing focus cannot be what closes this.
    this.release ??= dismissOutside({ parts: () => [this.rail], close: this.close });
    this.describe(button);
  }
  private describe(button: HTMLButtonElement) {
    // If the attribution displaced this marker upwards, keep its detail above
    // the touch target too. Hover-to-open must not steal the subsequent click.
    this.tip.style.bottom = TARGET + Math.max(0, -parseFloat(button.style.top || '0')) + 'px';
    this.tip.textContent = button.getAttribute("aria-label");
    this.tip.hidden = false;
  }
  private paint() {
    const scale = this.chart.timeScale();
    this.rail.toggleAttribute("data-compact", this.compactRail());
    const groups = eventGroups(
      this.items.flatMap(({ time, event }) => {
        const x = scale.timeToCoordinate(time as UTCTimestamp);
        return x === null ? [] : [{ x, event }];
      }),
      scale.width(),
      this.compactRail(),
    );
    this.rail.hidden = !groups.length;
    this.rail.style.top = Math.max(0, (this.chart.panes()[0]?.getHeight() ?? 0) - TARGET) + 'px';
    const box = this.rail.getBoundingClientRect();
    // Attribution remains clickable; lift individual markers that would otherwise
    // sit under its native link. Neither the plot nor the time axis loses a row.
    const logo = this.rail.parentElement?.querySelector('#tv-attr-logo')?.getBoundingClientRect();
    const retained = new Set<string>();
    for (const group of groups) {
      const first = group.entries[0]!;
      const key = first.time + ":" + first.type;
      retained.add(key);
      let button = this.buttons.get(key);
      if (!button) {
        const b = document.createElement("button");
        b.type = "button";
        b.append(document.createElement("i"), document.createElement("span"));
        b.onpointerenter = (e) => {
          if (!this.compactRail() && !this.pinned && e.pointerType === "mouse") this.describe(b);
        };
        b.onpointerleave = () => {
          if (!this.pinned && document.activeElement !== b)
            this.tip.hidden = true;
        };
        b.onfocus = () => { if (!this.compactRail()) this.describe(b); };
        b.onblur = (e) => {
          // Pressing the pinned note itself moves focus to no control: that must not close it.
          const next = e.relatedTarget;
          if (this.pinned && (!(next instanceof Node) || next.contains(this.rail))) return;
          this.close();
        };
        b.onclick = () => {
          if (this.pinned === b) this.close();
          else this.pin(b);
        };
        this.buttons.set(key, b);
        this.rail.append(b);
        button = b;
      }
      const x = this.chart.priceScale("left").width() + group.x;
      button.style.left = x + "px";
      const overlapsLogo = logo && logo.right > box.left + x - group.width / 2 && logo.left < box.left + x + group.width / 2 &&
        logo.bottom > box.top && logo.top < box.top + TARGET;
      button.style.top = overlapsLogo ? Math.min(0, logo.top - box.top - TARGET - 2) + 'px' : '0px';
      button.style.width = group.width + "px";
      button.dataset.density = group.mode;
      button.lastElementChild!.textContent = label(group);
      button.setAttribute(
        "aria-label",
        group.entries
          .map((event) => detail(event, this.dates.get(event.time)!))
          .join("；"),
      );
      if (this.pinned === button) this.describe(button);
    }
    for (const [key, b] of this.buttons)
      if (!retained.has(key)) {
        if (
          b === this.pinned ||
          document.activeElement === b ||
          b.matches(":hover")
        )
          this.close();
        b.remove();
        this.buttons.delete(key);
      }
  }
  destroy() {
    this.close();
    this.observer?.disconnect();
    cancelAnimationFrame(this.frame);
    this.chart.timeScale().unsubscribeVisibleLogicalRangeChange(this.schedule);
    this.chart.timeScale().unsubscribeSizeChange(this.schedule);
    this.rail.remove();
  }
}
