import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { holdingsContextApi } from './contextApi';
import type { CashLedgerSource, HoldingsDocument } from './model';

const empty: ReadonlyMap<string, CashLedgerSource> = new Map();

/** Read only while the current owner opted into this view. Never reuse one
 * identity's/kind's ledger with a newer revision or after switching accounts. */
export function useOwnedCashLedgers(document: HoldingsDocument | undefined, enabled: boolean, refresh = 0): ReadonlyMap<string,CashLedgerSource> {
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot, accessState.getSnapshot);
  const context = getStorageContextKey();
  const allowed = enabled && access.isAdmin && access.storageMode === 'cloud';
  const roster = (document?.accounts ?? []).filter(e=>e.account.principal !== undefined)
    .map(e=>[e.account.id,e.revision] as const);
  const anchor = JSON.stringify(roster);
  const expected = useMemo(() => new Map<string,number>(JSON.parse(anchor) as [string,number][]), [anchor]);
  const requestKey = JSON.stringify([context,anchor,refresh]);
  const [snapshot,setSnapshot] = useState<{
    key: string; sources: ReadonlyMap<string,CashLedgerSource>
  } | null>(null);
  const placeholder = (status: 'loading' | 'unavailable') => new Map([...expected].map(([accountId,revision]) =>
    [accountId,{accountId,revision,status,trades:[]}]));
  useEffect(()=>{
    if (!allowed || !expected.size) return;
    let active = true;
    void holdingsContextApi<{accounts: CashLedgerSource[]}>(context,'holdings.statement.cashLedger')
      .then(response => {
        if (!active) return;
        if (!Array.isArray(response?.accounts)) throw new Error();
        const sources = new Map<string,CashLedgerSource>();
        for (const item of response.accounts) {
          const revision = expected.get(item.accountId);
          if (revision === undefined) continue;
          sources.set(item.accountId,item.revision===revision && item.status==='ready' && Array.isArray(item.trades)
            ? item : {accountId:item.accountId,revision,status:'unavailable',trades:[]});
        }
        setSnapshot({key:requestKey,sources});
      }).catch(() => {
        if (active) setSnapshot({key:requestKey,sources:new Map([...expected].map(([accountId,revision]) =>
          [accountId,{accountId,revision,status:'unavailable',trades:[]}]))});
      });
    return ()=> { active=false; };
  },[allowed,context,expected,requestKey]);
  if (!allowed || !expected.size) return empty;
  return snapshot?.key===requestKey ? snapshot.sources : placeholder('loading');
}
