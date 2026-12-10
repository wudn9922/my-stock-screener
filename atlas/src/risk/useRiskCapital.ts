import { useEffect, useSyncExternalStore } from 'react';
import { accessState } from '../auth/access';
import { canPersist } from '../auth/storage';
import { holdingsStore } from '../holdings/store';
import type { HoldingAccount } from '../holdings/model';

type Currency = 'USD' | 'TWD';
type Account = Pick<HoldingAccount, 'id' | 'name' | 'currency'>;
export interface RiskCapitalOption {
  key: string;
  label: string;
  amount: string | null;
  reason?: string;
}
const noSnapshot = () => null;
const noSubscription = () => () => {};
const allLabel = '全部帳戶淨值';

/** The holdings contract has positions and optional contributed principal, not a
 * reconciled account balance. principal - open-position cost omits realized
 * P/L, withdrawals and liabilities; MEXC futures equity is only a subwallet. */
export function accountCapitalOptions(
  accounts: readonly Account[],
  currency: Currency,
  unavailable?: string,
): RiskCapitalOption[] {
  const missing = (key: string, label: string, reason: string): RiskCapitalOption => ({
    key, label, amount: null, reason,
  });
  if (unavailable || !accounts.length) {
    return [missing('all', allLabel, unavailable || '沒有可用的持股帳戶，請手動輸入總資金。')];
  }

  function fxNeeded(currencies: readonly string[]) {
    const pairs = [...new Set(currencies)].filter((c) => c !== currency).map((c) => c + '／' + currency);
    return pairs.length ? '；跨幣別還需要淨值同時點的 ' + pairs.join('、') + ' 匯率' : '';
  }
  const missingNav = '未取得含現金與負債的完整帳戶淨值';
  return [
    missing('all', allLabel, accounts.length + ' 個帳戶' + missingNav +
      fxNeeded(accounts.map((a) => a.currency)) + '。可改用手動輸入。'),
    ...accounts.map((a) => missing('account:' + a.id, a.name + '（' + a.currency + '）',
      missingNav + fxNeeded([a.currency]) + '。可改用手動輸入。')),
  ];
}

/** Only inspect the current identity's existing account roster when requested.
 * No quote request, cloud mutation, broker sync or derived balance. */
export function useRiskCapital(currency: Currency, enabled: boolean): { options: RiskCapitalOption[] } {
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot, accessState.getSnapshot);
  const store = enabled && access.ready && canPersist() ? holdingsStore() : null;
  const snapshot = useSyncExternalStore(store?.subscribe ?? noSubscription, store?.getSnapshot ?? noSnapshot, noSnapshot);
  useEffect(() => {
    if (store) void store.reload();
  }, [store]);
  const unavailable = !enabled ? '選擇帳戶來源後載入。'
    : !store ? '目前無法讀取帳戶，可手動輸入總資金。'
    : snapshot?.loading ? '正在載入帳戶。'
    : snapshot?.error ? '未能確認帳戶資料，可手動輸入總資金。' : undefined;
  return { options: accountCapitalOptions(snapshot?.document.accounts.map(({ account }) => account) ?? [], currency, unavailable) };
}
