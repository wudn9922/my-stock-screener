import { useEffect, useState } from 'react';
import { liveQuotes, type LiveDaily } from '../market-data/LiveQuotes';
import { usePageActive } from '../app/pageActivity';

/** The latest live observation for one symbol while the caller is on screen (undefined until one arrives). */
export function useLiveQuote(symbol: string, enabled = true): LiveDaily | undefined {
  return useQuoteLoad(symbol, enabled).data;
}

interface QuoteLoadState { data?: LiveDaily; failed?: boolean }

export function useQuoteLoad(symbol: string, enabled = true, freshOnSubscribe = false): QuoteLoadState {
  const [value, setValue] = useState<QuoteLoadState & { symbol: string }>();
  // A hidden kept page leaves the shared poll loop; returning subscribes again (the feed decides what is stale).
  const active = usePageActive();
  useEffect(() => {
    if (!enabled || !active) return;
    return liveQuotes().subscribe(symbol, (data) => setValue({ symbol, data }), {
      freshOnSubscribe,
      onError: () => setValue(previous => ({ symbol, failed: true, data: previous?.symbol === symbol ? previous.data : undefined })),
    });
  }, [symbol, enabled, active, freshOnSubscribe]);
  return value?.symbol === symbol ? value : {};
}
