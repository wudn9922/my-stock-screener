import { expect, it, vi } from 'vitest';
import { BTC_TICKER_URL, fetchBtcSpotTicker, parseBtcSpotTicker } from '../src/market-data/binanceTicker';

const now = Date.parse('2026-12-15T05:29:00Z');
const tick = { symbol: 'BTCUSDT', closeTime: now - 1000, openTime: now - 86_401_000,
  lastPrice: '43912.025600', priceChangePercent: '-7.112' };

it('requires the exact BTC/USDT pair, trustworthy UTC rolling window and finite positive price', () => {
  expect(parseBtcSpotTicker(tick, now)).toEqual({ price: 43912.0256, change: -7.112, stamp: (now - 1000) / 1000 });
  for (const invalid of [
    null, {}, { ...tick, symbol: 'BTCUSD' }, { ...tick, closeTime: tick.closeTime / 1000 }, { ...tick, openTime: now },
    { ...tick, lastPrice: '0' }, { ...tick, lastPrice: 'Infinity' }, { ...tick, priceChangePercent: ' ' },
    { ...tick, priceChangePercent: '-101' },
  ]) expect(parseBtcSpotTicker(invalid, now)).toBeNull();
});

it('rejects stale CDN data, future timestamps, and daily-only dates', () => {
  for (const offset of [-301_000, 61_000]) expect(parseBtcSpotTicker({
    ...tick, closeTime: now + offset, openTime: now + offset - 86_400_000,
  }, now)).toBeNull();
  expect(parseBtcSpotTicker({ ...tick, closeTime: '2026-12-14' }, now)).toBeNull();
});

it('uses one public request without auth or a redirect, and returns no snapshot on an HTTP error', async () => {
  const fetcher = vi.fn(async () => new Response(null, { status: 503 }));
  const controller = new AbortController();
  await expect(fetchBtcSpotTicker(controller.signal, fetcher)).resolves.toBeNull();
  expect(fetcher).toHaveBeenCalledOnce();
  expect(fetcher).toHaveBeenCalledWith(BTC_TICKER_URL, expect.objectContaining({
    credentials: 'omit', referrerPolicy: 'no-referrer', redirect: 'error', cache: 'no-store',
  }));
});
