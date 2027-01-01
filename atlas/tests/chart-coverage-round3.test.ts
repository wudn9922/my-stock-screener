import { afterEach, expect, it, vi } from 'vitest';
import { ChartEngine } from '../src/chart/ChartEngine';
import { indexVolumeShort } from '../src/chart/InspectionReadout';
import { researchDrawingSymbol } from '../src/market-data/researchIdentity';
import { formatVolumeAxis } from '../src/ui/format';
import { miniChartReadout } from '../src/ui/miniChartReadout';

afterEach(() => vi.unstubAllGlobals());
const colors = { up: 'red', down: 'green' };
const at = Date.parse('2026-12-21T01:00:00Z') / 1000;
const engineFor = (symbol: string, latestPrice: number, phone = true) => Object.assign(Object.create(ChartEngine.prototype), {
  symbol, latestPrice, compactPhone: { matches: phone }, pricePrecision: 2 });

it('gives index charts the narrow phone axis in short points, with exact prices everywhere else', () => {
  for (const [symbol, price, phone, compact, text] of [
    ['^TWII', 38_667.49, true, true, '38,667'],
    ['^GSPC', 6_900.55, true, true, '6,901'],
    ['^TWOII', 290.92, true, true, '290.9'],
    ['^VIX', 16.42, true, true, '16.42'],
    ['^TWII', 38_667.49, false, false, '38,667.49'],
    ['2330.TW', 1_465, true, true, '1,465.00'],
    ['NVDA', 1_195.32, true, false, '1,195.32'],
    // Inline research charts save drawings under a synthetic ^R… symbol: not an index.
    [researchDrawingSymbol('mexc:futures:BTC_USDT'), 65_000.5, true, false, '65,000.50'],
  ] as const) {
    const engine = engineFor(symbol, price, phone);
    expect([symbol, engine.compactScale(), engine.axisPrice(price)]).toEqual([symbol, compact, text]);
  }
});

it('gives an index its volume pane only when it has volume', () => {
  for (const [volume, separate] of [[4_723_000, true], [0, false]] as const) {
    const engine = Object.assign(engineFor(volume ? '^TWII' : '^VIX', 100), { legacyVolumeVisible: true, timeframe: '1D',
      indicators: { candlesOnlyScale: false }, bars: [{ volume }], placeDailyVolume: vi.fn() });
    engine.syncVolumePane([]);
    expect(engine.placeDailyVolume).toHaveBeenCalledExactlyOnceWith(separate);
  }
});

it('does not open a compact index volume pane for raw quantities hidden by the turnover view', () => {
  for (const symbol of ['^TWII', '^TWOII']) {
    const engine = Object.assign(engineFor(symbol, 100), { legacyVolumeVisible: true, timeframe: '1D',
      indicators: { candlesOnlyScale: false }, bars: [{ volume: 0, volumeUnknown: true }],
      tradedResult: { bars: [{ volume: 4_070_000 }] }, placeDailyVolume: vi.fn() });
    engine.syncVolumePane([]);
    expect(engine.placeDailyVolume).toHaveBeenCalledExactlyOnceWith(false);
  }
});

it('updates the compact daily index volume pane only when a same-time patch changes volume availability', () => {
  for (const [symbol, timeframe, phone, before, after, placement] of [
    ['^TWII', '1D', true, 0, 4_800e8, [true]],
    ['^TWII', '1D', true, 4_070_000, 0, [false]],
    ['^TWOII', '1D', true, 0, 120e9, [true]],
    ['^TWII', '1D', true, 4_070_000, 4_800e8, []],
    ['^TWII', '1D', true, 0, 0, []],
    ['^TWII', '1D', false, 0, 4_800e8, []],
    ['^TWII', '1W', true, 0, 4_800e8, []],
    ['2330.TW', '1D', true, 0, 1_000_000, []],
  ] as const) {
    const bar = { time: at, open: 100, high: 102, low: 99, close: 101, volume: before };
    const engine = Object.assign(engineFor(symbol, 100, phone), {
      timeframe, legacyVolumeVisible: true, indicators: { candlesOnlyScale: false },
      bars: [bar], ohlcBar: bar, indicatorInstances: [], revision: 0,
      mapper: { futureWhitespace: () => [] }, controller: { refresh: vi.fn() },
      candles: { setData: vi.fn() }, visibleRange: () => undefined,
      setLatestCandleLine: vi.fn(), refreshDrawings: vi.fn(), syncVolumeData: vi.fn(), syncIndicators: vi.fn(),
      refreshMaReturns: vi.fn(), renderHeader: vi.fn(), scheduleVisualFrame: vi.fn(), renderSource: vi.fn(),
      placeDailyVolume: vi.fn(),
    });
    const result = { bars: [{ ...bar, volume: after }] };
    expect(engine.patchBars(result)).toBe(true);
    expect(engine.placeDailyVolume.mock.calls.flat(), `${symbol} ${timeframe} ${phone} ${before} → ${after}`).toEqual(placement);
    expect(engine.bars).toEqual(result.bars);
  }
});

it('shortens index volume for phones and never invents a unit for the Taiwan source quantity', () => {
  expect(indexVolumeShort(4_723_000, '^TWII')).toBe('472萬');
  expect(indexVolumeShort(991_841_000, '^TWOII')).toBe('99.2萬張');
  expect(indexVolumeShort(4_512_345_678, '^GSPC')).toBe('45.1億股');
  expect(indexVolumeShort(4_512_345_678, '^GSPC', true), 'the average repeats no unit').toBe('45.1億');
  expect(indexVolumeShort(4_723_000, '2330.TW')).toBeNull();
  expect([formatVolumeAxis(4_351_111, '^TWII', true), formatVolumeAxis(4_512_345_678, '^GSPC', true), formatVolumeAxis(94_300_000, '^GSPC', true)])
    .toEqual(['435萬', '45.1億', '0.94億']);
});

it('reads the held candle of a small index chart: date, prices, change, averages and volume', () => {
  const items = miniChartReadout('^TWII', { time: at, open: 38_500.4, high: 38_700.6, low: 38_400.1, close: 38_667.49 }, 38_544.06,
    [{ name: 'MA20', value: 38_000.7, color: 'gold' }], 4_723_000, 38_667.49, colors, '2026-12-22');
  expect(items.map(item => item.text)).toEqual(['12/21', 'O 38,500', 'H 38,701', 'L 38,400', 'C 38,667', '+123 (+0.32%)', 'MA20 38,001', '成交量（參考） 472萬']);
  expect(items[0]!.color).toBe('red');
  expect(items[6]!.color).toBe('gold');
});

it('keeps cents for a small stock chart and falls back to the open without an earlier candle', () => {
  const items = miniChartReadout('NVDA', { time: at, open: 196, high: 197.5, low: 194.1, close: 195.32 }, null, [], null, 195.32, colors, '2027-01-04');
  expect(items.map(item => item.text)).toEqual(['2026/12/21', 'O 196.00', 'H 197.50', 'L 194.10', 'C 195.32', '-0.68 (-0.35%)']);
  expect(items[0]!.color).toBe('green');
});
