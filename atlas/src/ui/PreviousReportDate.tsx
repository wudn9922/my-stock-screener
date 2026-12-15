import { useEffect, useState } from 'react';
import type { Report } from '../report/schema';
import { marketCalendar, type MarketCalendarStore } from '../market-data/MarketCalendar';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';

export function previousReportDateText(reportDay: string, previous?: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(reportDay)) return `報告日 ${reportDay}`;
  return `報告日 ${reportDay.slice(5).replace('-', '/')}${reportDay === previous ? '（上一交易日）' : ''}`;
}

type StatusMarket = 'TW' | 'US';
const benchmarks = { TW: '^TWII', US: '^GSPC' } as const;
const names = { TW: '台股', US: '美股' } as const;
const dateStamp = /^\d{4}-\d{2}-\d{2}$/;

export function marketReportDates(report: Pick<Report, 'markets'>): Partial<Record<StatusMarket, string>> {
  const dates: Partial<Record<StatusMarket, string>> = {};
  for (const market of ['TW', 'US'] as const) {
    const day = report.markets.find(row => row.key === market.toLowerCase())?.indices
      .find(row => row.symbol === benchmarks[market])?.asOf;
    if (day && dateStamp.test(day)) dates[market] = day;
  }
  return dates;
}

export function marketReportDateLabel(day: string, market: StatusMarket, now: number, calendar: MarketCalendarStore) {
  if (!dateStamp.test(day)) return names[market] + ' 資料日未提供';
  const today = sessionDate(now / 1000, getMarketProfile(benchmarks[market]));
  const previous = calendar.recentSessions(market, today, 2, new Set()).filter(date => date < today).at(-1);
  const relation = day === today && calendar.sessionForDate(market, day) ? '（今日）'
    : day === previous ? '（上一交易日）' : '';
  return names[market] + ' ' + day.slice(5).replace('-', '/') + relation;
}

export function PreviousReportDate({ date, report }: { date: string; report?: Pick<Report, 'markets'> }) {
  const [checked, setChecked] = useState(false);
  const dates = report ? marketReportDates(report) : {};
  const { TW, US } = dates;
  useEffect(() => {
    if (!TW && !US) return;
    let active = true;
    void marketCalendar.ensure(Date.now()).then(() => {
      if (active) setChecked(true);
    });
    return () => { active = false; };
  }, [TW, US]);
  if (!TW && !US) return <span className="num">{previousReportDateText(date)}</span>;
  const when = Date.now();
  const labels = (['TW', 'US'] as const).flatMap(market => {
    const day = dates[market];
    if (!day) return [];
    return [checked ? marketReportDateLabel(day, market, when, marketCalendar)
      : names[market] + ' ' + day.slice(5).replace('-', '/')];
  });
  return <span className="num" aria-label="各市場報告資料日">{labels.join('／')}</span>;
}
