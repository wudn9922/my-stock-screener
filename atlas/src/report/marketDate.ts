import type { MarketKey, Report } from './schema';
import { formatDateTime } from '../ui/format';

/** The market's own data date when its indices share one; otherwise only the report's date is certain. */
export function marketHeadDate(report: Pick<Report, 'reportDate' | 'markets'>, market: MarketKey): string {
  const dates = new Set(report.markets.find(entry => entry.key === market)?.indices.map(index => index.asOf?.slice(0, 10)));
  const [day] = dates;
  return dates.size === 1 && day ? `資料日 ${formatDateTime(day, false)}` : `報告日 ${formatDateTime(report.reportDate, false)}`;
}
