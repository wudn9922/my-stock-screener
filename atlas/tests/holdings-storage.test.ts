import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { HoldingAccount, Holding, HoldingsDocument } from '../src/holdings/model';

const h = vi.hoisted(() => ({
  userId: null as string | null,
  mode: 'none',
  valid: true,
  document: { version: 1, accounts: [] } as unknown,
  failure: false,
  restart: '',
  calls: [] as string[],
}));
vi.mock('../src/app/HostingMode', () => ({ SCREENER_HOSTING: true, storageName: (key: string) => `${key}-screener` }));
vi.mock('../src/cloud/lineIdentity', () => ({
  refreshLineIdentity: async () => {
    const id = h.userId;
    return id ? { userId: id, idToken: () => (h.valid && id === h.userId ? 'test-token' : null) } : null;
  },
}));
const account: HoldingAccount = {
  id: '11111111-1111-4111-8111-111111111111',
  name: 'PRIVATE',
  kind: 'tw-broker',
  broker: 'kgi',
  currency: 'TWD',
};
const holding: Holding = {
  id: '22222222-2222-4222-8222-222222222222',
  accountId: account.id,
  symbol: '2330.TW',
  market: 'TW',
  quantity: '1500',
  averageCost: '800',
  costCurrency: 'TWD',
  source: 'paste',
  updatedAt: '2026-10-28T01:00:00Z',
};
let disk: Map<string, string>;
beforeEach(() => {
  vi.resetModules();
  h.userId = null;
  h.mode = 'none';
  h.valid = true;
  h.failure = false;
  h.restart = '';
  h.calls = [];
  h.document = { version: 1, accounts: [] };
  disk = new Map();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => disk.get(key) ?? null,
    setItem: (key: string, value: string) => {
      disk.set(key, value);
    },
    removeItem: (key: string) => disk.delete(key),
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: unknown, init: RequestInit) => {
      const body = JSON.parse(String(init.body));
      h.calls.push(body.action);
      if (body.action === 'access.get')
        return new Response(
          JSON.stringify({
            ok: true,
            data: { userId: h.userId, storageMode: h.mode, isAdmin: false, revision: h.mode },
          }),
        );
      if (h.failure)
        return new Response(JSON.stringify({ ok: false, error: 'PRIVATE server detail' }), { status: 503 });
      if (body.action === 'holdings.replaceAccount')
        h.document = { version: 1, accounts: [{ account: body.account, holdings: body.holdings, revision: 1 }] };
      if (body.action === 'holdings.setPrincipal' && h.restart) {
        const [entry] = (h.document as HoldingsDocument).accounts;
        h.document = { version: 1, accounts: [{ ...entry!, revision: entry!.revision + 1,
          account: { ...entry!.account, principal: body.principal, principalSetAt: h.restart } }] };
      }
      return new Response(JSON.stringify({ ok: true, data: h.document }));
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('holdings use the existing verified storage context', () => {
  it.each(['holdings.replaceAccount', 'holdings.mexc.connect'])(
    'never sends %s payloads under a new identity while access initialization awaits',
    async (action) => {
      const { accessState } = await import('../src/auth/access');
      h.userId = `U${'1'.repeat(32)}`;
      h.mode = 'cloud';
      await accessState.initialize();
      const { getStorageContextKey } = await import('../src/auth/storage');
      const { holdingsContextApi } = await import('../src/holdings/contextApi');
      type Access = Awaited<ReturnType<typeof accessState.initialize>>;
      let release!: (state: Access) => void;
      const gate = new Promise<Access>((resolve) => {
        release = resolve;
      });
      vi.spyOn(accessState, 'initialize').mockReturnValueOnce(gate);
      const pending = holdingsContextApi(getStorageContextKey(), action, {
        account,
        holdings: [holding],
        apiKey: 'FAKE-KEY-SHOULD-NOT-SEND',
        apiSecret: 'FAKE-SECRET-SHOULD-NOT-SEND',
      });
      h.userId = `U${'2'.repeat(32)}`;
      await accessState.refresh();
      release(accessState.getSnapshot());
      await expect(pending).rejects.toThrow();
      expect(h.calls).not.toContain(action);
    },
  );
  it('keeps guests in RAM across views, writes no local storage and never calls the cloud', async () => {
    const { accessState } = await import('../src/auth/access');
    await accessState.initialize();
    const { holdingsStore, HoldingsStore } = await import('../src/holdings/store');
    await holdingsStore().replace(account, [holding]);
    expect(new HoldingsStore().getSnapshot().document.accounts[0]!.holdings).toHaveLength(1);
    await holdingsStore().setPrincipal(account.id, '1234.56');
    expect(new HoldingsStore().getSnapshot().document.accounts[0]!.account.principal).toBe('1234.56');
    await holdingsStore().replace(account, [holding]);
    expect(new HoldingsStore().getSnapshot().document.accounts[0]!.account.principal).toBe('1234.56');
    await holdingsStore().setPrincipal(account.id, null);
    expect(new HoldingsStore().getSnapshot().document.accounts[0]!.account).not.toHaveProperty('principal');
    expect(disk.size).toBe(0);
    expect(h.calls).toEqual([]);
  });
  it('separates device accounts and denies operations from an old context', async () => {
    const { accessState } = await import('../src/auth/access');
    h.userId = `U${'1'.repeat(32)}`;
    h.mode = 'device';
    await accessState.initialize();
    const { holdingsStore, HoldingsStore } = await import('../src/holdings/store');
    const original = holdingsStore();
    await original.replace(account, [holding]);
    await original.setPrincipal(account.id, '999.123456789012345678');
    expect(new HoldingsStore().getSnapshot().document.accounts[0]!.account.principal).toBe('999.123456789012345678');
    await original.replace(account, [{ ...holding, quantity: '2' }]);
    expect(new HoldingsStore().getSnapshot().document.accounts[0]!.account.principal).toBe('999.123456789012345678');
    expect(new HoldingsStore().getSnapshot().document.accounts).toHaveLength(1);
    expect([...disk.keys()]).toEqual([expect.stringContaining(`:${h.userId}:device:holdings:v1`)]);
    h.userId = `U${'2'.repeat(32)}`;
    await accessState.refresh();
    expect(holdingsStore().getSnapshot().document.accounts).toEqual([]);
    expect(original.getSnapshot().document.accounts).toEqual([]);
    await expect(original.replace(account, [])).rejects.toThrow('權限已變更');
    expect(h.calls.every((action) => action === 'access.get')).toBe(true);
  });
  it('uses cloud POST actions and keeps no local portfolio copy; failed writes preserve the snapshot', async () => {
    const { accessState } = await import('../src/auth/access');
    h.userId = `U${'1'.repeat(32)}`;
    h.mode = 'cloud';
    await accessState.initialize();
    const { holdingsStore } = await import('../src/holdings/store');
    const store = holdingsStore();
    await store.reload();
    await store.replace(account, [holding]);
    expect(h.calls).toContain('holdings.replaceAccount');
    expect(disk.size).toBe(0);
    const previous = store.getSnapshot().document;
    h.failure = true;
    await expect(store.replace(account, [])).rejects.toThrow('無法確認');
    expect(store.getSnapshot().document).toEqual(previous);
    expect(disk.size).toBe(0);
  });
  it('restarts from the same cloud amount in one update and keeps the amount when that update is lost', async () => {
    const { accessState } = await import('../src/auth/access');
    h.userId = `U${'1'.repeat(32)}`;
    h.mode = 'cloud';
    await accessState.initialize();
    const { holdingsStore } = await import('../src/holdings/store');
    const store = holdingsStore(), sent = () => vi.mocked(fetch).mock.calls.map(([, init]) => JSON.parse(String(init!.body)))
      .filter(body => body.action === 'holdings.setPrincipal').map(body => [body.principal, body.expectedRevision]);
    for (const [saved, again] of [['300000', '300000.0'], ['300000.0', '300000'], ['1.5', '1.50'], ['1.50', '1.5']] as const) {
      h.document = { version: 1, accounts: [{ account: { ...account, principal: saved }, holdings: [holding], revision: 7 }] };
      await store.reload();
      vi.mocked(fetch).mockClear();
      h.failure = true;
      await expect(store.setPrincipal(account.id, saved)).rejects.toThrow('無法確認');
      h.failure = false;
      expect(store.getSnapshot().document.accounts[0]!.account.principal).toBe(saved);
      // A server that stores the amount without starting over must not be reported as done.
      h.restart = '';
      await expect(store.setPrincipal(account.id, saved)).rejects.toThrow('沒有重新起算');
      h.restart = '2026-12-23T07:00:00.000Z';
      await store.setPrincipal(account.id, saved);
      expect(sent()).toEqual([[again, 7], [again, 7], [again, 7]]); // Never null: nothing is cleared between two requests.
    }
  });
  it('blocks writes after a failed cloud load and preserves unreadable device data', async () => {
    const { accessState } = await import('../src/auth/access');
    h.userId = `U${'1'.repeat(32)}`;
    h.mode = 'cloud';
    await accessState.initialize();
    const { holdingsStore } = await import('../src/holdings/store');
    h.failure = true;
    const cloud = holdingsStore();
    await cloud.reload();
    await expect(cloud.replace(account, [])).rejects.toThrow('成功載入');
    h.failure = false;
    h.mode = 'device';
    await accessState.refresh();
    const { userStorage } = await import('../src/auth/storage');
    userStorage.setItem('holdings:v1', 'broken-private-data');
    const device = holdingsStore();
    expect(device.getSnapshot().error).toContain('停止寫入');
    await expect(device.replace(account, [])).rejects.toThrow();
    expect(userStorage.getItem('holdings:v1')).toBe('broken-private-data');
  });
  it.each(['none', 'device', 'cloud'] as const)(
    'stores hide preferences by the %s storage rules without touching the holdings document',
    async (mode) => {
      const { accessState } = await import('../src/auth/access');
      if (mode !== 'none') h.userId = `U${'1'.repeat(32)}`;
      h.mode = mode;
      await accessState.initialize();
      const { holdingsVisibility, hide, holdingKey } = await import('../src/holdings/visibility');
      const key = holdingKey(account.id, holding.symbol);
      holdingsVisibility().update((current) => hide(current, key));
      expect(holdingsVisibility().getSnapshot().hidden).toEqual([key]);
      expect(h.calls.every((action) => action === 'access.get')).toBe(true);
      if (mode === 'none') expect(disk.size).toBe(0);
      else {
        expect([...disk.keys()]).toEqual([expect.stringContaining(`:${h.userId}:${mode}:holdings-visibility-v1`)]);
        const stored = [...disk.values()].join('');
        expect(stored).not.toMatch(/holdings:v1|1500|800|PRIVATE/);
        vi.resetModules();
        const reloaded = await import('../src/holdings/visibility');
        const access = await import('../src/auth/access');
        await access.accessState.initialize();
        expect(reloaded.holdingsVisibility().getSnapshot().hidden).toEqual([key]);
      }
    },
  );
  it('falls back to showing everything on unreadable preferences and keeps them until a change', async () => {
    const { accessState } = await import('../src/auth/access');
    h.userId = `U${'1'.repeat(32)}`;
    h.mode = 'device';
    await accessState.initialize();
    const { userStorage } = await import('../src/auth/storage');
    userStorage.setItem('holdings-visibility-v1', '{broken');
    const { holdingsVisibility } = await import('../src/holdings/visibility');
    expect(holdingsVisibility().getSnapshot()).toEqual({ version: 1, hidden: [], shown: [], accounts: {} });
    expect(userStorage.getItem('holdings-visibility-v1')).toBe('{broken');
  });
  it('ignores an in-flight cloud read after its account context changes without an unhandled error', async () => {
    const { accessState } = await import('../src/auth/access');
    h.userId = `U${'1'.repeat(32)}`;
    h.mode = 'cloud';
    await accessState.initialize();
    const { holdingsStore } = await import('../src/holdings/store');
    let respond!: (response: Response) => void;
    const originalFetch = globalThis.fetch;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
        if (JSON.parse(String(init?.body)).action === 'holdings.list')
          return new Promise<Response>((resolve) => {
            respond = resolve;
          });
        return originalFetch(url, init);
      }),
    );
    const old = holdingsStore(),
      pending = old.reload();
    await vi.waitFor(() => expect(respond).toBeTypeOf('function'));
    h.userId = `U${'2'.repeat(32)}`;
    await accessState.refresh();
    respond(
      new Response(
        JSON.stringify({ ok: true, data: { version: 1, accounts: [{ account, holdings: [holding], revision: 1 }] } }),
      ),
    );
    await expect(pending).resolves.toBeUndefined();
    expect(holdingsStore().getSnapshot().document.accounts).toEqual([]);
    expect(old.getSnapshot().document.accounts).toEqual([]);
  });
});
