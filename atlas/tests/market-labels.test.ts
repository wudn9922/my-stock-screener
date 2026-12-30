import { describe, expect, it } from 'vitest';
import { TickMarkType, type Time, type UTCTimestamp } from 'lightweight-charts';
import { indexMonthStarts, marketIndexTick, marketTimeOptions } from '../src/chart/MarketTimeLabels';
import type { Drawing, DrawingProjection } from '../src/drawing/DrawingModel';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { measurementLabel } from '../src/tools/Measurement';

type PublicTimeLabelOptions = {
  localization?: { timeFormatter?: (time: Time) => string };
  timeScale?: {
    tickMarkFormatter?: (time: Time, type: TickMarkType) => string;
  };
};

function labels(symbol: string, timeframe: '1D' | '1W' | '1M' | '5m') {
  return marketTimeOptions(getMarketProfile(symbol), timeframe) as PublicTimeLabelOptions;
}

function priceRange(symbol: string): Drawing {
  return {
    id: `${symbol}-range`,
    symbol,
    type: 'price-range',
    points: [
      { time: 1_790_000_000, logical: 10, price: 100, timeframe: '1D' },
      { time: 1_790_086_400, logical: 11, price: 110, timeframe: '1D' },
    ],
    locked: false,
    visible: true,
    scope: { timeframes: 'all' },
    style: { color: '#5ca9ff', lineWidth: 2 },
  };
}

const projection: DrawingProjection = {
  toPoint: (anchor) => ({ x: anchor.logical * 10, y: anchor.price }),
  toAnchor: () => null,
  logicalAt: (anchor) => anchor.logical,
  width: () => 800,
  height: () => 400,
};

describe('market-aware chart and measurement labels', () => {
  it('uses the chart’s quote precision and unit for MEXC prices, not the hashed symbol’s equity currency', () => {
    const drawing = priceRange('^RMEXCFIXTURE');
    drawing.points[0].price = 1e-9;
    drawing.points[1].price = 1.1e-9;
    expect(measurementLabel(drawing, { ...projection, formatPrice: v => `${v.toFixed(10)} USDT` }))
      .toBe('+0.0000000001 USDT (+10.00%)');
  });

  it('distinguishes index month boundaries from daily ticks, even on the third', () => {
    const time = (Date.parse('2025-11-03T01:00:00Z') / 1000) as UTCTimestamp;
    expect(marketIndexTick(time, TickMarkType.Month)).toBe('11月');
    expect(marketIndexTick(time, TickMarkType.DayOfMonth)).toBe('11/3');
    expect(marketIndexTick('2026-01-02', TickMarkType.Year)).toBe('2026');
  });

  it('labels the first observed trading bar after a weekend or holiday, not every early date', () => {
    const at = (day: string) => (Date.parse(day + 'T01:00:00Z') / 1000) as UTCTimestamp;
    const starts = indexMonthStarts([
      { time: at('2025-10-27') }, { time: at('2025-10-31') },
      { time: at('2025-11-03') }, { time: at('2025-11-04') },
      { time: at('2025-12-31') }, { time: at('2026-01-02'), noTrade: true }, { time: at('2026-01-05') },
    ]);
    expect(marketIndexTick(at('2025-10-27'), TickMarkType.DayOfMonth, starts)).toBe('10/27');
    expect(marketIndexTick(at('2025-11-03'), TickMarkType.DayOfMonth, starts)).toBe('11月');
    expect(marketIndexTick({ year: 2025, month: 11, day: 3 }, TickMarkType.DayOfMonth, starts)).toBe('11月');
    expect(marketIndexTick(at('2025-11-04'), TickMarkType.DayOfMonth, starts)).toBe('11/4');
    expect(marketIndexTick(at('2026-01-05'), TickMarkType.DayOfMonth, starts)).toBe('2026');
  });

  it('retains ordinary date ticks on full daily stock charts', () => {
    const time = (Date.parse('2026-11-03T01:00:00Z') / 1000) as UTCTimestamp;
    for (const symbol of ['6488.TWO', 'NVDA']) {
      expect(labels(symbol, '1D').timeScale?.tickMarkFormatter?.(time, TickMarkType.DayOfMonth)).toBe('11/3');
    }
  });

  it('uses Taipei calendar dates for Taiwan monthly crosshair and month ticks', () => {
    const timestamp = (Date.parse('2026-09-30T16:00:00Z') / 1000) as UTCTimestamp;
    const options = labels('2330.TW', '1M');

    expect(options.localization?.timeFormatter?.(timestamp)).toBe('2026/10/01');
    expect(options.timeScale?.tickMarkFormatter?.(timestamp, TickMarkType.Month)).toBe('10月');
  });

  it('uses Taipei wall time for Taiwan intraday crosshair and time ticks', () => {
    const timestamp = (Date.parse('2026-10-08T01:00:00Z') / 1000) as UTCTimestamp;
    const options = labels('6488.TWO', '5m');
    const crosshair = options.localization?.timeFormatter?.(timestamp) ?? '';

    expect(crosshair).toBe('2026/10/08 09:00');
    expect(options.timeScale?.tickMarkFormatter?.(timestamp, TickMarkType.Time)).toBe('09:00');
  });

  it('keeps daily and five-minute stock labels in unambiguous Taipei order', () => {
    const time = (Date.parse('2026-12-11T05:25:00Z') / 1000) as UTCTimestamp;
    expect(labels('1618.TW', '1D').localization?.timeFormatter?.(time)).toBe('2026/12/11');
    expect(labels('2745.TWO', '5m').localization?.timeFormatter?.(time)).toBe('2026/12/11 13:25');
    expect(labels('2364.TW', '1D').localization?.timeFormatter?.({ year: 2026, month: 12, day: 11 })).toBe('2026/12/11');
  });

  it.each([
    ['NVDA', '2026-12-11T14:30:00Z', '22:30'],
    ['NVDA', '2026-06-01T13:30:00Z', '21:30'],
    ['^N225', '2026-12-11T00:00:00Z', '08:00'],
  ])('labels %s intraday ticks and crosshairs explicitly in Taipei at %s', (symbol, iso, expected) => {
    const time = (Date.parse(iso) / 1000) as UTCTimestamp;
    const options = labels(symbol, '5m');
    expect(options.timeScale?.tickMarkFormatter?.(time, TickMarkType.Time)).toBe(expected);
    expect(options.localization?.timeFormatter?.(time)).toContain(expected + ' 台北');
  });

  it.each(['1D', '1W', '1M'] as const)('shows US %s as year/month/day on its unchanged UTC candle day', (timeframe) => {
    const timestamp = (Date.parse('2026-10-01T00:00:00Z') / 1000) as UTCTimestamp;
    const options = labels('AAPL', timeframe);

    expect(options.localization?.timeFormatter?.(timestamp)).toBe('2026/10/01');
    expect(options.localization?.timeFormatter?.('2026-11-10')).toBe('2026/11/10');
    expect(options.timeScale?.tickMarkFormatter?.(timestamp, TickMarkType.Month)).toBe('10月');
  });

  it('shows TWD on Taiwan measurements and the established dollar label for US measurements', () => {
    const taiwanLabel = measurementLabel(priceRange('2330.TW'), projection);
    const usLabel = measurementLabel(priceRange('AAPL'), projection);

    expect(taiwanLabel).toContain('TWD 10.00');
    expect(usLabel).toContain('$10.00');
    expect(usLabel).not.toContain('USD');
  });
});
