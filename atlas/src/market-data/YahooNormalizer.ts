import { usVolumeInstrument, yahooDailyVolumeReceipt, yahooVolumeReceipt } from './volumeForecastFeed';
import { usGridStart, usGridMinutes } from './usIntradayGrid';
import { YAHOO_SOURCE } from './YahooSource';
import { foreignIndexDailyDate, foreignIndexPrintDate, observeIndex, indexZone, type IndexObservation } from './foreignIndex';
import { z } from 'zod';
import {
  normalizeSymbol,
  type BarNormalization,
  type YahooVolumeBound,
  type Bar,
  type BarResult,
  type CorporateEvent,
  type CorporateEventsResult,
  type Timeframe,
  type Quote,
  getMarketProfile,
  calendarPeriodStart,
  isSessionCloseObservation,
  SESSION_CLOSE_SOURCE_QUALIFIER,
} from './MarketDataProvider';
import { calendarDate, marketDateTime, sessionDate, TAIWAN_INDEX_EXCHANGES, US_SYMBOL_REGEX, US_VOLUME_INDICES, type MarketProfile } from './MarketProfile';
import { marketCalendar, type CalendarSession, type MarketCalendarStore } from './MarketCalendar';
import { isTaiwanNativeInterval, isTaiwanIntervalStamp } from './taiwanIntradayClock';
import { isQuarantinedBar, validKline } from './KlineIntegrity';
// Keep malformed cells distinct from missing ones so normalization can reject
// their row without treating an invalid close or volume as a Yahoo null.
const prices = z.array(z.number().finite().nullable().catch(NaN));
const dividendSchema = z.object({
  amount: z.number().finite(),
  date: z.number().int().positive(),
  currency: z.string().optional(),
});
const splitSchema = z.object({
  date: z.number().int().positive(),
  numerator: z.number().finite().positive(),
  denominator: z.number().finite().positive(),
});
const responseSchema = z.object({
  chart: z.object({
    result: z
      .array(
        z.object({
          meta: z.object({
            symbol: z.string(),
            currency: z.string().optional(),
            exchangeName: z.string().optional(),
            exchangeTimezoneName: z.string().optional(),
            currentTradingPeriod: z.object({ regular: z.object({ start: z.number().int().positive().max(8.64e12), end: z.number().int().positive().max(8.64e12) }) }).optional().catch(undefined),
            instrumentType: z.string().optional().catch(undefined),
            dataGranularity: z.string().optional().catch(undefined),
            regularMarketVolume: z.number().int().positive().safe().optional().catch(undefined),
            regularMarketPrice: z.number().finite().positive().optional(),
            regularMarketTime: z.number().int().positive().optional(),
            chartPreviousClose: z.number().finite().positive().optional().catch(undefined),
            atlasLiveSource: z.literal('twse-mis').optional().catch(undefined),
            atlasOhlcSource: z.literal('twse-mis').optional().catch(undefined),
            atlasFiveMinuteVolumeConflicts: z.array(z.object({ session: z.number().int().positive(),
              suspectAt: z.number().int().positive().nullable() })).optional().catch(undefined),
            // Older opt-in Edge versions used null volumes and separate legacy annotations.
            atlasFiveMinuteVolumes: z.array(z.object({ session: z.number().int().positive(), restored: z.number().int().nonnegative(),
              unknown: z.number().int().nonnegative() })).optional().catch(undefined),
            atlasHistoryUnavailable: z.boolean().optional().catch(undefined),
            atlasIntradayFill: z.unknown().optional(),
            // Optional extended metadata must never invalidate regular-session bars.
            preMarketPrice: z.number().finite().positive().optional().catch(undefined),
            preMarketTime: z.number().int().positive().optional().catch(undefined),
            postMarketPrice: z.number().finite().positive().optional().catch(undefined),
            postMarketTime: z.number().int().positive().optional().catch(undefined),
          }).optional(),
          timestamp: z.array(z.number().int().positive()),
          indicators: z.object({
            quote: z.array(
              z.object({
                open: prices,
                high: prices,
                low: prices,
                close: prices,
                volume: prices.optional(),
              }),
            ),
          }),
        }),
      )
      .nullable(),
  }),
});
type YahooChartResult = NonNullable<NonNullable<z.infer<typeof responseSchema>['chart']['result']>[number]>;
const eventsResponseSchema = z.object({
  chart: z.object({
    result: z
      .array(
        z.object({
          events: z
            .object({
              dividends: z.record(z.string(), dividendSchema).optional(),
              splits: z.record(z.string(), splitSchema).optional(),
            })
            .optional(),
          meta: z.object({
            symbol: z.string().optional(),
            currency: z.string().optional(),
            exchangeName: z.string().optional(),
            exchangeTimezoneName: z.string().optional(),
          }).optional(),
        }),
      )
      .nullable(),
  }),
});
export { YAHOO_SOURCE } from './YahooSource';
export const TWSE_MIS_SOURCE = '證交所即時（非官方 API）';
const TODAY_SOURCE = ' · 今日來源：';
const PARTIAL_SOURCE = ' · 今日開高低／量：';

/** Keep the historical provider visible when the shared feed replaces today's bar. */
export function liveDailySource(history: string, quote: Quote, recentSource?: string): string {
  const price = quote.source?.includes(TWSE_MIS_SOURCE), partial = recentSource?.includes(PARTIAL_SOURCE);
  if (quote.market?.market !== 'TW' || (!price && !partial && !history.includes(TODAY_SOURCE) && !history.includes(PARTIAL_SOURCE))) return history;
  const base = history.split(TODAY_SOURCE)[0]!.split(PARTIAL_SOURCE)[0];
  return partial && !price ? `${base}${PARTIAL_SOURCE}${recentSource!.split(PARTIAL_SOURCE)[1]}`
    : `${base}${TODAY_SOURCE}${quote.source ?? 'Yahoo 延遲行情'}`;
}

export function applyLiveQuoteMetadata(result: BarResult, quote?: Quote, recentSource?: string): BarResult {
  return quote ? { ...result, quote, source: liveDailySource(result.source, quote, recentSource),
    dataState: quote.dataState ?? result.dataState,
    delayed: quote.dataState === undefined ? result.delayed : quote.dataState !== 'live' } : result;
}

function nextCalendarPeriodStart(start: number, timeframe: '1W' | '1M', market: MarketProfile): number {
  if (market.market === 'TW') {
    return calendarPeriodStart(start + (timeframe === '1W' ? 8 : 32) * 86400, timeframe, market);
  }
  const date = new Date(start * 1000);
  return timeframe === '1M'
    ? Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 1) / 1000
    : start + 7 * 86400;
}

function maximumTimestamp(times: readonly number[]): number {
  return times.reduce((max, time) => Math.max(max, time), 0);
}

/** Keep the lower-bound rejection; equality can only recover a mark after a complete,
 * exact shared cutoff. The quote's clock by itself does not timestamp the volume. */
function checkUsVolumeBound(meta: YahooChartResult['meta'], bars: readonly Bar[], rawTimes: readonly number[],
  missingVolumeAt: ReadonlySet<number>, asOf: number, market: MarketProfile,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'>): {
    session?: BarResult['yahooVolumeSession']; conflict?: YahooVolumeBound; reconciled?: YahooVolumeBound;
  } {
  if (!meta || market.market !== 'US' || !(US_SYMBOL_REGEX.test(meta.symbol) || US_VOLUME_INDICES.includes(meta.symbol))
    || meta.exchangeTimezoneName !== market.timezone || meta.currency !== 'USD'
    || !(US_VOLUME_INDICES.includes(meta.symbol) ? ['INDEX'] : ['EQUITY', 'ETF']).includes(meta.instrumentType ?? '') || meta.dataGranularity !== '5m') return {};
  const period = meta.currentTradingPeriod?.regular, stamp = meta.regularMarketTime, cap = meta.regularMarketVolume;
  if (!period) return {};
  const date = sessionDate(period.start, market);
  const official = calendar.sessionForDate('US', date);
  const opening = official?.open ?? marketDateTime(date, market.sessionOpenMinutes, market);
  if (official === null || period.start !== opening || period.end <= opening
    || period.end > marketDateTime(date, market.sessionCloseMinutes, market)) return {};
  const session = { date, start: opening, end: Math.min(period.end, official?.close ?? period.end) };
  if (!stamp || cap === undefined || stamp > asOf || stamp < session.start || stamp > session.end)
    return { session };
  const witness = { symbol: meta.symbol, date, start: period.start, asOf: stamp, shares: cap };
  let completedShares = 0, count = 0;
  let complete = stamp > period.start && (stamp - period.start) % 300 === 0;
  const timestamps = new Set<number>();
  for (const t of rawTimes) {
    if (t < session.start || t >= session.end || t + 300 > asOf) continue;
    // A bucket starting inside but ending outside this session cannot prove the prefix.
    if (t + 300 > session.end) { complete = false; continue; }
    if (timestamps.has(t) || t + 300 > stamp || (t - period.start) % 300 !== 0) complete = false;
    timestamps.add(t);
  }
  for (const bar of bars) {
    if (bar.time < period.start || bar.time + 300 > stamp || (bar.time - period.start) % 300 !== 0
      || !Number.isSafeInteger(bar.volume) || bar.volume < 0) continue;
    if (missingVolumeAt.has(bar.time) || bar.volumeUnknown) complete = false;
    completedShares += bar.volume;
    count++;
    if (completedShares > cap) return { session, conflict: witness };
  }
  return complete && count === (stamp - period.start) / 300 && completedShares === cap
    ? { session, reconciled: witness } : { session };
}

type Calendar = Pick<MarketCalendarStore, 'sessionForDate'>;
type ChartMeta = YahooChartResult['meta'];

/** Only identified NY-listed equities/ETFs use these rules. A calendar null means a known
 * closed day, not permission to apply today's Yahoo session to a different date. */
function usStockSessions(meta: ChartMeta, symbol: string | undefined, market: MarketProfile, calendar: Calendar) {
  if (market.market !== 'US' || !symbol || !US_SYMBOL_REGEX.test(symbol) || meta?.symbol !== symbol ||
      meta.currency !== 'USD' || meta.exchangeTimezoneName !== market.timezone ||
      (meta.instrumentType !== 'EQUITY' && meta.instrumentType !== 'ETF')) return;
  const sessions = new Map<string, CalendarSession | null | undefined>();
  return (time: number) => {
    const date = sessionDate(time, market);
    if (!sessions.has(date)) {
      let session = calendar.sessionForDate('US', date);
      if (session === undefined && meta.currentTradingPeriod) {
        const { start, end } = meta.currentTradingPeriod.regular;
        const normalClose = marketDateTime(date, market.sessionCloseMinutes, market);
        if (start === marketDateTime(date, market.sessionOpenMinutes, market) && start < end && end <= normalClose)
          session = { open: start, close: end, earlyClose: end < normalClose };
      }
      sessions.set(date, session);
    }
    return sessions.get(date);
  };
}

function sourceBar(result: YahooChartResult, i: number): Bar | undefined {
  const q = result.indicators.quote[0];
  if (!q) return;
  const open = q.open[i], high = q.high[i], low = q.low[i], close = q.close[i], volume = q.volume?.[i];
  if (open == null || high == null || low == null || close == null) return;
  const bar = { time: result.timestamp[i], open, high, low, close, volume: volume ?? 0,
    ...(volume == null ? { volumeUnknown: true as const } : {}) };
  return validKline(bar) ? bar : undefined;
}

/** An early session can end halfway through the final hourly bucket. A separate native
 * 30m read may supply precisely that bucket, never an estimate or a shifted 13:00 row. */
export async function normalizeYahooHourlyResponse(raw: unknown, asOf: number, symbol: string,
  loadHalfHour: () => Promise<unknown>, calendar: Calendar = marketCalendar): Promise<BarResult> {
  if (!Number.isFinite(asOf) || asOf <= 0) throw new Error('Invalid Yahoo retrieval time');
  const result = responseSchema.parse(raw).chart.result?.[0];
  const lookup = usStockSessions(result?.meta, symbol, getMarketProfile(symbol), calendar);
  const targets = new Set<number>(), recovered: Bar[] = [];
  if (result && lookup && ['60m', '1h'].includes(result.meta?.dataGranularity ?? '')) {
    const present = new Set<number>();
    for (let i = 0; i < result.timestamp.length; i++) {
      const time = result.timestamp[i], session = lookup(time);
      if (!session?.earlyClose || asOf < session.close || (session.close - session.open) % 3600 !== 1800 ||
          time < session.open || time > session.close) continue;
      const last = session.close - 1800;
      // Every transport supplies 30m with range=1mo, while 60m covers 3mo.
      // Never issue an impossible supplementary read for an older gap.
      if (asOf - last <= 32 * 86400 && !isQuarantinedBar(symbol, last, '1H')) targets.add(last);
      if (time === last && sourceBar(result, i)) present.add(last);
    }
    for (const time of present) targets.delete(time);
  }
  if (targets.size) {
    try {
      const half = responseSchema.parse(await loadHalfHour()).chart.result?.[0];
      if (half && half.meta?.dataGranularity === '30m' && half.meta.symbol === symbol &&
          half.meta.currency === result?.meta?.currency && half.meta.exchangeTimezoneName === result?.meta?.exchangeTimezoneName &&
          half.meta.instrumentType === result?.meta?.instrumentType) {
        for (const time of targets) {
          const i = half.timestamp.indexOf(time);
          if (i < 0 || half.timestamp.lastIndexOf(time) !== i || isQuarantinedBar(symbol, time, '30m')) continue;
          const bar = sourceBar(half, i);
          if (bar) recovered.push(bar);
        }
      }
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') throw error;
      // Optional, unavailable or unverifiable: retain the valid native hours, leave a gap.
    }
  }
  return normalizeParsed(result, asOf, '1H', symbol, calendar, recovered);
}

/** Unofficial response structure stays entirely inside the provider boundary. */
export function normalizeYahooResponse(raw: unknown, asOf = Date.now() / 1000, timeframe?: Timeframe, expectedSymbol?: string,
  calendar: Pick<MarketCalendarStore, 'sessionForDate'> = marketCalendar): BarResult {
  return normalizeParsed(responseSchema.parse(raw).chart.result?.[0], asOf, timeframe, expectedSymbol, calendar);
}

function normalizeParsed(result: YahooChartResult | undefined, asOf: number, timeframe: Timeframe | undefined,
  expectedSymbol: string | undefined, calendar: Calendar, recovered: readonly Bar[] = []): BarResult {
  if (!Number.isFinite(asOf) || asOf <= 0) throw new Error('Invalid Yahoo retrieval time');
  const q = result?.indicators.quote[0];
  if (!result || !q) throw new Error('No data');
  const canonicalSymbol = expectedSymbol ? normalizeSymbol(expectedSymbol) : result.meta?.symbol ? normalizeSymbol(result.meta.symbol) : undefined;
  if (expectedSymbol && result.meta?.symbol !== canonicalSymbol) throw new Error('Yahoo response symbol mismatch');
  const market = getMarketProfile(canonicalSymbol);
  if (market.market === 'TW') {
    if (result.meta?.currency !== market.currency) throw new Error('Yahoo Taiwan response requires TWD currency metadata');
    if (result.meta?.exchangeTimezoneName !== market.timezone) throw new Error('Yahoo Taiwan response requires Asia/Taipei timezone metadata');
  } else if (!indexZone(canonicalSymbol) && result.meta?.currency && result.meta.currency !== market.currency) {
    throw new Error('Only USD market data is supported');
  }
  const indexIntraday = (canonicalSymbol === '^TWII' || canonicalSymbol === '^TWOII') &&
    !!timeframe && ['5m','15m','30m','1H'].includes(timeframe);
  const lookup = usGridMinutes(timeframe) ? usStockSessions(result.meta, canonicalSymbol, market, calendar) : undefined;
  const byTime = new Map<number, Bar>();
  const missingVolumeAt = new Set<number>();
  const volumeChecks = timeframe === '5m' && market.market === 'TW' ? result.meta?.atlasFiveMinuteVolumes ?? [] : [];
  const conflictDates = new Set(volumeChecks.map(check => calendarDate(check.session, market)));
  const checks = timeframe === '5m' && market.market === 'TW' ? result.meta?.atlasFiveMinuteVolumeConflicts ?? [] : [];
  const suspectTimes = new Set(checks.flatMap(c => c.suspectAt !== null && calendarDate(c.suspectAt, market) === calendarDate(c.session, market)
    ? [c.suspectAt] : []));
  const volumeConflictDates = [...new Set(checks.map(c => calendarDate(c.session, market)))];
  const periodStarts = new Map<number, number>();
  if (timeframe === '1W' || timeframe === '1M') {
    for (const time of result.timestamp) {
      const period = calendarPeriodStart(time, timeframe, market);
      periodStarts.set(period, Math.min(time, periodStarts.get(period) ?? Infinity));
    }
  }
  const sessionCloseEligibility = new Map<number, boolean>();
  const explicitlyZeroVolume = new Set<number>();
  const canMarkSessionClose = market.market === 'TW' &&
    ['5m', '15m', '30m', '1H', '4H'].includes(timeframe ?? '');
  // A timestamp explicitly identified as an extended trade cannot also be
  // the regular close, even when the two prices happen to match.
  const extendedStamp = (stamp: number) => timeframe === '1D' && market.market === 'US' &&
    !!canonicalSymbol && US_SYMBOL_REGEX.test(canonicalSymbol) &&
    (stamp === result.meta?.postMarketTime || stamp === result.meta?.preMarketTime);
  function canRecoverDailySession(rowTime: number, printTime: number): boolean {
    if (extendedStamp(printTime)) return false;
    const zone = indexZone(canonicalSymbol);
    if (!zone) return calendarDate(printTime, market) === calendarDate(rowTime, market);
    if (!canonicalSymbol || result?.meta?.exchangeTimezoneName !== zone) return false;
    // A bar can be a native session instant or a UTC date label; the quote is always an instant.
    const barDate = foreignIndexDailyDate(canonicalSymbol, rowTime);
    return barDate !== null && barDate === foreignIndexPrintDate(canonicalSymbol, { asOf: printTime });
  }
  const latestDailyTime = timeframe === '1D' ? maximumTimestamp(result.timestamp) : 0;
  let latestDailyIndex = -1;
  if (timeframe === '1D') {
    for (let i = 0; i < result.timestamp.length; i++) {
      if (result.timestamp[i] === latestDailyTime) latestDailyIndex = i;
    }
  }
  let healedDailyClose: BarNormalization['healedDailyClose'];
  let liveBarBounds: BarNormalization['liveBarBounds'];
  let firstInvalidTime: number | undefined;
  for (let i = 0; i < result.timestamp.length; i++) {
    if (canonicalSymbol && isQuarantinedBar(canonicalSymbol, result.timestamp[i]!, timeframe)) continue;
    const open = q.open[i],
      high = q.high[i],
      low = q.low[i],
      sourceClose = q.close[i],
      rawVolume = q.volume?.[i];
    let close = sourceClose;
    if (
      timeframe === '1D' &&
      i === latestDailyIndex &&
      sourceClose === null &&
      open != null &&
      high != null &&
      low != null &&
      typeof rawVolume === 'number' &&
      Number.isFinite(rawVolume) &&
      rawVolume >= 0
    ) {
      const metaTime = result.meta?.regularMarketTime,
        metaPrice = result.meta?.regularMarketPrice,
        rowTime = result.timestamp[i];
      if (
        metaTime !== undefined &&
        metaPrice !== undefined &&
        Number.isFinite(metaPrice) &&
        metaPrice > 0 &&
        metaTime >= rowTime &&
        metaTime <= asOf + 300 &&
        canRecoverDailySession(rowTime, metaTime) &&
        Number.isFinite(open) &&
        Number.isFinite(high) &&
        Number.isFinite(low) &&
        open >= 0 &&
        high >= Math.max(open, metaPrice) &&
        low <= Math.min(open, metaPrice)
      ) {
        close = metaPrice;
        healedDailyClose = {
          method: 'validated-regular-market-price',
          time: rowTime,
          quoteAsOf: metaTime,
        };
      }
    }
    if (open == null || high == null || low == null || close == null) continue;
    // Keep the normalized Bar shape stable: Yahoo omits volume in some intervals,
    // and this prototype retains its established zero fallback for that field.
    const volume = q.volume?.[i] ?? 0;
    let rowHigh = high,
      rowLow = low;
    // Right after the open Yahoo's still-forming daily row already carries the live price while its
    // high/low lag behind (e.g. close 100.7 above high 100.5). Only that row of the live session is
    // widened to its own open/close; any other inconsistent row is discarded.
    if (
      timeframe === '1D' &&
      i === latestDailyIndex &&
      open > 0 &&
      close > 0 &&
      (rowHigh < Math.max(open, close) || rowLow > Math.min(open, close))
    ) {
      const metaTime = result.meta?.regularMarketTime,
        rowTime = result.timestamp[i]!;
      if (
        metaTime !== undefined &&
        metaTime >= rowTime &&
        metaTime <= asOf + 300 &&
        canRecoverDailySession(rowTime, metaTime)
      ) {
        rowHigh = Math.max(rowHigh, open, close);
        rowLow = Math.min(rowLow, open, close);
        liveBarBounds = { method: 'live-session-open-close', time: rowTime, quoteAsOf: metaTime };
      }
    }
    const originalTime = result.timestamp[i];
    if (isTaiwanNativeInterval(market, timeframe) && !isTaiwanIntervalStamp(originalTime, timeframe, market)) continue;
    if (!validKline({ time: originalTime, open, high: rowHigh, low: rowLow, close, volume })) {
      firstInvalidTime ??= originalTime;
      // Do not publish healing provenance for a row that was discarded.
      if (healedDailyClose?.time === originalTime) healedDailyClose = undefined;
      if (liveBarBounds?.time === originalTime) liveBarBounds = undefined;
      continue;
    }
    const time = timeframe === '1M' || timeframe === '1W' ? calendarPeriodStart(originalTime, timeframe, market) : originalTime;
    // Native weekly/monthly responses append a latest-session row after the
    // aggregate. If the aggregate is invalid, never present the appended
    // single session as the whole period.
    if ((periodStarts.get(time) ?? originalTime) < originalTime) continue;
    // Interval timestamps are starts. A zero-share row at/after a verified close is not
    // a regular candle, even when Yahoo has updated its OHLC with after-hours prices.
    const session = rawVolume === 0 ? lookup?.(time) : undefined;
    if (session && time >= session.close) continue;
    // US 5m timestamps mark the start of the interval. A flat zero-share
    // snapshot at/after the regular close is not another five-minute candle.
    if (session === undefined && timeframe === '5m' && market.market === 'US' && canonicalSymbol && US_SYMBOL_REGEX.test(canonicalSymbol)
      && result.meta?.exchangeTimezoneName === market.timezone && rawVolume === 0
      && open === close && rowHigh === close && rowLow === close) {
      const day = sessionDate(time, market);
      const closeAt = marketDateTime(day, market.sessionCloseMinutes, market);
      const regular = result.meta.currentTradingPeriod?.regular;
      const early = regular && regular.start === marketDateTime(day, market.sessionOpenMinutes, market)
        && regular.end === regular.start + 210 * 60;
      if (time >= (early ? regular.end : closeAt)) continue;
    }
    if (q.volume?.[i] == null || indexIntraday && rawVolume === 0) missingVolumeAt.add(time); else missingVolumeAt.delete(time);
    if (rawVolume === 0) explicitlyZeroVolume.add(time); else explicitlyZeroVolume.delete(time);
    byTime.set(time, {
      time,
      open,
      high: rowHigh,
      low: rowLow,
      close,
      volume,
      ...(rawVolume != null && suspectTimes.has(time) ? { volumeSuspect: true as const } : {}),
      ...(indexIntraday && !rawVolume || rawVolume == null && (lookup || (conflictDates.size && conflictDates.has(calendarDate(time, market))))
        ? { volumeUnknown: true as const } : {}),
    });
    sessionCloseEligibility.set(
      time,
      canMarkSessionClose && rawVolume === 0 && isSessionCloseObservation({ time, open, high, low, close, volume }, market),
    );
  }
  for (const bar of recovered) {
    if (byTime.has(bar.time)) continue;
    byTime.set(bar.time, bar);
    if (bar.volumeUnknown) missingVolumeAt.add(bar.time);
  }
  const bars = [...byTime.values()].sort((a, b) => a.time - b.time);
  if (!bars.length) throw new Error(firstInvalidTime === undefined ? 'No valid bars' : `Invalid Yahoo OHLCV values at ${firstInvalidTime}`);
  const meta = result.meta;
  let intradayQuoteObservation: BarResult['intradayQuoteObservation'];
  const intervalMinutes = usGridMinutes(timeframe);
  if (intervalMinutes && market.market === 'US' && canonicalSymbol && US_SYMBOL_REGEX.test(canonicalSymbol)
    && meta?.exchangeTimezoneName === market.timezone && bars.length > 1) {
    const tail = bars.at(-1)!;
    // Yahoo sometimes appends the exact quote as a no-trade row between interval starts.
    // Never infer this from a missing volume, an off-grid stamp alone, or a rounded price match.
    const grid = usGridStart(tail.time, timeframe);
    const native = meta.dataGranularity;
    const matchingInterval = native === intervalMinutes + 'm' || (timeframe === '1H' && native === '1h');
    if ((matchingInterval || (!native && timeframe === '5m')) && grid !== tail.time && explicitlyZeroVolume.has(tail.time)
      && tail.time === meta.regularMarketTime && meta.regularMarketPrice !== undefined
      // Yahoo's raw OHLC may carry the exact float32 expansion of the metadata price.
      && (tail.close === meta.regularMarketPrice || tail.close === Math.fround(meta.regularMarketPrice))
      && tail.open === tail.close && tail.high === tail.close && tail.low === tail.close
      && tail.time <= asOf && asOf - tail.time <= 1800) {
      const day = sessionDate(tail.time, market);
      const open = marketDateTime(day, market.sessionOpenMinutes, market);
      const close = marketDateTime(day, market.sessionCloseMinutes, market);
      const regular = meta.currentTradingPeriod?.regular;
      // Without a matching source session the longer intervals stay unconfirmed.
      // For older 5m payloads keep the established no-schedule fallback.
      const inSourceSession = regular ? regular.start === open && regular.end > open && regular.end <= close && tail.time < regular.end : timeframe === '5m';
      if (inSourceSession && tail.time >= open && tail.time < close && day === sessionDate(asOf, market)
        && bars.at(-2)!.time === grid) {
        intradayQuoteObservation = { time: tail.time, price: meta.regularMarketPrice };
        bars.pop();
        missingVolumeAt.delete(tail.time);
      }
    }
  }
  const { session: usVolumeSession, conflict: usConflict, reconciled: usReconciled } = timeframe === '5m'
    ? checkUsVolumeBound(meta, bars, result.timestamp, missingVolumeAt, asOf, market, calendar) : {};
  if (usConflict) volumeConflictDates.push(usConflict.date);
  const sessionCloseObservations = bars
    .filter(bar => sessionCloseEligibility.get(bar.time))
    .map(bar => bar.time);
  // Yahoo's quote OHLC is already split-adjusted. adjclose also includes dividend
  // adjustment and is intentionally not used. Never divide by events.splits again.
  const verifiedBasis = !!meta;
  const observed: IndexObservation | undefined = meta && canonicalSymbol ? observeIndex(canonicalSymbol, meta, asOf) : undefined;
  if (observed && timeframe === '1D' && canonicalSymbol === '^AXJO' && meta?.symbol === canonicalSymbol &&
      meta.dataGranularity === '1d' && meta.instrumentType === 'INDEX' && meta.currency === 'AUD' &&
      meta.exchangeTimezoneName === indexZone(canonicalSymbol)) {
    // The existing Edge #224 path marks days rebuilt from 5m data.
    // Keep those chart bars visible where appropriate, but not as native proof.
    const upstreamFills = z.array(z.iso.date()).safeParse(meta.atlasIntradayFill === undefined ? [] : meta.atlasIntradayFill);
    const filled = new Set(upstreamFills.success ? upstreamFills.data : []);
    const rawDates = new Map<number, string>();
    const counts = new Map<string, number>();
    // Count even raw siblings that normalization drops or deduplicates.
    for (const stamp of result.timestamp) {
      const day = foreignIndexDailyDate(canonicalSymbol, stamp);
      if (!day) continue;
      rawDates.set(stamp, day);
      counts.set(day, (counts.get(day) ?? 0) + 1);
    }
    const rawDailyTimes = bars.filter(bar => {
      const day = rawDates.get(bar.time);
      return upstreamFills.success && day !== undefined && !filled.has(day) && counts.get(day) === 1 &&
        bar.time !== healedDailyClose?.time && bar.time !== liveBarBounds?.time;
    }).map(bar => bar.time);
    observed.sydneyCashIndex = { price: meta.regularMarketPrice, rawDailyTimes };
  }
  const provenance = observed ? { indexObservation: observed } : {};
  const latest = bars.at(-1)!;
  const metaTime = meta?.regularMarketTime;
  const metaPrice = meta?.regularMarketPrice;
  const useMeta = !!metaTime && !!metaPrice && !extendedStamp(metaTime) && metaTime >= latest.time && metaTime <= asOf + 300;
  const quoteTime = useMeta ? metaTime : latest.time;
  const quotePrice = useMeta ? metaPrice : latest.close;
  const sameDay = calendarDate(quoteTime, market) === calendarDate(latest.time, market);
  const mis = market.market === 'TW' && timeframe === '1D' && meta?.atlasLiveSource === 'twse-mis'
    && useMeta && sameDay && calendarDate(quoteTime, market) === calendarDate(asOf, market);
  const dataState = mis ? 'live' as const : 'delayed' as const;
  // Foreign-index daily rows and quote prints are native exchange timestamps. A Sydney
  // summer opening row is still on the previous UTC date; it is not yesterday’s close.
  const zone = timeframe === '1D' ? indexZone(canonicalSymbol) : undefined;
  let previous = mis && meta?.chartPreviousClose ? meta.chartPreviousClose : sameDay ? bars.at(-2)?.close : latest.close;
  if (timeframe === '1D' && canonicalSymbol && Object.hasOwn(TAIWAN_INDEX_EXCHANGES, canonicalSymbol)) {
    const quoteDay = calendarDate(quoteTime, market);
    // An MIS packet can include a previous-close estimate; prefer the actual
    // last completed trading day's normalized daily row when available.
    previous = bars.filter(bar => calendarDate(bar.time, market) < quoteDay).at(-1)?.close
      ?? meta?.chartPreviousClose;
  }
  if (zone && meta?.exchangeTimezoneName === zone) {
    const venueDate = new Intl.DateTimeFormat('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' });
    const printDate = venueDate.format(quoteTime * 1000);
    // A separate same-session snapshot may follow the opening row. Neither is a prior close.
    previous = undefined;
    for (let i = bars.length - 1; i >= 0; i--) {
      const bar = bars[i]!;
      if (venueDate.format(bar.time * 1000) !== printDate) { previous = bar.close; break; }
    }
  }
  // Do not treat the fallback daily bucket timestamp or a close healed from
  // this same metadata as independent proof of the regular-session price.
  const regularSessionPrint = useMeta && (market.market === 'US' && meta?.currency === 'USD'
    || market.market === 'TW' && meta?.currency === 'TWD')
    && meta.exchangeTimezoneName === market.timezone && metaTime <= asOf && !healedDailyClose
    && sessionDate(metaTime, market) === sessionDate(latest.time, market)
    && Math.abs(latest.close - metaPrice) < 0.005 ? { price: metaPrice, asOf: metaTime } : undefined;
  const quote = meta && timeframe === '1D' && previous && previous > 0 ? {
    ...(observed ? { indexObservation: { ...observed, asOf: useMeta ? observed.asOf : undefined } } : {}),
    symbol: canonicalSymbol ?? normalizeSymbol(meta.symbol), price: quotePrice, change: quotePrice - previous,
    changePercent: (quotePrice / previous - 1) * 100, asOf: quoteTime,
    source: mis ? TWSE_MIS_SOURCE : YAHOO_SOURCE, dataState, retrievedAt: asOf, cacheStatus: 'fresh' as const,
    market,
    ...(market.market === 'TW' && /^\d{4,6}[A-Z]?\.TW(?:O)?$/.test(canonicalSymbol ?? '') && !useMeta ? { dailyBucketTime: true as const } : {}),
    ...(regularSessionPrint ? { regularSessionPrint } : {}),
    ...(market.market === 'US' ? { extended: Object.fromEntries((['pre', 'post'] as const).flatMap(mode => {
      const price = mode === 'pre' ? meta.preMarketPrice : meta.postMarketPrice;
      const time = mode === 'pre' ? meta.preMarketTime : meta.postMarketTime;
      return price && time && time <= asOf + 300 ? [[mode, { price, asOf: time }]] : [];
    })) } : {}),
  } : undefined;
  sessionCloseObservations.sort((a, b) => a - b);
  const hasSessionCloseObservations = sessionCloseObservations.length > 0;
  // Currency on MarketProfile is inferred when Yahoo omits it. Carry proof
  // separately without changing any existing provider acceptance rules.
  const yahooRegular5mIdentity = timeframe === '5m' && market.market === 'US' && expectedSymbol
    && canonicalSymbol && meta?.symbol === canonicalSymbol && meta.currency === 'USD'
    && meta.exchangeTimezoneName === 'America/New_York'
    && (meta.instrumentType === 'EQUITY' || meta.instrumentType === 'ETF' || usVolumeInstrument(canonicalSymbol, meta.instrumentType))
    ? { symbol: canonicalSymbol, currency: meta.currency, timezone: meta.exchangeTimezoneName } as const : undefined;
  const historySource = meta?.atlasHistoryUnavailable && market.market === 'TW' ? '歷史行情暫時無法取得' : YAHOO_SOURCE;
  const source = mis ? `${historySource}${TODAY_SOURCE}${TWSE_MIS_SOURCE}`
    : meta?.atlasOhlcSource === 'twse-mis' && market.market === 'TW' ? `${historySource}${PARTIAL_SOURCE}${TWSE_MIS_SOURCE}；成交價沿用 Yahoo` : historySource;
  const nativeVolumeReceipt = yahooRegular5mIdentity ? yahooVolumeReceipt(yahooRegular5mIdentity.symbol, meta, result.timestamp, q,
    bars, asOf, usVolumeSession, usReconciled) : undefined;
  const nativeDailyVolumeReceipt = timeframe === '1D' && canonicalSymbol && expectedSymbol
    ? yahooDailyVolumeReceipt(canonicalSymbol, meta, result.timestamp, q, bars, asOf) : undefined;
  return {
    bars,
    ...provenance,
    ...(nativeDailyVolumeReceipt ? { nativeDailyVolumeReceipt } : {}),
    ...(nativeVolumeReceipt ? { nativeVolumeReceipt } : {}),
    ...(usVolumeSession ? { yahooVolumeSession: usVolumeSession } : {}),
    ...(usConflict ? { yahooVolumeBounds: [usConflict] } : {}),
    ...(usReconciled ? { yahooVolumeReconciled: usReconciled } : {}),
    ...(volumeConflictDates.length ? { volumeConflictDates } : {}),
    ...(missingVolumeAt.size ? { missingVolumeAt: [...missingVolumeAt] } : {}),
    source: [source, ...(hasSessionCloseObservations ? [SESSION_CLOSE_SOURCE_QUALIFIER] : []),
      ...(usConflict ? [`${usConflict.date} 已完成分 K 量超過 Yahoo 同場累計，保留原量，不計該日同時間量比`] : []),
      ...checks.map(c => `${calendarDate(c.session, market)} ${c.suspectAt === null
        ? '分 K 量與同場累計不符；無法定位單一量柱' : new Date(c.suspectAt * 1000).toLocaleTimeString('en-GB', { timeZone: 'Asia/Taipei', hour: '2-digit', minute: '2-digit' }) + ' 量柱與同場累計量不符，疑似來源異常'}，保留原量，不計該日同時間量比`),
      ...volumeChecks.map(volumeCheck => `${calendarDate(volumeCheck.session, market)} 分 K 量與全場累計不符：${volumeCheck.restored} 根以分鐘量重算，${volumeCheck.unknown} 根量待查`)].join(' · '),
    session: 'regular',
    delayed: !mis,
    adjusted: verifiedBasis,
    priceBasis: verifiedBasis ? 'split-adjusted' : 'unknown',
    ...(quote ? { quote } : {}),
    ...(healedDailyClose || liveBarBounds
      ? { normalization: { ...(healedDailyClose ? { healedDailyClose } : {}), ...(liveBarBounds ? { liveBarBounds } : {}) } }
      : {}),
    asOf,
    latestBarAt: bars.at(-1)!.time,
    dataState,
    cacheStatus: 'fresh',
    market,
    ...(hasSessionCloseObservations ? { sessionCloseObservations } : {}),
    ...(intradayQuoteObservation ? { intradayQuoteObservation } : {}),
    ...(yahooRegular5mIdentity ? { yahooRegular5mIdentity } : {}),
  };
}

interface VerifiedCurrentMeta {
  time: number;
  price: number;
  latestRowTime: number;
}

function verifyCurrentMeta(
  result: YahooChartResult,
  expectedSymbol: string,
  asOf: number,
  label: 'native' | 'daily',
  market: MarketProfile,
): VerifiedCurrentMeta {
  const meta = result.meta;
  if (!meta || meta.symbol !== expectedSymbol) throw new Error(`Yahoo ${label} response symbol mismatch`);
  if (indexZone(expectedSymbol) ? !/^[A-Z]{3}$/.test(meta.currency ?? '') : meta.currency !== market.currency) throw new Error(`Yahoo current-period data requires ${market.currency} currency metadata`);
  if (market.market === 'TW' && meta.exchangeTimezoneName !== market.timezone) throw new Error('Yahoo current-period data requires Asia/Taipei timezone metadata');
  const time = meta.regularMarketTime,
    price = meta.regularMarketPrice,
    latestRowTime = maximumTimestamp(result.timestamp);
  if (!result.timestamp.length || time === undefined || price === undefined) {
    throw new Error(`Yahoo ${label} response is missing verified market metadata`);
  }
  if (
    !Number.isFinite(time) ||
    !Number.isFinite(price) ||
    price <= 0 ||
    time < latestRowTime ||
    time > asOf + 300 ||
    (label === 'daily' && calendarDate(time, market) !== calendarDate(latestRowTime, market))
  ) {
    throw new Error(`Yahoo ${label} market metadata is stale or inconsistent`);
  }
  return { time, price, latestRowTime };
}

/**
 * Rebuild only the current calendar week/month from validated daily OHLCV.
 * Older native Yahoo aggregates retain their original prices and volumes.
 */
export function normalizeYahooCalendarResponse(
  rawNative: unknown,
  rawDaily: unknown,
  asOf: number,
  timeframe: '1W' | '1M',
  expectedSymbol: string,
): BarResult {
  if (!Number.isFinite(asOf) || asOf <= 0) throw new Error('Invalid Yahoo retrieval time');
  const symbol = normalizeSymbol(expectedSymbol);
  const nativeResult = responseSchema.parse(rawNative).chart.result?.[0];
  const dailyResult = responseSchema.parse(rawDaily).chart.result?.[0];
  if (!nativeResult || !dailyResult) throw new Error('No data for Yahoo current-period normalization');

  const native = normalizeYahooResponse(rawNative, asOf, timeframe, symbol);
  const daily = normalizeYahooResponse(rawDaily, asOf, '1D', symbol);
  const market = native.market ?? getMarketProfile(symbol);
  if (native.priceBasis !== 'split-adjusted' || daily.priceBasis !== 'split-adjusted') {
    throw new Error('Yahoo current-period data requires verified split-adjusted prices');
  }
  if (indexZone(symbol) && nativeResult.meta?.currency !== dailyResult.meta?.currency) throw new Error('Index source currencies disagree');
  const nativeMeta = verifyCurrentMeta(nativeResult, symbol, asOf, 'native', market);
  const dailyMeta = verifyCurrentMeta(dailyResult, symbol, asOf, 'daily', market);
  if (dailyMeta.time < nativeMeta.time) {
    throw new Error('Yahoo daily metadata is older than the native period response');
  }
  if (dailyMeta.time === nativeMeta.time && Math.abs(dailyMeta.price - nativeMeta.price) > 0.01) {
    throw new Error('Yahoo daily and native quotes disagree at the same market time');
  }
  if (calendarDate(dailyMeta.latestRowTime, market) !== calendarDate(dailyMeta.time, market)) {
    throw new Error('Yahoo latest daily row does not match the quote session date');
  }
  const latestDailyBar = daily.bars.at(-1);
  if (
    !latestDailyBar ||
    latestDailyBar.time !== dailyMeta.latestRowTime ||
    Math.abs(latestDailyBar.close - dailyMeta.price) > 0.01
  ) {
    throw new Error('Yahoo latest daily close does not match the verified quote');
  }

  const periodStart = calendarPeriodStart(dailyMeta.time, timeframe, market);
  const periodEnd = nextCalendarPeriodStart(periodStart, timeframe, market);
  const dailyQuote = dailyResult.indicators.quote[0];
  const currentDailyRows = dailyResult.timestamp
    .map((time, index) => ({ time, index }))
    .filter(({ time }) => time >= periodStart && time < periodEnd)
    .sort((a, b) => a.time - b.time);
  if (!currentDailyRows.length || currentDailyRows.at(-1)!.time !== dailyMeta.latestRowTime) {
    throw new Error('Yahoo daily response does not cover the full current period through its latest row');
  }

  const dailyByTime = new Map(daily.bars.map((bar) => [bar.time, bar]));
  const seenSessionDates = new Set<string>();
  const currentBars: Bar[] = [];
  for (const { time, index } of currentDailyRows) {
    const marketDate = calendarDate(time, market);
    if (seenSessionDates.has(marketDate)) {
      throw new Error(market.market === 'TW'
        ? 'Yahoo daily response has duplicate local session dates'
        : 'Yahoo daily response has duplicate UTC session dates');
    }
    seenSessionDates.add(marketDate);

    const open = dailyQuote.open[index],
      sourceClose = dailyQuote.close[index],
      volume = dailyQuote.volume?.[index];
    const normalized = dailyByTime.get(time);
    // The live row's high/low may have been widened to its open/close by the daily normalizer.
    const widened = daily.normalization?.liveBarBounds;
    const live = !!normalized && time === dailyMeta.latestRowTime && widened?.time === time && widened.quoteAsOf === dailyMeta.time;
    const high = live ? normalized!.high : dailyQuote.high[index],
      low = live ? normalized!.low : dailyQuote.low[index];
    let close = sourceClose;
    if (sourceClose === null) {
      const healing = daily.normalization?.healedDailyClose;
      if (
        time !== dailyMeta.latestRowTime ||
        !healing ||
        healing.time !== time ||
        healing.quoteAsOf !== dailyMeta.time ||
        !normalized
      ) {
        throw new Error('Yahoo daily row has an unhealed null close in the current period');
      }
      close = normalized.close;
    }
    if (
      typeof open !== 'number' ||
      typeof high !== 'number' ||
      typeof low !== 'number' ||
      typeof close !== 'number' ||
      typeof volume !== 'number' ||
      ![open, high, low, close, volume].every(Number.isFinite) ||
      open < 0 ||
      high < Math.max(open, close) ||
      low > Math.min(open, close) ||
      volume < 0
    ) {
      throw new Error(`Yahoo daily row has invalid current-period OHLCV at ${time}`);
    }
    if (
      !normalized ||
      normalized.open !== open ||
      normalized.high !== high ||
      normalized.low !== low ||
      normalized.close !== close ||
      normalized.volume !== volume
    ) {
      throw new Error(`Yahoo daily current-period row was not retained at ${time}`);
    }
    currentBars.push({ time, open, high, low, close, volume });
  }

  const firstDaily = currentBars[0];
  const lastDaily = currentBars.at(-1)!;
  const nativeQuote = nativeResult.indicators.quote[0];
  const nativeCurrentRows = nativeResult.timestamp
    .map((time, index) => ({ time, index }))
    .filter(({ time }) => calendarPeriodStart(time, timeframe, market) === periodStart)
    .sort((a, b) => a.time - b.time);
  for (const { time, index } of nativeCurrentRows) {
    if (isQuarantinedBar(symbol, time, timeframe)) continue;
    const { open, high, low, close, volume } = nativeQuote;
    const o = open[index], h = high[index], l = low[index], c = close[index];
    if (o != null && h != null && l != null && c != null && !validKline({ time, open:o, high:h, low:l, close:c, volume: volume?.[index] ?? 0 }))
      throw new Error(`Yahoo native row has invalid current-period OHLCV at ${time}`);
  }
  const nativeBucketSource = nativeCurrentRows[0];
  const nativeCandidate = native.bars.find((bar) => bar.time === periodStart);
  const nativeOpen = nativeBucketSource ? nativeQuote.open[nativeBucketSource.index] : undefined;
  const nativeHigh = nativeBucketSource ? nativeQuote.high[nativeBucketSource.index] : undefined;
  const nativeLow = nativeBucketSource ? nativeQuote.low[nativeBucketSource.index] : undefined;
  const nativeClose = nativeBucketSource ? nativeQuote.close[nativeBucketSource.index] : undefined;
  const hasNativeOpeningAggregate =
    nativeBucketSource !== undefined &&
    calendarDate(nativeBucketSource.time, market) === calendarDate(periodStart, market) &&
    typeof nativeOpen === 'number' &&
    typeof nativeHigh === 'number' &&
    typeof nativeLow === 'number' &&
    typeof nativeClose === 'number' &&
    nativeCandidate !== undefined &&
    nativeCandidate.open === nativeOpen &&
    nativeCandidate.high === nativeHigh &&
    nativeCandidate.low === nativeLow &&
    nativeCandidate.close === nativeClose;
  const nativeBucket = hasNativeOpeningAggregate ? nativeCandidate : undefined;
  if (nativeBucket) {
    if (Math.abs(firstDaily.open - nativeBucket.open) > 0.01) {
      throw new Error('Yahoo daily first open does not match the native current-period open');
    }
  } else if (Math.min(...dailyResult.timestamp) >= periodStart) {
    throw new Error('Yahoo daily history must begin before the period when native aggregate is absent');
  }

  const currentPeriodBar: Bar = {
    time: periodStart,
    open: firstDaily.open,
    high: Math.max(...currentBars.map((bar) => bar.high)),
    low: Math.min(...currentBars.map((bar) => bar.low)),
    close: lastDaily.close,
    volume: currentBars.reduce((sum, bar) => sum + bar.volume, 0),
  };
  if (
    ![currentPeriodBar.open, currentPeriodBar.high, currentPeriodBar.low, currentPeriodBar.close, currentPeriodBar.volume].every(Number.isFinite) ||
    currentPeriodBar.open < 0 ||
    currentPeriodBar.high < Math.max(currentPeriodBar.open, currentPeriodBar.close) ||
    currentPeriodBar.low > Math.min(currentPeriodBar.open, currentPeriodBar.close) ||
    currentPeriodBar.volume < 0
  ) {
    throw new Error('Yahoo daily current-period aggregate is invalid');
  }
  const bars = [
    ...native.bars.filter((bar) => bar.time !== periodStart),
    currentPeriodBar,
  ].sort((a, b) => a.time - b.time);
  const periodLabel = `${calendarDate(firstDaily.time, market)}–${calendarDate(lastDaily.time, market)}, ${currentBars.length} daily bars`;
  const normalization: BarNormalization = {
    ...native.normalization,
    ...daily.normalization,
    currentPeriod: {
      method: 'daily-ohlcv',
      timeframe,
      periodStart,
      firstDailyTime: firstDaily.time,
      lastDailyTime: lastDaily.time,
      dailyCount: currentBars.length,
      quoteAsOf: dailyMeta.time,
      ...(nativeBucket ? { native: nativeBucket } : {}),
    },
  };
  return {
    ...native,
    bars,
    missingVolumeAt: native.missingVolumeAt?.filter(time => time !== periodStart),
    source: `${native.source} · current period derived from daily OHLCV (${periodLabel})`,
    ...(daily.quote ? { quote: daily.quote } : {}),
    normalization,
    latestBarAt: bars.at(-1)!.time,
  };
}

/** Normalize only actual Yahoo corporate-event records; absent records remain a valid empty list. */
export function normalizeYahooEvents(
  raw: unknown,
  symbol: string,
  asOf = Date.now() / 1000,
): CorporateEventsResult {
  if (!Number.isFinite(asOf) || asOf <= 0) throw new Error('Invalid Yahoo retrieval time');
  const result = eventsResponseSchema.parse(raw).chart.result?.[0];
  if (!result) throw new Error('No corporate event data');
  const normalizedSymbol = normalizeSymbol(symbol);
  const market = getMarketProfile(normalizedSymbol);
  if (result.meta?.symbol && normalizeSymbol(result.meta.symbol) !== normalizedSymbol) {
    throw new Error('Yahoo corporate event response symbol mismatch');
  }
  if (market.market === 'TW') {
    if (result.meta?.currency !== market.currency) throw new Error('Yahoo Taiwan events require TWD currency metadata');
    if (result.meta?.exchangeTimezoneName !== market.timezone) throw new Error('Yahoo Taiwan events require Asia/Taipei timezone metadata');
  } else if (!indexZone(normalizedSymbol) && result.meta?.currency && result.meta.currency !== market.currency) {
    throw new Error('Yahoo events currency does not match the US market');
  }
  const events: CorporateEvent[] = [];
  for (const dividend of Object.values(result.events?.dividends ?? {})) {
    const event = {
      symbol: normalizedSymbol,
      type: 'dividend' as const,
      time: dividend.date,
      value: dividend.amount,
      source: YAHOO_SOURCE,
      ...(dividend.currency ? { currency: dividend.currency } : {}),
    };
    if (![event.time, event.value].every(Number.isFinite)) throw new Error('Invalid Yahoo dividend');
    events.push(event);
  }
  for (const split of Object.values(result.events?.splits ?? {})) {
    const value = split.numerator / split.denominator;
    const event = {
      symbol: normalizedSymbol,
      type: 'split' as const,
      time: split.date,
      value,
      source: YAHOO_SOURCE,
      numerator: split.numerator,
      denominator: split.denominator,
    };
    if (![event.time, event.value].every(Number.isFinite)) throw new Error('Invalid Yahoo split');
    events.push(event);
  }
  events.sort((a, b) => a.time - b.time || a.type.localeCompare(b.type));
  return { status: 'available', events, source: YAHOO_SOURCE, asOf };
}
