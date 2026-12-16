import { describe, expect, it, vi } from 'vitest';
import { marketCalendar } from '../src/market-data/MarketCalendar';
import { awaitingIndexQuote, overseasIndexObservation, regularPrintLag } from '../src/pages/overseasIndexObservation';
import { worldClosedIndexQuote, withWorldConfirmedClose, performanceRow, repeatedDailyCandle, smallWorldDayMove } from '../src/pages/worldPerformance';
import { breakoutTestLabel } from '../src/ui/BreakoutCard';
import { hasKnownIndexVolume, indexAxisColor } from '../src/ui/MiniChart';
import { timeChartPaddedRange } from '../src/ui/rates/TimeChart';
import { palette } from '../src/app/palette';
import type { LiveDaily } from '../src/market-data/LiveQuotes';

const unix = (iso: string) => Date.parse(iso) / 1000;
const previous = unix('2026-12-14T00:00:00Z');
const today = unix('2026-12-15T00:00:00Z');
const candle = { time: today, open: 99, high: 111, low: 98, close: 104, volume: 0 };

describe('Batch XVII regional index display', () => {
  it.each([
    ['^N225','15:30:00+09:00'], ['^KS11','15:30:00+09:00'], ['000001.SS','15:00:00+08:00'],
    ['^HSI','16:10:00+08:00'], ['^AXJO','16:10:00+11:00'],
  ])('advances %s only on source-matched session closure', (symbol, time) => {
    const close = unix('2026-12-15T' + time);
    const bars = [{ time: unix('2026-11-14T00:00:00Z'), close: 100 }, { time: previous, close: 103 }];
    const live: LiveDaily = { symbol, bars: [candle], retrievedAt: close + 120, quote: {
      symbol, price: 104, change: 1, changePercent: .97, asOf: close, indexObservation: { asOf: close },
    } };
    const final = worldClosedIndexQuote(symbol, '2026-12-15', live, close + 120);
    expect(final?.day).toBe('2026-12-15');
    const next = withWorldConfirmedClose(symbol, bars, final);
    expect(next.at(-1)).toEqual({ time: today, close: 104 });
    expect(performanceRow(next).r1m).toBeCloseTo(4);
    expect(worldClosedIndexQuote(symbol, '2026-12-16', live, close + 120)).toBeNull();
    expect(worldClosedIndexQuote(symbol, '2026-12-15', { ...live, bars: [] }, close + 120)).toBeNull();
    expect(worldClosedIndexQuote(symbol, '2026-12-15', { ...live, bars: [{ ...candle, time: previous }] }, close + 120)).toBeNull();
  });
  it.each([
    ['^HSI', '2026-12-24', '09:30:00+08:00', '12:00:00+08:00', '12:10:00+08:00'],
    ['^HSI', '2026-12-31', '09:30:00+08:00', '12:00:00+08:00', '12:10:00+08:00'],
    ['^HSI', '2027-12-24', '09:30:00+08:00', '12:00:00+08:00', '12:10:00+08:00'],
    ['^AXJO', '2026-12-24', '10:00:00+11:00', '14:10:00+11:00', '14:10:00+11:00'],
    ['^AXJO', '2026-12-31', '10:00:00+11:00', '14:10:00+11:00', '14:10:00+11:00'],
    ['^AXJO', '2027-12-31', '10:00:00+11:00', '14:10:00+11:00', '14:10:00+11:00'],
  ])('uses the dated official %s %s half-session for cards, table and comparison endpoints', (symbol, date, start, end, at) => {
    const close = unix(date + 'T' + at);
    const regular = { start: unix(date + 'T' + start), end: unix(date + 'T' + end) };
    const daily = { ...candle, time: unix(date + 'T00:00:00Z') };
    const previousDay = { ...daily, time: daily.time - 86400, close: 103 };
    const observation = (asOf: number, hours?: typeof regular, bars = [daily]): LiveDaily => ({
      symbol, bars, retrievedAt: close + 120,
      quote: { symbol, price: 104, change: 1, changePercent: .97, asOf, indexObservation: { asOf, regular: hours } },
    });
    const now = close + 120;
    const scheduled = observation(close, regular);
    expect(worldClosedIndexQuote(symbol, date, scheduled, now)?.day).toBe(date);
    expect(overseasIndexObservation(symbol, date, scheduled, now)).toMatch(/^收盤 /);
    const rollingHours = { start: regular.start + 86400, end: regular.end + 86400 };
    const corroborated = worldClosedIndexQuote(symbol, date, observation(close, rollingHours), now);
    expect(withWorldConfirmedClose(symbol, [previousDay], corroborated).at(-1)).toEqual({ time: daily.time, close: 104 });
    const unconfirmed = observation(close - 1, regular);
    expect(worldClosedIndexQuote(symbol, date, unconfirmed, now)).toBeNull();
    expect(overseasIndexObservation(symbol, date, unconfirmed, now)).not.toMatch(/^收盤 /);
    expect(worldClosedIndexQuote(symbol, date, observation(close, rollingHours, [{ ...daily, time: previousDay.time }]), now)).toBeNull();
    expect(worldClosedIndexQuote(symbol, date, observation(close, rollingHours, [{ ...daily, close: 103 }]), now)).toBeNull();
    expect(worldClosedIndexQuote(symbol, date, observation(close, { ...regular, end: close + 3600 }), now)).toBeNull();
    const elapsedHours = { ...regular, end: close - 16 * 60 };
    expect(worldClosedIndexQuote(symbol, date, observation(close, elapsedHours), now)?.day).toBe(date);
    expect(worldClosedIndexQuote(symbol, date, observation(close, elapsedHours, []), now)).toBeNull();
    expect(worldClosedIndexQuote(symbol, date, observation(regular.end, regular), now)?.day ?? null)
      .toBe(symbol === '^HSI' ? null : date);
  });

  it.each([
    ['^HSI', '2026-12-25', '16:10:00+08:00'],
    ['^AXJO', '2026-12-25', '16:10:00+11:00'],
    ['^AXJO', '2026-12-28', '16:10:00+11:00'],
    ['^HSI', '2027-01-01', '16:10:00+08:00'],
  ])('won’t use synthetic matching quote and daily data on the %s %s holiday', (symbol, date, at) => {
    const close = unix(date + 'T' + at);
    const live: LiveDaily = {
      symbol, bars: [{ ...candle, time: unix(date + 'T00:00:00Z') }], retrievedAt: close + 120,
      quote: {
        symbol, price: 104, change: 1, changePercent: .97, asOf: close,
        indexObservation: { asOf: close, regular: { start: close - 6 * 3600, end: close } },
      },
    };
    expect(worldClosedIndexQuote(symbol, date, live, close + 120)).toBeNull();
    expect(overseasIndexObservation(symbol, date, live, close + 120)).not.toMatch(/^收盤 /);
  });

  it.each([['^HSI', '+08:00'], ['^AXJO', '+11:00']])('keeps the regular January %s 16:10 close', (symbol, zone) => {
    const date = '2027-01-04';
    const close = unix(date + 'T16:10:00' + zone);
    const live: LiveDaily = {
      symbol, bars: [{ ...candle, time: unix(date + 'T00:00:00Z') }], retrievedAt: close + 120,
      quote: { symbol, price: 104, change: 1, changePercent: .97, asOf: close, indexObservation: { asOf: close } },
    };
    expect(worldClosedIndexQuote(symbol, date, live, close + 120)?.day).toBe(date);
    const early = unix(date + 'T14:10:00' + zone);
    expect(worldClosedIndexQuote(symbol, date, { ...live, quote: { ...live.quote!, asOf: early, indexObservation: { asOf: early } } }, close + 120)).toBeNull();
  });

  it('does not manufacture data when both archive and raw quote lack a verified close', () => {
    const bars = [candle];
    expect(withWorldConfirmedClose('^AXJO', bars, null)).toBe(bars);
  });
  it('does not suppress genuine equal closes or round a small verified move to zero', () => {
    const friday = { ...candle, time: previous, close: 6075.43 };
    const monday = { ...candle, high: 112, close: 6075.1499 };
    expect(repeatedDailyCandle(friday, monday)).toBe(false);
    expect(repeatedDailyCandle(friday, { ...monday, close: friday.close })).toBe(false);
    expect(repeatedDailyCandle(friday, { ...friday, time: today })).toBe(true);
    expect(smallWorldDayMove((monday.close / friday.close - 1) * 100)).toBe('小跌 <0.01%');
    expect(smallWorldDayMove(0)).toBeNull();
    expect(smallWorldDayMove(-0)).toBeNull();
    expect(smallWorldDayMove(-0, true)).toBe('小跌 <0.01%');
    expect(smallWorldDayMove(0.003)).toBe('小漲 <0.01%');
  });
  it('uses a real US session for pending quote and reports only measured in-session lag', () => {
    const open = unix('2026-12-15T14:30:00Z'), end = unix('2026-12-15T21:00:00Z'), now = open + 3600;
    const session = vi.spyOn(marketCalendar, 'session').mockReturnValue({ open, close: end, earlyClose: false });
    try {
      expect(awaitingIndexQuote('^GSPC', '2026-12-14', now)).toBe(true);
      expect(awaitingIndexQuote('^GSPC', '2026-12-15', now)).toBe(false);
      expect(awaitingIndexQuote('^GSPC', '2026-12-14', end)).toBe(false);
      expect(awaitingIndexQuote('^N225', '2026-12-14', now)).toBe(false);
      expect(regularPrintLag(now - 900, now, open, end)).toBe(15);
      expect(regularPrintLag(now - 59, now, open, end)).toBeNull();
      expect(regularPrintLag(end - 900, end, open, end)).toBeNull();
      session.mockReturnValue(null);
      expect(awaitingIndexQuote('^GSPC','2026-12-14',now)).toBe(false);
    } finally { session.mockRestore(); }
  });
  it('keeps badge colors tied to market return and only draws supplied volume', () => {
    expect(indexAxisColor(-1, 'tw')).toBe(palette.green);
    expect(indexAxisColor(-1, 'us')).toBe(palette.red);
    expect(indexAxisColor(0, 'tw')).toBe(palette.axis);
    expect(hasKnownIndexVolume([candle, { ...candle, volume: 20, volumeUnknown: true }])).toBe(false);
    expect(hasKnownIndexVolume([{ ...candle, volume: 20 }])).toBe(true);
  });
  it('names a sampled day and test date independently and leaves the first year inside narrow charts', () => {
    expect(breakoutTestLabel('2026-12-11','2026-12-12T09:30:00Z','')).toBe('12/11 資料（12/12 測試）');
    expect(breakoutTestLabel('2026-12-11',null,'')).toBe('12/11 資料');
    for (const width of [340, 730, 880, 1170]) {
      const range = timeChartPaddedRange({ from: 0, to: 725 }, width, 0, 34);
      expect(range.to).toBe(725);
      expect((-range.from * width) / (range.to - range.from)).toBeCloseTo(34);
    }
  });
});
