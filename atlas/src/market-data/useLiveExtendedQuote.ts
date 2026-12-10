import { useEffect, useState } from 'react';
import { defaultMarketProxyUrl } from './EdgeYahooProvider';
import { marketCalendar } from './MarketCalendar';
import { getMarketProfile } from './MarketProfile';
import { marketProxyAccess } from './marketProxyAccess';
import { extendedWindow, readExtendedTrade, usTicker } from './liveExtendedQuote';
import type { SelectedExtendedPrice } from './extendedQuotes';

interface Observation { symbol: string; start: number; end: number; trade: SelectedExtendedPrice | null }
/** undefined: fallback; null: a successful read with no prints in this session. Only the chart owns this timer. */
export function useLiveExtendedQuote(symbol: string, active: boolean): SelectedExtendedPrice | null | undefined {
  const [observed, setObserved] = useState<Observation>();
  useEffect(() => {
    const address = defaultMarketProxyUrl();
    if (!active || !address || !usTicker(symbol)) return;
    let version = 0, timer: ReturnType<typeof setTimeout> | undefined, controller: AbortController | undefined;
    const stop = () => { version++; clearTimeout(timer); controller?.abort(); controller = undefined; };
    const tick = async () => {
      stop();
      const id = version;
      if (document.visibilityState !== 'visible') { setObserved(undefined); return; }
      await marketCalendar.ensure(Date.now());
      if (id !== version) return;
      const now = Date.now() / 1000, session = marketCalendar.session(getMarketProfile(symbol), now * 1000);
      const window = extendedWindow(now);
      // Outside an extended session there is no quote polling. Wake at the next known intraday transition
      // or next UTC date; the calendar and session date are re-checked after every wake.
      if (!window) {
        setObserved(undefined);
        const midnight = (Math.floor(now / 86400) + 1) * 86400;
        const next = [session ? session.open - 19_800 : 0, session?.close ?? 0, midnight, now + 6*3600].filter(t => t > now).sort((a,b)=>a-b)[0]!;
        timer = setTimeout(() => void tick(), Math.max(1, (next - now) * 1000));
        return;
      }
      timer = setTimeout(() => void tick(), Math.max(1, Math.min(60, window.end - now) * 1000));
      if (!marketProxyAccess.canRequest()) { setObserved(undefined); return; }
      const token = marketProxyAccess.token();
      controller = new AbortController();
      try {
        const url = new URL(address, location.href);
        Object.entries({symbol,interval:'1m',range:'1d',prepost:'1',events:'0'}).forEach(([k,v])=>url.searchParams.set(k,v));
        const response = await marketProxyAccess.fetch(fetch, url.href, { cache:'no-store', signal: controller.signal });
        if (!response.ok) throw new Error('Extended quote unavailable');
        const raw: unknown = await response.json();
        const at = Date.now() / 1000;
        if (id !== version || token !== marketProxyAccess.token() || document.visibilityState !== 'visible' || at < window.start || at >= window.end) return;
        setObserved({symbol,start:window.start,end:window.end,trade:readExtendedTrade(raw,symbol,window,at)});
      } catch { if (id === version) setObserved(undefined); }
    };
    // Quota and login changes can happen mid-request (including a logout while the tab remains open).
    let identity = marketProxyAccess.token(), ready = marketProxyAccess.canRequest();
    const access = marketProxyAccess.subscribe(() => {
      const next = marketProxyAccess.token(), can = marketProxyAccess.canRequest();
      if (identity === next && ready === can) return;
      identity = next; ready = can; setObserved(undefined); void tick();
    });
    const visibility = () => void tick();
    document.addEventListener('visibilitychange', visibility);
    void tick();
    return () => { stop(); access(); document.removeEventListener('visibilitychange', visibility); };
  }, [symbol, active]);
  const now = Date.now()/1000;
  return active && document.visibilityState === 'visible' && observed?.symbol === symbol && now >= observed.start && now < observed.end
    ? observed.trade : undefined;
}
