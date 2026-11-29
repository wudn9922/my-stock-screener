import { accessState, requireCloudAccess, type AccessSnapshot } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { settingsApi } from '../cloud/settingsApi';
import { watchlistSchema } from './model';
import type { CloudWatchlist } from './cloud';
import type { WatchlistStore } from './store';

export function cloudRowName(row: CloudWatchlist): string {
  const definition = row.definition;
  return definition && typeof definition === 'object' && 'name' in definition && typeof definition.name === 'string' && definition.name.trim()
    ? definition.name : row.id;
}

export function missingCloudRows(rows: readonly CloudWatchlist[], store: WatchlistStore) {
  const ids = new Set(store.getSnapshot().document.lists.map(list => list.id));
  return rows.filter(row => !ids.has(row.id));
}

/** One discovery per account per document lifetime, including failures and concurrent callers. */
export class CloudRestoreSession {
  private requests = new Map<string, Promise<CloudWatchlist[]>>();
  private dismissed = new Set<string>();
  private excluded = new Map<string, Set<string>>();

  discover(access: AccessSnapshot, store: WatchlistStore): Promise<CloudWatchlist[]> {
    if (!access.ready || access.storageMode !== 'cloud' || !access.userId) return Promise.resolve([]);
    const userId = access.userId;
    const current = accessState.getSnapshot();
    if (current.userId !== userId || current.storageMode !== 'cloud' || !current.ready) return Promise.resolve([]);
    const previous = this.requests.get(userId);
    if (previous) return previous;
    const context = getStorageContextKey();
    const request = Promise.resolve().then(async () => {
      if (context !== getStorageContextKey()) return [];
      const rows = await settingsApi<CloudWatchlist[]>('watchlists.list');
      if (context !== getStorageContextKey() || !Array.isArray(rows)) return [];
      return missingCloudRows(rows.filter(row => row && typeof row.id === 'string'), store);
    }).catch(() => []);
    this.requests.set(userId, request);
    return request;
  }

  available(userId: string, rows: readonly CloudWatchlist[], store: WatchlistStore) {
    const excluded = this.excluded.get(userId);
    return missingCloudRows(rows, store).filter(row => !excluded?.has(row.id));
  }

  forget(userId: string, id: string) {
    const ids = this.excluded.get(userId) ?? new Set<string>();
    ids.add(id);
    this.excluded.set(userId, ids);
  }

  isDismissed(userId: string) { return this.dismissed.has(userId); }
  dismiss(userId: string) { this.dismissed.add(userId); }
}

export const cloudRestoreSession = new CloudRestoreSession();

/** Restore only missing IDs by default. Explicit, confirmed manual replacement is opt-in. */
export async function importCloudWatchlists(store: WatchlistStore, rows: readonly CloudWatchlist[], overwrite = false) {
  const context = getStorageContextKey();
  const identity = await requireCloudAccess();
  if (context !== getStorageContextKey() || accessState.getSnapshot().storageMode !== 'cloud')
    throw new Error('帳號或儲存權限已變更，請重新操作。');
  // Read again after awaiting authorization so another tab's edits are preserved.
  store.refresh();
  const restored: string[] = [];
  const skipped: string[] = [];
  const existing: string[] = [];
  const failed: string[] = [];
  for (const row of rows) {
    if (store.getSnapshot().document.lists.some(list => list.id === row.id) && !overwrite) {
      existing.push(row.id);
      continue;
    }
    let definition;
    try {
      definition = watchlistSchema.parse({
        ...watchlistSchema.parse(row.definition),
        cloud: { userId: identity.userId, version: row.updated_at },
      });
      if (definition.id !== row.id) throw new Error('雲端清單 ID 不一致');
    } catch {
      skipped.push(cloudRowName(row));
      continue;
    }
    try {
      store.save(definition);
      restored.push(row.id);
      cloudRestoreSession.forget(identity.userId, row.id);
    } catch {
      failed.push(cloudRowName(row));
    }
  }
  return { restored, skipped, existing, failed };
}
