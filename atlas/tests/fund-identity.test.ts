import { expect, it } from 'vitest';
import { isKnownFund } from '../src/market-data/fundIdentity';

it('relies on official identity for Taiwan ETFs and known US funds', () => {
  const directory = [{ symbol: '0050.TW', ticker: '0050', name: '元大台灣50', market: 'TWSE', kind: 'etf' }] as const;
  expect(isKnownFund('0050.TW', directory)).toBe(true);
  expect(isKnownFund('0050.TW', [])).toBe(false);
  expect(isKnownFund('00666.TW', directory)).toBe(false);
  expect(isKnownFund('SPY', [])).toBe(true);
  expect(isKnownFund('AAPL', [])).toBe(false);
});
