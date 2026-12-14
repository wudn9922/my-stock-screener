import { describe, expect, it } from 'vitest';
import { chartQuoteStatus, quoteStatus } from '../src/market-data/quoteStatus';
import { formatLiveTime, inRegularSession } from '../src/market-data/LiveQuotes';
import { getMarketProfile } from '../src/market-data/MarketProfile';
const ms = Date.parse;
describe('regular-session quote labels', () => {
  it('labels both TW and US receive times in Taipei, including midnight', () => {
    const tw = ms('2026-11-04T04:57:11Z'), us = ms('2026-11-04T16:00:01Z');
    expect(quoteStatus('2317.TW', { dataState: 'live', asOf: tw / 1000 }, tw, tw)).toBe('即時報價 · 更新於 12:57:11 台北');
    expect(chartQuoteStatus('NVDA', { dataState: 'delayed', asOf: us / 1000 }, us, us)).toBe('延遲報價 · 更新於 00:00:01 台北');
  });
  it('uses the receive time in an open TW session', () => {
    const now = ms('2026-11-04T04:20:00Z');
    expect(quoteStatus('2330.TW', { asOf: now / 1000 - 900 }, now, now)).toBe(`延遲報價 · 更新於 ${formatLiveTime(now)}`);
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
  it('preserves the candle source label for open sessions and simulation', () => {
    const now = ms('2026-11-04T04:20:00Z');
    expect(chartQuoteStatus('2330.TW', null, now, now)).toBe(`延遲報價 · 更新於 ${formatLiveTime(now)}`);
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
