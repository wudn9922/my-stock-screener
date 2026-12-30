import { useEffect, useState } from 'react';
import { reportUrl } from '../report/loadReport';
import { validMexcPair, type MexcMarket } from './mexcPair';

const REFRESH_MS = 5 * 60_000;
const MAX_BYTES = 512_000;
const MAX_ROWS = 3000;
const UNDERLYING = /^(?:[A-Z]{1,8}(?:-[A-Z]{1,2})?|[0-9]{4,6}[A-Z]?\.(?:TW|TWO))$/;
export type MexcCatalog = {
  readonly asOf: string;
  readonly exchangeOnly?: Readonly<Record<MexcMarket, ReadonlySet<string>>>;
  /** Coins per contract, for positions whose size the exchange did not return in time. */
  readonly contractSizes: ReadonlyMap<string, string>;
  /** Stock-like contracts the daily job read but could not match to an Atlas chart. */
  readonly unlinked?: ReadonlySet<string>;
  readonly byPair: Readonly<Record<MexcMarket, ReadonlyMap<string, string | null>>>;
};

export function parseMexcCatalog(doc: unknown, now = Date.now()): MexcCatalog | null {
  const data = doc as { version?: unknown; asOf?: unknown; rows?: unknown; contractSizes?: unknown; unlinked?: unknown } | null;
  if (data?.version !== 1 || typeof data.asOf !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(data.asOf)
      || !Array.isArray(data.rows) || !data.rows.length || data.rows.length > MAX_ROWS) return null;
  const midnight = Date.parse(data.asOf + 'T00:00:00+08:00');
  if (!Number.isFinite(midnight) || midnight > now
      || new Date(midnight + 8 * 3600_000).toISOString().slice(0, 10) !== data.asOf) return null;
  const byPair = { spot: new Map<string, string | null>(), futures: new Map<string, string | null>() };
  const exchangeOnly = { spot: new Set<string>(), futures: new Set<string>() };
  for (const row of data.rows) {
    const entry = row as { market?: unknown; pair?: unknown; symbol?: unknown; exchangeOnly?: unknown } | null;
    if ((entry?.market !== 'spot' && entry?.market !== 'futures') || typeof entry.pair !== 'string'
        || !validMexcPair(entry.market, entry.pair) || byPair[entry.market].has(entry.pair)
        || (entry.symbol !== null && (typeof entry.symbol !== 'string' || entry.symbol !== entry.symbol.trim() || !UNDERLYING.test(entry.symbol)))) return null;
    if (entry.exchangeOnly !== undefined && (typeof entry.exchangeOnly !== 'boolean'
        || (entry.exchangeOnly && entry.symbol !== null))) return null;
    if (entry.exchangeOnly === true) exchangeOnly[entry.market].add(entry.pair);
    byPair[entry.market].set(entry.pair, entry.symbol);
  }
  const contractSizes = new Map<string, string>();
  if (data.contractSizes && typeof data.contractSizes === 'object')
    for (const [pair, size] of Object.entries(data.contractSizes))
      if (validMexcPair('futures', pair) && typeof size === 'string' && /^\d{1,12}(?:\.\d{1,18})?$/.test(size) && Number(size) > 0)
        contractSizes.set(pair, size);
  const unlinked = new Set<string>();
  for (const row of Array.isArray(data.unlinked) ? data.unlinked as ({ pair?: unknown } | null)[] : [])
    if (typeof row?.pair === 'string' && validMexcPair('futures', row.pair)) unlinked.add(row.pair);
  return { asOf: data.asOf, byPair, exchangeOnly, contractSizes, unlinked };
}

// This is an anonymous public catalogue shared across mounted holdings views, not a
// broker/position request. A bad fetch never turns into an empty newer catalogue.
let latest: MexcCatalog | null = null;
let fetchedAt = -Infinity;
let pending: Promise<MexcCatalog | null> | null = null;
export function refreshMexcCatalog(): Promise<MexcCatalog | null> {
  if (pending) return pending;
  const now = Date.now();
  if (now >= fetchedAt && now - fetchedAt < REFRESH_MS) return Promise.resolve(latest);
  fetchedAt = now;
  const request = new AbortController();
  const timeout = setTimeout(() => request.abort(), 10_000);
  pending = fetch(new URL('mexc-equity-catalog.json', reportUrl()), {
    cache: 'no-cache', credentials: 'omit', signal: request.signal,
  }).then(async response => {
    if (!response.ok || Number(response.headers.get('content-length') ?? 0) > MAX_BYTES) return latest;
    const raw = await response.text();
    if (raw.length > MAX_BYTES) return latest;
    const parsed = parseMexcCatalog(JSON.parse(raw));
    if (parsed && (!latest || parsed.asOf >= latest.asOf)) latest = parsed;
    return latest;
  }).catch(() => latest).finally(() => { clearTimeout(timeout); pending = null; });
  return pending;
}

export function useMexcCatalog(enabled: boolean) {
  const [catalog, setCatalog] = useState(latest);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    const refresh = () => {
      if (document.hidden) return;
      void refreshMexcCatalog().then(next => { if (active) setCatalog(next); });
    };
    refresh();
    const timer = setInterval(refresh, REFRESH_MS);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      active = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [enabled]);
  return enabled ? catalog : null;
}
