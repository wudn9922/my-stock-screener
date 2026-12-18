import { expect, it } from 'vitest';
import { drawingAnchorDate, stockQuoteTimestamp } from '../src/ui/chartDates';
import { isForeignStale, isHoldersStale } from '../src/report/twChips';

const epoch = (iso: string) => Date.parse(iso) / 1000;
it('keeps UTC calendar keys for US daily drawings but venue time for real prints', () => {
  expect(drawingAnchorDate('AAPL', { time: epoch('2026-12-16T00:00:00Z'), timeframe: '1D' })).toBe('2026/12/16');
  expect(drawingAnchorDate('AAPL', { time: epoch('2026-12-16T00:00:00Z'), timeframe: '5m' })).toBe('2026/12/15');
  expect(stockQuoteTimestamp('AAPL', epoch('2026-12-16T00:00:00Z'))).toBe('2026/12/15 19:00 紐約');
  expect(stockQuoteTimestamp('2330.TW', epoch('2026-12-16T00:00:00Z'))).toBe('2026/12/16 08:00 台北');
  expect(stockQuoteTimestamp('2330.TW', Infinity)).toBeNull();
});
it('assesses Taiwan chip freshness on Taipei calendar days, not the browser date', () => {
  const instant = new Date('2026-12-16T17:00:00Z'); // Taipei Thursday 01:00, UTC Wednesday
  expect(isForeignStale('2026-12-09', instant)).toBe(true);
  expect(isForeignStale('2026-12-09', new Date('2026-12-16T15:59:00Z'))).toBe(false);
  expect(isHoldersStale('2026-12-17', instant)).toBe(false);
});
