import { expect, it } from 'vitest';
import type { Bar, BarResult } from '../src/market-data/MarketDataProvider';
import { matchingDailyPreviousClose } from '../src/market-data/stockClosingQuote';
import { formatCandleChange, formatPercent, formatPrice, formatSignedPriceChange, formatStockMove, formatStockPrice, percentOfPriceChange } from '../src/ui/format';

it.each([
  [3.5, 206, '+3.50 (+1.70%)'],
  [-3.5, 206, '-3.50 (-1.70%)'],
  [0, 206, '0.00 (0.00%)'],
  [1, 0, '+1.00 (—)'],
] as const)('formats a candle change of %s relative to %s', (change, previous, expected) => {
  expect(formatCandleChange(change, previous, n => formatPrice(n, 2))).toBe(expected);
});

it.each([
  ['2357.TW', 'TW', 801, 800, '801', '+1 (+0.13%)'],
  ['ABR', 'US', .79, .78, '0.7900', '+0.0100 (+1.28%)'],
  ['AAPL', 'US', 201.5, 201.45, '201.50', '+0.05 (+0.02%)'],
  ['1101.TW', 'TW', 50, 49.95, '50.0', '+0.05 (+0.10%)'],
] as const)('uses the same close and movement text for %s', (symbol, market, close, previous, price, move) => {
  const at = Date.parse('2026-12-31T05:30:00Z') / 1000 + (market === 'US' ? 55800 : 0);
  const candle = (value: number, time: number): Bar => ({ time, open: value, high: value, low: value, close: value, volume: 1 });
  const series: BarResult = { bars: [candle(previous, at - 86400), candle(close, at - 3600)], session: 'regular', source: 'fixture', delayed: true, adjusted: false };
  const pair = matchingDailyPreviousClose(symbol, '1D', series, { symbol, price: close, asOf: at });
  expect(pair).toBe(previous);
  const priceChange = (value: number) => formatStockMove(value, market, close, previous);
  const change = close - pair!;
  expect(formatStockPrice(close, market, close)).toBe(price);
  expect(formatCandleChange(close - previous, previous, priceChange)).toBe(move);
  expect(`${formatSignedPriceChange(change, priceChange)} (${formatPercent(percentOfPriceChange(change, pair!))})`).toBe(move);
  expect(matchingDailyPreviousClose(symbol, '1W', series, { symbol, price: close, asOf: at })).toBeNull();
  expect(matchingDailyPreviousClose(symbol, '1D', series, { symbol, price: close + .0001, asOf: at })).toBeNull();
  expect(matchingDailyPreviousClose(symbol, '1D', series, { symbol, price: close, asOf: at + 86400 })).toBeNull();
  expect(matchingDailyPreviousClose(symbol, '1D', { ...series, bars: series.bars.slice(-1) }, { symbol, price: close, asOf: at })).toBeNull();
});

it('keeps tiny US prices legible throughout the OHLC row and preserves adjusted Taiwan cents', () => {
  expect([.76, .8, .72, .79].map(value => formatStockPrice(value, 'US', .79)))
    .toEqual(['0.7600', '0.8000', '0.7200', '0.7900']);
  expect([9.99, 10, 49.95, 50, 99.9, 100, 499.5, 500, 999, 1000, 1234.5]
    .map(value => formatStockPrice(value, 'TW', value)))
    .toEqual(['9.99', '10.00', '49.95', '50.0', '99.9', '100.0', '499.5', '500', '999', '1,000', '1,234.50']);
});
