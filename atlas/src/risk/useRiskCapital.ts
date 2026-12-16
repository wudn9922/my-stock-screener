import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { getDailyBarResult } from '../app/dataSources';
import { accessState } from '../auth/access';
import { canPersist } from '../auth/storage';
import { Money, valueHolding, type HoldingAccount, type HoldingQuote, type HoldingsDocument } from '../holdings/model';
import { accountPrincipal, reconcileCashLedger } from '../holdings/principal';
import { holdingCloseQuote } from '../holdings/quotes';
import { holdingsStore } from '../holdings/store';
import { useOwnedCashLedgers } from '../holdings/useOwnedCashLedgers';
import { getMarketProfile } from '../market-data/MarketProfile';

type Currency = 'USD' | 'TWD';
type Account = Pick<HoldingAccount, 'id' | 'name' | 'currency'>;
export interface RiskCapitalOption {
  key: string;
  label: string;
  amount: string | null;
}
const noSnapshot = () => null;
const noSubscription = () => () => {};
const noPending: ReadonlySet<string> = new Set();
const noAccounts: HoldingsDocument['accounts'] = [];

/** The list can offer one verified account. "All" always means the complete roster.
 * No contributed principal, positions-only proxy, or implicit FX. */
export function accountCapitalOptions(
  accounts: readonly Account[],
  currency: Currency,
  verified: ReadonlyMap<string, string> = new Map(),
): RiskCapitalOption[] {
  const options = accounts.flatMap(({ id, name, currency: accountCurrency }) => {
    const amount = verified.get(id);
    if (accountCurrency !== currency || !amount || !new Money(amount).isFinite() || !new Money(amount).gt(0)) return [];
    return [{ key:'account:' + id, label:name + '（' + currency + '）', amount }];
  });
  return accounts.length > 1 && accounts.length === options.length
    ? [{ key:'all', label:'全部帳戶淨值', amount:options.reduce((sum, o) => sum.plus(o.amount), new Money(0)).toString() }, ...options]
    : options;
}

/** Only valuation inputs for verified ledger accounts are read. The account
 * roster/revision and quote response must belong to the same visible snapshot. */
export function useRiskCapital(currency: Currency, enabled: boolean): { options: RiskCapitalOption[] } {
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot, accessState.getSnapshot);
  const store = enabled && access.ready && canPersist() ? holdingsStore() : null;
  const snapshot = useSyncExternalStore(store?.subscribe ?? noSubscription, store?.getSnapshot ?? noSnapshot, noSnapshot);
  useEffect(() => {
    if (store) void store.reload();
  }, [store]);
  const document = store && !snapshot?.loading && !snapshot?.error ? snapshot?.document : undefined;
  const ledger = useOwnedCashLedgers(document, Boolean(document));
  const accounts = document?.accounts ?? noAccounts;
  const supported = useMemo(() => accounts.filter(({ account, holdings }) =>
    account.currency === currency &&
    holdings.every(h => h.costCurrency === currency && !h.symbol.includes('/') && getMarketProfile(h.symbol).currency === currency) &&
    reconcileCashLedger(account, holdings, ledger.get(account.id)).status === 'verified'), [accounts, currency, ledger]);
  const [closed, setClosed] = useState<{ candidates: typeof supported; quotes: Map<string, HoldingQuote> } | null>(null);
  useEffect(() => {
    if (!supported.length) return;
    const abort = new AbortController();
    const symbols = [...new Set(supported.flatMap(row => row.holdings.map(h => h.symbol)))];
    const quotes = new Map<string, HoldingQuote>();
    let cursor = 0;
    void Promise.all(Array.from({ length: Math.min(4, symbols.length) }, async () => {
      while (!abort.signal.aborted && cursor < symbols.length) {
        const symbol = symbols[cursor++]!;
        try {
          const bars = await getDailyBarResult(symbol);
          if (abort.signal.aborted || bars.cacheStatus === 'stale' || bars.sourceStale || bars.archive?.incomplete) continue;
          const quote = holdingCloseQuote(symbol, bars);
          if (quote) quotes.set(symbol, quote);
        } catch { /* An unavailable mark never becomes zero account capital. */ }
      }
    })).then(() => { if (!abort.signal.aborted) setClosed({ candidates:supported, quotes }); });
    return () => abort.abort();
  }, [supported]);
  const verified = new Map<string, string>();
  if (closed?.candidates === supported) {
    for (const { account, holdings } of supported) {
      const rows = holdings.map(holding => ({ holding, result:valueHolding(holding, closed.quotes.get(holding.symbol)) }));
      const amount = accountPrincipal(account, rows, noPending, ledger.get(account.id))?.verifiedAccountTotal ?? null;
      if (amount !== null) verified.set(account.id, amount);
    }
  }
  return { options:accountCapitalOptions(accounts.map(a => a.account), currency, verified) };
}
