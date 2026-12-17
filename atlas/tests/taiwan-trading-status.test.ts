import { expect, it } from 'vitest';
import { taiwanTradingStatus as status } from '../src/market-data/taiwanTradingStatus';
const trade = { time: Date.parse('2026-04-13') / 1000, open: 3.6, high: 3.6, low: 3.6, close: 3.6, volume: 1000 };
const noTrade = ['04-14', '04-15', '04-16'].map(day => ({
  ...trade, time: Date.parse('2026-' + day) / 1000, open: 3.27, high: 3.27, low: 3.27, close: 3.27, volume: 0, noTrade: true as const,
}));
it('labels official suspension only while witnessed Taiwan daily bars still show no trades', () => {
  expect(status('4804.TWO', '1D', [trade, ...noTrade])).toMatchObject({
    lastTradedDay: '2026-04-13', reference: 3.6, notice: { since: '2026-04-14' },
  });
  expect(status('4804.TWO', '1D', [...noTrade.slice(0, 2), { ...noTrade[2]!, volume: 300, noTrade: undefined }])).toBeNull();
  expect(status('4804.TWO', '1D', noTrade.map(bar => ({ ...bar, volumeUnknown: true })))).toBeNull();
  expect(status('4804.TWO', '5m', noTrade)).toBeNull();
  expect(status('9999.TWO', '1D', noTrade)?.notice).toBeNull();
});
