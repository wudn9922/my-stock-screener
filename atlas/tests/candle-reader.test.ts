import { expect, it } from 'vitest';
import { describeCandle } from '../src/ui/CandleReader';
import { getMarketProfile } from '../src/market-data/MarketProfile';

const bar = { time: Date.parse('2026-12-07T01:05:00Z') / 1000, open: 12, high: 15, low: 11, close: 13, volume: 12345 };
const props = { symbol: '2327.TW', timeframe: '5m' as const, market: getMarketProfile('2327.TW') };

it('describes the selected exchange-local bar, with exact shares and OHLC', () => {
  expect(describeCandle(bar, props)).toBe('2026-12-07 09:05（Asia/Taipei） 開 12.00 高 15.00 低 11.00 收 13.00 成交量 12,345 股');
});
it('keeps calendar bars on their canonical US date instead of the previous local evening', () => {
  expect(describeCandle({ ...bar, time: Date.UTC(2026, 11, 7) / 1000 }, {
    symbol: 'AAPL', timeframe: '1D', market: getMarketProfile('AAPL'),
  })).toMatch(/^2026-12-07 開/);
});
it('does not present missing or unverified index volume as traded volume', () => {
  expect(describeCandle({ ...bar, volumeUnknown: true }, props)).toContain('成交量 未知');
  expect(describeCandle(bar, { ...props, symbol: '^RUT' })).toContain('成交量 無法驗證');
  expect(describeCandle({ ...bar, volume: 0 }, props)).toContain('成交量 0 股');
});
