import { describe, expect, it } from 'vitest';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import { selectExtendedQuote, type ExtendedSnapshot } from '../src/market-data/extendedQuotes';
import { watchlistDailyIsStale, watchlistMarketCutoff, watchlistQuoteStatus } from '../src/market-data/watchlistQuotePolicy';
import type { Quote } from '../src/market-data/MarketDataProvider';
const unix = (date: string) => Date.parse(date) / 1000;
const session = (open: string, close: string, earlyClose = false) => ({ open: unix(open), close: unix(close), earlyClose });
const calendar = new MarketCalendarStore({ url: 'https://calendar.example/calendar.json', fetcher: async () => Response.json({
  version: 1, generatedAt: '2026-11-25T00:00:00Z', validFrom: '2026-11-23', validTo: '2026-12-01',
  markets: {
    US: { timezone: 'America/New_York', sessions: {
      '2026-11-24': session('2026-11-24T14:30:00Z', '2026-11-24T21:00:00Z'),
      '2026-11-25': session('2026-11-25T14:30:00Z', '2026-11-25T21:00:00Z'),
      '2026-11-27': session('2026-11-27T14:30:00Z', '2026-11-27T18:00:00Z', true),
      '2026-11-30': session('2026-11-30T14:30:00Z', '2026-11-30T21:00:00Z'),
    } },
    TW: { timezone: 'Asia/Taipei', sessions: { '2026-11-30': session('2026-11-30T01:00:00Z', '2026-11-30T05:30:00Z') } },
  },
}) });
describe('watchlist completed exchange session', () => {
  it('counts one trading session across a closure and weekend, and accepts the early close', async () => {
    const mondayBeforeOpen = Date.parse('2026-11-30T13:00:00Z');
    await calendar.ensure(mondayBeforeOpen);
    const cutoff = watchlistMarketCutoff('US', mondayBeforeOpen, calendar);
    expect(cutoff).toEqual({ lastCompletedDay: '2026-11-27', lastCompletedClose: unix('2026-11-27T18:00:00Z'), oldestVisibleDay: '2026-11-25' });
    expect(watchlistDailyIsStale('2026-11-25', cutoff)).toBe(false);
    expect(watchlistDailyIsStale('2026-11-24', cutoff)).toBe(true);
  });
  it('distinguishes a source post-close publication timestamp from the NY date of the close', async () => {
    const now = Date.parse('2026-11-27T23:30:00Z');
    await calendar.ensure(now);
    const asOf = unix('2026-11-27T18:04:46Z');
    const quote: Quote = { symbol: 'ORCL', asOf, dataState: 'delayed', price: 94, change: 0, changePercent: 0 };
    expect(watchlistQuoteStatus('ORCL', quote, { time: unix('2026-11-27T14:30:00Z') }, now, now, calendar))
      .toBe('已收盤 · 11/27 收盤（紐約）');
    expect(watchlistQuoteStatus('ORCL', quote, undefined, now, now, calendar)).toBe('已收盤');
    expect(watchlistQuoteStatus('^N225', undefined, { time: unix('2026-11-27T00:00:00Z') }, now, now, calendar))
      .toBe('交易時段未確認 · 指數報價 —');
  });
  it.each([
    ['2026-11-30T12:31:00Z', '盤前 · 11/27 收盤（紐約）'],
    ['2026-11-27T19:10:00Z', '盤後 · 11/27 收盤（紐約）'], // Friday's 13:00 early close
    ['2026-11-28T12:31:00Z', '已收盤 · 11/27 收盤（紐約）'],
    ['2026-11-30T08:30:00Z', '已收盤 · 11/27 收盤（紐約）'],
  ])('labels the exchange phase at %s independently of the retained close', async (clock, label) => {
    const now = Date.parse(clock);
    await calendar.ensure(now);
    expect(watchlistQuoteStatus('OKTA', undefined, { time: unix('2026-11-27T14:30:00Z') }, now, now, calendar)).toBe(label);
    expect(watchlistQuoteStatus('OKTA', undefined, undefined, now, now, calendar)).toBe(label.split(' · ')[0]);
  });
  it('does not give a US index an extended stock session', async () => {
    const now = Date.parse('2026-11-30T12:31:00Z');
    await calendar.ensure(now);
    expect(watchlistQuoteStatus('^GSPC', undefined, { time: unix('2026-11-27T14:30:00Z') }, now, now, calendar))
      .toBe('已收盤 · 11/27 收盤（紐約）');
  });
  it('does not use premarket fallback on a calendar-confirmed holiday', async () => {
    const now = Date.parse('2026-11-26T12:31:00Z');
    await calendar.ensure(now);
    expect(watchlistQuoteStatus('OKTA', undefined, { time: unix('2026-11-25T14:30:00Z') }, now, now, calendar))
      .toBe('已收盤 · 11/25 收盤（紐約）');
  });
  it('hides older extended values even when there is no visible daily quote date', async () => {
    const now = Date.parse('2026-11-30T13:00:00Z');
    await calendar.ensure(now);
    const cutoff = watchlistMarketCutoff('US', now, calendar)!;
    const snapshot: ExtendedSnapshot = { version: 1, symbol: 'MSTR', source: 'Yahoo', checkedAt: '2026-11-30T13:00:00Z',
      pre: { status: 'unavailable' }, post: { status: 'stale', asOf: '2026-11-24T23:30:00Z', price: 83.24 } };
    expect(selectExtendedQuote('MSTR', undefined, snapshot, now / 1000, { calendar, notBefore: cutoff.lastCompletedClose })).toBeUndefined();
    snapshot.post = { status: 'ok', asOf: '2026-11-27T20:00:00Z', price: 95 };
    expect(selectExtendedQuote('MSTR', undefined, snapshot, now / 1000, { calendar, notBefore: cutoff.lastCompletedClose })?.price).toBe(95);
  });
});
