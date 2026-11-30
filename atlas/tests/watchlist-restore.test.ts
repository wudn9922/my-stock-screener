import { beforeEach, describe, expect, it, vi } from 'vitest';
import { requireCloudAccess, type AccessSnapshot } from '../src/auth/access';
import { settingsApi } from '../src/cloud/settingsApi';
import { createWatchlist } from '../src/watchlists/model';
import { WatchlistStore } from '../src/watchlists/store';
import { CloudRestoreSession, importCloudWatchlists } from '../src/watchlists/restore';

const access = vi.hoisted(() => ({
  ready: true, settled: true, userId: 'account-a', storageMode: 'cloud' as AccessSnapshot['storageMode'],
  epoch: 0, revision: 'test', isAdmin: false, error: null,
}));
vi.mock('../src/auth/access', () => ({
  accessState: { getSnapshot: () => access },
  requireCloudAccess: vi.fn(),
}));
vi.mock('../src/auth/storage', () => ({
  getStorageContextKey: () => `${access.userId}:${access.epoch}:${access.storageMode}`,
  canPersist: () => true,
  userStorage: {},
}));
vi.mock('../src/cloud/settingsApi', () => ({ settingsApi: vi.fn() }));

function makeStore() {
  const data = new Map<string, string>();
  return new WatchlistStore({ getItem: key => data.get(key) ?? null, setItem: (key, value) => { data.set(key, value); } });
}
function makeRows() {
  return Array.from({ length: 5 }, (_, i) => {
    const definition = createWatchlist({ name: `清單 ${i}`, market: 'TW', group: 'tw_all', filters: '' });
    return { id: definition.id, definition, updated_at: '2026-11-29T00:00:00Z' };
  });
}
beforeEach(() => {
  vi.resetAllMocks();
  access.ready = true;
  access.storageMode = 'cloud';
  access.userId = 'account-a';
  access.epoch = 0;
  vi.mocked(requireCloudAccess).mockResolvedValue({ userId: access.userId, idToken: () => 'test-token' });
});

describe('cloud restore', () => {
  it('discovers once across pages and restores all five with cloud versions', async () => {
    const store = makeStore(), rows = makeRows(), session = new CloudRestoreSession();
    vi.mocked(settingsApi).mockResolvedValue(rows);
    const [a, b] = await Promise.all([session.discover(access, store), session.discover(access, store)]);
    expect(a).toEqual(rows);
    expect(b).toEqual(rows);
    expect(settingsApi).toHaveBeenCalledTimes(1);
    expect((await importCloudWatchlists(store, a)).restored).toHaveLength(5);
    expect(store.getSnapshot().document.lists).toEqual(rows.map(row => ({
      ...row.definition, cloud: { userId: access.userId, version: row.updated_at },
    })));
    session.dismiss(access.userId);
    expect(session.isDismissed(access.userId)).toBe(true);
    expect(session.isDismissed('other')).toBe(false);
  });
  it('adds only missing IDs even if another local list appeared after discovery', async () => {
    const store = makeStore(), rows = makeRows(), session = new CloudRestoreSession();
    store.save({ ...rows[0].definition, name: '本機修改 A' });
    vi.mocked(settingsApi).mockResolvedValue(rows);
    const missing = await session.discover(access, store);
    expect(missing).toHaveLength(4);
    store.save({ ...rows[1].definition, name: '本機修改 B' });
    const before = store.getSnapshot().document.lists;
    const result = await importCloudWatchlists(store, missing);
    expect(result.restored).toHaveLength(3);
    expect(store.getSnapshot().document.lists).toHaveLength(5);
    expect(store.getSnapshot().document.lists.slice(0, 2)).toEqual(before);
    expect(result.existing).toEqual([rows[1].id]);
  });
  it('skips and names invalid definitions and mismatched IDs', async () => {
    const store = makeStore(), rows = makeRows();
    const result = await importCloudWatchlists(store, [
      ...rows.slice(0, 3),
      { ...rows[3], definition: { name: '損壞清單' } },
      { ...rows[4], definition: rows[0].definition },
    ]);
    expect(result.restored).toHaveLength(3);
    expect(result.skipped).toEqual(['損壞清單', rows[0].definition.name]);
    expect(store.getSnapshot().document.lists).toHaveLength(3);
  });
  it.each(['none', 'device'] as const)('never queries in %s mode', async mode => {
    access.storageMode = mode;
    expect(await new CloudRestoreSession().discover(access, makeStore())).toEqual([]);
    expect(settingsApi).not.toHaveBeenCalled();
  });
  it('does not retry failures and ignores stale account responses', async () => {
    const store = makeStore(), session = new CloudRestoreSession();
    vi.mocked(settingsApi).mockRejectedValueOnce(new Error('offline'));
    expect(await session.discover(access, store)).toEqual([]);
    expect(await session.discover(access, store)).toEqual([]);
    expect(settingsApi).toHaveBeenCalledTimes(1);
    access.userId = 'account-b';
    let resolve!: (rows: unknown) => void;
    vi.mocked(settingsApi).mockImplementationOnce(() => new Promise(done => { resolve = done; }));
    const pending = session.discover(access, store);
    await vi.waitFor(() => expect(settingsApi).toHaveBeenCalledTimes(2));
    access.userId = 'account-c';
    resolve(makeRows());
    expect(await pending).toEqual([]);
  });
});
