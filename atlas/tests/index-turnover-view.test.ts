import { describe, expect, it } from 'vitest';
import { indexTurnoverView, turnoverNote, withIndexTurnover } from '../src/chart/indexTurnoverView';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import type { BarResult, Timeframe } from '../src/market-data/MarketDataProvider';
import type { OfficialIndexTurnover } from '../src/report/officialIndexTurnover';
import { formatMarketVolume, formatVolumeAxis, TURNOVER_UNIT } from '../src/ui/format';
import { indexVolumeShort } from '../src/chart/InspectionReadout';
import { describeCandle } from '../src/ui/CandleReader';

const market = getMarketProfile('^TWII');
const doc = (days: [string, number][], pending: string[] = []) => ({ source: { notice: '政府開放資料' },
  rows: days.map(([date, turnoverTwd]) => ({ date, turnoverTwd })), pending: Object.fromEntries(pending.map(d => [d, 'source-unavailable'])) }) as unknown as OfficialIndexTurnover;
const at = (date: string) => Date.parse(date + 'T01:00:00Z') / 1000;
const result = (...dates: string[]): BarResult => ({ source: 'x', bars: dates.map(date => ({ time: at(date), open: 1, high: 2, low: 1, close: 2, volume: 4_723_000 })),
  missingVolumeAt: [at(dates[0]!)] }) as unknown as BarResult;
const amounts = (r: BarResult) => r.bars.map(bar => bar.volumeUnknown ? null : bar.volume);
const shown = (tf: Timeframe, r: BarResult, d: OfficialIndexTurnover, live: { date: string; amount: number } | null = null) =>
  amounts(withIndexTurnover(r, indexTurnoverView('^TWII', d, live), tf));

describe('an index chart shows market money, never the source volume', () => {
  it('leaves a day without a published amount unknown and keeps the traded bars as they were', () => {
    const source = result('2026-12-29', '2026-12-30', '2026-12-31');
    const view = indexTurnoverView('^TWII', doc([['2026-12-29', 3e11], ['2026-12-30', 4.75e11]]));
    const shownBars = withIndexTurnover(source, view, '1D');
    expect(amounts(shownBars)).toEqual([3e11, 4.75e11, null]);
    expect(shownBars.missingVolumeAt).toEqual([at('2026-12-31')]);
    expect(shownBars.bars.map(b => [b.time, b.close])).toEqual(source.bars.map(b => [b.time, b.close]));
    expect(amounts(source)).toEqual([4_723_000, 4_723_000, 4_723_000]);
  });
  it('fills today from the live total only until the exchange has published it', () => {
    const live = { date: '2026-12-31', amount: 5e11 }, r = result('2026-12-30', '2026-12-31');
    expect(shown('1D', r, doc([['2026-12-30', 4e11]]), live)).toEqual([4e11, 5e11]);
    expect(shown('1D', r, doc([['2026-12-30', 4e11], ['2026-12-31', 5.5e11]]), live)).toEqual([4e11, 5.5e11]);
    const view = indexTurnoverView('^TWII', doc([['2026-12-30', 4e11]]), live);
    expect(turnoverNote(view, at('2026-12-31'), '1D', market)).toContain('富果');
    expect(turnoverNote(view, at('2026-12-30'), '1D', market)).toBe('政府開放資料');
    expect(turnoverNote(view, at('2026-12-28'), '1W', market)).toContain('富果');
  });
  it('sums weeks and months, but never a period with an unconfirmed day or one that began before the data', () => {
    const days: [string, number][] = [['2021-01-04', 1e11], ['2021-01-05', 2e11], ['2021-01-11', 3e11], ['2021-02-01', 4e11]];
    expect(shown('1W', result('2021-01-04', '2021-01-11'), doc(days))).toEqual([3e11, 3e11]);
    expect(shown('1W', result('2021-01-04', '2021-01-11'), doc(days, ['2021-01-12']))).toEqual([3e11, null]);
    expect(shown('1M', result('2020-12-01', '2021-01-04', '2021-02-01'), doc(days))).toEqual([null, 6e11, 4e11]);
    expect(shown('1M', result('2021-01-04'), doc([['2021-01-20', 1e11]]))).toEqual([null]);
    expect(shown('1W', result('2021-01-04', '2021-01-11'), doc(days), { date: '2021-01-12', amount: 1e11 })).toEqual([3e11, 4e11]);
  });
  it('writes money the way the market is quoted', () => {
    expect([5.5006e11, 9.87e9, 1.2345e13].map(n => formatMarketVolume(n, TURNOVER_UNIT))).toEqual(['5,501億元', '98.7億元', '12.35兆元']);
    expect(indexVolumeShort(5.5006e11, TURNOVER_UNIT)).toBe('5,501億');
    for (const compact of [true, false])
      expect([0, 2.5e11, 1.5e12].map(n => formatVolumeAxis(n, TURNOVER_UNIT, compact))).toEqual(['0', '2,500億', '1.5兆']);
    expect(describeCandle({ time: at('2026-12-31'), open: 1, high: 2, low: 1, close: 2, volume: 5.5e11 }, { symbol: '^TWII', timeframe: '1D', market, money: true }))
      .toContain('成交金額 5,500億元');
  });
});
