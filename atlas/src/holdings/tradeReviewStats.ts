import { REVIEW_LIMITS, REVIEW_STATS, reviewNumber, type ReviewEntry, type ReviewInput, type ReviewMarket, type ReviewPeriod,
  type ReviewStat, type ReviewStats } from '../../../supabase/functions/user-settings/tradeReviewContract';
import type { HoldingAccount } from './model';

export * from '../../../supabase/functions/user-settings/tradeReviewContract';

export interface BrokerRow { key:string; symbol:string; currency:string; opened:string|null; closed:string; quantity:string;
  buyAvg:string|null; sellAvg:string; profit:string|null; days:number|null; reliable:boolean }
export interface ContractRow { id:string; symbol:string; side:'long'|'short'; leverage:string; quantity:string;
  entryPrice:string; exitPrice:string; realized:string; fees:string|null; funding:string|null;
  openedAt:string; closedAt:string|null; updatedAt:string }

export interface ReviewTrade {
  key: string; symbol: string; market: ReviewMarket;
  /** -1 for a short contract: every percentage is signed so that a gain is positive. */
  direction: 1 | -1;
  opened: string; closed: string; days: number; entry: number; exit: number;
  /** Brokers: net profit over cost, fees included. Contracts: unlevered price change. */
  returnPct: number;
}
export type Exclusion = 'cost' | 'unreliable' | 'date';
export const EXCLUSIONS: Record<Exclusion, string> = { cost: '成本未知', unreliable: '庫存未能完全核對', date: '平倉時間待確認' };
export type ReviewRow = { market: ReviewMarket; closed: string } & ({ trade: ReviewTrade } | { excluded: Exclusion });

const DAY = 86400000;
export const SMALL_SAMPLE = 20;
/** Daily bars are read for the newest trades only. */
export const BAR_TRADES = 100;
const isDay = (value: string | null): value is string => !!value && /^\d{4}-\d\d-\d\d$/.test(value);
const utcDay = (iso: string) => new Date(iso).toISOString().slice(0, 10);

export function brokerReviewRow(account: Pick<HoldingAccount, 'id' | 'kind'>, row: BrokerRow): ReviewRow {
  const market = account.kind === 'us-broker' ? 'US' : 'TW', closed = row.closed;
  if (!row.reliable) return { market, closed, excluded: 'unreliable' };
  const entry = Number(row.buyAvg), exit = Number(row.sellAvg), cost = entry * Number(row.quantity), profit = Number(row.profit);
  // A row in another currency cannot join this market's percentages.
  if (row.currency !== (market === 'US' ? 'USD' : 'TWD') || row.buyAvg === null || row.profit === null || !isDay(row.opened) || row.days === null
    || !(cost > 0) || !(exit > 0) || !Number.isFinite(cost) || !Number.isFinite(profit)) return { market, closed, excluded: 'cost' };
  return { market, closed, trade: { key: `${account.id}:${row.key}`, symbol: row.symbol, market, direction: 1, opened: row.opened, closed,
    days: row.days, entry, exit, returnPct: profit / cost * 100 } };
}
/** Contract days are UTC, the boundary of MEXC daily candles. */
export function contractReviewRow(account: Pick<HoldingAccount, 'id'>, row: ContractRow): ReviewRow {
  const market = 'PERP';
  if (!row.closedAt) return { market, closed: utcDay(row.updatedAt), excluded: 'date' };
  const closed = utcDay(row.closedAt), opened = utcDay(row.openedAt);
  const entry = Number(row.entryPrice), exit = Number(row.exitPrice), direction = row.side === 'short' ? -1 : 1;
  if (!(entry > 0) || !(exit > 0)) return { market, closed, excluded: 'cost' };
  return { market, closed, trade: { key: `${account.id}:${row.id}`, symbol: row.symbol, market, direction, opened, closed,
    days: Math.floor((Date.parse(row.closedAt) - Date.parse(row.openedAt)) / DAY), entry, exit,
    returnPct: (exit / entry - 1) * 100 * direction } };
}

/** First closing day inside the period, or null for everything. */
export function periodStart(period: ReviewPeriod, today: string): string | null {
  if (period === 'all') return null;
  const [year, month, day] = today.split('-').map(Number) as [number, number, number];
  const first = new Date(Date.UTC(year, month - 1 - (period === '1y' ? 12 : 3), 1));
  const last = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth() + 1, 0)).getUTCDate();
  first.setUTCDate(Math.min(day, last));
  return first.toISOString().slice(0, 10);
}

export interface DayBar { date: string; high: number; low: number; close: number; open: number }
export interface PriceFacts {
  after5: number | null; after10: number | null;
  /** Deepest loss and best gain at prices that were certainly inside the holding period; null for a same-day trade. */
  worst: number | null; giveBack: number | null;
  entryType: ReviewEntry;
}
const TOLERANCE = 0.01;
/**
 * Compare one trade with completed daily bars. Null means the bars cannot be matched to this trade:
 * a missing session, or prices outside the bars' range (a different split basis). Never estimated.
 */
export function priceFacts(trade: ReviewTrade, bars: readonly DayBar[]): PriceFacts | null {
  const start = bars.findIndex((bar) => bar.date === trade.opened), end = bars.findIndex((bar) => bar.date === trade.closed);
  if (start < 0 || end < start) return null;
  const held = bars.slice(start, end + 1);
  const inside = (price: number, days: readonly DayBar[]) => price >= Math.min(...days.map((bar) => bar.low)) * (1 - TOLERANCE)
    && price <= Math.max(...days.map((bar) => bar.high)) * (1 + TOLERANCE);
  // Averages of several fills may miss one day's range, so one end must match its exact day and both must fit the holding period.
  if (!inside(trade.entry, held) || !inside(trade.exit, held)
    || !inside(trade.entry, [bars[start]!]) && !inside(trade.exit, [bars[end]!])) return null;
  const change = (price: number, base: number) => (price / base - 1) * 100 * trade.direction;
  const after = (sessions: number) => {
    const bar = bars[end + sessions];
    return bar ? change(bar.close, bars[end]!.close) : null;
  };
  let worst: number | null = null, giveBack: number | null = null;
  if (end > start) {
    // Highs and lows of the entry and exit days may fall before the buy or after the sale; only their close and open count.
    const moves = [bars[start]!.close, ...bars.slice(start + 1, end).flatMap((bar) => [bar.high, bar.low]), bars[end]!.open, trade.exit]
      .map((price) => change(price, trade.entry));
    worst = Math.min(0, ...moves);
    const best = Math.max(...moves);
    giveBack = best > 0 ? best - change(trade.exit, trade.entry) : null;
  }
  let entryType: ReviewEntry = 'unknown';
  const prior = bars.slice(Math.max(0, start - 20), start), entryClose = bars[start]!.close;
  if (prior.length === 20) {
    const average = [...prior.slice(1), bars[start]!].reduce((sum, bar) => sum + bar.close, 0) / 20;
    const breakout = trade.direction === 1 ? entryClose > Math.max(...prior.map((bar) => bar.high))
      : entryClose < Math.min(...prior.map((bar) => bar.low));
    entryType = breakout ? 'breakout' : Math.abs(entryClose / average - 1) <= 0.03 ? 'ma' : 'other';
  }
  return { after5: after(5), after10: after(10), worst, giveBack, entryType };
}

const mean = (values: number[]) => values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
export function median(values: number[]): number | null {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b), middle = sorted.length >> 1;
  return sorted.length % 2 ? sorted[middle]! : (sorted[middle - 1]! + sorted[middle]!) / 2;
}
const known = (values: (number | null | undefined)[]) => values.filter((value): value is number => value != null);
/** Newest first; the key settles trades closed on the same day so the order is stable. */
export const newestFirst = (a: ReviewTrade, b: ReviewTrade) => b.closed.localeCompare(a.closed) || b.key.localeCompare(a.key);

export interface MarketReview { market: ReviewMarket; stats: ReviewStats; exclusions: Partial<Record<Exclusion, number>> }
/** One market, one currency. A trade without price facts still counts in the basic statistics. */
export function reviewMarket(market: ReviewMarket, rows: readonly ReviewRow[], facts: ReadonlyMap<string, PriceFacts | null>): MarketReview {
  const exclusions: MarketReview['exclusions'] = {};
  const trades: ReviewTrade[] = [];
  for (const row of rows) if (row.market === market) {
    if ('trade' in row) trades.push(row.trade);
    else exclusions[row.excluded] = (exclusions[row.excluded] ?? 0) + 1;
  }
  trades.sort(newestFirst).reverse();
  const wins = trades.filter((trade) => trade.returnPct > 0), losses = trades.filter((trade) => trade.returnPct < 0);
  const avgWin = mean(wins.map((trade) => trade.returnPct)), avgLoss = mean(losses.map((trade) => trade.returnPct));
  let run = 0, lossRun = 0;
  for (const trade of trades) lossRun = Math.max(lossRun, run = trade.returnPct < 0 ? run + 1 : 0);
  const compared = trades.flatMap((trade) => { const fact = facts.get(trade.key); return fact ? [{ trade, fact }] : []; });
  const heldLosers = compared.filter(({ trade, fact }) => trade.returnPct < 0 && fact.worst !== null);
  const winRate = (list: ReviewTrade[]) => list.length ? list.filter((trade) => trade.returnPct > 0).length / list.length * 100 : null;
  const entry = (type: ReviewEntry) => {
    const list = compared.filter(({ fact }) => fact.entryType === type).map(({ trade }) => trade);
    return { trades: list.length, winRate: winRate(list), expectancy: mean(list.map((trade) => trade.returnPct)) };
  };
  const breakout = entry('breakout'), ma = entry('ma'), other = entry('other');
  return { market, exclusions, stats: {
    trades: trades.length, excluded: known(Object.values(exclusions)).reduce((sum, n) => sum + n, 0),
    winRate: winRate(trades), avgWin, avgLoss, payoff: avgWin !== null && avgLoss !== null ? avgWin / -avgLoss : null,
    expectancy: mean(trades.map((trade) => trade.returnPct)),
    winDays: median(wins.map((trade) => trade.days)), lossDays: median(losses.map((trade) => trade.days)),
    maxLoss: losses.length ? Math.min(...losses.map((trade) => trade.returnPct)) : null, lossRun,
    compared: compared.length,
    after5: median(known(compared.map(({ fact }) => fact.after5))), after10: median(known(compared.map(({ fact }) => fact.after10))),
    loserWorst: median(known(heldLosers.map(({ fact }) => fact.worst))), loserFinal: median(heldLosers.map(({ trade }) => trade.returnPct)),
    giveBack: median(known(compared.map(({ fact }) => fact.giveBack))),
    breakoutTrades: breakout.trades, breakoutWinRate: breakout.winRate, breakoutExpectancy: breakout.expectancy,
    maTrades: ma.trades, maWinRate: ma.winRate, maExpectancy: ma.expectancy,
    otherTrades: other.trades, otherWinRate: other.winRate, otherExpectancy: other.expectancy,
  } };
}

const rounded = (value: number | null) => value === null ? null : reviewNumber(value);
/** The anonymous request. `trades` must be newest first: its order is the server's T1..Tn numbering. */
export function buildReviewInput(period: ReviewPeriod, markets: readonly MarketReview[], trades: readonly ReviewTrade[],
  facts: ReadonlyMap<string, PriceFacts | null>): ReviewInput {
  return {
    period,
    groups: markets.filter(({ stats }) => stats.trades).map(({ market, stats }) => ({ market,
      stats: Object.fromEntries((Object.keys(REVIEW_STATS) as ReviewStat[]).map((key) => [key, rounded(stats[key])])) as ReviewStats })),
    trades: trades.slice(0, REVIEW_LIMITS.trades).map((trade) => {
      const fact = facts.get(trade.key);
      return { market: trade.market, entry: fact?.entryType ?? 'unknown', returnPct: reviewNumber(trade.returnPct), days: trade.days,
        after5: rounded(fact?.after5 ?? null), after10: rounded(fact?.after10 ?? null),
        worst: rounded(fact?.worst ?? null), giveBack: rounded(fact?.giveBack ?? null) };
    }),
  };
}
/** Cache key only (cyrb53): tells whether the numbers behind a saved review are still the same. */
export function reviewHash(input: ReviewInput): string {
  let a = 0xdeadbeef, b = 0x41c6ce57;
  for (const char of JSON.stringify(input)) {
    const code = char.codePointAt(0)!;
    a = Math.imul(a ^ code, 2654435761); b = Math.imul(b ^ code, 1597334677);
  }
  a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909);
  b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909);
  return (4294967296 * (2097151 & b) + (a >>> 0)).toString(36);
}
