import archiveInstruments from '../../../config/kline-archive-instruments.json';
import type { Quote, Timeframe } from './MarketDataProvider';
import { calendarDate, getMarketProfile } from './MarketProfile';
import { archiveSource } from './KlineArchive';

// These are the US benchmarks in Atlas' market overview. Never apply NY session
// rules to another ^ symbol (e.g. Paris/Sydney) merely because it is an index.
const benchmarks = new Set(archiveInstruments.indices.filter(entry => entry.bucket === 'us').map(entry => entry.symbol));
export const isUsIndexDailyHeadline = (symbol: string, timeframe: Timeframe, provider: string) =>
  provider !== 'demo' && timeframe === '1D' && benchmarks.has(symbol);

const hasPrint = (q: Quote) => q.regularSessionPrint?.price === q.price && q.regularSessionPrint.asOf === q.asOf;
const isArchive = (q: Quote) => q.source === archiveSource() || q.source === archiveSource(true);

/** The separately loaded quote may be yesterday's archive even if its request completed last.
 * Select one entire observation (including its own comparison base); never synthesize a quote from the legend. */
export function newestIndexQuote(symbol: string, dedicated: Quote | null, chart: Quote | null, now = Date.now() / 1000) {
  const usable = (q: Quote | null): q is Quote => !!q && q.symbol === symbol && Number.isFinite(q.asOf)
    && q.asOf > 0 && q.asOf <= now && Number.isFinite(q.price) && q.price > 0;
  const a = usable(dedicated) ? dedicated : null, b = usable(chart) ? chart : null;
  if (!a || !b) return a ?? b;
  if (b.asOf !== a.asOf) return b.asOf > a.asOf ? b : a;
  return hasPrint(b) && !hasPrint(a) ? b : a;
}

const printStamp = new Intl.DateTimeFormat('zh-TW', { timeZone: 'America/New_York', year: 'numeric',
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' });
export function usIndexHeadlineStatus(q: Quote): string {
  if (hasPrint(q)) return '延遲報價 · ' + printStamp.format(q.asOf * 1000).replace(/[,\s]+/g, ' ') + ' 紐約';
  // Midnight daily buckets are UTC-encoded session dates, not NY print times.
  const day = calendarDate(q.asOf, getMarketProfile(q.symbol)).replaceAll('-', '/');
  return (isArchive(q) ? '封存收盤 ' : '日線資料日 ') + day + ' 紐約';
}
