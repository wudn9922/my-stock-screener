import type { CurrentPe } from '../../fundamentals/peRiver';
import { marketCalendar, type MarketCalendarStore } from '../../market-data/MarketCalendar';
import type { BarResult } from '../../market-data/MarketDataProvider';
import { calendarDate, calendarPeriodStart, sessionDate, type MarketProfile } from '../../market-data/MarketProfile';

export interface WeeklyPriceEvidence {
  barTime: number;
  weekStart: string;
  tradingDay?: string;
  kind: 'week-close' | 'weekly-observation' | 'unknown';
}

const dayAt = (start: number, offset: number) => new Date(start + offset * 86_400_000).toISOString().slice(0, 10);
const dateText = (day: string) => day.replaceAll('-', '/');

/** A weekly bar's own timestamp marks the bucket, not the trade that supplied its close. */
export function weeklyPriceEvidence(result: BarResult, market: MarketProfile,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'> = marketCalendar): WeeklyPriceEvidence | undefined {
  const bar = result.bars.at(-1);
  if (!bar) return;
  const start = calendarPeriodStart(bar.time, '1W', market);
  const weekStart = calendarDate(start, market), day0 = Date.parse(weekStart);
  const friday = dayAt(day0, 4);
  const allowed = (day: string | undefined): day is string => Boolean(day &&
    /^\d{4}-\d{2}-\d{2}$/.test(day) && Number.isFinite(Date.parse(day)) && dayAt(Date.parse(day), 0) === day &&
    day >= weekStart && day <= friday && !result.closedSessions?.includes(day) &&
    calendar.sessionForDate(market.market, day) !== null);
  const archive = result.archive;
  const archiveDay = archive && !archive.incomplete && (archive.status === 'archive' || archive.status === 'unavailable')
    && allowed(archive.lastDate) ? archive.lastDate : undefined;
  const print = result.quote?.researchSession ? undefined : result.quote?.regularSessionPrint;
  const printedDay = print?.price === bar.close && Number.isFinite(print.asOf) ? sessionDate(print.asOf, market) : undefined;
  const quoteDay = allowed(printedDay) ? printedDay : undefined;
  const projection = result.normalization?.currentPeriod;
  const projectedDay = projection?.timeframe === '1W' && projection.periodStart === start && Number.isFinite(projection.lastDailyTime)
    ? calendarDate(projection.lastDailyTime, market) : undefined;
  const tradingDay = archiveDay ?? quoteDay ?? (allowed(projectedDay) ? projectedDay : undefined);
  if (!tradingDay) return { barTime: bar.time, weekStart, kind: 'unknown' };

  const session = calendar.sessionForDate(market.market, tradingDay);
  const finalizedDay = archiveDay === tradingDay ||
    (quoteDay === tradingDay && print && session && print.asOf >= session.close);
  let restClosed = true;
  for (let offset = 1; offset <= 4; offset++) {
    const next = dayAt(Date.parse(tradingDay), offset);
    if (next > friday) break;
    if (calendar.sessionForDate(market.market, next) !== null) { restClosed = false; break; }
  }
  return { barTime: bar.time, weekStart, tradingDay, kind: finalizedDay && restClosed ? 'week-close' : 'weekly-observation' };
}

export function weeklyPeBasis(current: CurrentPe, evidence?: WeeklyPriceEvidence) {
  const matching = evidence?.barTime === current.time ? evidence : undefined;
  const kind = matching?.kind === 'week-close' ? '週收盤' : '週 K 參考價';
  const day = matching?.tradingDay ? dateText(matching.tradingDay) : undefined;
  const price = day ? `${day} ${kind}`
    : matching ? `${dateText(matching.weekStart)} 當週 · 收盤日未確認` : '週 K · 收盤日未確認';
  return `${price} · ${current.close.toFixed(2)} · ${current.basis === 'ttm' ? '近四季' : '年度'} EPS ${current.eps.toFixed(2)}`;
}
