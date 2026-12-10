import { expect, it } from 'vitest';
import { collectMaReturnEvents, formatMaReturnDistance, maReturnExcursions, visibleReturnDistance, wickReturn } from '../src/chart/MaReturnExcursions';
import { maReturnGaps } from '../src/chart/MaReturnCoverage';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { closedBars } from '../src/market-data/MarketTiming';
import type { IndicatorInstance } from '../src/indicators/IndicatorRegistry';

const rows = (prices: number[]) => prices.map((close, i) => ({ time: i + 1, open: close, high: close, low: close, close }));
const constant = () => 100;
const ts = (value: string) => Date.parse(value) / 1000;

it('records strict upward and downward excursions, on the peak bar with the return date', () => {
  const events = maReturnExcursions(rows([90, 110, 120, 95, 80, 105]), constant);
  expect(events.map(e => [e.startTime, e.peakTime, e.returnTime])).toEqual([[2, 3, 4], [4, 5, 6]]);
  expect(events[0].distance).toBeCloseTo(20);
  expect(events[1].distance).toBeCloseTo(-20);
});

it('uses actual highest highs and lowest lows, not the farthest close or MA percentage', () => {
  const bars = rows([90, 120, 128, 131, 90, 88, 80, 76, 105]);
  const highs = [95, 122, 134, 133, 170, 90, 82, 77, 110];
  const lows = [89, 110, 124, 129, 89, 75, 70, 72, 50];
  const mas = [100, 100, 125, 130, 100, 90, 82, 77, 100];
  const events = maReturnExcursions(bars.map((bar, i) => ({ ...bar, high: highs[i], low: lows[i] })), t => mas[t - 1]);
  // Earliest strict close on the opposite side confirms the run but cannot win its extreme:
  // the returns have highs/lows of 170 and 50, respectively.
  expect(events).toMatchObject([
    { startTime: 2, peakTime: 3, returnTime: 5, price: 134, side: 'above' },
    { startTime: 5, peakTime: 7, returnTime: 9, price: 70, side: 'below' },
  ]);
  expect(events[0].distance).toBeCloseTo(7.2); // (134 - 125) / 125
  expect(events[1].distance).toBeCloseTo(-14.63414634); // (70 - 82) / 82
});

it('requires both an observed entry and strict return; equality is neutral', () => {
  for (const prices of [[110, 90], [90, 100, 90], [90, 110, 100], [100, 110, 90], [90, 110, 120]]) {
    expect(maReturnExcursions(rows(prices), constant)).toEqual([]);
  }
  const events = maReturnExcursions(rows([90, 100, 110, 100, 120, 100, 90]), constant);
  expect(events).toHaveLength(1);
  expect(events[0]).toMatchObject({ startTime: 3, peakTime: 5, returnTime: 7 });
});

it('includes a neutral candle\'s real high or low inside each already-open run', () => {
  const bars = rows([90, 100, 110, 104, 90, 98, 105]);
  const mas = [100, 100, 100, 104, 100, 98, 100];
  const maAt = (t: number) => mas[t - 1];
  bars[1].high = 150; // Equality before the first crossing cannot enter the first run.
  bars[1].low = 60;
  bars[3].high = 128;
  bars[4].high = 170; // The reverse close confirms but is not in the previous run.
  bars[5].low = 74;
  bars[6].low = 50;

  expect(maReturnExcursions(bars.slice(0, 4), maAt)).toEqual([]);
  expect(maReturnExcursions(bars.slice(0, 6), maAt)).toHaveLength(1);
  const events = maReturnExcursions(bars, maAt);
  expect(events).toMatchObject([
    { startTime: 3, peakTime: 4, returnTime: 5, price: 128, side: 'above' },
    { startTime: 5, peakTime: 6, returnTime: 7, price: 74, side: 'below' },
  ]);
  expect(events[0].distance).toBeCloseTo((128 - 104) / 104 * 100);
  expect(events[1].distance).toBeCloseTo((74 - 98) / 98 * 100);
  expect(wickReturn(bars[3], 104)).toBeNull();
  expect(wickReturn(bars[5], 98)).toBeNull();

  expect(maReturnExcursions(rows([100, 100]).map(bar => ({ ...bar, high: 150, low: 50 })), constant)).toEqual([]);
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

it('does not fill missing or malformed OHLC with close, or carry an extreme across a broken run', () => {
  const bars = rows([90, 110, 120, 90]);
  for (const invalidCandle of [
    { time: 3, close: 120 },
    { ...bars[2], high: 119.99 },
    { ...bars[2], low: 121 },
    { ...bars[2], high: Infinity },
  ]) {
    expect(maReturnExcursions([bars[0], bars[1], invalidCandle, bars[3]], constant)).toEqual([]);
  }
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
  const indicators = [ma('a'), ma('b', { type: 'EMA', color: '#ffca40' }), ma('c', { color: '#a675ee' }),
    ma('hidden', { visible: false }), ma('other', { symbol: 'NVDA' }),
    ma('weekly', { scope: { timeframe: '1W' } }), ma('volume', { type: 'Volume' })];
  const events = collectMaReturnEvents(rows([90, 110, 90]), indicators, 'AAPL', '1D', () => 100);
  expect(events.map(e => e.indicatorId)).toEqual(['a', 'b', 'c']);
  expect(events.map(e => e.label)).toEqual(['SMA 2 CLOSE #1', 'EMA 2 CLOSE', 'SMA 2 CLOSE #2']);
  expect(events.map(e => e.color)).toEqual(['#ff0000', '#ffca40', '#a675ee']);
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

it('an unfinished K bar is neither a return confirmation nor a wick event', () => {
  const market = getMarketProfile('AAPL');
  const bars = ['2026-11-23', '2026-11-24', '2026-11-25'].map((d, i) => {
    const close = [90, 110, 90][i];
    return { time: ts(d), open: close, high: i === 2 ? 101 : close, low: close, close, volume: 1 };
  });
  const beforeClose = closedBars({ bars, market }, '1D', ts('2026-11-25T17:00:00Z'));
  expect(maReturnExcursions(beforeClose, constant)).toEqual([]);
  expect(beforeClose.map(bar => wickReturn(bar, 100)).filter(Boolean)).toEqual([]);
  const afterClose = closedBars({ bars, market }, '1D', ts('2026-11-25T22:00:00Z'));
  expect(maReturnExcursions(afterClose, constant)).toHaveLength(1);
  expect(afterClose.map(bar => wickReturn(bar, 100)).filter(Boolean)).toMatchObject([{ price: 101, side: 'above' }]);
});

it('every consecutive closed wick piercing has its own signed high/low distance, without waiting another candle', () => {
  const indicator: IndicatorInstance = { id: 'ma', symbol: 'AAPL', type: 'EMA', period: 20, source: 'close',
    visible: true, locked: false, lineWidth: 2, color: '#ff9900', scope: { timeframe: '1D' } };
  const bars = [
    { time: 1, open: 99, close: 99.5, high: 100.63, low: 98 },
    { time: 2, open: 98, close: 99, high: 100.16, low: 97 },
    { time: 3, open: 101, close: 100.5, high: 102, low: 99.28 },
    { time: 4, open: 102, close: 101, high: 103, low: 98.79 },
    { time: 5, open: 100.2, close: 99.7, high: 102, low: 99 }, // body crossing, not a wick-only return
    { time: 6, open: 99.5, close: 99.5, high: 100, low: 99 }, // touch only
    { time: 7, open: 99, close: 99, high: 101, low: 99.5 }, // malformed candle
  ];
  const events = collectMaReturnEvents(bars, [indicator], 'AAPL', '1D', () => 100);
  const wick = events.filter(e => e.kind === 'wick');
  expect(wick.map(e => [e.peakTime, e.returnTime, formatMaReturnDistance(e.distance)]))
    .toEqual([[1, 1, '+0.63%'], [2, 2, '+0.16%'], [3, 3, '-0.72%'], [4, 4, '-1.21%']]);
  expect(wick.map(({ side, price }) => ({ side, price }))).toEqual([
    { side: 'above', price: 100.63 }, { side: 'above', price: 100.16 },
    { side: 'below', price: 99.28 }, { side: 'below', price: 98.79 },
  ]);
  expect(events.filter(e => e.kind === 'close')).toEqual(expect.arrayContaining([
    expect.objectContaining({ startTime: 3, peakTime: 4, returnTime: 5, price: 103, side: 'above' })
  ]));
  expect(events.filter(e => e.peakTime === 4).map(e => [e.kind, e.side])).toEqual([['close', 'above'], ['wick', 'below']]);
  expect(collectMaReturnEvents(bars, [indicator], 'AAPL', '1D', () => null)).toEqual([]);
});

it('does not flag a wick that never crosses or a K bar with a real body crossing', () => {
  const below = { time: 1, open: 98, close: 99, high: 100, low: 97 };
  const above = { time: 2, open: 102, close: 101, high: 103, low: 100 };
  for (const bar of [
    below, above,
    { ...below, high: 99.99 }, { ...above, low: 100.01 },
    { ...below, open: 100, high: 101 }, { ...above, close: 100, low: 99 },
    { ...below, open: 101, high: 102 }, { ...above, close: 99, low: 98 },
  ]) expect(wickReturn(bar, 100)).toBeNull();
});

it('hides a 0.5% wick and shows an exact 1% wick by default; explicit zero shows both', () => {
  const wicks = [100.5, 101].map(high => wickReturn({ time: 1, open: 99, close: 99.5, low: 98, high }, 100)!.distance);
  expect(wicks).toEqual([0.5, 1]);
  expect(wicks.filter(d => visibleReturnDistance(d))).toEqual([1]);
  expect(wicks.filter(d => visibleReturnDistance(d, 0))).toEqual([0.5, 1]);
});

it('compares unrounded absolute amplitude including its boundary', () => {
  expect(visibleReturnDistance(0.001, 0)).toBe(true);
  expect(visibleReturnDistance(-(100.16 - 100), 0.16)).toBe(true);
  expect(visibleReturnDistance(-0.159999, 0.16)).toBe(false);
  expect(visibleReturnDistance(0.161, 0.16)).toBe(true);
});
