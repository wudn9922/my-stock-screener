import { useEffect, useState, useSyncExternalStore } from 'react';
import { marketProvider } from '../app/dataSources';
import { marketProxyAccess } from '../market-data/marketProxyAccess';
import { inRegularSession } from '../market-data/LiveQuotes';
import { getMarketProfile, isIndexSymbol } from '../market-data/MarketProfile';
import type { Bar, Quote } from '../market-data/MarketDataProvider';
import { queueSessionSeed, sessionPath, sessionSeed, watchlistPrint, type Sample } from './watchlistSession';
import { formatDateTime, toneClass } from './format';

/** Only the intraday line follows the row quote; a daily-history fallback represents its own period. */
export function watchlistSparkTone(change: number | null | undefined, trend: number | null | undefined, intraday = true) {
  return toneClass(intraday && typeof change === 'number' && Number.isFinite(change) ? change : trend);
}

export function sparkFallbackNote(caption: string, regular: boolean, signedOut: boolean) {
  if (!regular) return '非正規交易時段，或沒有可驗證的分時成交；' + caption;
  return (signedOut ? '登入後可看盤中走勢' : '尚無可驗證的盤中成交') + '；' + caption;
}

const serverAccess = { status: 'pending' } as const;
const subscribeVisibility = (notify: () => void) => {
  document.addEventListener('visibilitychange', notify);
  return () => document.removeEventListener('visibilitychange', notify);
};

export function WatchlistSessionSpark({
  symbol,
  active,
  quote,
  history,
  dailyBar,
  showHistoryCaption,
  change,
}: {
  symbol: string;
  /** The row’s change against the previous close, shared with the verified intraday line. */
  change?: number | null;
  active: boolean;
  showHistoryCaption: boolean;
  quote?: Quote;
  dailyBar?: Pick<Bar, 'time' | 'close'>;
  history: { points: string; trend: number | null } | null;
}) {
  const visible = useSyncExternalStore(subscribeVisibility, () => document.visibilityState === 'visible', () => false);
  const access = useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot, () => serverAccess);
  const [, setClosedAt] = useState(0);
  const print =
    !isIndexSymbol(symbol) && access.status === 'ready'
      ? watchlistPrint(symbol, quote, Date.now() / 1000, dailyBar?.time)
      : null;
  const [seen, setSeen] = useState<{ day: string; points: Sample[] }>();
  const [seed, setSeed] = useState<{ symbol: string; day: string; points: Sample[] }>();
  const day = print?.day,
    open = print?.open,
    close = print?.close,
    time = print?.time,
    price = print?.price;
  useEffect(() => {
    if (close === undefined) return; // Redraw at the bell even when no further quote arrives.
    const timer = setTimeout(() => setClosedAt(close), Math.max(0, close * 1000 - Date.now()));
    return () => clearTimeout(timer);
  }, [close]);
  useEffect(() => {
    if (!day || time === undefined || price === undefined) return;
    setSeen((old) => ({
      day,
      points: [...(old?.day === day ? old.points : []).filter((p) => p.time !== time), { time, price }]
        .sort((a, b) => a.time - b.time)
        .slice(-400),
    }));
  }, [day, time, price]);
  useEffect(() => {
    if (!active || !visible || !day || open === undefined || close === undefined
      || seed?.symbol === symbol && seed.day === day) return;
    const abort = new AbortController();
    queueSessionSeed(async () => {
      const result = await marketProvider().getBars(symbol, '5m', { from: open, to: close }, abort.signal);
      if (!abort.signal.aborted && result.dataState !== 'simulated') {
        const bounds = { day, open, close }, now = Date.now() / 1000;
        setSeed({ symbol, day, points: sessionSeed(result.bars, bounds, now) });
      }
    }, abort.signal);
    return () => abort.abort();
  }, [active, visible, symbol, day, open, close, seed?.symbol, seed?.day]);

  const points = seed?.symbol === symbol && seed.day === day ? seed.points : [];
  const path = print
    ? sessionPath(points.filter(p => p.time <= print.time), [...(seen?.day === day ? seen?.points ?? [] : []), print], print)
    : null;
  const caption = path ? '分時走勢' : history?.points ? '近半年日線' : '暫無走勢';
  const shownTime = print?.time;
  const capturedAt = shownTime === undefined ? '' : formatDateTime(shownTime) + ' 台北';
  const note = print
    ? (quote?.dataState === 'live' ? '最新點：證交所 MIS；歷史線：Yahoo' : 'Yahoo 成交（可能延遲）') +
      ' · ' + caption + ' · 最後成交 ' + capturedAt
    : sparkFallbackNote(caption, inRegularSession(getMarketProfile(symbol), Date.now(), 0), access.status === 'signed-out');
  return (
    <span className="wb-spark-cell" title={note}>
      <svg
        className={'wb-spark ' + watchlistSparkTone(change, path?.trend ?? history?.trend, !!path)}
        viewBox="0 0 72 24"
        role="img"
        aria-label={note}
      >
        {(path?.line || (!path && history?.points)) && (
          <polyline points={path ? path.line : history!.points} />
        )}
        {path?.last && <circle cx={path.last[0]} cy={path.last[1]} r="1.6" />}
      </svg>
      {(caption !== '近半年日線' || showHistoryCaption) && <small>{caption}</small>}
      {path && shownTime !== undefined && <time className="wb-spark-time" dateTime={new Date(shownTime * 1000).toISOString()}>{capturedAt.slice(5)}</time>}
    </span>
  );
}
