import { useEffect, useSyncExternalStore } from 'react';
import { SETTINGS_URL } from '../auth/accountCredential';
import { loadReport } from '../report/loadReport';
import type { Report } from '../report/schema';
import { readTimeframeMas, validParameterPeriods, type TimeframeMas } from './stockTimeframeParameters';

/**
 * Indices whose MAs live in index_configs (the same list user-settings accepts for admin.index.save).
 * Their 1D/1W/1M chart SMAs, the Markets page mini charts and the daily report all use this one set.
 */
export const MANAGED_INDEX_NAMES: Readonly<Record<string, string>> = Object.freeze({
  '^TWII': '台灣加權指數', '^TWOII': '台灣櫃買指數', '^GSPC': 'S&P 500', '^DJI': '道瓊工業指數', '^IXIC': '那斯達克綜合指數',
  '^RUT': '羅素 2000', '^SOX': '費城半導體指數', '^FCHI': '法國 CAC 40', '^FTSE': '英國富時 100', '^GDAXI': '德國 DAX',
  '^N225': '日經 225', '^KS11': '韓國綜合指數',
});
export const isManagedIndex = (symbol: string) => Object.hasOwn(MANAGED_INDEX_NAMES, symbol.trim().toUpperCase());

/** One index_configs row as user-settings `index.list` returns it (`name` only from the admin list). */
export interface IndexMaRow {
  ticker: string;
  name?: string;
  ma1: number;
  ma2: number;
  ma3: number;
  ma4: number;
  timeframe_mas: TimeframeMas | null;
}

/** Validates an `index.list` / `admin.index.list` payload; malformed rows are skipped, a non-list is null. */
export function parseIndexList(data: unknown): IndexMaRow[] | null {
  if (!Array.isArray(data)) return null;
  const rows: IndexMaRow[] = [];
  for (const entry of data) {
    if (!entry || typeof entry !== 'object') continue;
    const record = entry as Record<string, unknown>;
    const ticker = typeof record.ticker === 'string' ? record.ticker.trim().toUpperCase() : '';
    const daily = [record.ma1, record.ma2, record.ma3, record.ma4].map(value => Number(value ?? 0));
    if (!ticker || daily.some(value => !Number.isInteger(value) || value < 0)) continue;
    const periods = validParameterPeriods(daily.filter(value => value > 0));
    if (!periods) continue;
    const extra = readTimeframeMas(record.timeframe_mas);
    rows.push({ ticker, ...(typeof record.name === 'string' ? { name: record.name } : {}),
      ma1: periods[0] ?? 0, ma2: periods[1] ?? 0, ma3: periods[2] ?? 0, ma4: periods[3] ?? 0,
      timeframe_mas: Object.keys(extra).length ? extra : null });
  }
  return rows;
}

export const indexMaRow = (rows: readonly IndexMaRow[], symbol: string) => rows.find(row => row.ticker === symbol.trim().toUpperCase());
export const indexDailyPeriods = (row: Pick<IndexMaRow, 'ma1' | 'ma2' | 'ma3' | 'ma4'>) => [row.ma1, row.ma2, row.ma3, row.ma4].filter(period => period > 0);

/** The report's daily index MAs (index_configs as of the last report run): the fallback when `index.list` fails. */
export function reportIndexRows(report: Report): IndexMaRow[] {
  const rows = new Map<string, IndexMaRow>();
  for (const index of [...report.markets.flatMap(market => market.indices), ...report.worldIndices]) {
    const periods = validParameterPeriods(index.maList.slice(0, 4));
    if (!periods || rows.has(index.symbol)) continue;
    rows.set(index.symbol, { ticker: index.symbol, ma1: periods[0] ?? 0, ma2: periods[1] ?? 0, ma3: periods[2] ?? 0, ma4: periods[3] ?? 0, timeframe_mas: null });
  }
  return [...rows.values()];
}

/** Public read: no credential (index MA settings are shared market configuration), one POST per page load. */
export async function fetchIndexMaRows(fetcher: typeof fetch = fetch, signal?: AbortSignal): Promise<IndexMaRow[]> {
  const response = await fetcher(import.meta.env?.VITE_SETTINGS_API_URL || SETTINGS_URL, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'index.list' }), signal,
  });
  const result = (await response.json().catch(() => null)) as { ok?: boolean; data?: unknown } | null;
  const rows = response.ok && result?.ok ? parseIndexList(result.data) : null;
  if (!rows) throw new Error('大盤均線設定暫時無法讀取');
  return rows;
}

/**
 * - ready: index_configs as stored now (all three timeframes).
 * - fallback: the read failed; daily MAs from the last daily report (read-only, weekly/monthly unknown).
 * - error: neither is available.
 */
export interface IndexMaSnapshot { status: 'idle' | 'loading' | 'ready' | 'fallback' | 'error'; rows: readonly IndexMaRow[] }
const RETRY_AFTER_MS = 60_000;

class IndexMaStore {
  private snapshot: IndexMaSnapshot = { status: 'idle', rows: [] };
  private listeners = new Set<() => void>();
  private request: Promise<void> | null = null;
  private failedAt = 0;
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  getSnapshot = () => this.snapshot;
  private set(snapshot: IndexMaSnapshot) { this.snapshot = snapshot; this.listeners.forEach(listener => listener()); }
  /** Loads once per page; a failure is retried at most once a minute (when a page asks again). */
  load(fetcher: typeof fetch = fetch, now = Date.now(), force = false) {
    if (this.request) return this.request;
    if (!force && this.snapshot.status === 'ready') return Promise.resolve();
    if (!force && (this.snapshot.status === 'fallback' || this.snapshot.status === 'error') && now - this.failedAt < RETRY_AFTER_MS) return Promise.resolve();
    if (this.snapshot.status === 'idle') this.set({ status: 'loading', rows: [] });
    const timeout = new AbortController();
    const timer = setTimeout(() => timeout.abort(), 10_000);
    this.request = fetchIndexMaRows(fetcher, timeout.signal).then(rows => this.set({ status: 'ready', rows }), async () => {
      this.failedAt = Date.now();
      const report = await loadReport().catch(() => null);
      const rows = report?.status === 'ok' ? reportIndexRows(report.report) : [];
      // A later successful read (or an admin save) is never replaced by the older report.
      if (this.snapshot.status !== 'ready') this.set({ status: rows.length ? 'fallback' : 'error', rows });
    }).finally(() => { clearTimeout(timer); this.request = null; });
    return this.request;
  }
  /** After an administrator save: every page in this session shows the new set at once. */
  replace(row: IndexMaRow) {
    const rows = [...this.snapshot.rows.filter(entry => entry.ticker !== row.ticker), row].sort((a, b) => a.ticker.localeCompare(b.ticker));
    this.set({ status: 'ready', rows });
  }
  /** After an edit elsewhere (ParameterConsole): read the stored rows again. */
  refresh(fetcher: typeof fetch = fetch) {
    return (this.request ?? Promise.resolve()).then(() => this.load(fetcher, Date.now(), true));
  }
  /** Tests only. */
  reset() { this.snapshot = { status: 'idle', rows: [] }; this.request = null; this.failedAt = 0; }
}

export const indexMaParameters = new IndexMaStore();

/** The shared index MA rows (loaded on first use). */
export function useIndexMaParameters(enabled = true) {
  const snapshot = useSyncExternalStore(indexMaParameters.subscribe, indexMaParameters.getSnapshot);
  useEffect(() => { if (enabled) void indexMaParameters.load(); }, [enabled]);
  return snapshot;
}

/**
 * The daily MA periods the Markets page draws for an index: the current index_configs set, or the report's
 * maList while it loads or when the read failed.
 */
export function marketIndexPeriods(snapshot: IndexMaSnapshot, symbol: string, reported: readonly number[]): readonly number[] {
  if (snapshot.status !== 'ready') return reported;
  const row = indexMaRow(snapshot.rows, symbol);
  return row ? indexDailyPeriods(row) : reported;
}
