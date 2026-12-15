import { useEffect, useState } from 'react';
import { marketCalendar } from '../market-data/MarketCalendar';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';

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
