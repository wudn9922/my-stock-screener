import type { Bar, BarResult, Timeframe } from '../market-data/MarketDataProvider';
import { calendarDate, calendarPeriodStart, getMarketProfile, type MarketProfile } from '../market-data/MarketProfile';
import type { OfficialIndexTurnover } from '../report/officialIndexTurnover';

/** The market's daily money (TWD) shown under an index chart in place of its source volume. */
export interface IndexTurnoverView {
  symbol: string;
  days: ReadonlyMap<string, number>;
  /** Days the exchange total could not be confirmed: their period is unknown, never a partial sum. */
  pending: ReadonlySet<string>;
  /** Today's running total from the reader's own live feed, until the exchange publishes the day. */
  live: { date: string; amount: number } | null;
  notice: string;
}

export const turnoverTimeframe = (timeframe: Timeframe) => timeframe === '1D' || timeframe === '1W' || timeframe === '1M';

export function indexTurnoverView(symbol: string, doc: OfficialIndexTurnover | null | undefined,
  live: IndexTurnoverView['live'] = null): IndexTurnoverView {
  const days = new Map(doc?.rows.map(row => [row.date, row.turnoverTwd]));
  return { symbol, days, pending: new Set(Object.keys(doc?.pending ?? {})),
    live: live && live.amount > 0 && !days.has(live.date) ? live : null, notice: doc?.source.notice ?? '' };
}

/** Seconds inside the exchange's own calendar day, whatever the reader's time zone. */
const noon = (date: string) => Date.parse(date + 'T12:00:00Z') / 1000;
/** The first published day may follow a holiday or weekend, but a period that began earlier is only partly known. */
const FIRST_SESSION_GAP = 4 * 86_400;

function periodTotals(view: IndexTurnoverView, timeframe: '1W' | '1M', market: MarketProfile) {
  const totals = new Map<number, number>();
  const start = (date: string) => calendarPeriodStart(noon(date), timeframe, market);
  for (const [date, amount] of view.days) totals.set(start(date), (totals.get(start(date)) ?? 0) + amount);
  const first = view.days.keys().next().value;
  if (first && noon(first) - start(first) > FIRST_SESSION_GAP) totals.delete(start(first));
  if (view.live) totals.set(start(view.live.date), (totals.get(start(view.live.date)) ?? 0) + view.live.amount);
  for (const date of view.pending) if (date !== view.live?.date) totals.delete(start(date));
  return totals;
}

/** Display only: prices and times are untouched, and a bar without a published amount is unknown, not zero. */
export function withIndexTurnover(result: BarResult, view: IndexTurnoverView, timeframe: Timeframe): BarResult {
  const market = result.market ?? getMarketProfile(view.symbol);
  const period = timeframe === '1W' || timeframe === '1M' ? timeframe : null;
  const totals = period && periodTotals(view, period, market);
  const missingVolumeAt: number[] = [];
  const bars = result.bars.map((bar): Bar => {
    const day = calendarDate(bar.time, market);
    const amount = period && totals ? totals.get(calendarPeriodStart(bar.time, period, market))
      : view.days.get(day) ?? (view.live?.date === day ? view.live.amount : undefined);
    const shown: Bar = { ...bar, volume: amount ?? 0 };
    // Both flags describe the source quantity that this amount replaces.
    delete shown.volumeUnknown;
    delete shown.volumeSuspect;
    if (amount !== undefined) return shown;
    missingVolumeAt.push(bar.time);
    return { ...shown, volumeUnknown: true };
  });
  return { ...result, bars, missingVolumeAt };
}

/** Where a bar's money comes from, for its tooltip. */
export function turnoverNote(view: IndexTurnoverView, time: number, timeframe: Timeframe, market: MarketProfile): string {
  const live = view.live && (timeframe === '1W' || timeframe === '1M'
    ? calendarPeriodStart(noon(view.live.date), timeframe, market) === calendarPeriodStart(time, timeframe, market)
    : calendarDate(time, market) === view.live.date);
  return [live ? '今日為富果盤中統計，交易所公布全日金額後會換成官方數字。' : '', view.notice].filter(Boolean).join(' ');
}
