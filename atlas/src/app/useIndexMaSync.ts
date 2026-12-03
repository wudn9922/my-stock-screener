import { useEffect, useSyncExternalStore } from 'react';
import type { AppStore } from './AppStore';
import type { Timeframe } from '../market-data/MarketDataProvider';
import type { SymbolState } from '../storage/schema';
import { accessState, type AccessSnapshot } from '../auth/access';
import { settingsApi } from '../cloud/settingsApi';
import {
  indexMaParameters, indexMaRow, isManagedIndex, parseIndexList, useIndexMaParameters, MANAGED_INDEX_NAMES, type IndexMaRow,
} from '../cloud/indexMaParameters';
import { isParameterTimeframe, timeframeMasPayload, INDEX_DAILY_REQUIRED_MESSAGE, PARAMETER_TIMEFRAMES } from '../cloud/stockTimeframeParameters';
import { maSync, useStockMaSyncState, type MaSyncSource } from './useStockMaSync';

/** Only the administrator with Supabase storage writes index_configs (user-settings admin.index.save). */
export const indexMaEditable = (access: Pick<AccessSnapshot, 'settled' | 'isAdmin' | 'storageMode'>) =>
  access.settled && access.isAdmin && access.storageMode === 'cloud';

/** An index's shared MA set in index_configs: the administrator writes it, everyone else follows it read-only. */
export function indexMaSource(symbol: string, rows: readonly IndexMaRow[], readOnly: boolean): MaSyncSource<IndexMaRow | undefined> {
  const ticker = symbol.trim().toUpperCase();
  return {
    kind: 'index', readOnly, row: indexMaRow(rows, ticker),
    fetch: async () => {
      const list = parseIndexList(await settingsApi<unknown>('admin.index.list'));
      if (!list) throw new Error('大盤參數讀取失敗');
      const row = indexMaRow(list, ticker);
      return { row, fresh: row };
    },
    write: async (next, fresh) => {
      if (!next['1D'].length) throw new Error(INDEX_DAILY_REQUIRED_MESSAGE);
      const timeframeMas = timeframeMasPayload(next);
      await settingsApi('admin.index.save', { ticker, name: fresh?.name || MANAGED_INDEX_NAMES[ticker] || ticker, mas: next['1D'], timeframeMas });
      const [ma1 = 0, ma2 = 0, ma3 = 0, ma4 = 0] = next['1D'];
      // The Markets page and every index chart in this session follow at once; others see it on their next load.
      indexMaParameters.replace({ ticker, ...(fresh?.name ? { name: fresh.name } : {}), ma1, ma2, ma3, ma4, timeframe_mas: timeframeMas });
    },
  };
}

/**
 * Index charts (1D/1W/1M) show index_configs' MAs. When the read failed, the report's daily set is shown
 * read-only and weekly/monthly are left alone until the next successful read.
 */
export function useIndexMaSync(store: AppStore, symbol: string, state: SymbolState, enabled: boolean) {
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const managed = enabled && isManagedIndex(symbol);
  const index = useIndexMaParameters(managed);
  const editable = indexMaEditable(access);
  const settled = access.settled;
  useEffect(() => {
    // Wait for the account check: an administrator's chart must not be rewritten as a viewer's first.
    if (!managed || !settled || (index.status !== 'ready' && index.status !== 'fallback')) {
      if (symbol.startsWith('^')) maSync.disable(symbol);
      return;
    }
    const fallback = index.status === 'fallback';
    for (const timeframe of PARAMETER_TIMEFRAMES) {
      if (fallback && timeframe !== '1D') { maSync.disable(symbol, [timeframe]); continue; }
      maSync.reconcile({ store, symbol, timeframe, source: indexMaSource(symbol, index.rows, fallback || !editable) });
    }
  }, [store, symbol, state.indicators, state.preferences.maEmpty, state.preferences.maSync, index, editable, managed, settled]);
}

/** Whether this viewer must not change the index chart's SMAs on this timeframe (blocked with 「指數均線由管理員設定」). */
export function useIndexMaReadOnly(symbol: string, timeframe: Timeframe) {
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const { info } = useStockMaSyncState(symbol, timeframe);
  if (!isManagedIndex(symbol) || !isParameterTimeframe(timeframe)) return false;
  return !indexMaEditable(access) || !!info?.readOnly;
}
