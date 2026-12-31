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

export interface OfficialIndexRead {
  /** undefined while it loads, null when the file cannot be read. */
  doc: OfficialIndexTurnover | null | undefined;
  lastDay: OfficialDayTurnover | null;
}

/** An index's public daily money: every published day for the chart, and the last full day for its label. */
export function useOfficialIndexTurnover(symbol: string, enabled: boolean): OfficialIndexRead {
  const day = sessionDate(Date.now() / 1000, getMarketProfile(symbol));
  const key = symbol + '|' + day;
  const [read, setRead] = useState<OfficialIndexRead & { key: string }>();
  const active = enabled && isTurnoverIndex(symbol);
  useEffect(() => {
    if (!active) return;
    const abort = new AbortController();
    void loadOfficialIndexTurnover(symbol as '^TWII' | '^TWOII', abort.signal).then(async doc => {
      if (abort.signal.aborted) return;
      setRead({ key, doc, lastDay: null });
      await marketCalendar.ensure(Date.now());
      if (!abort.signal.aborted) setRead({ key, doc, lastDay: officialDayTurnover(doc, day) });
    }).catch(() => undefined);
    return () => abort.abort();
  }, [active, symbol, day, key]);
  return read?.key === key ? read : { doc: undefined, lastDay: null };
}
