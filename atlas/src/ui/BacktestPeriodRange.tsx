import { calendarDate, calendarPeriodStart, type MarketProfile } from '../market-data/MarketProfile';
import type { BarNormalization } from '../market-data/MarketDataProvider';

/** Aggregated bars are stamped at the beginning of their bucket, not at their final trade. */
export function BacktestPeriodRange({ from, to, timeframe, market, observed }: {
  from: number; to: number; timeframe: '1W' | '1M'; market: MarketProfile;
  observed?: BarNormalization['currentPeriod'];
}) {
  const weekly = timeframe === '1W';
  const first = calendarDate(from, market);
  const last = calendarDate(to, market);
  // A scheduled close, retrieval date or the latest quote is not an observed trading session.
  const period = calendarPeriodStart(to, timeframe, market);
  const finalDay = observed?.timeframe === timeframe && observed.periodStart === period &&
    observed.dailyCount > 0 && Number.isFinite(observed.lastDailyTime) &&
    calendarPeriodStart(observed.lastDailyTime, timeframe, market) === period
    ? calendarDate(observed.lastDailyTime, market) : null;
  return <>
    {weekly ? '首週' : '首月'}：{weekly ? first : first.slice(0, 7)}；
    {weekly ? '末週' : '末月'}：{weekly ? last : last.slice(0, 7)}{weekly && ' 起'}
    <small className="small muted">（{finalDay ? `最後納入的交易日：${finalDay}` :
      '日期標示 K 棒所屬週期，非最後交易日'}）</small>
  </>;
}
