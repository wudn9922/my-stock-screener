import { describe, expect, it } from 'vitest';
import { peObservationTime, pePaneSegments, pePaneStrokes, pePaneTimeframe, tradedPeCandles } from '../src/chart/PePaneData';
import { getMarketProfile, marketDateTime } from '../src/market-data/MarketProfile';
import { peAtPrices } from '../src/fundamentals/peRiver';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';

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

  it('does not display the P/E pane on intraday charts', () => {
    expect([pePaneTimeframe('5m'), pePaneTimeframe('1H'), pePaneTimeframe('1D'), pePaneTimeframe('1W'), pePaneTimeframe('1M')]).toEqual([false, false, true, true, true]);
  });

  it('observes a monthly close at the month\'s last trading close, never after the data date', () => {
    const calendar = (sessions: Record<string, number | null>) => ({
      sessionForDate: (_: string, day: string) => {
        const close = sessions[day];
        return close === undefined ? undefined : close === null ? null : { open: close - 1, close, earlyClose: false };
      },
    });
    // 2026-02-27 (Friday) was a Taiwan holiday and 2026-05-31 a Sunday.
    const february = marketDateTime('2026-02-01', 0, tw);
    expect(peObservationTime(february, '1M', tw, Infinity)).toBe(marketDateTime('2026-02-27', 810, tw));
    expect(peObservationTime(february, '1M', tw, Infinity, calendar({ '2026-02-27': null }))).toBe(marketDateTime('2026-02-26', 810, tw));
    expect(peObservationTime(marketDateTime('2026-05-01', 0, tw), '1M', tw, Infinity)).toBe(marketDateTime('2026-05-29', 810, tw));
    expect(peObservationTime(marketDateTime('2025-12-01', 0, tw), '1M', tw, Infinity)).toBe(marketDateTime('2025-12-31', 810, tw));
    const now = marketDateTime('2026-02-10', 600, tw);
    expect(peObservationTime(february, '1M', tw, now)).toBe(now);
    // US: a verified (early) close is used as is; without one, the bound stays before the last two weekdays end.
    const close = Date.parse('2026-05-29T17:00:00Z') / 1000;
    expect(peObservationTime(time('2026-05-01'), '1M', us, Infinity, calendar({ '2026-05-29': close }))).toBe(close);
    expect(peObservationTime(time('2026-05-01'), '1M', us, Infinity)).toBe(time('2026-05-28'));
    expect(peObservationTime(NaN, '1M', tw, Infinity)).toBeNaN();
  });

  it('gives a month only the EPS published by its close, and a gap while the EPS is a loss', () => {
    const parsed = parseFinancials({
      version: 1, symbol: '1240.TWO', market: 'TW', currency: 'TWD', split: { adjusted: false, events: [] },
      annual: { end: [], fy: [], fq: [], values: {} },
      // Usable from: Q4 on 2024-03-31 (a Sunday, after March's last close), Q1 on 05-15, Q2 on 08-29.
      quarterly: { end: ['2022-12-31', '2023-03-31', '2023-06-30', '2023-09-30', '2023-12-31', '2024-03-31', '2024-06-30'],
        fy: [2022, 2023, 2023, 2023, 2023, 2024, 2024], fq: [4, 1, 2, 3, 4, 1, 2], values: { epsDiluted: [10, 10, 10, 10, 50, -200, 320] } },
    });
    if (parsed.status !== 'ok') throw new Error(parsed.status);
    const months = ['2024-02', '2024-03', '2024-04', '2024-05', '2024-06', '2024-07', '2024-08'];
    const prices = months.map(month => {
      const start = marketDateTime(month + '-01', 0, tw);
      return { time: start, close: 400, observedAt: peObservationTime(start, '1M', tw, Infinity) };
    });
    const series = peAtPrices(parsed.data, prices, 'split-adjusted');
    if (series.status !== 'ok') throw new Error(series.message);
    // TTM 40 through March, 80 in April, a loss for three months, then 180.
    expect(series.points.map(point => point.pe)).toEqual([10, 10, 5, null, null, null, 400 / 180]);
    expect(pePaneSegments(series.points, '1M', tw).map(run => run.map(point => point.label)))
      .toEqual([['2024-02 當月', '2024-03 當月', '2024-04 當月'], ['2024-08 當月']]);
  });
});
