import { HelpDisclosure } from './HelpDisclosure';
import { useEffect, useState } from "react";
import {
  EXTENDED_SNAPSHOT_INTERVAL_MS,
  inlineExtended,
  loadExtendedSnapshot,
  onExtendedRefresh,
  selectExtendedQuote,
  type SelectedExtendedPrice,
  type ExtendedSnapshot,
  type ExtendedPrice,
  type LiveExtendedPrices,
} from "../market-data/extendedQuotes";
import type { Quote } from "../market-data/MarketDataProvider";
import { postAxisUntil } from '../chart/PostMarketAxis';
import { extendedSessionAfterDailyClose, visibleExtendedUntil } from '../market-data/extendedHeadline';
import { marketCalendar } from '../market-data/MarketCalendar';
import { getMarketProfile } from '../market-data/MarketProfile';
import { extendedWindowAt, nextExtendedSnapshotWake } from '../market-data/liveExtendedQuotes';
import { formatDateTime, formatPercent, formatPrice } from "./format";

const US = getMarketProfile();
const CALENDAR_RECHECK_MS = 60_000;
/** A direct, signed-out chart may never start the live feed that normally warms the calendar. */
function useExtendedCalendar(active: boolean) {
  const [, calendarLoaded] = useState(0);
  useEffect(() => {
    if (!active) return;
    let mounted = true;
    const ensure = () => {
      if (document.hidden) return;
      void marketCalendar.ensure(Date.now()).then(() => { if (mounted) calendarLoaded(version => version + 1); });
    };
    ensure();
    window.addEventListener('pageshow', ensure);
    document.addEventListener('visibilitychange', ensure);
    return () => {
      mounted = false;
      window.removeEventListener('pageshow', ensure);
      document.removeEventListener('visibilitychange', ensure);
    };
  }, [active]);
}
function useSnapshot(symbol: string, active: boolean, attempt = 0) {
  const [state, setState] = useState<{ symbol: string; data?: ExtendedSnapshot; error?: string }>();
  useEffect(() => {
    if (!active) return;
    let version = 0;
    let mounted = true;
    let initial = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stopTimer = () => { clearTimeout(timer); timer = undefined; };
    const schedule = () => {
      stopTimer();
      if (!mounted || document.hidden) return;
      const now = Date.now();
      const nextSnapshot = nextExtendedSnapshotWake(now, EXTENDED_SNAPSHOT_INTERVAL_MS);
      const missingCalendar = marketCalendar.session(US, now) === undefined;
      // Without today's calendar, 16:00 is only a fallback. Recheck the shared calendar
      // (which deduplicates requests and backs off), not the quote, before that fallback.
      // A confirmed holiday is null, not undefined: never probe it as a trading session.
      const at = missingCalendar ? Math.min(nextSnapshot ?? Infinity, now + CALENDAR_RECHECK_MS) : nextSnapshot;
      if (at !== null) timer = setTimeout(() => {
        if (!mounted || document.hidden) return;
        const clock = Date.now();
        if (marketCalendar.session(US, clock) !== undefined) refresh(false);
        else void marketCalendar.ensure(clock).then(() => refresh(false));
      }, Math.max(1, at - now));
    };
    const refresh = (force: boolean) => {
      stopTimer();
      if (!mounted || document.hidden) return;
      if (!initial && !force && !extendedWindowAt(Date.now() / 1000)) { schedule(); return; }
      initial = false; // Load retained history once on entry; never poll outside New York extended hours.
      const request = ++version;
      void loadExtendedSnapshot(symbol, force).then(
        data => { if (request === version) setState({ symbol, data }); },
        error => {
          if (request !== version) return;
          setState(last => ({ symbol, data: last?.symbol === symbol ? last.data : undefined,
            error: error instanceof Error && /尚未收錄|HTTP/.test(error.message) ? error.message : '延長時段快照連線失敗或格式無效' }));
        },
      );
      schedule();
    };
    refresh(attempt > 0);
    // Recompute early-close openings with the validated calendar rather than relying on a fallback timer.
    void marketCalendar.ensure(Date.now()).then(() => { if (mounted) schedule(); });
    // A focused/resumed view shares the same five-minute cache; a hidden tab sends nothing.
    const resume = () => refresh(false);
    window.addEventListener('focus', resume);
    window.addEventListener('pageshow', resume);
    document.addEventListener('visibilitychange', resume);
    const stopForced = onExtendedRefresh(symbol, () => refresh(true));
    return () => {
      mounted = false;
      version++;
      stopTimer();
      stopForced();
      window.removeEventListener('focus', resume);
      window.removeEventListener('pageshow', resume);
      document.removeEventListener('visibilitychange', resume);
    };
  }, [symbol, active, attempt]);
  return state?.symbol === symbol ? state : null;
}

export function extendedLineText(value: SelectedExtendedPrice, compact = false, now = Date.now(), dailyDate?: string | null): string {
  // Only chart headings carry the displayed daily close; the compact watchlist copy is unchanged.
  const newerSession = compact ? null : extendedSessionAfterDailyClose(value.asOf, dailyDate);
  const date = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' });
  const showDate = newerSession !== null || date.format(value.asOf * 1000) !== date.format(now);
  const time = new Intl.DateTimeFormat('zh-TW', { timeZone: 'America/New_York', ...(showDate ? { month: '2-digit', day: '2-digit' } as const : {}), hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(value.asOf * 1000).replace(/[,\s]+/g, ' ');
  const closeNote = newerSession ? ` · ${newerSession.slice(5).replace('-', '/')} 收盤尚未載入` : '';
  return `${value.mode === 'pre' ? '盤前' : '盤後'}${value.indicative ? '參考' : ''} ${formatPrice(value.price)}${value.changePercent === undefined ? '' : ` ${formatPercent(value.changePercent)}`}${compact ? ` · ${time}紐約` : `（${time} 紐約）`}${closeNote}`;
}

/** Signed-in watchlist rows distinguish an unvisited rotation slot from a checked, empty session. */
export function ExtendedQuoteLine({ symbol, quote, live, closeQuotes, dailyDate, notBefore, onPostPrice, active = true, compact = false, expanded = false, onToggle, signedOut = false, boardRotation }: {
  symbol: string; quote: Quote | null | undefined; dailyDate?: string | null; notBefore?: number; live?: LiveExtendedPrices | null; closeQuotes?: readonly (Quote | null | undefined)[];
  onPostPrice?: (price: number | null) => void;
  boardRotation?: { emptySessionStart?: number };
  active?: boolean; compact?: boolean; expanded?: boolean; onToggle?: () => void; signedOut?: boolean;
}) {
  useExtendedCalendar(active && !compact);
  const state = useSnapshot(symbol, active);
  const value = selectExtendedQuote(symbol, quote, state?.data, undefined, { live, closeQuotes, dailyDate, notBefore });
  const [, tick] = useState(0);
  const now = Date.now() / 1000;
  const headlineUntil = compact ? null : visibleExtendedUntil(value, now);
  const current = extendedWindowAt(now);
  // A retained chart or an empty live feed may not issue another quote at the exchange open.
  // Expire the label on time without polling the network or adding per-watchlist-row timers.
  useEffect(() => {
    if (headlineUntil === null) return;
    const id = window.setTimeout(() => tick(n => n + 1), Math.max(1, Math.ceil(headlineUntil * 1000 - Date.now())));
    return () => window.clearTimeout(id);
  }, [headlineUntil]);
  // Share the selected header observation; the axis must not initiate a second request.
  const until = !signedOut && onPostPrice && value && !value.indicative && postAxisUntil(value, now) !== null ? headlineUntil : null;
  const postPrice = until !== null && value ? value.price : null;
  useEffect(() => {
    if (!onPostPrice) return;
    onPostPrice(postPrice);
    const expiry = until === null ? undefined : window.setTimeout(() => onPostPrice(null), Math.max(0, until * 1000 - Date.now()));
    return () => { clearTimeout(expiry); onPostPrice(null); };
  }, [onPostPrice, postPrice, until]);
  const modeName = (current?.mode ?? value?.mode) === 'pre' ? '盤前' : '盤後';
  const signIn = !compact && signedOut && (current || (value?.mode === 'post' && headlineUntil !== null))
    ? <small className="ws-extended-login">{modeName}價需登入才會即時更新</small> : null;
  if (!value || (compact && current && (value.mode !== current.mode || value.asOf < current.start || value.asOf > now))) {
    if (!compact || !current || !boardRotation) return signIn;
    const empty = boardRotation.emptySessionStart === current.start;
    return <small className="wb-extended-time" title={empty ? '來源暫未提供此時段的成交報價' : undefined}>{modeName} {empty ? '暫無成交' : '等待更新'}</small>;
  }
  if (!compact && headlineUntil === null) return <><button type="button" className="ws-extended-line" data-testid="extended-quotes-toggle"
    aria-expanded={expanded} aria-controls="extended-quote-details" onClick={onToggle}>{current ? `${current.mode === 'pre' ? '盤前' : '盤後'}待更新 · 查看歷史` : '查看歷史延長時段報價'}</button>{signIn}</>;
  const headline = extendedLineText(value, compact, now * 1000, dailyDate);
  const text = signedOut ? headline.replace(/^(盤前|盤後)/, '$1快照') : headline;
  if (compact) return <><span className="wb-extended" data-testid="board-extended-quote" title={text + " · " + value.source}>
    <span className="wb-extended-value">{value.mode === 'pre' ? '盤前' : '盤後'}{value.indicative ? '參考' : signedOut ? '快照' : ''} <span>{formatPrice(value.price)}</span>{value.changePercent !== undefined && <span className={value.changePercent > 0 ? 'up' : value.changePercent < 0 ? 'down' : 'flat'}> {formatPercent(value.changePercent)}</span>}</span>
    <time className="wb-extended-time" dateTime={new Date(value.asOf * 1000).toISOString()}>{formatDateTime(value.asOf).slice(5)} 台北</time>
  </span>{signIn}</>;
  return <><button type="button" className={`ws-extended-line${postPrice !== null ? ' with-post-axis' : ''}`} data-testid="extended-quotes-toggle" title={value.indicative ? 'Yahoo 延遲分 K 參考價，非確認成交' : value.source} aria-label={`盤前盤後報價：${text}`} aria-expanded={expanded} aria-controls="extended-quote-details" onClick={onToggle}>{text}</button>{signIn}</>;
}
export function ExtendedQuotes({
  symbol,
  quote,
  live,
  active,
}: {
  symbol: string;
  quote: Quote | null;
  live?: LiveExtendedPrices | null;
  active: boolean;
}) {
  const [attempt, setAttempt] = useState(0);
  useExtendedCalendar(active);
  const current = useSnapshot(symbol, active, attempt);
  const time = (asOf: number) =>
    new Intl.DateTimeFormat("zh-TW", {
      timeZone: "America/New_York",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(asOf * 1000);
  return (
    <div className="extended-quotes" aria-label="美股盤前盤後價">
      {(["pre", "post"] as const).map((mode) => {
        const inline = inlineExtended(symbol, mode, quote, live);
        const snapshot = current?.data?.[mode];
        const recorded: ExtendedPrice | undefined =
          snapshot?.status !== 'unavailable' && snapshot?.price && snapshot.asOf
            ? { price: snapshot.price, asOf: Date.parse(snapshot.asOf) / 1000 }
            : undefined;
        const value =
          inline && (!recorded || inline.asOf > recorded.asOf || (inline.asOf === recorded.asOf && !inline.indicative))
            ? inline
            : recorded;
        const now = Date.now() / 1000;
        const valid = value && value.asOf <= now && extendedWindowAt(value.asOf)?.mode === mode;
        const page = mode === "pre" ? "pre-market" : "after-hours";
        return (
          <section key={mode}>
            <h3>{mode === "pre" ? "盤前" : "盤後"}</h3>
            {valid ? (
              <>
                <b>{formatPrice(value.price)} USD</b>
                <p>{value.indicative ? '分 K 參考時間' : '成交時間'} {time(value.asOf)}（紐約）</p>
                {value.indicative && <p>Yahoo 延遲分 K 參考價，成交量未確認，非確認成交。</p>}
                <small>
                  {inline === value ? "Yahoo 延遲行情" : current?.data?.source}
                </small>
                {extendedWindowAt(now)?.start !== extendedWindowAt(value.asOf)?.start && (
                  <p>歷史最近可用報價，非目前時段</p>
                )}
              </>
            ) : (
              <p role="status">
                {!current
                  ? "載入盤前盤後報價…"
                  : (snapshot?.reason ??
                    current.error ??
                    "來源未提供此時段成交報價")}
              </p>
            )}
            {snapshot?.status === "stale" && inline !== value && (
              <p role="status">{snapshot.reason}</p>
            )}
            <a
              href={`https://www.nasdaq.com/market-activity/stocks/${encodeURIComponent(symbol.toLowerCase())}/${page}`}
              target="_blank"
              rel="noopener noreferrer"
            >
              查看官方{mode === "pre" ? "盤前" : "盤後"}頁面
            </a>
          </section>
        );
      })}
      {current?.error && current.data && <p role="status">{current.error}；保留上次取得的快照與成交時間。</p>}
      <p>延遲行情，不是即時報價。</p>
      <HelpDisclosure label="更新說明">
        延長時段與正常交易報價分開；盤前盤後時段開著圖表時每分鐘更新 Yahoo 延遲行情，公開快照可見時每五分鐘重讀。未成交／尚未收錄不使用收盤價代替。
      </HelpDisclosure>
      <button
        type="button"
        className="ghost-button"
        onClick={() => setAttempt((n) => n + 1)}
      >
        重新讀取快照
      </button>
    </div>
  );
}
