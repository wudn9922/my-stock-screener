import type { BarResult, Quote } from './MarketDataProvider';
import type { LiveQuoteFeed } from './LiveQuotes';
import { archiveQuote } from './ArchiveFirstProvider';

/** Visible rows share the existing feed. A late historical response never replaces live prices. */
export function subscribeWatchlistQuotes(symbols: readonly string[], feed: Pick<LiveQuoteFeed, 'subscribe'>,
  history: (symbol: string) => Promise<BarResult>, receive: (symbol: string, quote: Quote) => void): () => void {
  let active = true;
  const received = new Set<string>();
  const stops = [...new Set(symbols)].map(symbol => {
    const stop = feed.subscribe(symbol, value => {
      if (!active || !value.quote) return;
      received.add(symbol); receive(symbol, value.quote);
    });
    void history(symbol).then(result => {
      if (active && !received.has(symbol) && result.bars.length) receive(symbol, result.quote ?? archiveQuote(symbol, result));
    }).catch(() => undefined);
    return stop;
  });
  return () => { active = false; for (const stop of stops) stop(); };
}

/** Keep overlapping rows subscribed while the viewport scrolls. */
export function syncVisibleQuotes(active: Map<string, () => void>, visible: readonly string[], subscribe: (symbol: string) => () => void) {
  const next = new Set(visible);
  for (const [symbol, stop] of active) {
    if (!next.has(symbol)) { stop(); active.delete(symbol); }
  }
  for (const symbol of next) if (!active.has(symbol)) active.set(symbol, subscribe(symbol));
}
