import type { Anchor } from '../drawing/DrawingModel';
import { calendarDate, getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { indexZone } from '../market-data/foreignIndex';

export function drawingAnchorDate(symbol: string, anchor: Pick<Anchor, 'time' | 'timeframe'>): string {
  const market = getMarketProfile(symbol);
  const higher = ['1D', '1W', '1M'].includes(anchor.timeframe);
  // A US daily anchor at 00:00 UTC belongs to that UTC calendar date.
  return (higher ? calendarDate(anchor.time, market) : sessionDate(anchor.time, market)).replaceAll('-', '/');
}

export function stockQuoteTimestamp(symbol: string, seconds: number): string | null {
  if (!Number.isFinite(seconds) || seconds <= 0 || !Number.isFinite(new Date(seconds * 1000).getTime())) return null;
  const timeZone = indexZone(symbol) ?? getMarketProfile(symbol).timezone;
  const formatted = new Intl.DateTimeFormat('sv-SE', {
    timeZone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(seconds * 1000);
  return formatted.replaceAll('-', '/') + (timeZone === 'Asia/Taipei' ? ' 台北' : timeZone === 'America/New_York' ? ' 紐約' : '（當地）');
}
