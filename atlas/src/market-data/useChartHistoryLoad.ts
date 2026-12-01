import { useCallback, useEffect, useRef } from 'react';
import { MarketDataUnavailableError } from './ProviderErrors';

interface Retry {
  eligible(): boolean;
  run(): Promise<void>;
}

let resumeGeneration = 0;
let inFlight = 0;
const waiting = new Set<Retry>();

function drain() {
  if (document.hidden || !navigator.onLine) return;
  for (const retry of waiting) {
    if (inFlight >= 2) break;
    if (!retry.eligible()) continue;
    waiting.delete(retry);
    inFlight++;
    void retry.run().finally(() => { inFlight--; drain(); });
  }
}

function resumed() {
  resumeGeneration++;
  drain();
}

if (typeof window !== 'undefined') {
  window.addEventListener('pageshow', event => { if (event.persisted) resumed(); });
  window.addEventListener('online', resumed);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) resumed(); });
}

/** Retry a failed initial history read once on return, including errors delivered after pageshow. */
export function useChartHistoryLoad(visible: boolean) {
  const eligible = useRef(visible);
  useEffect(() => {
    eligible.current = visible;
    if (visible) drain();
  }, [visible]);

  return useCallback(<T,>(read: () => Promise<T>, ready: (value: T) => void,
    failed: (error: unknown) => void, loading: () => void) => {
    const initialGeneration = resumeGeneration;
    let active = true;
    const retry: Retry = { eligible: () => eligible.current && resumeGeneration !== initialGeneration, run: () => load(true) };
    async function load(retrying: boolean) {
      loading();
      let value: T;
      try {
        value = await read();
      } catch (error) {
        if (!active) return;
        failed(error);
        if (!retrying && (error instanceof MarketDataUnavailableError ||
            (error instanceof Error && ['AbortError', 'TimeoutError'].includes(error.name)))) {
          waiting.add(retry);
          drain();
        }
        return;
      }
      if (active) {
        try { ready(value); } catch (error) { failed(error); }
      }
    }
    void load(false);
    return () => { active = false; waiting.delete(retry); };
  }, []);
}
