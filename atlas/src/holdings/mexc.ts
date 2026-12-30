import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { holdingsContextApi } from './contextApi';
import {
  MEXC_ERRORS,
  validateMexcState,
  validateSkippedAssetNames,
  validateSkippedValue,
  type MexcState,
  type SkippedValue,
} from '../../../supabase/functions/user-settings/mexcContract';
import type { MexcRealized } from './mexcMetrics';
import { holdingsStore } from './store';
import { retainQuotes } from './quoteRetention';
import {
  validateMexcFutures,
  type MexcFutures,
} from '../../../supabase/functions/user-settings/mexcFuturesContract';
export type { MexcConnection, MexcState } from '../../../supabase/functions/user-settings/mexcContract';

const blank = {
  connections: [],
  retryAt: null,
  configured: false,
} as MexcState;
const inactive = {
  state: blank,
  loading: false,
  busy: false,
  error: '',
  accountErrors: {} as Record<string, string>,
  accountSkippedAssets: {} as Record<string, number>,
  accountSkippedAssetNames: {} as Record<string, string[]>,
  accountSkippedValues: {} as Record<string, SkippedValue | null>,
  accountRetainedQuotes: {} as Record<string, string[]>,
  accountFutures: {} as Record<string, MexcFutures>,
  accountHistory: {} as Record<string, MexcRealized>,
  futuresLoading: {} as Record<string, boolean>,
  futuresErrors: {} as Record<string, boolean>,
  futuresUpdatedAt: {} as Record<string, string>,
};
export class MexcStore {
  private readonly context = getStorageContextKey();
  private readonly mode = accessState.getSnapshot().storageMode;
  private snapshot = {
    state: blank,
    loading: false,
    busy: false,
    error: '',
    accountErrors: {} as Record<string, string>,
    accountSkippedAssets: {} as Record<string, number>,
    accountSkippedAssetNames: {} as Record<string, string[]>,
    accountSkippedValues: {} as Record<string, SkippedValue | null>,
    accountRetainedQuotes: {} as Record<string, string[]>,
    accountFutures: {} as Record<string, MexcFutures>,
    accountHistory: {} as Record<string, MexcRealized>,
    futuresLoading: {} as Record<string, boolean>,
    futuresErrors: {} as Record<string, boolean>,
    futuresUpdatedAt: {} as Record<string, string>,
  };
  private listeners = new Set<() => void>();
  private futuresAttempts = new Map<string, number>();
  private futuresRequests = new Map<string, Promise<void>>();
  private futuresGeneration = new Map<string, number>();
  private readonly historyAttempts = new Map<string, number>();
  private readonly historyGeneration = new Map<string, number>();
  private readonly spotAttempts = new Map<string, number>();
  async refreshSpot(accountId: string) {
    const c = this.snapshot.state.connections.find((c) => c.accountId === accountId);
    if (
      !c ||
      this.mode !== 'cloud' ||
      this.context !== getStorageContextKey() ||
      this.snapshot.busy ||
      this.snapshot.loading ||
      this.snapshot.accountErrors[accountId] === MEXC_ERRORS.credentials ||
      Date.now() < Date.parse(this.snapshot.state.retryAt ?? '') ||
      Date.now() - (this.spotAttempts.get(accountId) ?? -Infinity) < 300000 ||
      // A reopened page has no total until its own first sync, however recent the saved one is.
      (accountId in this.snapshot.accountSkippedAssets && Date.now() - Date.parse(c.syncedAt) < 300000)
    )
      return;
    this.spotAttempts.set(accountId, Date.now());
    try {
      await this.call('sync', { accountId });
    } catch {
      /* Safe account error is retained. */
    }
  }
  async loadHistory(accountId: string) {
    if (
      this.context !== getStorageContextKey() ||
      this.mode !== 'cloud' ||
      !this.snapshot.state.connections.some((c) => c.accountId === accountId) ||
      Date.now() - (this.historyAttempts.get(accountId) ?? -Infinity) < 300000
    )
      return;
    this.historyAttempts.set(accountId, Date.now());
    const generation = this.historyGeneration.get(accountId);
    const accept = (h: MexcRealized) => {
      if (
        this.historyGeneration.get(accountId) === generation &&
        this.snapshot.state.connections.some((c) => c.accountId === accountId)
      )
        this.set({ accountHistory: { ...this.snapshot.accountHistory, [accountId]: h } });
    };
    const parse = (r: Record<string, unknown>): MexcRealized => {
      if (
        (r.realized !== null &&
          (typeof r.realized !== 'string' || !/^-?\d{1,32}(?:\.\d{1,18})?$/.test(r.realized))) ||
        (r.syncedAt !== null &&
          (typeof r.syncedAt !== 'string' || !Number.isFinite(Date.parse(r.syncedAt)))) ||
        typeof r.complete !== 'boolean'
      )
        throw new Error();
      return {
        realized: r.realized as string | null,
        syncedAt: r.syncedAt as string | null,
        complete: r.complete,
      };
    };
    let saved = this.snapshot.accountHistory[accountId] ?? {
      realized: null,
      syncedAt: null,
      complete: false,
    };
    try {
      const current = parse(
        await holdingsContextApi(this.context, 'holdings.mexc.closed', { accountId, page: 0 }),
      );
      this.active();
      saved = current;
      accept(current);
      if (current.syncedAt && Date.now() - Date.parse(current.syncedAt) < 300000) return;
      const fresh = parse(await holdingsContextApi(this.context, 'holdings.mexc.historySync', { accountId }));
      this.active();
      accept(fresh);
    } catch (e) {
      const safe =
        e instanceof Error && (Object.values(MEXC_ERRORS) as string[]).includes(e.message)
          ? e.message
          : MEXC_ERRORS.service;
      accept({ ...saved, error: safe });
    }
  }
  private invalidateFutures(accountId: string) {
    this.futuresGeneration.set(accountId, (this.futuresGeneration.get(accountId) ?? 0) + 1);
  }
  private acceptFutures(accountId: string, value: unknown, timestamp: unknown, reset = false) {
    let futures: MexcFutures;
    try {
      futures = validateMexcFutures(value);
    } catch {
      futures = { status: 'unavailable' };
    }
    const validTime =
      typeof timestamp === 'string' &&
      /^\d{4}-\d{2}-\d{2}T/.test(timestamp) &&
      timestamp.length <= 35 &&
      Number.isFinite(Date.parse(timestamp));
    const failed = futures.status === 'unavailable' || !validTime;
    const accountFutures = { ...this.snapshot.accountFutures };
    const futuresUpdatedAt = { ...this.snapshot.futuresUpdatedAt };
    if (reset) {
      delete accountFutures[accountId];
      delete futuresUpdatedAt[accountId];
    }
    if (!failed) {
      accountFutures[accountId] = futures;
      futuresUpdatedAt[accountId] = timestamp as string;
    } else if (!accountFutures[accountId]) accountFutures[accountId] = { status: 'unavailable' };
    this.set({
      accountFutures,
      futuresUpdatedAt,
      futuresErrors: { ...this.snapshot.futuresErrors, [accountId]: failed },
    });
  }
  loadFutures(accountId: string): Promise<void> {
    if (this.context !== getStorageContextKey() || this.mode !== 'cloud') return Promise.resolve();
    const existing = this.futuresRequests.get(accountId);
    if (existing) return existing;
    if (
      this.snapshot.busy ||
      this.snapshot.loading ||
      !this.snapshot.state.connections.some((c) => c.accountId === accountId) ||
      Date.now() - (this.futuresAttempts.get(accountId) ?? -Infinity) < 60000
    )
      return Promise.resolve();
    this.futuresAttempts.set(accountId, Date.now());
    this.invalidateFutures(accountId);
    const generation = this.futuresGeneration.get(accountId);
    this.set({
      futuresLoading: { ...this.snapshot.futuresLoading, [accountId]: true },
    });
    const request = (async () => {
      try {
        const raw = await holdingsContextApi<Record<string, unknown>>(this.context, 'holdings.mexc.futures', {
          accountId,
        });
        this.active();
        if (generation !== this.futuresGeneration.get(accountId)) return;
        this.acceptFutures(accountId, raw.futures, raw.fetchedAt);
      } catch {
        if (generation === this.futuresGeneration.get(accountId))
          this.set({
            futuresErrors: {
              ...this.snapshot.futuresErrors,
              [accountId]: true,
            },
          });
      } finally {
        this.futuresRequests.delete(accountId);
        if (generation === this.futuresGeneration.get(accountId))
          this.set({
            futuresLoading: {
              ...this.snapshot.futuresLoading,
              [accountId]: false,
            },
          });
      }
    })();
    this.futuresRequests.set(accountId, request);
    return request;
  }
  getSnapshot = () => (this.context === getStorageContextKey() ? this.snapshot : inactive);
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  private active() {
    if (this.context !== getStorageContextKey() || this.mode !== 'cloud')
      throw new Error('MEXC 同步需要目前帳號的雲端儲存授權。');
  }
  private set(update: Partial<typeof this.snapshot>) {
    if (this.context !== getStorageContextKey()) return;
    this.snapshot = { ...this.snapshot, ...update };
    this.listeners.forEach((listener) => listener());
  }
  private acceptState(state: MexcState, resetAccount?: string) {
    const accountRetainedQuotes: Record<string, string[]> = {};
    const connections = state.connections.map((connection) => {
      const previous =
        resetAccount === connection.accountId
          ? undefined
          : this.snapshot.state.connections.find((row) => row.accountId === connection.accountId);
      const result = retainQuotes(previous?.quotes ?? {}, connection.quotes);
      accountRetainedQuotes[connection.accountId] = result.retained;
      return { ...connection, quotes: result.quotes };
    });
    this.set({ state: { ...state, connections }, accountRetainedQuotes });
  }
  async load() {
    if (this.mode !== 'cloud') return;
    this.active();
    if (this.snapshot.loading || this.snapshot.busy) return;
    this.set({ loading: true });
    try {
      const state = validateMexcState(await holdingsContextApi(this.context, 'holdings.mexc.status'));
      this.active();
      this.acceptState(state);
      this.set({ error: '' });
    } catch {
      this.set({ error: '無法載入 MEXC 連線狀態，請確認同步服務已啟用。' });
    } finally {
      this.set({ loading: false });
    }
  }
  async call(action: 'connect' | 'sync' | 'apply' | 'disconnect', payload: Record<string, unknown>) {
    this.active();
    if (this.snapshot.busy || this.snapshot.loading) throw new Error('請等候目前操作完成。');
    const account = payload.account as { id?: unknown } | undefined;
    const accountId =
      typeof payload.accountId === 'string'
        ? payload.accountId
        : typeof account?.id === 'string'
          ? account.id
          : undefined;
    if (accountId && action !== 'apply') {
      this.invalidateFutures(accountId);
      this.set({
        futuresLoading: { ...this.snapshot.futuresLoading, [accountId]: false },
      });
    }
    this.set({
      busy: true,
      error: '',
      ...(action === 'connect' || action === 'sync'
        ? {
            state: {
              ...this.snapshot.state,
              retryAt: new Date(Date.now() + 30000).toISOString(),
            },
          }
        : {}),
    });
    try {
      const raw = await holdingsContextApi<Record<string, unknown>>(
        this.context,
        `holdings.mexc.${action}`,
        payload,
      );
      this.active();
      const state = validateMexcState(raw);
      const syncing = action === 'connect' || action === 'sync';
      const skippedAssets = syncing && raw.skippedAssets !== undefined ? raw.skippedAssets : 0;
      if (!Number.isSafeInteger(skippedAssets) || Number(skippedAssets) < 0 || Number(skippedAssets) > 10000)
        throw new Error(MEXC_ERRORS.service);
      const skippedAssetNames = syncing
        ? validateSkippedAssetNames(raw.skippedAssetNames, Number(skippedAssets))
        : [];
      const skippedValue = syncing ? validateSkippedValue(raw.skippedValue, Number(skippedAssets)) : null;
      holdingsStore().acceptCloudDocument(raw.document);
      const accountErrors = { ...this.snapshot.accountErrors };
      const accountSkippedAssets = { ...this.snapshot.accountSkippedAssets };
      const accountSkippedAssetNames = {
        ...this.snapshot.accountSkippedAssetNames,
      };
      const accountSkippedValues = { ...this.snapshot.accountSkippedValues };
      const accountFutures = { ...this.snapshot.accountFutures };
      if (accountId) delete accountErrors[accountId];
      if (accountId && syncing) accountSkippedAssets[accountId] = Number(skippedAssets);
      if (accountId && syncing) accountSkippedAssetNames[accountId] = skippedAssetNames;
      if (accountId && syncing) accountSkippedValues[accountId] = skippedValue;
      if (accountId && action === 'disconnect') delete accountSkippedAssets[accountId];
      if (accountId && action === 'disconnect') delete accountSkippedAssetNames[accountId];
      if (accountId && action === 'disconnect') delete accountSkippedValues[accountId];
      if (accountId && action === 'disconnect') delete accountFutures[accountId];
      if (accountId && (action === 'connect' || action === 'disconnect')) {
        this.historyGeneration.set(accountId, (this.historyGeneration.get(accountId) ?? 0) + 1);
        this.historyAttempts.delete(accountId);
        this.spotAttempts.delete(accountId);
        const accountHistory = { ...this.snapshot.accountHistory };
        delete accountHistory[accountId];
        this.set({ accountHistory });
      }
      this.acceptState(state, action === 'connect' ? accountId : undefined);
      this.set({
        accountErrors,
        accountSkippedAssets,
        accountSkippedAssetNames,
        accountSkippedValues,
        accountFutures,
      });
      if (accountId && syncing) {
        this.futuresAttempts.set(accountId, Date.now());
        this.acceptFutures(
          accountId,
          raw.futures,
          raw.futuresFetchedAt ?? state.connections.find((c) => c.accountId === accountId)?.syncedAt,
          action === 'connect',
        );
      }
      if (accountId && action === 'disconnect') {
        const futuresErrors = { ...this.snapshot.futuresErrors },
          futuresUpdatedAt = { ...this.snapshot.futuresUpdatedAt };
        delete futuresErrors[accountId];
        delete futuresUpdatedAt[accountId];
        this.futuresAttempts.delete(accountId);
        this.set({ futuresErrors, futuresUpdatedAt });
      }
      return state;
    } catch (error) {
      const message =
        error instanceof Error && (Object.values(MEXC_ERRORS) as string[]).includes(error.message)
          ? error.message
          : MEXC_ERRORS.service;
      const errorUpdate = accountId
        ? {
            error: '',
            accountErrors: {
              ...this.snapshot.accountErrors,
              [accountId]: message,
            },
          }
        : { error: message };
      this.set(errorUpdate);
      if (message === MEXC_ERRORS.limit && this.context === getStorageContextKey()) {
        try {
          const state = validateMexcState(await holdingsContextApi(this.context, 'holdings.mexc.status'));
          this.active();
          this.acceptState(state);
          this.set(errorUpdate);
        } catch {
          /* Keep the local cooldown and fixed error when metadata is unavailable. */
        }
      }
      throw new Error(message);
    } finally {
      this.set({ busy: false });
    }
  }
}
let current: { context: string; store: MexcStore } | undefined;
export function mexcStore() {
  const context = getStorageContextKey();
  if (current?.context !== context) current = { context, store: new MexcStore() };
  return current.store;
}
