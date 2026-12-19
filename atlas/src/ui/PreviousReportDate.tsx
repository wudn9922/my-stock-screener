import { useEffect, useState } from 'react';
import { marketCalendar, type MarketCalendarStore } from '../market-data/MarketCalendar';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import type { Report } from '../report/schema';

export function previousReportDateText(reportDay: string, previous?: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(reportDay)) return `報告日 ${reportDay}`;
  return `報告日 ${reportDay.slice(5).replace('-', '/')}${reportDay === previous ? '（上一交易日）' : ''}`;
}

export function PreviousReportDate({ date }: { date: string }) {
  const [previous, setPrevious] = useState<string>();
  useEffect(() => {
    let active = true;
    const now = Date.now();
    const today = sessionDate(now / 1000, getMarketProfile('^TWII'));
    void marketCalendar.ensure(now).then(() => {
      if (active) setPrevious(marketCalendar.recentSessions('TW', today, 2, new Set()).filter(day => day < today).at(-1));
    });
    return () => { active = false; };
  }, [date]);
  return <span className="num">{previousReportDateText(date, previous)}</span>;
}


const bases = [{ market: 'TW', label: '台股', symbol: '^TWII' }, { market: 'US', label: '美股', symbol: '^GSPC' }] as const;
function tradingDay(value: string | null | undefined) {
  if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const parsed = new Date(value + 'T00:00:00Z');
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value ? value : null;
}

export function marketReportDateText(report: Pick<Report, 'markets' | 'worldIndices'>, now: number,
  calendar: Pick<MarketCalendarStore, 'recentSessions'>) {
  return bases.map(({ label, market, symbol }) => {
    const marketReport = report.markets.find(group => group.key === market.toLowerCase());
    const row = marketReport?.indices.find(index => index.symbol === symbol)
      ?? report.worldIndices.find(index => index.symbol === symbol);
    const day = tradingDay(row?.asOf);
    if (!day) return `${label} 資料日未提供`;
    const today = sessionDate(now / 1000, getMarketProfile(symbol));
    const previous = calendar.recentSessions(market, today, 2, new Set()).filter(date => date < today).at(-1);
    return `${label} ${day.slice(5).replace('-', '/')}${day === today ? '（今日）' : day === previous ? '（上一交易日）' : ''}`;
  }).join('／');
}

/** The report edition date is not the data date of either market. */
export function MarketReportDates({ report }: { report: Report }) {
  const [now, setNow] = useState(() => Date.now());
  const [, updateCalendar] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    let active = true;
    void marketCalendar.ensure(now).then(() => { if (active) updateCalendar(tick => tick + 1); });
    return () => { active = false; };
  }, [now]);
  return <span className="num" aria-label="各市場報告資料日">
    {marketReportDateText(report, now, marketCalendar)}
  </span>;
}
