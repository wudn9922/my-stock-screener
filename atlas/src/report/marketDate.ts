import type { MarketKey, Report } from './schema';
import { formatDateTime } from '../ui/format';

export function retainedMarketNotice(report: Pick<Report, 'marketUpdates'>, market: MarketKey | 'TW' | 'US') {
  const key = market.toUpperCase();
  if (key !== 'TW' && key !== 'US') return null;
  const update = report.marketUpdates?.[key];
  if (!update) return null;
  // The publisher includes the carry-forward date in its reason too.
  const reason = update.reason?.split('，沿用 ')[0];
  const day = formatDateTime(update.asOf, false).slice(5);
  return `${key === 'TW' ? '台股' : '美股'}這次沿用 ${day} 報告${reason ? `（${reason}）` : ''}`;
}

/** The market's own data date when its indices share one; otherwise only the report's date is certain. */
export function marketHeadDate(report: Pick<Report, 'reportDate' | 'markets'>, market: MarketKey): string {
  const dates = new Set(report.markets.find(entry => entry.key === market)?.indices.map(index => index.asOf?.slice(0, 10)));
  const [day] = dates;
  return dates.size === 1 && day ? `資料日 ${formatDateTime(day, false)}` : `報告日 ${formatDateTime(report.reportDate, false)}`;
}
