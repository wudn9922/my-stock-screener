import { z } from 'zod';
import { getChartStore, initializeChartStore } from '../app/chartStore';
import { canPersist, getStorageContextKey } from '../auth/storage';
import { parameterDocumentSchema } from '../cloud/localParameters';
import { settingsApi, type ParameterGroup, type ParameterStock } from '../cloud/settingsApi';
import { parseTimeframeMas } from '../cloud/stockTimeframeParameters';
import { parameterMAs, stockParameterRows } from '../cloud/stockParameters';
import { saveStockParameters } from '../cloud/saveStockParameters';
import { listsChanged } from '../lists/listActions';
import { appSchema } from '../storage/schema';
import { watchlistDocumentSchema } from './model';
import { watchlistStore } from './store';

const schema = z.object({
  version: z.literal(2),
  lists: watchlistDocumentSchema.shape.lists,
  favorites: appSchema.shape.watchlist,
  groups: parameterDocumentSchema.shape.groups,
  stocks: parameterDocumentSchema.shape.stocks,
});
export type Backup = z.output<typeof schema>;
export type Category = Exclude<keyof Backup, 'version'>;
export const categories: Record<Category, string> = {
  lists: '清單與篩選條件',
  favorites: '圖表收藏',
  groups: '收藏分組',
  stocks: '個股均線',
};
export function parseBackup(raw: string) {
  const data = JSON.parse(raw);
  if (data?.version === 1) return watchlistDocumentSchema.parse(data);
  const backup = schema.parse(data);
  watchlistDocumentSchema.parse({ version: 1, lists: backup.lists });
  if (new Set(backup.favorites).size !== backup.favorites.length) throw Error('收藏代號重複');
  // Cloud group IDs and stock IDs are allocated independently.
  const ids = new Set(backup.groups.map((g) => g.id));
  if (ids.size !== backup.groups.length) throw Error('分組 ID 重複');
  const base = Math.max(0, ...ids) + 1;
  parameterDocumentSchema.parse({
    version: 1,
    nextId: base + backup.stocks.length,
    groups: backup.groups,
    stocks: backup.stocks.map((s, i) => ({
      ...s,
      id: base + i,
      timeframe_mas: parseTimeframeMas(data.stocks[i].timeframe_mas),
    })),
  });
  return backup;
}
function check(context: string) {
  if (context !== getStorageContextKey() || !canPersist()) throw Error('帳號或保存授權已變更，請重新操作。');
}
export async function downloadBackup(context: string, automatic = false) {
  check(context);
  const chart = getChartStore();
  const [groups, stocks] = await Promise.all([
    settingsApi<ParameterGroup[]>('groups.list'),
    settingsApi<ParameterStock[]>('stocks.list'),
    initializeChartStore(chart),
  ]);
  check(context);
  await chart.flush();
  check(context);
  const { app, storageError, ready } = chart.getSnapshot();
  const { document, error } = watchlistStore().getSnapshot();
  if (!ready || storageError || error) throw Error('無法完整讀取目前資料。');
  const backup: Backup = { version: 2, lists: document.lists, favorites: app.watchlist, groups, stocks };
  const raw = JSON.stringify(backup, null, 2);
  parseBackup(raw);
  const url = URL.createObjectURL(new Blob([raw], { type: 'application/json' }));
  const link = globalThis.document.createElement('a');
  link.href = url;
  link.download = automatic ? 'atlas-before-restore.json' : 'atlas-watchlists.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  return backup;
}
export async function restoreBackup(context: string, backup: ReturnType<typeof parseBackup>, selected: Category[]) {
  const current = await downloadBackup(context, true);
  const groups = selected.includes('groups'),
    stocks = selected.includes('stocks');
  if (backup.version === 2) {
    const mapping = new Map<string, string>();
    if (groups)
      for (const group of backup.groups) {
        check(context);
        const match =
          current.groups.find((g) => g.name === group.name) ??
          (await settingsApi<ParameterGroup>('groups.create', { name: group.name }));
        mapping.set('custom_' + group.id, 'custom_' + match.id);
      }
    if (groups || stocks)
      for (const row of backup.stocks) {
        check(context);
        const prior = stockParameterRows(current.stocks, row.ticker)[0];
        const values = stocks ? row : prior;
        const groupId = groups ? (mapping.get(row.group_id) ?? row.group_id) : (prior?.group_id ?? 'ungrouped');
        if (!values && groupId === 'ungrouped') continue;
        await saveStockParameters(
          row.ticker,
          values ? parameterMAs(values) : [],
          prior,
          groupId,
          current.stocks,
          values ? values.timeframe_mas ?? null : {resetDaily:true},
        );
      }
    check(context);
    if (groups) listsChanged();
    if (selected.includes('favorites')) {
      const chart = getChartStore();
      chart.updateApp({ watchlist: backup.favorites });
      await chart.flush();
      if (chart.getSnapshot().storageError) throw Error('收藏寫入失敗，請保留匯入前的備份。');
    }
  }
  check(context);
  if (selected.includes('lists')) watchlistStore().importJson(JSON.stringify({ version: 1, lists: backup.lists }));
}
