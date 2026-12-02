import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import type { Bar, Timeframe } from '../market-data/MarketDataProvider';

export interface MaReturnExcursion {
  startTime: number;
  peakTime: number;
  returnTime: number;
  distance: number;
}

type CloseBar = Pick<Bar, 'time' | 'close'>;
type OpenExcursion = Omit<MaReturnExcursion, 'returnTime'>;

/** Every strict opposite-side run with an observed entry AND return. Equality is neutral. */
export function maReturnExcursions(
  bars: readonly CloseBar[],
  valueAt: (time: number) => number | null | undefined,
  gapBefore: ReadonlySet<number> = new Set(),
): MaReturnExcursion[] {
  const events: MaReturnExcursion[] = [];
  let side = 0;
  let open: OpenExcursion | null = null;
  for (const bar of bars) {
    if (gapBefore.has(bar.time)) { side = 0; open = null; }
    const ma = valueAt(bar.time);
    if (ma == null || !Number.isFinite(ma) || ma <= 0 || !Number.isFinite(bar.close) || bar.close <= 0) {
      side = 0; open = null;
      continue;
    }
    const distance = (bar.close / ma - 1) * 100;
    if (!Number.isFinite(distance)) { side = 0; open = null; continue; }
    const nextSide = Math.sign(bar.close - ma);
    if (nextSide === 0) continue;
    if (side !== 0 && side !== nextSide) {
      if (open) events.push({ ...open, returnTime: bar.time });
      // The return bar is also the entry of the next opposite-side run.
      open = { startTime: bar.time, peakTime: bar.time, distance };
    } else if (open && Math.abs(distance) > Math.abs(open.distance)) {
      open.peakTime = bar.time;
      open.distance = distance;
    }
    side = nextSide;
  }
  return events;
}

export interface MaReturnEvent extends MaReturnExcursion {
  indicatorId: string;
  label: string;
  color: string;
}

export function collectMaReturnEvents(
  bars: readonly CloseBar[],
  indicators: readonly IndicatorInstance[],
  symbol: string,
  timeframe: Timeframe,
  valueAt: (id: string, time: number) => number | null | undefined,
  gapBefore: ReadonlySet<number> = new Set(),
): MaReturnEvent[] {
  const active = indicators.filter(i => i.symbol === symbol && i.visible &&
    (i.type === 'SMA' || i.type === 'EMA') && (!i.scope.timeframe || i.scope.timeframe === timeframe));
  const names = active.map(i => `${i.type} ${i.period} ${i.source.toUpperCase()}`);
  return active.flatMap((i, index) => {
    const name = names[index];
    const label = names.filter(n => n === name).length > 1
      ? `${name} #${names.slice(0, index + 1).filter(n => n === name).length}` : name;
    return maReturnExcursions(bars, time => valueAt(i.id, time), gapBefore)
      .map(event => ({ ...event, indicatorId: i.id, label, color: i.color }));
  }).sort((a, b) => a.peakTime - b.peakTime);
}

export function formatMaReturnDistance(distance: number): string {
  return `${distance >= 0 ? '+' : ''}${distance.toFixed(2)}%`;
}
