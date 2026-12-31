import { useEffect, useState } from 'react';
import { marketCalendar, type MarketCalendarStore } from '../market-data/MarketCalendar';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { isTurnoverIndex } from '../market-data/volumeForecastFeed';
import { loadOfficialIndexTurnover, type OfficialIndexTurnover } from '../report/officialIndexTurnover';

export type OfficialDayTurnover = {
  date: string; amount: number;
  /** The trading day right before it. Absent when that day is missing, never an older day in its place. */
  previous: { date: string; amount: number } | null;
  notice: string; datasetUrl: string;
};

/** The newest official full-day total, while it is still among the last three trading days. */
export function officialDayTurnover(doc: OfficialIndexTurnover | null, today: string,
  calendar: Pick<MarketCalendarStore, 'recentSessions'> = marketCalendar): OfficialDayTurnover | null {
  const last = doc?.rows.at(-1);
  if (!doc || !last || last.date > today) return null;
  const sessions = calendar.recentSessions('TW', today, 3, new Set());
  if (sessions.length && !sessions.includes(last.date)) return null;
  const expected = calendar.recentSessions('TW', last.date, 2, new Set());
  const before = doc.rows.at(-2);
  const previous = before && expected.at(-1) === last.date && expected.at(-2) === before.date
    ? { date: before.date, amount: before.turnoverTwd } : null;
  return { date: last.date, amount: last.turnoverTwd, previous, notice: doc.source.notice, datasetUrl: doc.source.datasetUrl };
}

/** Public daily money for an index whose live five-minute amount is not available (night, holiday, no permission). */
export function useOfficialIndexTurnover(symbol: string, enabled: boolean): OfficialDayTurnover | null {
  const day = sessionDate(Date.now() / 1000, getMarketProfile(symbol));
  const key = symbol + '|' + day;
  const [read, setRead] = useState<{ key: string; value: OfficialDayTurnover | null }>();
  const active = enabled && isTurnoverIndex(symbol);
  useEffect(() => {
    if (!active) return;
    const abort = new AbortController();
    void Promise.all([loadOfficialIndexTurnover(symbol as '^TWII' | '^TWOII', abort.signal), marketCalendar.ensure(Date.now())])
      .then(([doc]) => { if (!abort.signal.aborted) setRead({ key, value: officialDayTurnover(doc, day) }); }, () => {});
    return () => abort.abort();
  }, [active, symbol, day, key]);
  return active && read?.key === key ? read.value : null;
}
