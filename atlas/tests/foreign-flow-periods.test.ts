import { describe, expect, it } from 'vitest';
import { flowPaneTimeframe, flowPeriodStart, foreignFlowPoints } from '../src/chart/ForeignFlowPeriods';
import type { Bar } from '../src/market-data/MarketDataProvider';
import { calendarPeriodStart, getMarketProfile, marketDateTime, sessionDate } from '../src/market-data/MarketProfile';
import { aggregateBars } from '../src/market-data/StaticSeriesProvider';
import { ownershipSegments } from '../src/ui/ForeignOwnershipTrend';

const symbol = '2330.TW';
const tw = getMarketProfile(symbol);
// 2025-12-25 and 2026-01-01 fell on Thursdays; Lunar New Year closed 2026-02-12 through 2026-02-20.
const holidays = new Set(['2025-12-25', '2026-01-01', '2026-02-12', '2026-02-13', '2026-02-16', '2026-02-17', '2026-02-18', '2026-02-19', '2026-02-20', '2026-02-27']);
const closed = (day: string) => holidays.has(day);
function sessions(from: string, to: string, skip: readonly string[] = []) {
  const days: string[] = [];
  for (let ms = Date.parse(from); ms <= Date.parse(to); ms += 86_400_000) {
    const date = new Date(ms), day = date.toISOString().slice(0, 10);
    if (date.getUTCDay() % 6 && !closed(day) && !skip.includes(day)) days.push(day);
  }
  return days;
}
// The real candle builder, fed with one 09:00 daily candle per session.
const candles = (days: readonly string[], timeframe: '1W' | '1M', code = symbol) => aggregateBars(days.map((day): Bar =>
  ({ time: marketDateTime(day, 540, tw), open: 1, high: 1, low: 1, close: 1, volume: 1000 })), timeframe, getMarketProfile(code));
const flows = (days: readonly string[], net: (index: number) => number = () => 1000) => new Map(days.map((day, i) => [day, net(i)]));
const read = (points: ReturnType<typeof foreignFlowPoints>) => points.map(({ label, value, note }) => [label, value, note]);

describe('foreign flow on weekly and monthly candles', () => {
  it('is offered on daily, weekly and monthly charts only', () => {
    expect((['5m', '15m', '30m', '1H', '4H', '1D', '1W', '1M'] as const).filter(flowPaneTimeframe)).toEqual(['1D', '1W', '1M']);
  });

  it('maps every calendar day to the timestamp the app gives its week and month candle', () => {
    for (let ms = Date.parse('2024-12-01'); ms <= Date.parse('2027-01-31'); ms += 86_400_000) {
      const day = new Date(ms).toISOString().slice(0, 10);
      for (const timeframe of ['1W', '1M'] as const)
        expect(marketDateTime(flowPeriodStart(day, timeframe), 0, tw), day + timeframe)
          .toBe(calendarPeriodStart(marketDateTime(day, 540, tw), timeframe, tw));
    }
  });

  it.each(['2330.TW', '6488.TWO'])('%s: every published day lands in exactly one candle, across the year end', code => {
    const days = sessions('2025-11-03', '2026-03-31');
    const shares = flows(days, i => (i % 2 ? -1 : 1) * (i + 1) * 1000);
    const total = [...shares.values()].reduce((sum, net) => sum + net, 0);
    for (const timeframe of ['1W', '1M'] as const) {
      const points = foreignFlowPoints(candles(days, timeframe, code), shares, code, timeframe, closed);
      expect(points.reduce((sum, point) => sum + point.value!, 0)).toBe(total);
      expect(points.slice(0, -1).every(point => point.note === '')).toBe(true);
      expect(points.at(-1)!.note).toBe(timeframe === '1W' ? '至 03/31' : '');
    }
  });

  it('keeps the year-end week whole although two months and two years share it', () => {
    const days = sessions('2025-12-22', '2026-01-09');
    const shares = new Map([['2025-12-29', 1000], ['2025-12-30', -5000], ['2025-12-31', 2000], ['2026-01-02', 300],
      ...sessions('2025-12-22', '2025-12-26').map(day => [day, 10] as const), ...sessions('2026-01-05', '2026-01-09').map(day => [day, 20] as const)]);
    expect(read(foreignFlowPoints(candles(days, '1W'), shares, symbol, '1W', closed)))
      .toEqual([['2025-12-22', 40, ''], ['2025-12-29', -1700, ''], ['2026-01-05', 100, '']]);
    expect(read(foreignFlowPoints(candles(days, '1M'), shares, symbol, '1M', closed)))
      .toEqual([['2025-12', -1960, '僅 12/22 起'], ['2026-01', 400, '至 01/09']]);
  });

  it('counts holiday weeks as complete and draws nothing for a week without trading', () => {
    const days = sessions('2026-02-09', '2026-02-26');
    const shares = flows(days);
    const weeks = candles(days, '1W');
    // Monday stays the candle's date; the Lunar New Year week has no candle and no record.
    expect(weeks.map(bar => sessionDate(bar.time, tw))).toEqual(['2026-02-09', '2026-02-23']);
    expect(read(foreignFlowPoints(weeks, shares, symbol, '1W', closed))).toEqual([['2026-02-09', 3000, ''], ['2026-02-23', 4000, '']]);
  });

  it('marks a history that starts inside a period, missing days and the unfinished period', () => {
    const traded = sessions('2026-03-02', '2026-04-15');
    const shares = flows(traded.filter(day => day >= '2026-03-11' && !['2026-03-17', '2026-03-19'].includes(day)));
    const weekly = foreignFlowPoints(candles(traded, '1W'), shares, symbol, '1W', closed);
    expect(read(weekly)).toEqual([
      ['2026-03-02', undefined, ''], ['2026-03-09', 3000, '僅 03/11 起'], ['2026-03-16', 3000, '2 日無紀錄'], ['2026-03-23', 5000, ''],
      ['2026-03-30', 5000, ''], ['2026-04-06', 5000, ''], ['2026-04-13', 3000, '至 04/15'],
    ]);
    expect(weekly.at(-1)!.date).toBe('2026-04-15');
    expect(read(foreignFlowPoints(candles(traded, '1M'), shares, symbol, '1M', closed)))
      .toEqual([['2026-03', 13000, '僅 03/11 起、2 日無紀錄'], ['2026-04', 11000, '至 04/15']]);
  });

  it('never turns an unpublished period into zero, while a real zero sum stays zero', () => {
    const traded = sessions('2026-03-02', '2026-03-20');
    const shares = new Map([...sessions('2026-03-02', '2026-03-06').map((day, i) => [day, [500, -500, 0, 0, 0][i]!] as const),
      ...sessions('2026-03-16', '2026-03-20').map(day => [day, -1000] as const)]);
    expect(read(foreignFlowPoints(candles(traded, '1W'), shares, symbol, '1W', closed)))
      .toEqual([['2026-03-02', 0, ''], ['2026-03-09', undefined, ''], ['2026-03-16', -5000, '']]);
    expect(foreignFlowPoints(candles(traded, '1W'), new Map(), symbol, '1W').every(point => point.value === undefined)).toBe(true);
  });

  it('leaves daily candles one to one', () => {
    const bars = [{ time: marketDateTime('2026-03-02', 540, tw) }, { time: marketDateTime('2026-03-03', 540, tw) }];
    expect(foreignFlowPoints(bars, new Map([['2026-03-02', -7]]), symbol, '1D')).toEqual([
      { time: bars[0]!.time, date: '2026-03-02', label: '2026-03-02', value: -7, note: '' },
      { time: bars[1]!.time, date: '2026-03-03', label: '2026-03-03', value: undefined, note: '' },
    ]);
  });

  it('plots the last holding published inside each period, not a sum, and lifts the pen without one', () => {
    const dates = ['2026-03-02', '2026-03-05', '2026-03-06', '2026-03-16', '2026-03-17'];
    const holding = { count: 900, asOf: '2026-03-17', dates, series: [100, 300, null, 800, 900] };
    const weeks = candles(sessions('2026-03-02', '2026-03-20'), '1W');
    expect(ownershipSegments(weeks, holding, '6488.TWO', '1W').map(run => run.map(({ time, date, value }) => [time, date, value])))
      .toEqual([[[weeks[0]!.time, '2026-03-05', 300]], [[weeks[2]!.time, '2026-03-17', 900]]]);
    const months = candles(sessions('2026-03-02', '2026-03-20'), '1M');
    expect(ownershipSegments(months, holding, '6488.TWO', '1M').flat()).toEqual([{ time: months[0]!.time, date: '2026-03-17', value: 900 }]);
  });
});
