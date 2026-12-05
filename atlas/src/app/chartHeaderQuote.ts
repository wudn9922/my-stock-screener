import type { MarketDataProvider, Quote } from '../market-data/MarketDataProvider';
import type { MarketAccessStatus } from '../market-data/marketProxyAccess';
import type { LiveQuoteFeed } from '../market-data/LiveQuotes';

export interface HeaderQuoteOwner { symbol: string; provider: string }
export interface HeaderQuote { quote: Quote; receivedAt?: number }
export interface OwnedHeaderQuote extends HeaderQuote { owner: HeaderQuoteOwner; order: number }

export function quoteReceiveTime(quote: Quote, fallback?: number): number | undefined {
  return quote.retrievedAt && Number.isFinite(quote.retrievedAt) ? quote.retrievedAt * 1000 : fallback;
}

export function acceptHeaderQuote(current: HeaderQuoteOwner | null, previous: OwnedHeaderQuote | null,
  owner: HeaderQuoteOwner, value: HeaderQuote, order: number): OwnedHeaderQuote | null {
  // Object identity protects an A → B → A navigation, not just a matching symbol string.
  if (current !== owner || value.quote.symbol !== owner.symbol) return previous;
  // Earlier requests can't overwrite a later stream/manual observation when
  // they resolve late. Don't reorder the feeds by prices/trade timestamps:
  // an extended-hours baseline is separate from the displayed regular quote.
  if (previous?.owner === owner && order <= previous.order) return previous;
  return { owner, order, quote: value.quote, receivedAt: quoteReceiveTime(value.quote, value.receivedAt) };
}

export function selectChartHeaderQuote(owner: HeaderQuoteOwner, observation: OwnedHeaderQuote | null,
  history: HeaderQuote | undefined, fast: { enabled: boolean; status: MarketAccessStatus; inSession: boolean; entry?: HeaderQuote | null }) {
  // A null entry means the live feed explicitly returned nothing / failed.
  // An undefined entry means we are still waiting for its first response.
  const fallback = observation?.owner === owner ? observation : history?.quote.symbol === owner.symbol ? history : undefined;
  const entry = fast.enabled && fast.status === 'ready' ? fast.entry : undefined;
  const fastQuote = entry?.quote.symbol === owner.symbol ? entry : null;
  const waiting = fast.enabled && fast.inSession && (fast.status === 'pending' || fast.status === 'ready')
    && (entry === undefined || (!!entry && entry.quote.symbol !== owner.symbol))
    && fallback?.quote.dataState !== 'live';
  const selected = waiting ? null : fastQuote ?? fallback ?? null;
  return {
    headerQuote: selected?.quote ?? null,
    headerQuoteReceivedAt: selected ? quoteReceiveTime(selected.quote, selected.receivedAt) : undefined,
    hasFastQuote: selected !== null && selected === fastQuote,
    loadingTaiwanQuote: waiting,
  };
}

export function loadHeaderQuote(provider: Pick<MarketDataProvider, 'getQuote'>, symbol: string,
  accept: (quote: Quote) => void): () => void {
  const controller = new AbortController();
  void provider.getQuote(symbol, controller.signal).then(quote => {
    if (!controller.signal.aborted) accept(quote);
  }).catch(() => undefined); // The chart's independently available bars still supply a fallback.
  return () => controller.abort();
}

export function subscribeTaiwanHeaderQuote(feed: Pick<LiveQuoteFeed, 'subscribe'>, symbol: string,
  accept: (quote: HeaderQuote | null) => void): () => void {
  let live = true;
  const stop = feed.subscribe(symbol, ({ quote, retrievedAt }) => {
    if (live && (!quote || quote.symbol === symbol)) accept(quote ? { quote, receivedAt: retrievedAt * 1000 } : null);
  }, { freshOnSubscribe: true, onError: () => { if (live) accept(null); } });
  return () => { live = false; stop(); };
}
