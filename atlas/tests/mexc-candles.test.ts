import { describe, expect, it, vi } from 'vitest';
import { loadMexcCandles, mexcCandlesUrl, mexcDailyCandleFinal, mexcPairParts, parseMexcCandles } from '../src/market-data/MexcCandleProvider';

const PROXY = 'https://atlas.test/functions/v1/market-chart';
const TIME = 1_796_169_600;
const DAY = 86_400;
const LONG = [100, 115, 98, 112, 18] as const;
const SHORT = [114, 117, 97, 100, 17] as const;
const spot = (time: number, row: readonly number[]) => [time * 1000, ...row.map(String)];
const futures = { success: true, code: 0, data: { time: [TIME], open: [100], high: [115], low: [98], close: [112], vol: [18] } };

describe('MEXC read-only candles', () => {
  it('keeps public spot and futures identities distinct on the gated proxy', () => {
    const spotUrl = mexcCandlesUrl('spot', 'BTC/USDT', PROXY);
    expect(spotUrl.href).toBe(`${PROXY}?mexcMarket=spot&mexcPair=BTC%2FUSDT`);
    const futuresUrl = mexcCandlesUrl('futures', 'BTC_USDT', PROXY);
    expect(futuresUrl.href).toBe(`${PROXY}?mexcMarket=futures&mexcPair=BTC_USDT`);
    expect(mexcPairParts('spot', 'ETH/USDT')).toEqual({ base: 'ETH', quote: 'USDT' });
    for (const pair of ['USDT/USDT', 'ETH/BTC', 'BTC_USDT', 'BTC/USDT\n', 'BTC/USDT?x=1', 'https://example.com']) {
      expect(() => mexcCandlesUrl('spot', pair, PROXY)).toThrow('無法辨識');
    }
    for (const pair of ['BTC/USDT', 'USDT_USDT', 'BTC_USDC', 'BTC_USDT\n']) {
      expect(() => mexcCandlesUrl('futures', pair, PROXY)).toThrow('無法辨識');
    }
  });

  it('normalizes spot milliseconds and futures seconds into chronological OHLCV', () => {
    const expected = { time: TIME, open: 100, high: 115, low: 98, close: 112, volume: 18 };
    expect(parseMexcCandles('spot', [spot(TIME + DAY, SHORT), spot(TIME, LONG)])).toEqual([
      expected, { time: TIME + DAY, open: 114, high: 117, low: 97, close: 100, volume: 17 },
    ]);
    expect(parseMexcCandles('futures', futures)).toEqual([expected]);
    expect(parseMexcCandles('spot', [])).toEqual([]);
  });

  it('rejects invalid candle bounds, volume, arrays, duplicate times and exchange failures', () => {
    for (const payload of [null, [spot(TIME, [100, 99, 98, 112, 18])], [spot(TIME, [100, 115, 98, 112, -1])],
      [spot(TIME, [100, 115, 0, 112, 18])], [spot(0, LONG)], [spot(TIME, LONG), spot(TIME, SHORT)], [[TIME * 1000, '  ', 1, 1, 1, 1]]]) {
      expect(() => parseMexcCandles('spot', payload)).toThrow('資料格式不符');
    }
    expect(() => parseMexcCandles('futures', { ...futures, data: { ...futures.data, open: [100, 101] } })).toThrow('資料格式不符');
    expect(() => parseMexcCandles('futures', { ...futures, data: { ...futures.data, time: [TIME * 1000] } })).toThrow('資料格式不符');
    expect(() => parseMexcCandles('futures', { ...futures, success: false, code: 1001 })).toThrow('行情暫不可用');
  });

  it('uses the shared Atlas gate without cookies or redirects', async () => {
    const signal = new AbortController().signal;
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(JSON.stringify([spot(TIME, LONG)])));
    const access = { fetch: vi.fn((f: typeof fetch, url: string, options?: RequestInit) => f(url, options)) };
    const load = () => loadMexcCandles('spot', 'BTC/USDT', signal, { fetcher, access, proxy: PROXY });
    await expect(load()).resolves.toHaveLength(1);
    expect(access.fetch).toHaveBeenCalledOnce();
    expect(fetcher).toHaveBeenCalledWith(`${PROXY}?mexcMarket=spot&mexcPair=BTC%2FUSDT`, {
      method: 'GET', credentials: 'omit', signal, referrerPolicy: 'no-referrer', redirect: 'error', cache: 'no-store',
    });
    fetcher.mockResolvedValue(new Response(JSON.stringify({ error: { code: 'mexc_pair_unavailable' } }), { status: 404 }));
    await expect(load()).resolves.toEqual([]);
    fetcher.mockResolvedValue(new Response(null, { status: 404 }));
    await expect(load()).rejects.toThrow('HTTP 404');
    fetcher.mockResolvedValue(new Response(null, { status: 502 }));
    await expect(load()).rejects.toThrow('HTTP 502');
    await expect(loadMexcCandles('spot', 'BTC/USDT', signal, { proxy: '', fetcher, access })).rejects.toThrow('尚未設定');
    expect(access.fetch).toHaveBeenCalledTimes(4);
  });
});

it('uses the exchange UTC candle boundary, not Taipei midnight or the clock after a snapshot', () => {
  const ts = (value: string) => Date.parse(value) / 1000;
  const start = ts('2026-12-15T00:00:00Z');
  expect(mexcDailyCandleFinal(start, ts('2026-12-16T00:00:00+08:00'))).toBe(false);
  expect(mexcDailyCandleFinal(start, ts('2026-12-16T07:59:59+08:00'))).toBe(false);
  expect(mexcDailyCandleFinal(start, ts('2026-12-16T08:00:00+08:00'))).toBe(true);
  expect(mexcDailyCandleFinal(NaN, start)).toBe(false);
});
