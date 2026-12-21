import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { getStorageContextKey } from '../auth/storage';
import { isMarketLoginRequired, marketProxyAccess } from '../market-data/marketProxyAccess';
import { loadWarrantQuotes, WARRANT_BATCH, WARRANT_GROUP_MAX, WARRANT_QUOTE_CACHE_MS, type WarrantQuoteSample, type WarrantQuotes } from '../report/warrants';

const documentVisible = () => !document.hidden;
const subscribeVisibility = (listener: () => void) => {
  document.addEventListener('visibilitychange', listener);
  return () => document.removeEventListener('visibilitychange', listener);
};

export type WarrantScan = {
  scopeId: string;
  status: 'loading' | 'complete' | 'cancelled' | 'busy';
  attempted: number;
  received: number;
  firstAsOf: number | null;
  lastAsOf: number | null;
  session: WarrantQuotes['session'] | null;
  samples: Record<string, WarrantQuoteSample>;
};

export async function scanWarrants(
  scopeId: string,
  requested: readonly string[],
  signal: AbortSignal,
  publish: (scan: WarrantScan) => void,
  load = loadWarrantQuotes,
) {
  const symbols = [...new Set(requested)].slice(0, WARRANT_GROUP_MAX);
  const scan: WarrantScan = {
    scopeId, status: 'loading', attempted: 0, received: 0, firstAsOf: null, lastAsOf: null, session: null, samples: {},
  };
  const emit = () => {
    if (!signal.aborted) publish({ ...scan, samples: { ...scan.samples } });
  };
  emit();
  while (!signal.aborted && scan.attempted < symbols.length) {
    const batch = symbols.slice(scan.attempted, scan.attempted + WARRANT_BATCH);
    try {
      const response = await load(batch, AbortSignal.any([signal, AbortSignal.timeout(15_000)]));
      if (signal.aborted) return;
      scan.attempted += batch.length;
      scan.firstAsOf ??= response.asOf;
      scan.lastAsOf = response.asOf;
      scan.session = response.session;
      let hardFailure = false;
      let receivedInBatch = 0;
      for (const symbol of batch) {
        const book = response.results[symbol];
        if (!book) {
          hardFailure = true;
          continue;
        }
        scan.samples[symbol] = { book, session: response.session, asOf: response.asOf };
        if (book.status !== 'source_unavailable') receivedInBatch++;
        else if (book.reason !== 'parse_error' || book.errorScope !== 'row') hardFailure = true;
      }
      scan.received += receivedInBatch;
      // HTTP 200 can contain an upstream outage or a failed MIS envelope
      // alongside cached books. A wholly unreadable multi-row batch is also
      // busy, but one isolated row remains soft even as the final singleton.
      if (hardFailure || (batch.length > 1 && receivedInBatch === 0)) {
        scan.status = 'busy';
        emit();
        return;
      }
      scan.status = scan.attempted === symbols.length ? 'complete' : 'loading';
      emit();
    } catch (error) {
      if (signal.aborted || isMarketLoginRequired(error)) return;
      scan.status = 'busy';
      emit();
      return;
    }
  }
}

// Bounded, RAM-only readouts. Returning to a previously visited scope never
// makes another upstream request until the user explicitly refreshes it.
const savedScans = new Map<string, { until: number; scan: WarrantScan }>();
let savedContext: string | undefined;

export function useWarrantQuotes(active: boolean, key: string, scopeId: string) {
  const access = useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot);
  const visible = useSyncExternalStore(subscribeVisibility, documentVisible, () => true);
  const [scan, setScan] = useState<WarrantScan | null>(null);
  const [attempt, setAttempt] = useState(0);
  const cancelRef = useRef<(() => void) | null>(null);
  const context = getStorageContextKey();
  const ownedScope = JSON.stringify([context, scopeId]);
  const signedIn = access.status === 'ready' || access.status === 'quota';

  useEffect(() => {
    if (savedContext !== context) {
      savedScans.clear();
      savedContext = context;
    }
    setScan(null);
  }, [context]);

  useEffect(() => {
    if (!active || !visible || !signedIn || !key) return;
    const hit = savedScans.get(ownedScope);
    if (hit) {
      setScan(hit.scan);
      return;
    }
    const controller = new AbortController();
    let latest: WarrantScan | null = null;
    const save = (value: WarrantScan, render: boolean) => {
      if (savedContext !== context) return;
      latest = value;
      savedScans.set(ownedScope, { scan: value, until: Date.now() + WARRANT_QUOTE_CACHE_MS });
      while (savedScans.size > 8) savedScans.delete(savedScans.keys().next().value!);
      if (render) setScan(value);
    };
    const stop = (render: boolean) => {
      controller.abort();
      if (latest?.status === 'loading') save({ ...latest, status: 'cancelled' }, render);
    };
    cancelRef.current = () => stop(true);
    void scanWarrants(ownedScope, key.split(','), controller.signal, value => save(value, true));
    return () => { stop(false); cancelRef.current = null; };
  }, [active, visible, signedIn, context, key, ownedScope, attempt]);

  return {
    access,
    scan: signedIn && scan?.scopeId === ownedScope ? scan : null,
    until: signedIn ? savedScans.get(ownedScope)?.until : undefined,
    refresh: () => { savedScans.delete(ownedScope); setAttempt(value => value + 1); },
    cancel: () => cancelRef.current?.(),
  };
}
