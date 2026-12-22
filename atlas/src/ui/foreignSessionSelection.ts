import type { IChartApi } from 'lightweight-charts';

/** The candle the reader is inspecting (crosshair held or hovered), shared by
 * the price legend and the foreign-flow / P/E panes, outside React. Undefined
 * means "latest": ChartEngine clears it whenever the crosshair goes away. */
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
