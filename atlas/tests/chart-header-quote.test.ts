import { describe, expect, it, vi } from 'vitest';
import {
  acceptHeaderQuote, loadHeaderQuote, selectChartHeaderQuote, subscribeTaiwanHeaderQuote,
  type HeaderQuote, type HeaderQuoteOwner,
} from '../src/app/chartHeaderQuote';
import type { Quote } from '../src/market-data/MarketDataProvider';
import type { LiveListener, LiveSubscriptionOptions } from '../src/market-data/LiveQuotes';

const nvda: HeaderQuoteOwner = { symbol: 'NVDA', provider: 'market' };
const tw: HeaderQuoteOwner = { symbol: '2330.TW', provider: 'market' };
const quote = (symbol: string, price = 100, extra: Partial<Quote> = {}): Quote =>
  ({ symbol, price, change: 0, changePercent: 0, asOf: 100, ...extra });
const observed = (symbol: string, price = 100, extra: Partial<Quote> = {}): HeaderQuote =>
  ({ quote: quote(symbol, price, extra), receivedAt: 7_000 });
const noFast = { enabled: false, status: 'ready', inSession: true } as const;

describe('chart-header ownership and freshness', () => {
  it('suppresses prior symbol, prior provider, same-symbol navigation epoch and mismatched responses', () => {
    const firstNvda = acceptHeaderQuote(nvda, null, nvda, observed('NVDA', 150.57), 1);
    const apple: HeaderQuoteOwner = { symbol: 'AAPL', provider: 'market' };
    const reopenedNvda = { ...nvda };
    const demoNvda = { symbol: nvda.symbol, provider: 'demo' };
    for (const wrongOwner of [apple, reopenedNvda, demoNvda]) {
      expect(acceptHeaderQuote(wrongOwner, null, nvda, observed('NVDA', 150.57), 2)).toBeNull();
      expect(selectChartHeaderQuote(wrongOwner, firstNvda, undefined, noFast).headerQuote).toBeNull();
    }
    expect(acceptHeaderQuote(nvda, firstNvda, nvda, observed('AAPL', 100), 3)).toBe(firstNvda);
    expect(selectChartHeaderQuote(nvda, null, observed('AAPL'), noFast).headerQuote).toBeNull();
  });

  it('a direct request started earlier cannot replace an already accepted stream; keep source precedence separate from bar history', () => {
    const streamed = acceptHeaderQuote(nvda, null, nvda, observed('NVDA', 150.57), 5);
    // A delayed resolution can even carry a later asOf; the existing stream owns the headline.
    expect(acceptHeaderQuote(nvda, streamed, nvda, observed('NVDA', 111, { asOf: 101 }), 4)).toBe(streamed);
    const history = observed('NVDA', 138.81, { asOf: 101 });
    expect(selectChartHeaderQuote(nvda, streamed, history, noFast).headerQuote?.price).toBe(150.57);
    expect(selectChartHeaderQuote(nvda, null, history, noFast).headerQuote?.price).toBe(138.81);
    const refreshed = acceptHeaderQuote(nvda, streamed, nvda, history, 6);
    expect(selectChartHeaderQuote(nvda, refreshed, history, noFast).headerQuote?.price).toBe(138.81);
  });

  it('requests the usual direct quote once, aborts the old lifecycle, and ignores a non-cooperative late provider', async () => {
    let finish!: (quote: Quote) => void;
    const pending = new Promise<Quote>(resolve => { finish = resolve; });
    const provider = { getQuote: vi.fn<Parameters<typeof loadHeaderQuote>[0]['getQuote']>(() => pending) };
    const receive = vi.fn();
    const stop = loadHeaderQuote(provider, 'NVDA', receive);
    expect(provider.getQuote).toHaveBeenCalledExactlyOnceWith('NVDA', expect.any(AbortSignal));
    const signal = provider.getQuote.mock.calls[0]?.[1] as AbortSignal | undefined;
    expect(signal?.aborted).toBe(false);
    stop();
    expect(signal?.aborted).toBe(true);
    finish(quote('NVDA'));
    await pending;
    expect(receive).not.toHaveBeenCalled();
    const fresh = { getQuote: vi.fn(async () => quote('AAPL', 116)) };
    loadHeaderQuote(fresh, 'AAPL', receive);
    await Promise.resolve();
    expect(receive).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ symbol: 'AAPL', price: 116 }));
  });
});

describe('Taiwan header fast feed', () => {
  const regular = observed('2330.TW', 990);
  const fast = observed('2330.TW', 1010, { dataState: 'live', retrievedAt: 123 });
  const enabled = { enabled: true, inSession: true } as const;

  it('waits in-session with permission pending/ready, but immediately shows live data or explicit fallback', () => {
    for (const status of ['pending', 'ready'] as const) {
      expect(selectChartHeaderQuote(tw, null, regular, { ...enabled, status }))
        .toMatchObject({ headerQuote: null, loadingTaiwanQuote: true });
      expect(selectChartHeaderQuote(tw, null, fast, { ...enabled, status }).headerQuote?.price).toBe(1010);
    }
    expect(selectChartHeaderQuote(tw, null, regular, { ...enabled, status: 'ready', entry: null }).headerQuote?.price).toBe(990);
    expect(selectChartHeaderQuote(tw, null, regular, { ...enabled, status: 'ready', entry: fast }))
      .toMatchObject({ headerQuote: { price: 1010 }, headerQuoteReceivedAt: 123_000, hasFastQuote: true });
  });

  it('ignores fast receipts without permission, outside its scope or when the receipt belongs to another symbol', () => {
    for (const status of ['signed-out', 'quota', 'pending'] as const) {
      const value = selectChartHeaderQuote(tw, null, regular, { ...enabled, status, inSession: status !== 'pending', entry: fast });
      expect(value).toMatchObject({ headerQuote: { price: 990 }, headerQuoteReceivedAt: 7_000, hasFastQuote: false });
    }
    expect(selectChartHeaderQuote(tw, null, regular, { ...enabled, status: 'pending', entry: fast }).headerQuote).toBeNull();
    expect(selectChartHeaderQuote(tw, null, regular, { ...enabled, status: 'ready', inSession: false }).headerQuote?.price).toBe(990);
    expect(selectChartHeaderQuote(tw, null, regular, { ...enabled, status: 'ready', entry: observed('2317.TW') })
      .headerQuote).toBeNull();
  });

  it('subscribes with the original fast option and suppresses late receiver/error callbacks after cleanup', () => {
    let listener!: LiveListener;
    let options!: LiveSubscriptionOptions;
    const unsubscribe = vi.fn();
    const subscribe = vi.fn((_symbol: string, next: LiveListener, opts?: LiveSubscriptionOptions) => {
      listener = next;
      options = opts!;
      return unsubscribe;
    });
    const receive = vi.fn();
    const stop = subscribeTaiwanHeaderQuote({ subscribe }, tw.symbol, receive);
    expect(subscribe).toHaveBeenCalledExactlyOnceWith(tw.symbol, expect.any(Function), {
      freshOnSubscribe: true, onError: expect.any(Function),
    });
    listener({ symbol: tw.symbol, quote: quote('2317.TW'), bars: [], retrievedAt: 8 });
    expect(receive).not.toHaveBeenCalled();
    listener({ symbol: tw.symbol, quote: fast.quote, bars: [], retrievedAt: 8 });
    expect(receive).toHaveBeenLastCalledWith({ quote: fast.quote, receivedAt: 8_000 });
    options.onError?.();
    expect(receive).toHaveBeenLastCalledWith(null);
    stop();
    listener({ symbol: tw.symbol, quote: fast.quote, bars: [], retrievedAt: 9 });
    options.onError?.();
    expect(unsubscribe).toHaveBeenCalledTimes(1);
    expect(receive).toHaveBeenCalledTimes(2);
  });
});
