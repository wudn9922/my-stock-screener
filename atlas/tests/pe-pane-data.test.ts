import { describe, expect, it } from 'vitest';
import { alignPePane, pePaneStrokes, pePaneTimeframe, tradedPeCandles } from '../src/chart/PePaneData';
import { getMarketProfile, marketDateTime } from '../src/market-data/MarketProfile';

const tw = getMarketProfile('1240.TWO');
const us = getMarketProfile('AAPL');
const time = (date: string) => Date.parse(`${date}T00:00:00Z`) / 1000;
const unknown = { sessionForDate: () => undefined };

describe('chart historical P/E alignment', () => {
  it('uses the actual Taiwan Friday candle on daily, never the weekly starting timestamp', () => {
    const monday = marketDateTime('2026-10-05', 0, tw);
    const friday = marketDateTime('2026-10-09', 0, tw);
    const samples = [{ time: monday, pe: 21 }];
    const bars = [{ time: monday }, { time: friday }];
    expect(alignPePane(samples, bars, '1D', tw, marketDateTime('2026-10-09', 810, tw) - 1, unknown)).toEqual([]);
    expect(alignPePane(samples, bars, '1D', tw, time('2026-10-10'), unknown)).toEqual([[{ time: friday, label: '2026-10-09', value: 21 }]]);
    expect(alignPePane(samples, bars, '1W', tw, time('2026-10-10'), unknown)).toEqual([]);
    expect(alignPePane(samples, bars, '1W', tw, time('2026-10-10'), unknown, [{ time: friday }])).toEqual([[{ time: monday, label: '2026-10-09', value: 21 }]]);
  });

  it('requires a matching actual Friday daily candle and does not extrapolate holiday-shortened weeks', () => {
    const monday = time('2026-04-06');
    const thursday = time('2026-04-09');
    const friday = time('2026-04-10');
    const samples = [{ time: monday, pe: 18 }];
    expect(alignPePane(samples, [{ time: thursday }], '1D', us, time('2026-04-11'), unknown)).toEqual([]);
    const closed = { sessionForDate: (_: string, date: string) => date === '2026-04-10' ? null : { open: thursday + 48600, close: thursday + 72000, earlyClose: false } };
    expect(alignPePane(samples, [{ time: monday }, { time: friday }], '1W', us, time('2026-04-11'), closed, [{ time: friday }])).toEqual([]);
  });

  it('uses the actual exchange close, splits gaps, and rejects nonsensical multiples', () => {
    const days = ['2026-10-05', '2026-10-12', '2026-10-19', '2026-11-02'];
    const bars = days.map(date => ({ time: time(date) }));
    const samples = bars.map(({ time }, idx) => ({ time, pe: [22, null, 26, 28][idx]! }));
    const daily = bars.map(bar => ({ time: bar.time + 4 * 86_400 }));
    const result = alignPePane(samples, bars, '1W', us, time('2026-11-07'), unknown, daily);
    expect(result.map(group => group.map(point => point.value))).toEqual([[22], [26], [28]]);
    const session = { open: time('2026-11-06') + 52200, close: time('2026-11-06') + 64800, earlyClose: true };
    const calendar = { sessionForDate: () => session };
    expect(alignPePane(samples.slice(-1), bars, '1W', us, session.close - 1, calendar, daily)).toEqual([]);
    expect(alignPePane(samples.slice(-1), bars, '1W', us, session.close, calendar, daily)).toEqual([[{ time: bars[3]!.time, label: '2026-11-06', value: 28 }]]);
    expect(alignPePane([{ time: bars[3]!.time, pe: -2 }], bars, '1W', us, session.close, calendar, daily)).toEqual([]);
  });

  it('does not use synthetic, absent-volume or no-trade daily bars as weekly evidence', () => {
    const example = { time: time('2026-11-06'), open: 10, high: 11, low: 9, close: 10, volume: 400 };
    expect(tradedPeCandles([
      { ...example, noTrade: true }, { ...example, volumeUnknown: true },
      { ...example, volume: 0 }, example,
    ])).toEqual([example]);
  });

  it('draws all valid weekly stretches even past 24 gaps; only an actual singleton becomes a dot', () => {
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

  it('does not display a weekly valuation as an intraday or monthly indicator', () => {
    expect([pePaneTimeframe('5m'), pePaneTimeframe('1M'), pePaneTimeframe('1D'), pePaneTimeframe('1W')]).toEqual([false, false, true, true]);
  });
});
