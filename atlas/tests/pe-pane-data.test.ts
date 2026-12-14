import { describe, expect, it } from 'vitest';
import { peObservationTime, pePaneSegments, pePaneStrokes, pePaneTimeframe, tradedPeCandles } from '../src/chart/PePaneData';
import { getMarketProfile, marketDateTime } from '../src/market-data/MarketProfile';

const tw = getMarketProfile('1240.TWO');
const us = getMarketProfile('AAPL');
const time = (date: string) => Date.parse(`${date}T00:00:00Z`) / 1000;

describe('chart historical P/E pane', () => {
  it('observes a daily close at that session\'s close and a weekly close at the week\'s end, never after the data date', () => {
    const monday = marketDateTime('2026-10-05', 0, tw);
    const friday = marketDateTime('2026-10-09', 0, tw);
    const fridayClose = marketDateTime('2026-10-09', 810, tw);
    expect(peObservationTime(friday, '1D', tw, Infinity)).toBe(fridayClose);
    expect(peObservationTime(monday, '1W', tw, Infinity)).toBe(fridayClose);
    expect(peObservationTime(monday, '1W', tw, fridayClose - 60)).toBe(fridayClose - 60);
  });

  it('keeps one line across holidays and missing days, and breaks only where the P/E is not meaningful', () => {
    const days = ['2026-02-10', '2026-02-11', '2026-02-23', '2026-02-24', '2026-02-25', '2026-02-26', '2026-03-02'];
    const points = days.map((date, idx) => ({ time: marketDateTime(date, 0, tw), pe: [20, 21, 22, null, 23, -1, 24][idx]! }));
    const segments = pePaneSegments(points, '1D', tw);
    expect(segments.map(segment => segment.map(point => point.value))).toEqual([[20, 21, 22], [23], [24]]);
    expect(segments[0]![2]).toEqual({ time: points[2]!.time, value: 22, label: '2026-02-23' });
    expect(pePaneSegments([{ time: marketDateTime('2026-10-05', 0, tw), pe: 18 }], '1W', tw))
      .toEqual([[{ time: marketDateTime('2026-10-05', 0, tw), value: 18, label: '2026-10-05 當週' }]]);
    expect(pePaneSegments([{ time: time('2026-04-06'), pe: Number.NaN }], '1D', us)).toEqual([]);
  });

  it('does not treat synthetic, absent-volume or no-trade bars as closes', () => {
    const example = { time: time('2026-11-06'), open: 10, high: 11, low: 9, close: 10, volume: 400 };
    expect(tradedPeCandles([
      { ...example, noTrade: true }, { ...example, volumeUnknown: true },
      { ...example, volume: 0 }, example,
    ])).toEqual([example]);
  });

  it('draws every valid stretch; only an actual singleton becomes a dot', () => {
    const point = (n: number) => ({ time: n * 604800, value: n + 1, label: String(n) });
    const runs = Array.from({ length: 27 }, (_, i) => [point(i * 3), point(i * 3 + 1)]);
    runs.splice(1, 0, [point(2)]);
    const { line, isolated } = pePaneStrokes(runs);
    expect(isolated).toEqual([{ time: point(2).time, value: 3 }]);
    expect(line).toHaveLength(54);
    expect(line.map(p => p.time)).toEqual(runs.filter(s => s.length > 1).flat().map(p => p.time));
    for (let i = 0; i < 27; i++) {
      expect(line[2 * i]).toEqual({ time: point(3 * i).time, value: point(3 * i).value });
      expect(line[2 * i + 1]).toEqual({ time: point(3 * i + 1).time, value: point(3 * i + 1).value, color: 'transparent' });
    }
    expect(pePaneStrokes([])).toEqual({ line: [], isolated: [] });
  });

  it('does not display the P/E pane on intraday or monthly charts', () => {
    expect([pePaneTimeframe('5m'), pePaneTimeframe('1M'), pePaneTimeframe('1D'), pePaneTimeframe('1W')]).toEqual([false, false, true, true]);
  });
});
