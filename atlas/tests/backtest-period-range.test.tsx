import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { getMarketProfile, marketDateTime } from '../src/market-data/MarketProfile';
import { closedBars } from '../src/market-data/MarketDataProvider';
import { BacktestPeriodRange } from '../src/ui/BacktestPeriodRange';

const market = getMarketProfile('2330.TW');
const t = (day: string) => marketDateTime(day, 0, market);

describe('aggregate backtest period labels', () => {
  it('labels the completed Taiwan week by its Monday, without claiming a Friday trade or using the forming week', () => {
    const prior = t('2026-11-30'), forming = t('2026-12-07');
    const weekly = [prior, forming].map(time => ({time,open:1,high:1,low:1,close:1,volume:1}));
    const eligible = closedBars({bars:weekly,market},'1W',forming+11*3600);
    expect(eligible.map(x=>x.time)).toEqual([prior]);
    const html = renderToStaticMarkup(<BacktestPeriodRange from={prior} to={eligible.at(-1)!.time}
      timeframe="1W" market={market} observed={{method:'daily-ohlcv', timeframe:'1W', periodStart:forming,
        firstDailyTime:forming, lastDailyTime:forming, dailyCount:1, quoteAsOf:forming+10*3600}} />);
    expect(html).toContain('末週：2026-11-30 起');
    expect(html).toContain('日期標示 K 棒所屬週期，非最後交易日');
    expect(html).not.toContain('12-04');
    expect(html).not.toContain('12-07');
  });
  it('only shows a trading date supported by matching daily evidence, including short weeks', () => {
    const start = t('2026-11-30'), end = t('2026-12-03');
    const html = renderToStaticMarkup(<BacktestPeriodRange from={start} to={start} timeframe="1W" market={market}
      observed={{method:'daily-ohlcv', timeframe:'1W', periodStart:start, firstDailyTime:start,
        lastDailyTime:end, dailyCount:4, quoteAsOf:t('2026-12-04')}} />);
    expect(html).toContain('最後納入的交易日：2026-12-03');
    expect(html).not.toContain('12-04');
  });
  it('uses the calendar month rather than presenting the first of the month as the end of trading', () => {
    const html = renderToStaticMarkup(<BacktestPeriodRange from={t('2026-09-01')} to={t('2026-11-01')}
      timeframe="1M" market={market} />);
    expect(html).toContain('末月：2026-11');
    expect(html).toContain('非最後交易日');
    expect(html).not.toContain('11-01');
  });
});
