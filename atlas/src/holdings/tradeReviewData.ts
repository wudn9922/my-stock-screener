import { getDailyBarResult } from '../app/dataSources';
import type { Bar, BarResult } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { loadMexcCandles } from '../market-data/MexcCandleProvider';
import { holdingsContextApi } from './contextApi';
import type { HoldingAccount } from './model';
import { brokerReviewRow, contractReviewRow, priceFacts, type BrokerRow, type ContractRow, type DayBar, type PriceFacts,
  type ReviewRow, type ReviewTrade } from './tradeReviewStats';

/** 20 rows a page: at most the newest 500 closed records of each account. */
const MAX_PAGES = 25;

/** Read closed records newest first, stopping at the period start. `capped` means older ones were left unread. */
export async function loadReviewRows(context: string, accounts: readonly HoldingAccount[], start: string | null, active: () => boolean) {
  const rows: ReviewRow[] = [];
  let capped = false;
  for (const account of accounts) {
    let after: string | null = null;
    for (let page = 0; active(); page++) {
      if (page === MAX_PAGES) { capped = true; break; }
      let batch: ReviewRow[], more: boolean;
      if (account.kind === 'crypto-exchange') {
        const data: { rows: ContractRow[]; more: boolean } = await holdingsContextApi(context, 'holdings.mexc.closed', { accountId: account.id, page });
        if (!Array.isArray(data?.rows)) throw new Error('invalid');
        batch = data.rows.map((row) => contractReviewRow(account, row)); more = data.more === true;
      } else {
        const data: { rows: BrokerRow[]; next: string | null } = await holdingsContextApi(context, 'holdings.historyClosed', { accountId: account.id, after });
        if (!Array.isArray(data?.rows)) throw new Error('invalid');
        batch = data.rows.map((row) => brokerReviewRow(account, row)); after = data.next; more = after !== null;
      }
      rows.push(...batch.filter((row) => start === null || row.closed >= start));
      if (!more || !batch.length || start !== null && batch.at(-1)!.closed < start) break;
    }
  }
  return { rows, capped };
}

const dayBar = (bar: Bar, date: string): DayBar => ({ date, open: bar.open, high: bar.high, low: bar.low, close: bar.close });
/** Completed sessions on a verified split-adjusted basis only; anything else cannot be compared with fills. */
export function comparableBars(symbol: string, result: BarResult, now = Date.now()): DayBar[] {
  if (result.dataState === 'simulated' || result.priceBasis !== 'split-adjusted' || result.archive?.incomplete || result.archive?.status === 'split') return [];
  const market = result.market ?? getMarketProfile(symbol), today = sessionDate(now / 1000, market);
  return result.bars.map((bar) => dayBar(bar, calendarDate(bar.time, market))).filter((bar) => bar.date < today);
}
async function loadBars(trade: ReviewTrade, signal: AbortSignal): Promise<DayBar[]> {
  if (trade.market !== 'PERP') return comparableBars(trade.symbol, await getDailyBarResult(trade.symbol));
  // The contract's own candles, never a guessed stock or coin with a similar name.
  const today = new Date().toISOString().slice(0, 10);
  return (await loadMexcCandles('futures', trade.symbol, signal))
    .map((bar) => dayBar(bar, new Date(bar.time * 1000).toISOString().slice(0, 10))).filter((bar) => bar.date < today);
}
/** Four symbols at a time. A failed or unusable symbol leaves its trades uncompared (null). */
export async function loadPriceFacts(trades: readonly ReviewTrade[], signal: AbortSignal) {
  const facts = new Map<string, PriceFacts | null>(), groups = new Map<string, ReviewTrade[]>();
  for (const trade of trades) {
    const key = `${trade.market}:${trade.symbol}`;
    groups.set(key, [...(groups.get(key) ?? []), trade]);
  }
  const queue = [...groups.values()];
  await Promise.all(Array.from({ length: Math.min(4, queue.length) }, async () => {
    for (let group = queue.shift(); group && !signal.aborted; group = queue.shift()) {
      const bars = await loadBars(group[0]!, signal).catch(() => []);
      for (const trade of group) facts.set(trade.key, priceFacts(trade, bars));
    }
  }));
  return facts;
}
