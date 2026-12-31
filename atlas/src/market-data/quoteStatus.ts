import { indexStatus } from './foreignIndex';
import { calendarDate, getMarketProfile, marketDateTime, sessionDate, TAIWAN_SYMBOL_REGEX, US_SYMBOL_REGEX } from './MarketProfile';
import { marketCalendar } from './MarketCalendar';
import { closedMarketDates } from './MarketClosures';
import { formatLiveTime, inRegularSession } from './LiveQuotes';
import type { Quote } from './MarketDataProvider';
import { ARCHIVE_SOURCE } from './KlineArchive';

/** `closeSettled`: the official daily row proves this earlier trade is the closing price (no auction trade). */
type QuoteStatusInput = Partial<Pick<Quote, 'asOf' | 'dataState' | 'retrievedAt' | 'indexObservation' | 'source'>> & { closeSettled?: boolean } | null | undefined;
const MISSING_TRADE = '已收盤 · 最後成交 —';

type SessionQuoteLabel = { text: string; badge: '即時' | '延遲' | '收盤價' | '參考價' };
const noClosures = new Set<string>();

/** Only warn when four *closed* exchange sessions are proved to follow the last daily bar.
 * Do not count weekends, holidays, an open session, or infer a halt from missing/zero volume. */
export function staleDailyBarStatus(symbol: string, day: string | undefined, nowMs: number, extraClosed?: readonly string[]): string | null {
  if (!day || (!TAIWAN_SYMBOL_REGEX.test(symbol) && !US_SYMBOL_REGEX.test(symbol))) return null;
  const profile = getMarketProfile(symbol), today = sessionDate(nowMs / 1000, profile);
  const known = closedMarketDates(symbol);
  const closed = extraClosed?.length ? new Set([...known, ...extraClosed]) : known;
  const recent = marketCalendar.recentSessions(profile.market, today, 5, closed);
  const completed = recent.filter(d => {
    const session = marketCalendar.sessionForDate(profile.market, d);
    return session != null && session.close <= nowMs / 1000;
  }).slice(-4);
  return completed.length === 4 && day < completed[0]!
    ? `日 K 資料停在 ${day.slice(5).replace('-', '/')} · 可能暫停更新或停牌` : null;
}

/** Only listed/OTC stocks during their regular session. Fresh retrieval is not a fresh quote. */
export function taiwanSessionQuoteLabel(symbol: string, quote: QuoteStatusInput, nowMs: number, receivedAt?: number): SessionQuoteLabel | null {
  if (!TAIWAN_SYMBOL_REGEX.test(symbol.trim().toUpperCase()) || quote?.dataState === 'simulated') return null;
  const market = getMarketProfile(symbol);
  if (!inRegularSession(market, nowMs, 0)) return null;
  const at = quote?.asOf;
  if (!at || !Number.isFinite(at) || at < 0 || at * 1000 > nowMs)
    return { text: '報價時間未確認', badge: '參考價' };

  const day = sessionDate(at, market), today = sessionDate(nowMs / 1000, market);
  const date = (day.slice(0, 4) === today.slice(0, 4) ? day.slice(5) : day).replaceAll('-', '/');
  const archived = quote.source?.startsWith(ARCHIVE_SOURCE);
  if (day < today && (archived || at === marketDateTime(day, market.sessionCloseMinutes, market))) {
    const previous = marketCalendar.recentSessions('TW', today, 2, noClosures).at(-2)
      ?? sessionDate(nowMs / 1000 - 86400, market);
    return { text: `${day === previous ? '昨收' : '收盤'} ${date}`, badge: '收盤價' };
  }
  if (day !== today || archived || !inRegularSession(market, at * 1000, 0))
    return { text: `${archived ? '封存參考價' : '最近報價'} ${date}`, badge: '參考價' };

  if (quote.dataState === 'live') {
    const received = receivedAt ?? (quote.retrievedAt ? quote.retrievedAt * 1000 : undefined);
    return { text: '即時報價 · 更新於 ' + (received && Number.isFinite(received) ? formatLiveTime(received) : '—'), badge: '即時' };
  }
  return { text: '延遲報價 · 更新於 ' + formatLiveTime(at * 1000), badge: '延遲' };
}

/** The candle source is independent of the header quote. Omit the trade field if it has no quote time. */
export function chartQuoteStatus(symbol: string, quote: QuoteStatusInput, receivedAt?: number, nowMs = Date.now()): string {
  const label = quoteStatus(symbol, quote, receivedAt, nowMs);
  return label === MISSING_TRADE ? '已收盤' : label;
}

/** Shared regular-session label. Extended trades never supply this timestamp or price. */
export function quoteStatus(symbol: string, quote: QuoteStatusInput, receivedAt?: number, nowMs = Date.now(), clock: 'quote' | 'batch' = 'quote'): string {
  const updatedAt = receivedAt ?? (quote?.retrievedAt ? quote.retrievedAt * 1000 : undefined);
  const update = updatedAt && Number.isFinite(updatedAt) ? formatLiveTime(updatedAt) : '—';
  if (quote?.dataState === 'simulated') return `模擬報價 · 更新於 ${update}`;
  const foreign = indexStatus(symbol, quote?.indexObservation, nowMs / 1000);
  // An archived close carries its trading date as a UTC date key, not a print time.
  if (foreign && quote?.asOf !== undefined && !quote.indexObservation && quote.source?.startsWith(ARCHIVE_SOURCE))
    return `封存收盤 ${new Date(quote.asOf * 1000).toISOString().slice(0, 10).replaceAll('-', '/')}`;
  if (foreign) return foreign;
  if (clock === 'quote' && quote?.source?.startsWith(ARCHIVE_SOURCE) && quote.asOf && Number.isFinite(quote.asOf)) {
    const warning = staleDailyBarStatus(symbol, calendarDate(quote.asOf, getMarketProfile(symbol)), nowMs);
    if (warning) return warning;
  }
  const taiwan = clock === 'quote' && taiwanSessionQuoteLabel(symbol, quote, nowMs, receivedAt);
  if (taiwan) return taiwan.text;
  // The feed's final-print grace period is not part of the regular trading session.
  if (inRegularSession(getMarketProfile(symbol), nowMs, 0)) return `${quote?.dataState === 'live' && getMarketProfile(symbol).market === 'TW' ? '即時報價' : '延遲報價'} · 更新於 ${update}`;
  const trade = quote?.asOf;
  const time = trade && Number.isFinite(trade) && trade * 1000 <= nowMs + 300_000
    ? new Intl.DateTimeFormat('zh-TW', { timeZone: 'Asia/Taipei', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(trade * 1000).replace(/[,\s]+/g, ' ')
    : '—';
  if (time !== '—' && trade && quote?.dataState === 'delayed' && !quote.closeSettled && getMarketProfile(symbol).market === 'TW') {
    const profile = getMarketProfile(symbol), date = sessionDate(trade, profile);
    if (trade < marketDateTime(date, profile.sessionCloseMinutes, profile)) return `已收盤 · 尚待收盤價（最近報價 ${time} 台北）`;
  }
  return time === '—' ? MISSING_TRADE : `已收盤 · 最後成交 ${time} 台北`;
}
