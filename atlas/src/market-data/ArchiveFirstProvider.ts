import { indexCandleDay, pendingIndexCandleDay, usStockCandleGap } from './indexCandleDay';
import { marketCalendar } from './MarketCalendar';
import { archiveSource, consistentSplitRatio, KlineArchive, klineArchive, mergeArchiveDaily, samePriceBasis } from './KlineArchive';
import { aggregateBars } from './StaticSeriesProvider';
import { calendarPeriodStart, filterBarsByRange, getMarketProfile, type BarResult, type CorporateEventsResult,
  type MarketDataProvider, type MarketRange, type Quote, type Timeframe } from './MarketDataProvider';
import { EdgeYahooProvider } from './EdgeYahooProvider';
import { liveQuotes, mergeDailyBars, mergePeriodBars, type LiveDaily } from './LiveQuotes';
import { usableBarResult } from './KlineIntegrity';
import { worldAssetFor } from './worldAssets';
import { calendarDate, isIndexSymbol, marketDateTime, sessionDate } from './MarketProfile';
import { applyLiveQuoteMetadata, TWSE_MIS_SOURCE } from './YahooNormalizer';
import { closedMarketDates, withoutClosedDates } from './MarketClosures';
import { indexZone } from './foreignIndex';
import { isMarketLoginRequired } from './marketProxyAccess';

// Shared archive lookups may outlive a component, but must not start another
// provider request once this document has left. A restored BFCache page gets
// a fresh lifetime; already pending work retains its aborted signal.
const pageLifetime = typeof window === 'undefined' ? undefined : { current: new AbortController() };
if (pageLifetime) {
  const lifetime = pageLifetime;
  window.addEventListener('pagehide', () => lifetime.current.abort());
  window.addEventListener('pageshow', () => {
    if (lifetime.current.signal.aborted) lifetime.current = new AbortController();
  });
}

export function archiveQuote(symbol: string, result: BarResult): Quote {
  const last = result.bars.at(-1)!, previous = result.bars.at(-2);
  const profile = getMarketProfile(symbol);
  // Daily rows identify the session. Quote time is that venue's closing time. An overseas index keeps
  // its trading-date key: the shared US profile would stamp it with a New York close.
  const asOf = indexZone(symbol) ? last.time : marketDateTime(new Date(last.time * 1000).toISOString().slice(0, 10), profile.sessionCloseMinutes, profile);
  return { symbol, price: last.close, change: previous ? last.close - previous.close : 0,
    changePercent: previous ? (last.close / previous.close - 1) * 100 : 0, asOf,
    market: profile, source: result.source, dataState: 'delayed', retrievedAt: result.asOf };
}

export function archiveUnavailableSource(lastDate: string, incomplete?: boolean): string {
  return `${archiveSource(incomplete)} · 即時報價暫時無法取得，顯示至 ${lastDate} 收盤`;
}

export function archivePeriod(daily: BarResult, symbol: string, timeframe: Timeframe, range?: MarketRange): BarResult {
  const closed = new Set([...(daily.closedSessions ?? []),...closedMarketDates(symbol)]);
  const projected = withoutClosedDates(daily.bars,symbol,closed);
  if (!projected.length) throw new Error('沒有已開市且有效的封存 K 線資料');
  const bars = timeframe === '1W' || timeframe === '1M' ? aggregateBars(projected, timeframe, getMarketProfile(symbol)) : projected;
  const profile = getMarketProfile(symbol);
  const lastArchived = projected.filter(bar => !daily.archive || calendarDate(bar.time,profile) <= daily.archive.lastDate).at(-1) ?? projected.at(-1)!;
  const lastDate = daily.archive && !closed.has(daily.archive.lastDate) ? daily.archive.lastDate : calendarDate(lastArchived.time,profile);
  const validTimes = new Set(projected.map(bar => bar.time));
  const missing = [...new Set((daily.missingVolumeAt ?? []).filter(time => validTimes.has(time)).map(time => timeframe === '1W' || timeframe === '1M'
    ? calendarPeriodStart(time, timeframe, getMarketProfile(symbol)) : time))];
  return usableBarResult({ ...daily, bars: filterBarsByRange(bars, range), missingVolumeAt: missing,
    closedSessions: [...closed],
    quote: daily.quote && !closed.has(calendarDate(daily.quote.asOf,profile)) ? daily.quote : archiveQuote(symbol,{...daily,bars:projected}),
    archive: { ...(daily.archive ?? { status:'archive' as const }), lastDate } }, symbol, timeframe);
}

/** All archived history is available before either live quotes or optional Yahoo supplements finish. */
export class ArchiveFirstProvider implements MarketDataProvider {
  readonly id: string;
  readonly cacheVersion = 'archive-first-v7-volume-receipts:us-5m-quote-v1';
  readonly supportedTimeframes: readonly Timeframe[];
  readonly capabilities;
  constructor(readonly fallback: MarketDataProvider, readonly archive = klineArchive(), readonly yahoo?: EdgeYahooProvider,
    private readonly lifetime: () => AbortSignal | undefined = () => pageLifetime?.current.signal) {
    this.id = fallback.id; this.supportedTimeframes = fallback.supportedTimeframes; this.capabilities = fallback.capabilities;
  }
  private checkActive(signal?: AbortSignal, lifetime = this.lifetime()) {
    signal?.throwIfAborted();
    lifetime?.throwIfAborted();
  }
  private async daily(symbol: string, range?: MarketRange, signal?: AbortSignal): Promise<BarResult | null> {
    const lifetime = this.lifetime();
    this.checkActive(signal, lifetime);
    if (worldAssetFor(symbol)) return null;
    try {
      const result = await this.archive.getDaily(symbol, range, signal);
      this.checkActive(signal, lifetime);
      return result;
    } catch (error) {
      this.checkActive(signal, lifetime);
      // Explicit document/request cancellation is not evidence of an absent
      // archive. In particular, beforeunload precedes WebKit's pagehide.
      if (error instanceof Error && error.name === 'AbortError') throw error;
      return null;
    }
  }
  /** Overseas indices stay on the live provider (its bar times anchor saved drawings). A visitor it
   * refuses for want of a login gets the same public archive as the world index page instead. */
  private async guestIndexDaily(symbol: string, error: unknown, signal?: AbortSignal): Promise<BarResult> {
    if (!isMarketLoginRequired(error)) throw error;
    const daily = await this.archive.getGlobalIndexDaily(symbol, undefined, signal).catch((reason: unknown) => {
      if (reason instanceof Error && reason.name === 'AbortError') throw reason;
      return null;
    });
    this.checkActive(signal);
    if (!daily) throw error;
    return daily;
  }
  async getBars(symbol: string, timeframe: Timeframe, range?: MarketRange, signal?: AbortSignal): Promise<BarResult> {
    if (timeframe === '1D' || timeframe === '1W' || timeframe === '1M') {
      const daily = await this.daily(symbol, undefined, signal);
      if (daily) return archivePeriod(daily, symbol, timeframe, range);
      this.checkActive(signal);
      try { return await this.fallback.getBars(symbol, timeframe, range, signal); }
      catch (error) { return archivePeriod(await this.guestIndexDaily(symbol, error, signal), symbol, timeframe, range); }
    }
    this.checkActive(signal);
    return this.fallback.getBars(symbol, timeframe, range, signal);
  }
  async getQuote(symbol: string, signal?: AbortSignal): Promise<Quote> {
    const daily = await this.daily(symbol, undefined, signal);
    this.checkActive(signal);
    if (daily) return archiveQuote(symbol, daily);
    try { return await this.fallback.getQuote(symbol, signal); }
    catch (error) { return archiveQuote(symbol, await this.guestIndexDaily(symbol, error, signal)); }
  }
  async refreshBars(symbol: string, timeframe: Timeframe, signal?: AbortSignal): Promise<BarResult> {
    // Intraday intervals have no archive: refresh them directly (one request, not a stale read first).
    if (timeframe !== '1D' && timeframe !== '1W' && timeframe !== '1M')
      return this.fallback.refreshBars?.(symbol, timeframe, signal) ?? this.fallback.getBars(symbol, timeframe, undefined, signal);
    // LiveQuoteFeed is the only current-day refresh source for an archived daily/period chart.
    const current = await this.getBars(symbol, timeframe, undefined, signal);
    if (!current.archive) return this.fallback.refreshBars?.(symbol, timeframe, signal) ?? current;
    const value = await liveQuotes().refresh(symbol);
    this.checkActive(signal);
    const merged = await mergeArchivedLive(current, value, timeframe, this.archive);
    return merged.archive?.status === 'split' ? this.getOlderBars(symbol, timeframe, merged, signal) : merged;
  }
  async getCorporateEvents(symbol: string, range?: MarketRange, signal?: AbortSignal): Promise<CorporateEventsResult> {
    const daily = await this.daily(symbol, undefined, signal);
    this.checkActive(signal);
    if (daily)
      return this.yahoo ? this.yahoo.getArchiveEvents(symbol, signal) : { status: 'unavailable', events: [], source: '公司事件來源暫時無法取得' };
    return this.fallback.getCorporateEvents?.(symbol, range, signal) ?? { status: 'unavailable', events: [], source: '此來源不提供公司事件' };
  }
  async getSymbolTimeframes(symbol: string, signal?: AbortSignal): Promise<readonly Timeframe[]> {
    this.checkActive(signal);
    return this.fallback.getSymbolTimeframes?.(symbol, signal) ?? this.supportedTimeframes;
  }
  private async splitHistory(yahoo: EdgeYahooProvider, symbol: string, timeframe: Timeframe, current: BarResult, signal?: AbortSignal): Promise<BarResult> {
    try {
      const daily = await yahoo.getBars(symbol, '1D', undefined, signal);
      return archivePeriod({ ...daily, archive: { ...current.archive!, status: 'split' }, closedSessions: current.closedSessions,
        source: 'Yahoo 延遲行情 · 與封存價格基準不一致，整段採用 Yahoo 分割調整資料' }, symbol, timeframe);
    } catch {
      signal?.throwIfAborted();
      return { ...current, source: `${current.source} · 較長 Yahoo 歷史暫時無法取得` };
    }
  }
  async getOlderBars(symbol: string, timeframe: Timeframe, current: BarResult, signal?: AbortSignal): Promise<BarResult> {
    this.checkActive(signal);
    if (!current.archive || !this.yahoo) return current;
    if (current.archive.status === 'split') return this.splitHistory(this.yahoo, symbol, timeframe, current, signal);
    if (timeframe !== '1W' && timeframe !== '1M') return current;
    try {
      const older = await this.yahoo.getArchiveHistory(symbol, timeframe, signal);
      const profile = getMarketProfile(symbol);
      const latest = calendarPeriodStart(current.bars.at(-1)!.time, timeframe, profile);
      const archiveCloses = new Map(current.bars.map(bar => [calendarPeriodStart(bar.time, timeframe, profile), bar.close]));
      const ratios = new Map<number, number>();
      for (const bar of older.bars) {
        const period = calendarPeriodStart(bar.time, timeframe, profile), close = archiveCloses.get(period);
        if (period < latest && close) ratios.set(period, Math.log(bar.close / close));
      }
      if (consistentSplitRatio([...ratios.values()]))
        return this.splitHistory(this.yahoo, symbol, timeframe, current, signal);
      const first = current.bars[0]!.time;
      const earlier = older.bars.filter(bar => bar.time < first);
      if (!earlier.length) return current;
      // Compare at the historical join, not at an arbitrary later outlier.
      const joinRatio = ratios.get(Math.min(...ratios.keys()));
      if (joinRatio === undefined || !samePriceBasis(joinRatio))
        return { ...current, source: `${current.source} · 更早期間的價格基準待確認，保留封存範圍` };
      const bars = [...earlier, ...current.bars];
      return usableBarResult({ ...current, bars, source: `${current.source} · 更早期間 Yahoo` }, symbol, timeframe);
    } catch (error) {
      signal?.throwIfAborted(); void error;
      return { ...current, source: `${current.source} · 更早期間暫時無法取得，保留封存範圍` };
    }
  }
}

/** The official Taiwan rows are published around 18:15 Taipei, but a browser that read the index
 * earlier keeps it for the rest of the UTC day. Name the finished session worth one more look. */
const TW_ARCHIVE_DELAY_SECONDS = 4 * 3600;
function missingTaiwanDay(value: LiveDaily, daily: BarResult, closed: ReadonlySet<string>): string | null {
  const profile = getMarketProfile(value.symbol);
  if (profile.market !== 'TW' || isIndexSymbol(value.symbol) || !value.quote || !daily.archive) return null;
  const day = calendarDate(value.quote.asOf, profile), session = marketCalendar.sessionForDate('TW', day);
  if (session === null || closed.has(day) || daily.archive.lastDate >= day) return null;
  const close = session?.close ?? marketDateTime(day, profile.sessionCloseMinutes, profile);
  return value.retrievedAt >= close + TW_ARCHIVE_DELAY_SECONDS ? day : null;
}

export async function mergeArchivedLive(current: BarResult, value: LiveDaily, timeframe: Timeframe,
  archive: KlineArchive = klineArchive()): Promise<BarResult> {
  const closed = new Set([...(current.closedSessions ?? []),...closedMarketDates(value.symbol)]);
  value = { ...value, bars: withoutClosedDates(value.bars,value.symbol,closed),
    quote: value.quote && closed.has(calendarDate(value.quote.asOf,getMarketProfile(value.symbol))) ? undefined : value.quote };
  if (current.archive?.status === 'split') {
    const bars = timeframe === '1W' || timeframe === '1M'
      ? mergePeriodBars(current.bars, value.bars, timeframe, getMarketProfile(value.symbol)) ?? current.bars
      : mergeDailyBars(current.bars, value.bars);
    return applyLiveQuoteMetadata({ ...current, bars, asOf: value.retrievedAt, quote: value.quote,
      latestBarAt: bars.at(-1)!.time }, value.quote, value.source);
  }
  let daily = await archive.getDaily(value.symbol);
  if (!daily) return current;
  for (const day of daily.closedSessions ?? []) closed.add(day);
  const twDay = missingTaiwanDay(value, daily, closed);
  if (twDay) {
    const refreshed = await archive.getDailyThrough?.(value.symbol, twDay).catch(() => null);
    if (refreshed?.archive && refreshed.archive.lastDate > daily.archive!.lastDate) daily = refreshed;
  }
  let merged = mergeArchiveDaily(daily.bars, value.bars, value.symbol, undefined, closed);
  let recoveredFromArchive = false;
  const gap = usStockCandleGap(value.symbol, timeframe, merged.bars.at(-1)?.time, value.quote);
  if (gap && !merged.withheldRecent && !merged.splitMismatch && !closed.has(gap.quoteDay)) {
    const venue = getMarketProfile(value.symbol);
    const dayOfWeek = new Date(gap.quoteDay + 'T00:00:00Z').getUTCDay();
    const session = marketCalendar.sessionForDate('US', gap.quoteDay);
    const close = session?.close ?? marketDateTime(gap.quoteDay, venue.sessionCloseMinutes, venue);
    const quoteTime = value.quote!.asOf;
    if (session !== null && dayOfWeek !== 0 && dayOfWeek !== 6 && quoteTime >= close && quoteTime <= close + 900) {
      // A quote by itself is never a candle. Recover a newly published real
      // candle even when the browser cached the older public index on entry.
      const refreshed = await archive.getDailyThrough?.(value.symbol, gap.quoteDay).catch(() => null);
      if (refreshed?.archive && refreshed.archive.lastDate >= gap.quoteDay) {
        recoveredFromArchive = true;
        daily = refreshed;
        for (const day of daily.closedSessions ?? []) closed.add(day);
        merged = mergeArchiveDaily(daily.bars, value.bars, value.symbol, undefined, closed);
      }
    }
  }
  const dailyArchive = daily.archive ?? current.archive!;
  const quote = merged.withheldRecent ? undefined : value.quote;
  // A quote-only packet can follow a valid same-session candle. Do not roll it
  // back, and do not replace any of its OHLCV fields with the latest quote.
  const previous = current.bars.at(-1);
  const profile = getMarketProfile(value.symbol);
  const usStock = timeframe === '1D' && profile.market === 'US' && !isIndexSymbol(value.symbol);
  const latest = merged.bars.at(-1);
  const previousDay = usStock && previous ? calendarDate(previous.time, profile) : indexCandleDay(value.symbol, timeframe, previous?.time);
  const quoteDay = usStock && quote ? sessionDate(quote.asOf, profile) : indexCandleDay(value.symbol, timeframe, quote?.asOf);
  const mergedDay = usStock && latest ? calendarDate(latest.time, profile) : indexCandleDay(value.symbol, timeframe, latest?.time);
  const candidate = previous && previousDay && previousDay === quoteDay && mergedDay && mergedDay < previousDay
    && !merged.splitMismatch && !merged.withheldRecent && !closed.has(previousDay)
    && current.archive?.status === 'live' && previousDay > dailyArchive.lastDate && current.quote?.symbol === value.symbol;
  // Recheck the new packet's historical overlap before retaining the old session bar. A
  // quote-only packet may still carry conflicting basis evidence in its older, valid OHLCs.
  const retained = candidate ? mergeArchiveDaily(daily.bars, [...value.bars, previous], value.symbol, undefined, closed) : null;
  const retainPrevious = retained && !retained.splitMismatch && !retained.withheldRecent;
  const bars = retainPrevious ? retained.bars : merged.bars;
  const missingVolumeAt = retainPrevious && current.missingVolumeAt?.includes(previous!.time)
    ? [...new Set([...(daily.missingVolumeAt ?? []), previous!.time])] : daily.missingVolumeAt;
  const base: BarResult = { ...daily, bars, missingVolumeAt, asOf: value.retrievedAt, quote,
    source: merged.splitMismatch ? 'Yahoo 延遲行情 · 重疊日收盤價呈一致倍率差異，暫用 Yahoo 以免混用分割前後價格'
      : merged.withheldRecent ? `${archiveSource(dailyArchive.incomplete)} · 部分即時日 K 的價格基準待確認`
      : recoveredFromArchive ? `${archiveSource(dailyArchive.incomplete)} · 公開封存已補上報價日的日 K`
      : retainPrevious ? `${archiveSource(dailyArchive.incomplete)} · 報價已更新，日 K 沿用上次收到的同日資料`
      : (pendingIndexCandleDay(value.symbol, timeframe, bars.at(-1)?.time, quote) ||
          usStockCandleGap(value.symbol, timeframe, bars.at(-1)?.time, quote)) ? `${archiveSource(dailyArchive.incomplete)} · 尚未收到報價日的有效日 K`
      : value.source?.includes(TWSE_MIS_SOURCE) ? `${archiveSource(dailyArchive.incomplete)} · 缺少交易日由 Yahoo／MIS 補上`
      : `${archiveSource(dailyArchive.incomplete)} · 今日與缺少交易日由 Yahoo 延遲報價補上`,
    archive: { ...dailyArchive, status: merged.splitMismatch ? 'split' : 'live' } };
  const period = archivePeriod(base, value.symbol, timeframe);
  // Keep optional pre-archive weekly/monthly history unless its adjustment basis changed.
  if (!merged.splitMismatch && (timeframe === '1W' || timeframe === '1M'))
    period.bars = [...current.bars.filter(bar => bar.time < period.bars[0]!.time), ...period.bars];
  return applyLiveQuoteMetadata(period, quote, value.source);
}
