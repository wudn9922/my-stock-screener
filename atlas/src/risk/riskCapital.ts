import type { MexcFutures } from '../../../supabase/functions/user-settings/mexcFuturesContract';
import type { MexcConnection } from '../holdings/mexc';
import type { SkippedValue } from '../../../supabase/functions/user-settings/mexcContract';
import { exchangeMetrics } from '../holdings/mexcMetrics';
import { Money, decimalText, valueHolding, type CashLedgerSource, type FxRate, type HoldingAccount, type HoldingAccountState, type HoldingQuote } from '../holdings/model';
import { portfolioTotals } from '../holdings/portfolioTotals';
import { accountPrincipal, principalByCurrency, type CashLedgerState } from '../holdings/principal';
import { getMarketProfile } from '../market-data/MarketProfile';

export type RiskMarket = 'TW' | 'US' | 'MEXC';
/** Which MEXC wallet pays: spot USDT or the contract account. */
export type MexcVenue = 'spot' | 'futures';
export interface CapitalOption {
  key: string;
  name: string;
  /** Usable options always carry a positive amount in the market's currency. */
  status: 'verified' | 'estimated' | 'loading' | 'unusable';
  amount: string | null;
  cash: string | null;
  /** What the number is based on, or why there is none and what to do about it. */
  note: string;
}
/** `dated`: the only close available came from an old or incomplete source. */
export type CapitalQuotes = ReadonlyMap<string, HoldingQuote & { dated?: boolean }>;
const WHERE = '請到「我的 › 持股」';
const PREFERRED: Record<RiskMarket, HoldingAccount['broker']> = { TW: 'sinopac', US: 'cathay', MEXC: 'mexc' };
const isExchange = (account: HoldingAccount) => account.broker === 'mexc' && account.currency === 'USDT';
const isBroker = (account: HoldingAccount, market: RiskMarket) => market === 'TW'
  ? account.kind === 'tw-broker' && account.currency === 'TWD' : market === 'US' && account.kind === 'us-broker' && account.currency === 'USD';

/** Accounts that can fund this market, in order of preference: the main broker, other brokers, then MEXC. A MEXC pair is paid from MEXC only. */
export function capitalAccounts(accounts: readonly HoldingAccountState[], market: RiskMarket) {
  const rank = ({ account }: HoldingAccountState) => isExchange(account) ? 2 : account.broker === PREFERRED[market] ? 0 : 1;
  return accounts.filter(({ account }) => isBroker(account, market) || (market !== 'TW' && isExchange(account)))
    .sort((a, b) => rank(a) - rank(b));
}

function option({ account }: HoldingAccountState, status: CapitalOption['status'], note: string, amount: string | null = null, cash: string | null = null): CapitalOption {
  return { key: 'account:' + account.id, name: account.name, status, note, amount, cash };
}

const LEDGER_ESTIMATE: Partial<Record<CashLedgerState, string>> = {
  'waiting-trades': '起算後還沒有成交紀錄可核對',
  unreconciled: '庫存成本或交易順序待核對',
  unlinked: '沒有連結對帳單，以本金推算，賣出獲利未計入',
};
/** Reuses the holdings page's account total; never fills in a missing price or cash balance. */
export function brokerCapital(entry: HoldingAccountState, ledger: CashLedgerSource | undefined, quotes: CapitalQuotes | null,
  sharing: readonly HoldingAccountState[] = []): CapitalOption {
  const { account } = entry, holdings = [entry, ...sharing].flatMap(item => item.holdings);
  if (account.principal === undefined) return option(entry, 'unusable', `還沒設定本金，${WHERE}設定。`);
  if (holdings.some(h => h.costCurrency !== account.currency || h.symbol.includes('/') || getMarketProfile(h.symbol).currency !== account.currency))
    return option(entry, 'unusable', `有不同幣別的持股，算不出總值，${WHERE}檢查。`);
  const rows = holdings.map(holding => ({ holding, result: valueHolding(holding, quotes?.get(holding.symbol)) }));
  const metrics = sharing.length
    ? principalByCurrency([account, ...sharing.map(item => item.account)], rows, undefined, new Map(ledger ? [[account.id, ledger]] : [])).get(account.currency)!
    : accountPrincipal(account, rows, undefined, ledger)!;
  if (metrics.ledgerStatus === 'loading') return option(entry, 'loading', '讀取中');
  if (metrics.ledgerStatus === 'basis') return option(entry, 'unusable', `尚未設定券商現金起點，${WHERE}設定。`);
  if (metrics.cash === null) return option(entry, 'unusable', metrics.ledgerStatus === 'unreconciled'
    ? `起算日的成交還沒核對，${WHERE}確認。` : `對帳單現金讀取失敗，${WHERE}重新載入。`);
  if (!quotes) return option(entry, 'loading', '讀取中');
  if (metrics.total === null) {
    const missing = rows.filter(row => row.result.value === null).map(row => row.holding.symbol);
    return option(entry, 'unusable', `缺少 ${missing.slice(0, 3).join('、')}${missing.length > 3 ? ` 等 ${missing.length} 檔` : ''} 的收盤價，算不出總值，請稍後再試。`);
  }
  if (new Money(metrics.total).lte(0)) return option(entry, 'unusable', `帳戶總值不是正數，${WHERE}檢查現金與本金。`);
  const dated = holdings.some(h => quotes.get(h.symbol)?.dated);
  if (metrics.verifiedAccountTotal !== null && !dated)
    return option(entry, 'verified', '現金＋持股按收盤價估值', metrics.total, metrics.cash);
  const reasons = [LEDGER_ESTIMATE[metrics.ledgerStatus], sharing.length && `含共用總資金的 ${sharing.length} 個台股帳戶，那些帳戶的賣出獲利未計入`, dated && '部分持股只有較早的收盤價'].filter(Boolean);
  return option(entry, 'estimated', reasons.join('；'), metrics.total, metrics.cash);
}

export interface MexcCapitalState {
  loading: boolean;
  failed?: boolean;
  connection?: MexcConnection;
  futures?: MexcFutures;
  futuresFailed?: boolean;
  spotFailed?: boolean;
  /** Assets the last sync could not price; unknown until this page has synced once. */
  skippedAssets?: number;
  skippedValue?: SkippedValue | null;
  retainedQuotes?: readonly string[];
}
/** MEXC equity in USD, or in USDT for a MEXC pair (`venue`), where cash is what that wallet can pay right now.
 * `rates` null = still loading; a missing USDT or USD rate never becomes 1:1. */
export function mexcCapital(entry: HoldingAccountState, state: MexcCapitalState, rates: FxRate[] | null, venue?: MexcVenue): CapitalOption {
  const { connection, futures } = state;
  if (state.loading) return option(entry, 'loading', '讀取中');
  if (state.failed) return option(entry, 'unusable', 'MEXC 連線狀態讀取失敗，請稍後再試。');
  if (!connection) return option(entry, 'unusable', `尚未連接 MEXC，${WHERE}連接。`);
  if (state.spotFailed) return option(entry, 'unusable', `MEXC 同步失敗，${WHERE}重新同步。`);
  if (!futures && !state.futuresFailed) return option(entry, 'loading', '讀取中');
  if (futures?.status === 'no-permission') return option(entry, 'unusable', `MEXC 金鑰不能讀取合約權益，算不出總值，${WHERE}更新金鑰。`);
  if (state.futuresFailed || futures?.status !== 'ok') return option(entry, 'unusable', 'MEXC 合約權益讀取失敗，請稍後再試。');
  if (state.skippedAssets && !state.skippedValue) return option(entry, 'unusable', `MEXC 有 ${state.skippedAssets} 種資產無法估價，算不出總值。`);
  const { total, cash, skipped } = exchangeMetrics(entry.account.principal, connection, futures, { retained: state.retainedQuotes, skippedAssets: state.skippedAssets, skippedValue: state.skippedValue });
  if (total === null || cash === null) return option(entry, 'unusable', `MEXC 部分幣種缺少最新報價，${WHERE}重新同步。`);
  if (!venue && !rates) return option(entry, 'loading', '讀取中');
  const factor = venue ? '1' : portfolioTotals([], [], rates!).factor;
  if (!factor) return option(entry, 'unusable', '缺少 USDT 對美元的匯率，MEXC 總值無法換算，請稍後再試。');
  const usd = (value: string) => decimalText(new Money(value).times(factor));
  if (new Money(total).lte(0)) return option(entry, 'unusable', 'MEXC 總值是 0。');
  const synced = new Intl.DateTimeFormat('zh-TW', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'Asia/Taipei' })
    .format(Date.parse(connection.syncedAt));
  const wallet = venue === 'futures' ? futures.account.available
    : venue ? connection.balances.find(b => b.asset === 'USDT')?.free ?? '0' : cash;
  return option(entry, 'estimated', `${venue ? '現貨＋合約權益' : `1 USDT ＝ ${new Money(factor).toFixed(4)} USD`}；現貨 ${synced} 同步${state.skippedAssets === undefined ? '，不支援的幣種未計入'
    : skipped?.unpriced ? `，${skipped.unpriced} 種資產沒有報價、未計入` : ''}`, usd(total), usd(wallet));
}

export const usable = (o: CapitalOption) => o.amount !== null && (o.status === 'verified' || o.status === 'estimated');

/** "All" exists only when every account of this market has a usable total. */
export function withCombined(options: CapitalOption[]): CapitalOption[] {
  if (options.length < 2 || !options.every(usable)) return options;
  const sum = (field: 'amount' | 'cash') => options.some(o => o[field] === null) ? null
    : decimalText(options.reduce((total, o) => total.plus(o[field]!), new Money(0)));
  return [...options, { key: 'all', name: '全部帳戶合計', status: options.every(o => o.status === 'verified') ? 'verified' : 'estimated',
    note: options.map(o => o.name).join('＋'), amount: sum('amount'), cash: sum('cash') }];
}

export const MANUAL_CAPITAL = 'manual';
export type CapitalPick = { kind: 'account'; option: CapitalOption; skipped: CapitalOption[] } | { kind: 'loading' } | { kind: 'manual'; skipped: CapitalOption[] };
/** The saved choice first, then the preferred order. A loading account is waited for, so the plan never jumps between accounts. */
export function pickCapital(options: readonly CapitalOption[], saved: string | null): CapitalPick {
  if (saved === MANUAL_CAPITAL) return { kind: 'manual', skipped: [] };
  const chosen = options.find(o => o.key === saved);
  if (saved === 'all' && !chosen && options.some(o => o.status === 'loading')) return { kind: 'loading' };
  const skipped: CapitalOption[] = [];
  for (const candidate of [...(chosen ? [chosen] : []), ...options.filter(o => o !== chosen && o.key !== 'all')]) {
    if (candidate.status === 'loading') return { kind: 'loading' };
    if (usable(candidate)) return { kind: 'account', option: candidate, skipped };
    skipped.push(candidate);
  }
  return { kind: 'manual', skipped };
}
