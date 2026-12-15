import { useEffect, useState, useSyncExternalStore } from 'react';
import { marketProvider } from '../app/dataSources';
import { marketProxyAccess } from '../market-data/marketProxyAccess';
import { isIndexSymbol } from '../market-data/MarketProfile';
import type { Quote } from '../market-data/MarketDataProvider';
import { queueSessionSeed, sessionPath, sessionSeed, watchlistPrint, type Sample } from './watchlistSession';
import { formatDateTime, toneClass } from './format';

/** Row change wins for both daily and intraday charts; use the path only when no row change exists. */
export function watchlistSparkTone(change: number | null | undefined, trend: number | null | undefined) {
  return toneClass(typeof change === 'number' && Number.isFinite(change) ? change : trend);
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
  dailyBarTime,
  descriptionId,
  change,
}: {
  symbol: string;
  /** The row’s change against the previous close; either sparkline takes the same colour. */
  change?: number | null;
  active: boolean;
  descriptionId: string;
  quote?: Quote;
  dailyBarTime?: number;
  history: { points: string; trend: number | null } | null;
}) {
  const visible = useSyncExternalStore(subscribeVisibility, () => document.visibilityState === 'visible', () => false);
  const access = useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot, () => serverAccess);
  const print =
    !isIndexSymbol(symbol) && access.status === 'ready'
      ? watchlistPrint(symbol, quote, Date.now() / 1000, dailyBarTime)
      : null;
  const [seen, setSeen] = useState<{ day: string; points: Sample[] }>();
  const [seed, setSeed] = useState<{ day: string; points: Sample[] }>();
  const day = print?.day,
    open = print?.open,
    close = print?.close,
    time = print?.time,
    price = print?.price;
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
    if (!active || !visible || !day || open === undefined || close === undefined || seed?.day === day) return;
    const abort = new AbortController();
    queueSessionSeed(async () => {
      const result = await marketProvider().getBars(symbol, '5m', { from: open, to: close }, abort.signal);
      if (!abort.signal.aborted && result.dataState !== 'simulated')
        setSeed({ day, points: sessionSeed(result.bars, { day, open, close }, Date.now() / 1000) });
    }, abort.signal);
    return () => abort.abort();
  }, [active, visible, symbol, day, open, close, seed?.day]);

  const path =
    print &&
    sessionPath(
      (seed?.day === day ? seed?.points : [])?.filter((p) => p.time <= print.time) ?? [],
      [...(seen?.day === day ? (seen?.points ?? []) : []), print],
      print,
    );
  const caption = path ? '分時走勢' : history?.points ? '近半年日線' : '暫無走勢';
  const capturedAt = print ? formatDateTime(print.time) + ' 台北' : '';
  const note = print
    ? (quote?.dataState === 'live' ? '最新點：證交所 MIS；歷史線：Yahoo' : 'Yahoo 成交（可能延遲）') +
      ' · ' + caption + ' · 最後成交 ' + capturedAt
    : '沒有可驗證的分時成交；' + caption;
  return (
    <span className="wb-spark-cell" title={note}>
      <svg
        className={'wb-spark ' + watchlistSparkTone(change, path?.trend ?? history?.trend)}
        viewBox="0 0 72 24"
        role="img"
        aria-label={note}
      >
        {(path?.line || (!path && history?.points)) && (
          <polyline points={path ? path.line : history!.points} />
        )}
        {path?.last && <circle cx={path.last[0]} cy={path.last[1]} r="1.6" />}
      </svg>
      <small id={descriptionId}>{caption}</small>
      {path && print && <time className="wb-spark-time" dateTime={new Date(print.time * 1000).toISOString()}>{capturedAt.slice(5)}</time>}
    </span>
  );
}
