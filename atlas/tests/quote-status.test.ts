import { afterEach, describe, expect, it, vi } from 'vitest';
import calendar from './fixtures/market-calendar.json';
import { MarketCalendarStore, marketCalendar } from '../src/market-data/MarketCalendar';
import { chartQuoteStatus, quoteStatus, staleDailyBarStatus } from '../src/market-data/quoteStatus';
import { inRegularSession } from '../src/market-data/LiveQuotes';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import type { BarResult, Quote } from '../src/market-data/MarketDataProvider';
import { referenceQuoteSource } from '../src/ui/referenceQuoteSource';
const ms = Date.parse;
describe('regular-session quote labels', () => {
  it('labels both TW and US receive times in Taipei, including midnight', () => {
    const tw = ms('2026-11-04T04:57:11Z'), us = ms('2026-11-04T16:00:01Z');
    expect(quoteStatus('2317.TW', { dataState: 'live', asOf: tw / 1000 }, tw, tw)).toBe('即時報價 · 更新於 12:57:11 台北');
    expect(chartQuoteStatus('NVDA', { dataState: 'delayed', asOf: us / 1000 }, us, us)).toBe('延遲報價 · 更新於 00:00:01 台北');
  });
  const noon = ms('2026-12-23T12:25:06+08:00'), retrievedAt = noon / 1000;
  const yesterday = ms('2026-12-22T13:30:00+08:00') / 1000;
  const archive = { source: 'GitHub 永久封存 · 交易日', dataState: 'delayed', retrievedAt } as const;
  it.each(['2851.TW', '6488.TWO'])('shows the previous archived close instead of its retrieval time (%s)', symbol => {
    const quote = { ...archive, asOf: yesterday };
    expect(quoteStatus(symbol, quote, noon, noon)).toBe('昨收 12/22');
    expect(chartQuoteStatus(symbol, quote, noon, noon)).toBe('昨收 12/22');
  });
  it('uses a current delayed quote’s observation clock, not the later fetch or receive clock', () => {
    const ten = ms('2026-12-23T10:00:13+08:00') / 1000;
    expect(quoteStatus('2851.TW', { asOf: ten, retrievedAt, dataState: 'delayed' }, noon + 2000, noon))
      .toBe('延遲報價 · 更新於 10:00:13 台北');
    expect(quoteStatus('2851.TW', { asOf: ten, retrievedAt, dataState: 'live' }, noon, noon))
      .toBe('即時報價 · 更新於 12:25:06 台北');
  });
  it('does not call an older close yesterday, a prior intraday print a close, or an archive a current print', () => {
    expect(quoteStatus('2851.TW', { ...archive, asOf: yesterday - 86400 }, noon, noon)).toBe('收盤 12/21');
    expect(quoteStatus('2851.TW', { asOf: yesterday - 3600, dataState: 'live' }, noon, noon)).toBe('最近報價 12/22');
    expect(quoteStatus('2851.TW', { ...archive, asOf: retrievedAt - 1200 }, noon, noon)).toBe('封存參考價 12/23');
    expect(quoteStatus('2851.TW', { asOf: ms('2026-12-23T08:50:00+08:00') / 1000 }, noon, noon)).toBe('最近報價 12/23');
  });
  it.each([undefined, 0, NaN, Infinity, retrievedAt + 60])('never invents a date or current price from an unknown print (%s)', asOf => {
    expect(quoteStatus('2851.TW', { ...archive, asOf }, noon, noon)).toBe('報價時間未確認');
  });
  it('does not alter the TW index, demo or closed-session policy', () => {
    expect(quoteStatus('^TWII', { ...archive, asOf: yesterday }, noon, noon)).toBe('延遲報價 · 更新於 12:25:06 台北');
    expect(quoteStatus('2851.TW', { ...archive, asOf: yesterday, dataState: 'simulated' }, noon, noon)).toBe('模擬報價 · 更新於 12:25:06 台北');
    expect(quoteStatus('2851.TW', { ...archive, asOf: yesterday }, noon, ms('2026-12-23T14:00:00+08:00')))
      .toBe('已收盤 · 最後成交 12/22 13:30 台北');
  });
  it('uses the last regular trade after close, including the final-print polling grace', () => {
    const trade = ms('2026-11-04T05:30:00Z') / 1000, now = ms('2026-11-04T05:31:00Z');
    expect(inRegularSession(getMarketProfile('2330.TW'), now)).toBe(true);
    expect(quoteStatus('2330.TW', { asOf: trade }, now, now)).toBe('已收盤 · 最後成交 11/04 13:30 台北');
  });
  it.each(['2026-11-04T13:00:00Z', '2026-11-04T21:05:00Z', '2026-11-07T16:00:00Z'])('uses the regular trade in pre/postmarket and on weekends (%s)', date => {
    expect(quoteStatus('AAPL', { asOf: ms('2026-11-03T21:00:00Z') / 1000 }, ms(date), ms(date))).toBe('已收盤 · 最後成交 11/04 05:00 台北');
  });
  it('handles US daylight saving hours and never fabricates a missing/future trade', () => {
    expect(quoteStatus('AAPL', null, undefined, ms('2026-07-06T14:00Z'))).toBe('延遲報價 · 更新於 —');
    expect(quoteStatus('AAPL', { asOf: Infinity }, undefined, ms('2026-11-04T23:00Z'))).toBe('已收盤 · 最後成交 —');
    expect(quoteStatus('AAPL', { asOf: ms('2026-11-05T01:00Z') / 1000 }, undefined, ms('2026-11-04T23:00Z'))).toBe('已收盤 · 最後成交 —');
  });
  it('shows only session status when a closed candle source lacks its own trade time', () => {
    const now = ms('2026-12-06T08:37:00Z');
    const headerTrade = { asOf: ms('2026-12-04T21:00:00Z') / 1000 } as const;
    expect(quoteStatus('NVDA', headerTrade, now, now)).toBe('已收盤 · 最後成交 12/05 05:00 台北');
    expect(chartQuoteStatus('NVDA', { asOf: 0, dataState: 'delayed' }, now, now)).toBe('已收盤');
    expect(chartQuoteStatus('NVDA', headerTrade, now, now)).toBe('已收盤 · 最後成交 12/05 05:00 台北');
  });
  it('does not give a quote-less Taiwan candle a fresh timestamp; preserves simulation', () => {
    const now = ms('2026-11-04T04:20:00Z');
    expect(chartQuoteStatus('2330.TW', null, now, now)).toBe('報價時間未確認');
    expect(chartQuoteStatus('NVDA', { asOf: 0, dataState: 'simulated' }, undefined, 0)).toBe('模擬報價 · 更新於 —');
  });
  it('labels the overnight Taipei date explicitly on a US Friday close', () => {
    const lastTrade = ms('2026-12-04T21:00:00Z') / 1000;
    expect(quoteStatus('AAPL', { asOf: lastTrade }, undefined, ms('2026-12-06T03:00:00Z')))
      .toBe('已收盤 · 最後成交 12/05 05:00 台北');
  });
  it('preserves the simulation label', () => {
    expect(quoteStatus('AAPL', { asOf: 0, dataState: 'simulated' }, undefined, 0)).toBe('模擬報價 · 更新於 —');
  });
});


describe('daily source details while Taiwan stocks are trading', () => {
  const now = ms('2026-12-23T12:25:06+08:00'), prior = ms('2026-12-22T13:30:00+08:00') / 1000;
  const quote: Quote = { symbol: '2851.TW', price: 42.45, change: 0.15, changePercent: 0.35, asOf: prior,
    dataState: 'delayed', source: 'GitHub 永久封存', retrievedAt: now / 1000 };
  const history: BarResult = { bars: [{ time: prior, open: 42.3, high: 42.5, low: 42.25, close: 42.45, volume: 1000 }],
    source: 'GitHub 永久封存', priceBasis: 'split-adjusted', cacheStatus: 'fresh', session: 'regular',
    dataState: 'delayed', delayed: true, adjusted: true, asOf: now / 1000, quote };
  it('keeps retrieval, price date, volume scope and cache provenance separate', () => {
    const fresh = referenceQuoteSource(quote.symbol, '1D', history, now);
    expect(fresh).toContain('昨收 12/22 · GitHub 永久封存');
    expect(fresh).toContain('本次取得 · 分割已調整 · 取得 2026/12/23');
    expect(fresh).toContain('最後 K 棒 2026/12/22');
    expect(fresh).toContain('台股成交量以 K 線來源為準');
    expect(fresh).not.toMatch(/最新|延遲報價/);
    expect(referenceQuoteSource(quote.symbol, '1D', { ...history, cacheStatus: 'cached' }, now)).toContain('較早取得');
    expect(referenceQuoteSource(quote.symbol, '1D', { ...history, sourceStale: true }, now)).toContain('舊資料');
  });
  it('does not mistake archived candles for a stale header quote or override an unrelated source display', () => {
    const currentQuote = { ...quote, source: 'Yahoo', asOf: now / 1000 - 1200 };
    expect(referenceQuoteSource(quote.symbol, '1D', { ...history, quote: currentQuote }, now)).toBeNull();
    expect(referenceQuoteSource(quote.symbol, '5m', history, now)).toBeNull();
    expect(referenceQuoteSource('AAPL', '1D', history, now)).toBeNull();
    expect(referenceQuoteSource('^TWII', '1D', history, now)).toBeNull();
  });
});

describe('last daily archive age in completed exchange sessions', () => {
  afterEach(() => { vi.restoreAllMocks(); });
  async function verifiedCalendar(now: number) {
    const store = new MarketCalendarStore({ url: 'https://example.test/calendar', fetcher: async () => Response.json(calendar) });
    await store.ensure(now);
    vi.spyOn(marketCalendar, 'recentSessions').mockImplementation(store.recentSessions.bind(store));
    vi.spyOn(marketCalendar, 'sessionForDate').mockImplementation(store.sessionForDate.bind(store));
  }
  it('warns even if an old archive date falls outside the available calendar, using exchange-local candle dates', async () => {
    const now = ms('2026-12-23T10:00:00Z');
    await verifiedCalendar(now);
    for (const [symbol, day, date] of [['4304.TWO', '2026-12-04', '12/04'], ['INTZ', '2026-11-04', '11/04']] as const) {
      const print = ms(day + (symbol === 'INTZ' ? 'T21:00:00Z' : 'T05:30:00Z')) / 1000;
      const status = chartQuoteStatus(symbol, { source: 'GitHub 永久封存', dataState: 'delayed', asOf: print }, now, now);
      expect(status).toContain('資料停在 ' + date);
      expect(status).not.toContain('已收盤');
    }
    expect(staleDailyBarStatus('INTZ', '2020-01-02', now)).toContain('資料停在 01/02');
    expect(staleDailyBarStatus('^GSPC', '2026-11-04', now)).toBeNull();
  });
  it('does not count Thanksgiving, the weekend, or the in-progress US session as completed', async () => {
    const earlyClose = ms('2026-11-27T18:00:00Z');
    await verifiedCalendar(earlyClose);
    expect(staleDailyBarStatus('INTZ', '2026-11-20', earlyClose - 1)).toBeNull();
    expect(staleDailyBarStatus('INTZ', '2026-11-20', earlyClose)).toContain('資料停在 11/20');
    const fifth = ms('2026-11-30T22:00:00Z');
    expect(staleDailyBarStatus('INTZ', '2026-11-20', fifth)).toContain('資料停在 11/20');
    expect(staleDailyBarStatus('INTZ', '2026-11-24', fifth)).toBeNull();
    expect(staleDailyBarStatus('INTZ', '2026-11-20', earlyClose, ['2026-11-24'])).toBeNull();
    expect(staleDailyBarStatus('4304.TWO', '2026-11-20', ms('2035-01-01T22:00:00Z'))).toBeNull();
  });
});
