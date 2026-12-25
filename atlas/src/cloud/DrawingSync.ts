import type { SymbolState } from '../storage/schema';
import { digest, drawingDigests, mergeDrawings, sameDigests, serialize, syncedDigests, type DrawingDigests } from './drawingMerge';

export { digest };

/**
 * Keeps each symbol's drawings in sync with the cloud copy (Supabase chart-drawings function, keyed by
 * the LINE user). One record per symbol holds every timeframe's drawings.
 *
 * - start(): downloads the cloud list once; merges each record into the local drawings, uploads local
 *   edits the cloud does not have yet.
 * - Two devices' edits are merged per drawing against the last synced state (drawingMerge.ts), both on
 *   pull and when a save reports that the cloud record is no longer the version this device last saw.
 * - Afterwards every local drawings change is uploaded after a short debounce. Pointer movement never
 *   reaches here: AppStore publishes drawings only on commit.
 * - pull(): re-downloads (e.g. when the app returns to the foreground) to pick up other devices' edits.
 *
 * Local edit times and the last synced content live in SyncMetaStore so a reload does not re-upload or
 * overwrite anything. IndexedDB remains the source of truth for the chart; errors only change status.
 */

export interface RemoteDrawings {
  symbol: string;
  drawings: unknown[];
  /** Epoch milliseconds of the edit that produced this copy. */
  updatedAt: number;
}

export type SaveResult =
  | { ok: true; updatedAt: number }
  /** The cloud record is not the caller's base version; it is returned so the caller can merge it. */
  | { ok: false; conflict: RemoteDrawings };

export interface DrawingCloudApi {
  list(): Promise<RemoteDrawings[]>;
  /**
   * baseUpdatedAt is the cloud version these drawings build on, null when none was ever seen. A function
   * deployed before it existed ignores it and lets the newer updatedAt win.
   */
  save(symbol: string, drawings: unknown[], updatedAt: number, baseUpdatedAt?: number | null): Promise<SaveResult>;
}

export class CloudAuthError extends Error {}

export interface SyncStore {
  getSnapshot(): { ready: boolean; symbols: Record<string, SymbolState> };
  subscribe(listener: () => void): () => void;
  /** Validates and replaces one symbol's drawings; false when the cloud copy is invalid. */
  applyRemoteDrawings(symbol: string, drawings: unknown[]): boolean;
}

export interface SyncMeta {
  /** Epoch ms of the last local edit not known to be older than the cloud copy. */
  editedAt?: number;
  /** Digest of the drawings last confirmed equal to the cloud copy (the only record in older metadata). */
  synced?: string;
  /** The cloud copy's updatedAt when it was last synced. */
  version?: number;
  /** Digest of each drawing in the last synced cloud copy. */
  base?: DrawingDigests;
}

export interface SyncMetaStore {
  get(symbol: string): SyncMeta;
  set(symbol: string, meta: SyncMeta): void;
}

export type DrawingSyncStatus = 'syncing' | 'synced' | 'error' | 'expired';

export interface DrawingSyncOptions {
  debounceMs?: number;
  retryMs?: number;
  now?: () => number;
  onStatus?: (status: DrawingSyncStatus) => void;
}

/** Conflict → merge → save rounds in one push before it is reported as an error and retried later. */
const MAX_SAVE_ATTEMPTS = 3;

export class DrawingSync {
  private readonly debounceMs: number;
  private readonly retryMs: number;
  private readonly now: () => number;
  private readonly onStatus: (status: DrawingSyncStatus) => void;
  /** Last seen drawings array per symbol (reference check before serializing). */
  private readonly seen = new Map<string, SymbolState['drawings']>();
  private readonly timers = new Map<string, ReturnType<typeof setTimeout>>();
  private readonly failed = new Set<string>();
  /** Symbols with a save in progress: one at a time, so every save builds on the previous one's version. */
  private readonly saving = new Set<string>();
  /** Finished saves per symbol, to recognise a downloaded list that predates one. */
  private readonly saves = new Map<string, number>();
  private inFlight = 0;
  private unsubscribe: (() => void) | null = null;
  private applyingRemote = false;
  private stopped = false;
  private status: DrawingSyncStatus | null = null;

  constructor(
    private readonly store: SyncStore,
    private readonly api: DrawingCloudApi,
    private readonly meta: SyncMetaStore,
    options: DrawingSyncOptions = {},
  ) {
    this.debounceMs = options.debounceMs ?? 1500;
    this.retryMs = options.retryMs ?? 30_000;
    this.now = options.now ?? Date.now;
    this.onStatus = options.onStatus ?? (() => undefined);
  }

  async start() {
    this.rememberCurrent();
    this.unsubscribe = this.store.subscribe(() => this.onStoreChange());
    await this.pull();
  }

  stop() {
    this.stopped = true;
    this.unsubscribe?.();
    this.unsubscribe = null;
    for (const timer of this.timers.values()) clearTimeout(timer);
    this.timers.clear();
  }

  /** Downloads the cloud copies and reconciles them with local drawings. */
  async pull() {
    if (this.stopped) return;
    this.setStatus('syncing');
    const savesBefore = new Map(this.saves);
    let remote: RemoteDrawings[];
    try {
      remote = await this.api.list();
    } catch (error) {
      this.fail(error);
      return;
    }
    if (this.stopped) return;
    const remoteSymbols = new Set<string>();
    for (const record of remote) {
      remoteSymbols.add(record.symbol);
      // This copy may predate the save; the save itself reports a conflict if it has to be merged
      if (this.saving.has(record.symbol) || this.saves.get(record.symbol) !== savesBefore.get(record.symbol)) continue;
      this.reconcile(record);
    }
    // Local drawings the cloud has never seen (e.g. drawn before sync existed)
    for (const [symbol, state] of Object.entries(this.store.getSnapshot().symbols)) {
      if (remoteSymbols.has(symbol) || !state.drawings.length) continue;
      if (!this.isPending(symbol)) continue;
      const meta = this.meta.get(symbol);
      this.meta.set(symbol, { ...meta, editedAt: meta.editedAt ?? this.now() });
      this.schedule(symbol, 0);
    }
    this.settle();
  }

  private reconcile(record: RemoteDrawings) {
    const { symbol } = record;
    if (this.merge(record)) {
      this.failed.delete(symbol);
      if (this.isPending(symbol)) this.schedule(symbol, 0);
    } else if (this.isPending(symbol)) {
      // Local edits cannot be combined with a copy this version cannot read; overwriting it would lose data
      this.failed.add(symbol);
    }
  }

  private local(symbol: string): SymbolState['drawings'] {
    return this.store.getSnapshot().symbols[symbol]?.drawings ?? [];
  }

  /** Whether this device has edits (or drawings of unknown origin) that are not in the last synced copy. */
  private isPending(symbol: string) {
    const local = this.local(symbol), meta = this.meta.get(symbol), base = syncedDigests(meta, local);
    return base ? !sameDigests(base, drawingDigests(local)) : local.length > 0 || meta.editedAt !== undefined;
  }

  /**
   * Merges one cloud copy into the local drawings and records it as the last synced state. What is left of
   * the local edits stays pending. False, with nothing changed, when the cloud copy is invalid.
   */
  private merge(record: RemoteDrawings): boolean {
    const { symbol } = record, meta = this.meta.get(symbol), local = this.local(symbol);
    const localWins = (meta.editedAt ?? 0) > record.updatedAt;
    const merged = mergeDrawings(syncedDigests(meta, local, record), local, record.drawings, localWins);
    if (!merged) return false;
    if (merged.changesLocal) {
      this.applyingRemote = true;
      try {
        if (!this.store.applyRemoteDrawings(symbol, merged.drawings)) return false;
      } finally {
        this.applyingRemote = false;
      }
      this.seen.set(symbol, this.local(symbol));
    }
    // Validation may normalize a cloud drawing; the stored form is what later edits are compared with
    const stored = drawingDigests(this.local(symbol)), base = { ...merged.remote };
    for (const id of merged.fromRemote) base[id] = stored[id];
    const editedAt = sameDigests(base, stored) ? record.updatedAt : Math.max(meta.editedAt ?? 0, record.updatedAt + 1);
    // The usual pull finds nothing new; skip rewriting the metadata of every symbol
    if (meta.version === record.updatedAt && meta.editedAt === editedAt && meta.base && sameDigests(meta.base, base)) return true;
    this.meta.set(symbol, { editedAt, synced: digest(serialize(record.drawings)), version: record.updatedAt, base });
    return true;
  }

  private rememberCurrent() {
    for (const [symbol, state] of Object.entries(this.store.getSnapshot().symbols)) this.seen.set(symbol, state.drawings);
  }

  private onStoreChange() {
    if (this.applyingRemote || this.stopped) return;
    for (const [symbol, state] of Object.entries(this.store.getSnapshot().symbols)) {
      if (this.seen.get(symbol) === state.drawings) continue;
      const previous = this.seen.get(symbol) ?? [];
      this.seen.set(symbol, state.drawings);
      // A symbol opened for the first time has no drawings yet; that is not an edit
      if (serialize(previous) === serialize(state.drawings)) continue;
      const meta = this.meta.get(symbol), base = syncedDigests(meta, previous);
      // An edit made on top of a cloud version is newer than it, even when this device's clock is slow
      const editedAt = Math.max(this.now(), (meta.version ?? 0) + 1);
      // Without a trusted base this edit builds on no known cloud version
      this.meta.set(symbol, base ? { ...meta, base, editedAt } : { editedAt });
      this.schedule(symbol, this.debounceMs);
    }
  }

  private schedule(symbol: string, delay: number, retry = false) {
    const existing = this.timers.get(symbol);
    if (existing) clearTimeout(existing);
    // A pending retry keeps showing the error until it succeeds
    if (!retry) this.setStatus('syncing');
    this.timers.set(symbol, setTimeout(() => {
      this.timers.delete(symbol);
      void this.push(symbol);
    }, delay));
  }

  private async push(symbol: string) {
    if (this.stopped || this.saving.has(symbol)) return; // the running save re-checks for newer edits
    this.saving.add(symbol);
    this.inFlight++;
    try {
      await this.save(symbol);
      this.failed.delete(symbol);
    } catch (error) {
      this.failed.add(symbol);
      this.fail(error);
      if (!this.stopped && !(error instanceof CloudAuthError)) this.schedule(symbol, this.retryMs, true);
      return;
    } finally {
      this.saving.delete(symbol);
      this.inFlight--;
    }
    if (this.stopped) return;
    if (!this.timers.has(symbol) && this.isPending(symbol)) this.schedule(symbol, 0);
    this.settle();
  }

  /** Uploads one symbol's pending edits, merging and saving again while other devices got there first. */
  private async save(symbol: string) {
    for (let attempt = 0; this.isPending(symbol); attempt++) {
      if (attempt === MAX_SAVE_ATTEMPTS) throw new Error(`Drawings of ${symbol} kept changing in the cloud`);
      const drawings = this.local(symbol), sent = drawingDigests(drawings), meta = this.meta.get(symbol);
      const version = syncedDigests(meta, drawings) ? meta.version : undefined;
      const updatedAt = Math.max(meta.editedAt ?? this.now(), (meta.version ?? 0) + 1);
      const result = await this.api.save(symbol, drawings, updatedAt, version ?? null);
      if (result.ok) {
        this.saves.set(symbol, (this.saves.get(symbol) ?? 0) + 1);
        // A newer local edit may have landed while this request was in flight; it has its own timer.
        const edited = !sameDigests(sent, drawingDigests(this.local(symbol)));
        this.meta.set(symbol, {
          editedAt: edited ? Math.max(this.meta.get(symbol).editedAt ?? 0, result.updatedAt + 1) : result.updatedAt,
          synced: digest(serialize(drawings)),
          version: result.updatedAt,
          base: sent,
        });
        return;
      }
      if (this.stopped) return;
      if (!this.merge(result.conflict)) throw new Error(`Cloud drawings of ${symbol} are invalid`);
    }
  }

  private settle() {
    if (this.status === 'expired') return;
    if (this.failed.size) this.setStatus('error');
    else if (!this.timers.size && !this.inFlight) this.setStatus('synced');
  }

  private fail(error: unknown) {
    this.setStatus(error instanceof CloudAuthError ? 'expired' : 'error');
  }

  private setStatus(status: DrawingSyncStatus) {
    if (this.status === 'expired' && status !== 'expired') return;
    if (status === this.status) return;
    this.status = status;
    this.onStatus(status);
  }
}

/** SyncMetaStore in localStorage, one key per LINE user. Falls back to memory when storage is blocked. */
export function createLocalSyncMetaStore(userKey: string, storage: Storage | undefined = globalThis.localStorage): SyncMetaStore {
  const key = `atlas-drawing-sync:${userKey}`;
  let cache: Record<string, SyncMeta> = {};
  try {
    const raw = storage?.getItem(key);
    if (raw) cache = JSON.parse(raw) as Record<string, SyncMeta>;
  } catch {
    cache = {};
  }
  return {
    get: (symbol) => cache[symbol] ?? {},
    set(symbol, meta) {
      cache = { ...cache, [symbol]: meta };
      try {
        storage?.setItem(key, JSON.stringify(cache));
      } catch {
        // Memory-only for this session; the cloud copy stays authoritative for the next start.
      }
    },
  };
}
