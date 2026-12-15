import type { Bar } from './MarketDataProvider';
import { defaultMarketProxyUrl } from './EdgeYahooProvider';
import { marketProxyAccess, type MarketProxyAccess } from './marketProxyAccess';

import { mexcPairParts, type MexcMarket } from '../holdings/mexcPair';
export { mexcPairParts, type MexcMarket } from '../holdings/mexcPair';

const DAYS = 180;
const UTC_DAY_SECONDS = 86_400;

/** Keep an intraday snapshot provisional even if the user leaves this page open past the boundary. */
export function mexcDailyCandleFinal(openTime: number, observedAt: number): boolean {
  if (!Number.isFinite(openTime) || openTime <= 0 || !Number.isFinite(observedAt)) return false;
  return observedAt >= (Math.floor(openTime / UTC_DAY_SECONDS) + 1) * UTC_DAY_SECONDS;
}

export function mexcCandlesUrl(market: MexcMarket, pair: string, proxy = defaultMarketProxyUrl()) {
  if (!mexcPairParts(market, pair)) throw new Error('無法辨識 MEXC 交易對。');
  if (!proxy) throw new Error('MEXC 行情代理尚未設定。');
  const url = new URL(proxy);
  url.search = new URLSearchParams({ mexcMarket: market, mexcPair: pair }).toString();
  return url;
}

const INVALID = 'MEXC 回傳的 K 線資料格式不符。';

function decimal(value: unknown): number {
  if (typeof value === 'number') return value;
  if (typeof value === 'string' && /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(value)) return Number(value);
  return NaN;
}

function bar(timestamp: unknown, values: unknown[], factor: number): Bar {
  const time = decimal(timestamp) / factor;
  const [open, high, low, close, volume] = values.map(decimal);
  if (!Number.isSafeInteger(time) || time < 1 || time >= 10_000_000_000 ||
      open === undefined || high === undefined || low === undefined || close === undefined || volume === undefined ||
      ![open, high, low, close, volume].every(Number.isFinite) || low <= 0 || volume < 0 ||
      low > Math.min(open, close) || high < Math.max(open, close)) throw new Error(INVALID);
  return { time, open, high, low, close, volume };
}

function spotBars(payload: unknown): Bar[] {
  if (!Array.isArray(payload) || payload.length > DAYS) throw new Error(INVALID);
  return payload.map((row: unknown) => {
    if (!Array.isArray(row) || row.length < 6) throw new Error(INVALID);
    return bar(row[0], row.slice(1, 6), 1000);
  });
}

function record(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(INVALID);
  return value as Record<string, unknown>;
}

function futuresBars(payload: unknown): Bar[] {
  const result = record(payload);
  if (result.success !== true || result.code !== 0) throw new Error('MEXC 合約行情暫不可用，請確認交易對或稍後再試。');
  const data = record(result.data);
  const time = data.time;
  if (!Array.isArray(time) || time.length > DAYS) throw new Error(INVALID);
  const fields = [data.open, data.high, data.low, data.close, data.vol].map((field) => {
    if (!Array.isArray(field) || field.length !== time.length) throw new Error(INVALID);
    return field;
  });
  return time.map((timestamp, index) => bar(timestamp, fields.map((field) => field[index]), 1));
}

export function parseMexcCandles(market: MexcMarket, payload: unknown): Bar[] {
  const bars = market === 'spot' ? spotBars(payload) : futuresBars(payload);
  bars.sort((a, b) => a.time - b.time);
  if (bars.some((row, i) => i > 0 && row.time === bars[i - 1]?.time)) throw new Error(INVALID);
  return bars;
}

/** Use the site's gated proxy; never send any MEXC credentials or substitute another market. */
export async function loadMexcCandles(
  market: MexcMarket,
  pair: string,
  signal: AbortSignal,
  { proxy, access = marketProxyAccess, fetcher = fetch }: {
    proxy?: string;
    access?: Pick<MarketProxyAccess, 'fetch'>;
    fetcher?: typeof fetch;
  } = {},
): Promise<Bar[]> {
  const url = mexcCandlesUrl(market, pair, proxy);
  const response = await access.fetch(fetcher, url.href, {
    method: 'GET', signal, credentials: 'omit', referrerPolicy: 'no-referrer', redirect: 'error',
    cache: 'no-store',
  });
  if (response.status === 404) {
    const failure: unknown = await response.json().catch(() => null);
    if (failure && typeof failure === 'object' && 'error' in failure &&
      failure.error && typeof failure.error === 'object' &&
      'code' in failure.error && failure.error.code === 'mexc_pair_unavailable') return [];
  }
  if (!response.ok) throw new Error(`MEXC 行情暫不可用（HTTP ${response.status}）。`);
  const payload: unknown = await response.json().catch(() => { throw new Error(INVALID); });
  return parseMexcCandles(market, payload);
}
