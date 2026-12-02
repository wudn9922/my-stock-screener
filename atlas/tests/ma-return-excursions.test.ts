import { expect, it } from 'vitest';
import { collectMaReturnEvents, formatMaReturnDistance, maReturnExcursions } from '../src/chart/MaReturnExcursions';
import { maReturnGaps } from '../src/chart/MaReturnCoverage';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { closedBars } from '../src/market-data/MarketTiming';
import type { IndicatorInstance } from '../src/indicators/IndicatorRegistry';

const rows = (prices: number[]) => prices.map((close, i) => ({ time: i + 1, close }));
const constant = () => 100;
const ts = (value: string) => Date.parse(value) / 1000;

it('records strict upward and downward excursions, on the peak bar with the return date', () => {
  const events = maReturnExcursions(rows([90, 110, 120, 95, 80, 105]), constant);
  expect(events.map(e => [e.startTime, e.peakTime, e.returnTime])).toEqual([[2, 3, 4], [4, 5, 6]]);
  expect(events[0].distance).toBeCloseTo(20);
  expect(events[1].distance).toBeCloseTo(-20);
});

it('maximizes distance against the MA of each bar, not absolute close', () => {
  const events = maReturnExcursions(rows([90, 110, 120, 95]), t => [100, 100, 115, 100][t - 1]);
  expect(events[0].peakTime).toBe(2);
  expect(events[0].distance).toBeCloseTo(10);
});

it('requires both an observed entry and strict return; equality is neutral', () => {
  for (const prices of [[110, 90], [90, 100, 90], [90, 110, 100], [100, 110, 90], [90, 110, 120]]) {
    expect(maReturnExcursions(rows(prices), constant)).toEqual([]);
  }
  const events = maReturnExcursions(rows([90, 100, 110, 100, 120, 100, 90]), constant);
  expect(events).toHaveLength(1);
  expect(events[0]).toMatchObject({ startTime: 3, peakTime: 5, returnTime: 7 });
});

it('invalid or missing MA cancels an open run rather than filling zero', () => {
  for (const missing of [null, undefined, NaN, Infinity, 0, -10]) {
    expect(maReturnExcursions(rows([90, 110, 120, 90]), t => t === 3 ? missing : 100)).toEqual([]);
  }
});

it('invalid close and absent expected bar cancel open runs', () => {
  for (const close of [NaN, Infinity, 0, -10]) {
    expect(maReturnExcursions(rows([90, 110, close, 90]), constant)).toEqual([]);
  }
  expect(maReturnExcursions(rows([90, 110, 120, 90]), constant, new Set([3]))).toEqual([]);
});

it('can recognize a separately observed run after a gap', () => {
  const events = maReturnExcursions(rows([90, 110, 90, 110, 90]), constant, new Set([3]));
  expect(events).toHaveLength(1);
  expect(events[0]).toMatchObject({ startTime: 4, peakTime: 4, returnTime: 5 });
});

it('uses the first occurrence of a tied extreme and imposes no duration cap', () => {
  const events = maReturnExcursions(rows([90, 120, ...Array(400).fill(120), 90]), constant);
  expect(events).toHaveLength(1);
  expect(events[0]).toMatchObject({ startTime: 2, peakTime: 2, returnTime: 403 });
});

it('handles independent MA IDs, with only visible same-symbol and same-period SMA/EMA', () => {
  const ma = (id: string, overrides: Partial<IndicatorInstance> = {}): IndicatorInstance => ({
    id, symbol: 'AAPL', type: 'SMA', period: 2, source: 'close', visible: true,
    locked: false, lineWidth: 2, color: '#ff0000', scope: { timeframe: '1D' }, ...overrides,
  });
  const indicators = [ma('a'), ma('b', { type: 'EMA' }), ma('c'),
    ma('hidden', { visible: false }), ma('other', { symbol: 'NVDA' }),
    ma('weekly', { scope: { timeframe: '1W' } }), ma('volume', { type: 'Volume' })];
  const events = collectMaReturnEvents(rows([90, 110, 90]), indicators, 'AAPL', '1D', () => 100);
  expect(events.map(e => e.indicatorId)).toEqual(['a', 'b', 'c']);
  expect(events.map(e => e.label)).toEqual(['SMA 2 CLOSE #1', 'EMA 2 CLOSE', 'SMA 2 CLOSE #2']);
  expect(collectMaReturnEvents(rows([90, 110, 90]), indicators, 'AAPL', '1W', () => 100).map(e => e.indicatorId)).toEqual(['weekly']);
  expect(collectMaReturnEvents(rows([90, 110, 90]), indicators, 'NVDA', '1D', () => 100).map(e => e.indicatorId)).toEqual(['other']);
  expect(formatMaReturnDistance(10.1234)).toBe('+10.12%');
  expect(formatMaReturnDistance(-10.1234)).toBe('-10.12%');
});

it('does not treat weekends or known closures as missing daily bars, but missing trading weekdays break runs', () => {
  const market = getMarketProfile('AAPL');
  const bars = ['2026-11-20', '2026-11-23', '2026-11-25'].map(d => ({ time: ts(d) }));
  expect([...maReturnGaps(bars, '1D', market)]).toEqual([bars[2].time]);
  expect([...maReturnGaps(bars, '1D', market, new Set(['2026-11-24']))]).toEqual([]);
  expect([...maReturnGaps(bars, '1D', market, new Set(), d => d === '2026-11-24' ? null : undefined)]).toEqual([]);
});

it('detects missing weekly/monthly buckets and same-session intraday bars', () => {
  const market = getMarketProfile('AAPL');
  const buckets = (values: string[]) => values.map(d => ({ time: ts(d) }));
  const weekly = buckets(['2026-11-02', '2026-11-09', '2026-11-23']);
  expect([...maReturnGaps(weekly, '1W', market)]).toEqual([weekly[2].time]);
  const monthly = buckets(['2025-12-01', '2026-01-01', '2026-03-01']);
  expect([...maReturnGaps(monthly, '1M', market)]).toEqual([monthly[2].time]);
  const intraday = buckets(['2026-11-20T20:55:00Z', '2026-11-23T14:30:00Z', '2026-11-23T14:40:00Z']);
  expect([...maReturnGaps(intraday, '5m', market)]).toEqual([intraday[2].time]);
});

it('an unfinished K bar cannot be the return confirmation', () => {
  const market = getMarketProfile('AAPL');
  const bars = ['2026-11-23', '2026-11-24', '2026-11-25'].map((d, i) => {
    const close = [90, 110, 90][i];
    return { time: ts(d), open: close, high: close, low: close, close, volume: 1 };
  });
  const beforeClose = closedBars({ bars, market }, '1D', ts('2026-11-25T17:00:00Z'));
  expect(maReturnExcursions(beforeClose, constant)).toEqual([]);
  const afterClose = closedBars({ bars, market }, '1D', ts('2026-11-25T22:00:00Z'));
  expect(maReturnExcursions(afterClose, constant)).toHaveLength(1);
});
