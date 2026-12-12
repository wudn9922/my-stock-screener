import { afterEach, describe, expect, it, vi } from 'vitest';
import { applyChartDateRange, centerDateRange, resolveChartDate } from '../src/chart/ChartDateJump';
import { getMarketProfile } from '../src/market-data/MarketProfile';

const us = getMarketProfile('NVDA'), tw = getMarketProfile('2330.TW');
const candle = (value: string) => ({ time: Date.parse(value) / 1000 });
const daily = [candle('2026-12-04T00:00:00Z'), candle('2026-12-07T00:00:00Z')];

describe('loaded candle date resolution', () => {
  afterEach(() => { vi.useRealTimers(); });
  it('preserves canonical US daily/weekly/monthly UTC buckets', () => {
    vi.useFakeTimers({ now: new Date('2026-12-11T20:00Z') });
    expect(resolveChartDate('2026-12-04', daily, '1D', us)).toEqual({
      status: 'ok', date: '2026-12-04', time: daily[0]!.time,
    });
    const weekly = [candle('2026-11-30T00:00:00Z'), candle('2026-12-07T00:00:00Z')];
    expect(resolveChartDate('2026-12-04', weekly, '1W', us)).toMatchObject({ date: '2026-11-30' });
    const monthly = [candle('2026-11-01T00:00:00Z'), candle('2026-12-01T00:00:00Z')];
    expect(resolveChartDate('2026-11-19', monthly, '1M', us)).toMatchObject({ date: '2026-11-01' });
  });

  it.each([['1W', '2026-12-07'], ['1M', '2026-12-01']] as const)(
    'uses the final %s bucket only through the last available session', (tf, anchor) => {
      const bars = [candle(anchor)];
      const archive = { lastDate: '2026-12-11', status: 'archive' as const };
      vi.useFakeTimers({ now: new Date('2027-02-01T12:00Z') });
      const resolve = (day: string) => resolveChartDate(day, bars, tf, us, 'regular', { archive });
      expect(resolve('2026-12-11')).toEqual({ status: 'ok', date: anchor, time: bars[0].time, period: tf });
      expect(resolve('2026-12-12')).toMatchObject({ status: 'outside', last: '2026-12-11' });
      expect(resolve('2027-01-01')).toMatchObject({ status: 'outside' });
      vi.setSystemTime(new Date('2026-12-11T02:00Z')); // Still 12/10 in New York.
      expect(resolve('2026-12-11')).toMatchObject({ status: 'outside', last: '2026-12-10' });
      expect(resolve('2026-12-10')).toMatchObject({ status: 'ok', date: anchor });
    });

  it('bounds period-only history by the actual calendar month or Monday-to-Sunday week', () => {
    vi.useFakeTimers({ now: new Date('2026-12-11T16:00Z') });
    const week = [candle('2026-11-29T16:00Z')];
    expect(resolveChartDate('2026-12-04', week, '1W', tw)).toMatchObject({ status: 'ok', date: '2026-11-30' });
    expect(resolveChartDate('2026-12-07', week, '1W', tw)).toMatchObject({ status: 'outside', last: '2026-12-06' });
    const month = [candle('2024-02-01')];
    expect(resolveChartDate('2024-02-29', month, '1M', us)).toMatchObject({ status: 'ok', date: '2024-02-01' });
    expect(resolveChartDate('2024-03-01', month, '1M', us)).toMatchObject({ status: 'outside', last: '2024-02-29' });
  });

  it('uses the first real intraday candle from the New York date across UTC midnight and keeps UTC for continuous assets', () => {
    const bars = [candle('2026-12-04T14:30:00Z'), candle('2026-12-05T00:00:00Z'), candle('2026-12-07T14:30:00Z')];
    expect(resolveChartDate('2026-12-04', bars, '1H', us)).toEqual({ status: 'ok', date: '2026-12-04', time: bars[0]!.time });
    expect(resolveChartDate('2026-12-05', bars, '1H', us)).toMatchObject({ date: '2026-12-04' });
    expect(resolveChartDate('2026-12-05', bars, '1H', us, 'continuous-utc')).toEqual({
      status: 'ok', date: '2026-12-05', time: bars[1]!.time,
    });
  });

  it('uses Taiwan exchange day, not the UTC day of a market-local midnight anchor', () => {
    const bars = [candle('2026-12-03T16:00:00Z'), candle('2026-12-06T16:00:00Z')];
    expect(resolveChartDate('2026-12-04', bars, '1D', tw)).toMatchObject({ date: '2026-12-04' });
    expect(resolveChartDate('2026-12-05', bars, '1D', tw)).toMatchObject({ date: '2026-12-04' });
  });

  it('falls back only within the loaded date bounds; does not accept future whitespace or malformed dates', () => {
    for (const date of ['2026-12-03', '2026-12-08']) {
      expect(resolveChartDate(date, daily, '1D', us)).toEqual({ status: 'outside', first: '2026-12-04', last: '2026-12-07' });
    }
    expect(resolveChartDate('2026-12-06', daily, '1D', us)).toMatchObject({ date: '2026-12-04' });
    expect(resolveChartDate('2026-02-30', daily, '1D', us)).toEqual({ status: 'invalid' });
    expect(resolveChartDate('2026-12-04', [], '1D', us)).toEqual({ status: 'unavailable' });
  });
});

describe('date jump only pans the public time scale', () => {
  it('keeps fractional width and uses the real candle index, never a guessed fallback index', () => {
    type Scale = Parameters<typeof applyChartDateRange>[0];
    const timeToIndex = vi.fn<Scale['timeToIndex']>().mockReturnValueOnce(18 as NonNullable<ReturnType<Scale['timeToIndex']>>)
      .mockReturnValueOnce(null);
    const getVisibleLogicalRange = vi.fn<Scale['getVisibleLogicalRange']>()
      .mockReturnValue({ from: 100.5, to: 165.75 } as NonNullable<ReturnType<Scale['getVisibleLogicalRange']>>);
    const setVisibleLogicalRange = vi.fn<Scale['setVisibleLogicalRange']>();
    const scale = { timeToIndex, getVisibleLogicalRange, setVisibleLogicalRange };
    expect(applyChartDateRange(scale, daily[0]!.time)).toBe(true);
    expect(timeToIndex).toHaveBeenCalledWith(daily[0]!.time, false);
    expect(setVisibleLogicalRange).toHaveBeenCalledExactlyOnceWith({ from: -14.625, to: 50.625 });
    expect(applyChartDateRange(scale, daily[1]!.time)).toBe(false);
    expect(setVisibleLogicalRange).toHaveBeenCalledTimes(1);
    expect(centerDateRange({ from: 4, to: 4 }, 3)).toBeNull();
  });
});
