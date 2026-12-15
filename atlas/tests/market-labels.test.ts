import { describe, expect, it } from 'vitest';
import { TickMarkType, type Time, type UTCTimestamp } from 'lightweight-charts';
import { marketIndexTick, marketTimeOptions } from '../src/chart/MarketTimeLabels';
import type { Drawing, DrawingProjection } from '../src/drawing/DrawingModel';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { measurementLabel } from '../src/tools/Measurement';

type PublicTimeLabelOptions = {
  localization?: { timeFormatter?: (time: Time) => string };
  timeScale?: {
    tickMarkFormatter?: (time: Time, type: TickMarkType) => string;
  };
};

function labels(symbol: string, timeframe: '1D' | '1M' | '5m') {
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
    expect(marketIndexTick('2026-01-02', TickMarkType.Year)).toBeNull();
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

    expect(crosshair).toContain('09:00');
    expect(options.timeScale?.tickMarkFormatter?.(timestamp, TickMarkType.Time)).toBe('09:00');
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

  it('keeps US date labels on canonical UTC dates', () => {
    const timestamp = (Date.parse('2026-10-01T00:00:00Z') / 1000) as UTCTimestamp;
    const options = labels('AAPL', '1M');

    expect(options.localization?.timeFormatter?.(timestamp)).toBe('2026/10/01');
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


it('explicitly labels local midnight on US intraday axes and preserves higher anchors', () => {
  const utc = (Date.parse('2026-12-16T16:00:00Z') / 1000) as UTCTimestamp;
  expect(labels('ORCL', '5m').timeScale?.tickMarkFormatter?.(utc, TickMarkType.Time)).toBe('12/17 00:00');
  expect(labels('ORCL', '5m').timeScale?.tickMarkFormatter?.((utc + 300) as UTCTimestamp, TickMarkType.Time)).toBe('12/17 00:05');
  expect(labels('ORCL', '5m').localization?.timeFormatter?.(utc)).toBe('2026/12/17 00:00 台北');
  expect(labels('ORCL', '1D').localization?.timeFormatter?.(utc)).toBe('2026/12/16');
});
