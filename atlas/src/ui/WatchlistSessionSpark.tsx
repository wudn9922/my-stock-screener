import { useEffect, useState, useSyncExternalStore } from 'react';
import { marketProvider } from '../app/dataSources';
import { marketProxyAccess } from '../market-data/marketProxyAccess';
import { isIndexSymbol } from '../market-data/MarketProfile';
import { marketCalendar } from '../market-data/MarketCalendar';
import type { Bar, Quote } from '../market-data/MarketDataProvider';
import { confirmedRegularSessionPoints, queueSessionSeed, sessionPath, sessionSeed, watchlistClosePublication, watchlistPrint, type Sample } from './watchlistSession';
import { formatDateTime, toneClass } from './format';

/** Only the intraday line follows the row quote; a daily-history fallback represents its own period. */
export function watchlistSparkTone(change: number | null | undefined, trend: number | null | undefined, intraday = true) {
  return toneClass(intraday && typeof change === 'number' && Number.isFinite(change) ? change : trend);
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
  descriptionId,
  change,
}: {
  symbol: string;
  /** The row’s change against the previous close, shared with the verified intraday line. */
  change?: number | null;
  active: boolean;
  descriptionId: string;
  quote?: Quote;
  dailyBar?: Pick<Bar, 'time' | 'close'>;
  history: { points: string; trend: number | null } | null;
}) {
  const visible = useSyncExternalStore(subscribeVisibility, () => document.visibilityState === 'visible', () => false);
  const access = useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot, () => serverAccess);
  const print =
    !isIndexSymbol(symbol) && access.status === 'ready'
      ? watchlistPrint(symbol, quote, Date.now() / 1000, dailyBar?.time)
      : null;
  const reportedStamp = !isIndexSymbol(symbol) && !print && active && visible && access.status === 'ready' && quote?.market?.market === 'US'
    ? quote.regularSessionPrint?.asOf : undefined;
  const [calendarReadyFor, setCalendarReadyFor] = useState<number>();
  useEffect(() => {
    if (reportedStamp === undefined) return;
    let current = true;
    void marketCalendar.ensure(Date.now()).then(() => {
      if (current) setCalendarReadyFor(reportedStamp);
    });
    return () => { current = false; };
  }, [reportedStamp]);
  const publication = reportedStamp !== undefined && calendarReadyFor === reportedStamp
    ? watchlistClosePublication(symbol, quote, Date.now() / 1000, dailyBar) : null;
  const bounds = print ?? publication;
  const [seen, setSeen] = useState<{ day: string; points: Sample[] }>();
  const [seed, setSeed] = useState<{ symbol: string; day: string; late: boolean; points: Sample[] }>();
  const day = bounds?.day,
    open = bounds?.open,
    close = bounds?.close,
    late = !!publication,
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
    if (!active || !visible || !day || open === undefined || close === undefined
      || seed?.symbol === symbol && seed.day === day && seed.late === late) return;
    const abort = new AbortController();
    queueSessionSeed(async () => {
      const result = await marketProvider().getBars(symbol, '5m', { from: open, to: close }, abort.signal);
      if (!abort.signal.aborted && result.dataState !== 'simulated') {
        const bounds = { day, open, close }, now = Date.now() / 1000;
        setSeed({ symbol, day, late, points: late
          ? confirmedRegularSessionPoints(symbol, result, bounds, now)
          : sessionSeed(result.bars, bounds, now) });
      }
    }, abort.signal);
    return () => abort.abort();
  }, [active, visible, symbol, day, open, close, late, seed?.symbol, seed?.day, seed?.late]);

  const points = seed?.symbol === symbol && seed.day === day && seed.late === late ? seed.points : [];
  const path = print
    ? sessionPath(points.filter(p => p.time <= print.time), [...(seen?.day === day ? seen?.points ?? [] : []), print], print)
    : publication && points.length ? sessionPath(points, [], publication) : null;
  const caption = path ? '分時走勢' : history?.points ? '近半年日線' : '暫無走勢';
  const shownTime = print?.time ?? (path && publication ? points.at(-1)?.time : undefined);
  const capturedAt = shownTime === undefined ? '' : formatDateTime(shownTime) + ' 台北';
  const reportedAt = publication ? formatDateTime(publication.reportedAt)
    + ':' + String(publication.reportedAt % 60).padStart(2, '0') : '';
  const note = print
    ? (quote?.dataState === 'live' ? '最新點：證交所 MIS；歷史線：Yahoo' : 'Yahoo 成交（可能延遲）') +
      ' · ' + caption + ' · 最後成交 ' + capturedAt
    : publication && path ? 'Yahoo 正常交易分 K · ' + caption + ' · 末根分 K 截至 ' + capturedAt
      + ' · 來源收盤時間戳 ' + reportedAt + ' 台北（非成交時刻）'
      : '沒有可驗證的分時成交；' + caption;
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
      <small id={descriptionId}>{caption}</small>
      {path && shownTime !== undefined && <time className="wb-spark-time" dateTime={new Date(shownTime * 1000).toISOString()}>{publication ? '分 K 至 ' : ''}{capturedAt.slice(5)}</time>}
    </span>
  );
}
