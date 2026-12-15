/** Read-only, unsigned market data on the same Binance host as the completed daily candles.
 * https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints#24hr-ticker-price-change-statistics
 */
export const BTC_TICKER_URL = 'https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT';

export function parseBtcSpotTicker(value: unknown, now = Date.now()) {
  if (!value || typeof value !== 'object' || !('symbol' in value) || value.symbol !== 'BTCUSDT' ||
      !('closeTime' in value) || typeof value.closeTime !== 'number' || !Number.isSafeInteger(value.closeTime) ||
      !('openTime' in value) || typeof value.openTime !== 'number' || !Number.isSafeInteger(value.openTime) ||
      !('lastPrice' in value) || !('priceChangePercent' in value)) return null;
  const elapsed = now - value.closeTime;
  // Small clock skew is possible; a cached quote older than 5 minutes is not a fresh snapshot.
  if (elapsed < -60_000 || elapsed > 5 * 60_000 ||
      Math.abs(value.closeTime - value.openTime - 86_400_000) > 60_000) return null;
  const number = (raw: unknown) => typeof raw === 'string' && /^-?\d+(?:\.\d+)?$/.test(raw) ? Number(raw) : NaN;
  const price = number(value.lastPrice), change = number(value.priceChangePercent);
  if (!Number.isFinite(price) || price <= 0 || !Number.isFinite(change) || change < -100) return null;
  return { price, change, stamp: value.closeTime / 1000 };
}

export async function fetchBtcSpotTicker(signal: AbortSignal, fetcher: typeof fetch = fetch) {
  const response = await fetcher(BTC_TICKER_URL, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(6_000)]),
    cache: 'no-store', credentials: 'omit', referrerPolicy: 'no-referrer', redirect: 'error',
  });
  if (!response.ok) return null;
  return parseBtcSpotTicker(await response.json());
}
