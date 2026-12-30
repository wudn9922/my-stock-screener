import { TWII_SOURCE_VOLUME_NOTE, TWII_VOLUME_LABEL } from '../market-data/IntradayVolume';
import { isIndexSymbol } from '../market-data/MarketProfile';
import { palette } from '../app/palette';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type LogicalRange,
  type TickMarkType,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import { getDailyBarResult, getLegacyDailyResult, getWatchlistDailyResult } from '../app/dataSources';
import { LIVE_INTERVAL_MS, liveQuotes, mergeDailyBars, sameBars, type LiveDaily } from '../market-data/LiveQuotes';
import { mergeArchiveDaily } from '../market-data/KlineArchive';
import { sitePreferences, upDownColors } from '../app/sitePreferences';
import { AXIS_FONT_FAMILY } from '../chart/AxisAppearance';
import { indexMonthStarts, marketIndexTick } from '../chart/MarketTimeLabels';
import { hasUnverifiedChartVolume } from '../chart/RutVolumePresentation';
import type { Bar, BarResult } from '../market-data/MarketDataProvider';
import { sma } from '../indicators/MovingAverage';
import { ema } from '../indicators/ExponentialMovingAverage';
import { indicatorColors } from '../indicators/IndicatorRegistry';
import { previewMovingAverages } from '../app/defaultMovingAverage';
import './mini-chart-controls.css';
import { attachMiniChartReadout } from './miniChartReadout';
import { keepRangeOnResize, type RangeKeeper } from './keepRangeOnResize';
import { miniChartStart } from './miniChartRange';
import { useChartHistoryLoad } from '../market-data/useChartHistoryLoad';
import { usePageActive } from '../app/pageActivity';
import { isMarketLoginRequired, isMarketQuotaError } from '../market-data/marketProxyAccess';
import { MarketLoginPrompt } from './MarketLogin';

const VISIBLE_BARS = 130;
const NO_MAS: readonly number[] = [];
export const indexPreviewPriceFormat = (lastClose: number) => ({
  type: 'custom' as const, minMove: lastClose >= 1000 ? 1 : 0.01,
  formatter: (value: number) => value.toLocaleString('zh-TW', { maximumFractionDigits: lastClose >= 1000 ? 0 : 2 }),
});
export const indexPreviewVolumeFormat = {
  type: 'custom' as const, minMove: 1,
  formatter: (value: number) => value.toLocaleString('zh-TW', { maximumFractionDigits: 0 }),
};

/** Starts work only once the element is near the viewport (long market pages stay cheap). */
export function useNearViewport<T extends Element>(margin = '200px') {
  const ref = useRef<T>(null);
  const [near, setNear] = useState(false);
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const element = ref.current;
    if (!element || near) return;
    if (typeof IntersectionObserver === 'undefined') {
      setNear(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setNear(true);
      },
      { rootMargin: margin },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [margin, near]);
  useEffect(() => {
    if (!ref.current) return;
    if (typeof IntersectionObserver === 'undefined') { setVisible(true); return; }
    const observer = new IntersectionObserver(entries => setVisible(entries.some(entry => entry.isIntersecting)));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return { ref, near, visible };
}

export type MiniChartStatus = 'idle' | 'loading' | 'ready' | 'error';

/**
 * Previews draw their configured MAs, or the display-only default EMA 20 when none are configured.
 * Market previews also opt into volume and public time-scale controls.
 */
export function MiniChart({
  symbol,
  height = 150,
  ariaLabel,
  onStatus,
  onInitialDaily,
  maPeriods = NO_MAS,
  interactive = false,
  showVolume = false,
  wheelZoom = true,
  initialMonths,
  displayMonths,
  marketMonthTicks = false,
  live = false,
}: {
  symbol: string;
  height?: number;
  ariaLabel?: string;
  /** The accepted initial series and its certification metadata, without another market request. */
  onInitialDaily?: (result: BarResult | null) => void;
  onStatus?: (status: MiniChartStatus, bars: Bar[] | null) => void;
  maPeriods?: readonly number[];
  interactive?: boolean;
  showVolume?: boolean;
  /** Long review lists let the mouse wheel scroll the page; buttons/pinch still zoom. */
  wheelZoom?: boolean;
  initialMonths?: number;
  /** Viewport-only period: never changes the history source or reloads bars. */
  displayMonths?: number;
  /** Label a month on its first actual index session, including after holidays. */
  marketMonthTicks?: boolean;
  /** Keep the latest daily bar moving with the site's once-a-minute live refresh (market cards). */
  live?: boolean;
}) {
  const volumeUnverified = showVolume && hasUnverifiedChartVolume(symbol);
  const drawVolume = showVolume && !volumeUnverified;
  const { ref, near, visible } = useNearViewport<HTMLDivElement>();
  // A hidden kept page takes no part in the live refresh.
  const pageActive = usePageActive();
  const loadHistory = useChartHistoryLoad(pageActive && visible);
  const [attempt, setAttempt] = useState(0);
  const hostRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const keeperRef = useRef<RangeKeeper | null>(null);
  const viewRef = useRef<{ symbol: string; range: LogicalRange | null } | null>(null);
  const countRef = useRef<HTMLOutputElement>(null);
  const readoutRef = useRef<HTMLDivElement>(null);
  const [bars, setBars] = useState<Bar[] | null>(null);
  const barsRef = useRef<Bar[] | null>(null);
  const archivedThrough = useRef<string | undefined>(undefined);
  const recentRef = useRef<LiveDaily | null>(null);
  const mounted = useRef(true), splitPending = useRef(false);
  const context = useRef('');
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const [sourceNote, setSourceNote] = useState('');
  // Series drawn from `bars`; a live update repaints them in place so zoom and pan survive.
  const paintRef = useRef<((next: Bar[]) => void) | null>(null);
  const drawnRef = useRef<Bar[] | null>(null);
  const [status, setStatus] = useState<MiniChartStatus>('idle');
  // Why an error has no chart: signed out (login prompt) or the function's quota text.
  const [blocked, setBlocked] = useState<{ login: true } | { message: string } | null>(null);
  const colors = useSyncExternalStore(sitePreferences.subscribe, () => sitePreferences.get().colors);
  const statusRef = useRef(onStatus);
  statusRef.current = onStatus;
  const initialDaily = useRef(onInitialDaily);
  initialDaily.current = onInitialDaily;
  const configuredPeriods = maPeriods.filter(period => Number.isInteger(period) && period > 0);
  const usesDefaultMa = configuredPeriods.length === 0;
  const maKey = [...new Set(previewMovingAverages(configuredPeriods))].join(',');
  context.current = `${symbol}:${maKey}:${interactive}:${initialMonths}`;
  const replaceSplitHistory = () => {
    archivedThrough.current = undefined;
    initialDaily.current?.(null);
    setSourceNote('封存價格差異超過 2%，整段改用 Yahoo');
    if (splitPending.current) return;
    splitPending.current = true;
    const requestedContext = context.current;
    void getLegacyDailyResult(symbol).then(result => {
      if (!mounted.current || context.current !== requestedContext) return;
      const all = mergeDailyBars(result.bars, barsRef.current?.slice(-30) ?? []);
      const next = Math.max(0, ...maPeriods) > 126 ? all : all.slice(-126);
      barsRef.current = next; setBars(next); statusRef.current?.('ready', next);
    }).catch(() => { if (mounted.current && context.current === requestedContext) setSourceNote('封存價格差異超過 2%，暫用較短的 Yahoo 範圍；較長歷史暫時無法取得'); });
  };
  useEffect(() => {
    if (!near) return;
    recentRef.current = null; barsRef.current = null; archivedThrough.current = undefined;
    splitPending.current = false; setSourceNote('');
    setBars(null); setBlocked(null);
    initialDaily.current?.(null);
    // Long configured MAs need historical warm-up; the visible chart still starts at six months.
    return loadHistory(
      () => Math.max(0, ...maPeriods) > 126 || (interactive && initialMonths !== 6) ? getDailyBarResult(symbol) : getWatchlistDailyResult(symbol),
      (result) => {
        archivedThrough.current = result.archive?.lastDate;
        const recent = recentRef.current;
        const merged = result.archive && recent ? mergeArchiveDaily(result.bars, recent.bars, symbol, result.archive.lastDate) : null;
        const next = merged?.bars ?? (recent ? mergeDailyBars(result.bars, recent.bars) : result.bars);
        barsRef.current = next; setBars(next);
        setSourceNote(result.source);
        initialDaily.current?.(merged?.splitMismatch ? null : result);
        if (merged?.splitMismatch) replaceSplitHistory();
        setStatus(next.length ? 'ready' : 'error');
        statusRef.current?.(next.length ? 'ready' : 'error', next);
      },
      (error) => {
        setBlocked(isMarketLoginRequired(error) ? { login: true } : isMarketQuotaError(error) ? { message: error.message } : null);
        setStatus('error');
        statusRef.current?.('error', null);
      },
      () => { setStatus('loading'); statusRef.current?.('loading', null); },
    );
  }, [near, symbol, maKey, interactive, initialMonths, attempt, loadHistory]);
  useEffect(() => {
    if (!visible || !pageActive) return;
    return liveQuotes().subscribe(symbol, value => {
      recentRef.current = value;
      const current = barsRef.current;
      if (!current?.length) return; // historical load owns initial/error state
      const merged = archivedThrough.current ? mergeArchiveDaily(current, value.bars, symbol, archivedThrough.current) : null;
      const next = merged?.bars ?? mergeDailyBars(current, value.bars);
      if (sameBars(current, next)) return;
      barsRef.current = next;
      if (paintRef.current) paintRef.current(next); else setBars(next);
      if (merged?.splitMismatch) replaceSplitHistory();
      statusRef.current?.('ready', next);
    }, { minIntervalMs: live ? LIVE_INTERVAL_MS : 300_000 });
  }, [visible, pageActive, symbol, live]);
  useEffect(() => {
    const host = hostRef.current;
    if (!host || !bars?.length) return;
    const { up, down } = upDownColors(colors);
    let monthStarts = marketMonthTicks ? indexMonthStarts(barsRef.current ?? bars) : undefined;
    const chart: IChartApi = createChart(host, {
      autoSize: true,
      layout: {
        // Keep volume pixels translucent on the canvas. Its host paints the shared background.
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: palette.axis,
        fontSize: 10,
        fontFamily: AXIS_FONT_FAMILY,
        attributionLogo: interactive,
      },
      grid: { vertLines: { visible: false }, horzLines: { color: palette.grid } },
      crosshair: {
        mode: interactive ? CrosshairMode.Normal : CrosshairMode.Hidden,
        vertLine: { color: palette.crosshair, labelBackgroundColor: palette.label },
        horzLine: { color: palette.crosshair, labelBackgroundColor: palette.label },
      },
      rightPriceScale: {
        borderVisible: false,
        // A tick at the very edge would be drawn half outside the canvas; leave it out instead.
        entireTextOnly: true,
        scaleMargins: { top: 0.1, bottom: drawVolume ? 0.25 : 0.08 },
      },
      timeScale: {
        borderVisible: false, rightOffset: 2, fixLeftEdge: true, fixRightEdge: true,
        tickMarkFormatter: marketMonthTicks ? (time: Time, kind: TickMarkType) => marketIndexTick(time, kind, monthStarts) : undefined,
      },
      handleScroll: interactive ? { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false } : false,
      handleScale: interactive ? { mouseWheel: wheelZoom, pinch: true, axisPressedMouseMove: { time: true, price: false } } : false,
      localization: { locale: 'zh-TW' },
    });
    chartRef.current = chart;
    // Index levels in the thousands read better without cents on the axis; the card shows the exact value.
    const lastClose = (barsRef.current ?? bars).at(-1)?.close ?? 0;
    const candles = chart.addSeries(CandlestickSeries, {
      ...(isIndexSymbol(symbol) ? { priceFormat: indexPreviewPriceFormat(lastClose) }
        : lastClose >= 1000 ? { priceFormat: { type: 'price' as const, precision: 0, minMove: 1 } } : {}),
      upColor: up,
      downColor: down,
      borderVisible: false,
      wickUpColor: up,
      wickDownColor: down,
      priceLineVisible: false,
      lastValueVisible: true,
    });
    const averages = maKey.split(',').filter(Boolean).map(Number).map((period, index) => ({
      period, name: `${usesDefaultMa ? 'EMA' : 'MA'}${period}`, color: indicatorColors[index % indicatorColors.length]!,
      series: chart.addSeries(LineSeries, {
        color: indicatorColors[index % indicatorColors.length],
        lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
      }) }));
    let volume: ISeriesApi<'Histogram'> | null = null;
    if (drawVolume) {
      volume = chart.addSeries(HistogramSeries, {
        priceScaleId: 'volume', priceFormat: indexPreviewVolumeFormat,
        priceLineVisible: false, lastValueVisible: false,
      });
      volume.priceScale().applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });
    }
    const paint = (source: Bar[]) => {
      const nextStarts = marketMonthTicks ? indexMonthStarts(source) : undefined;
      const changedBoundary = nextStarts && (nextStarts.size !== monthStarts?.size
        || [...nextStarts].some(([day, kind]) => monthStarts?.get(day) !== kind));
      monthStarts = nextStarts;
      const visible = interactive ? source : source.slice(-VISIBLE_BARS);
      candles.setData(
        visible.map((bar) => ({
          time: bar.time as UTCTimestamp,
          open: bar.open,
          high: bar.high,
          low: bar.low,
          close: bar.close,
        })),
      );
      // Calculate with the full source history, including warmup before the
      // initial viewport; a long configured MA must not start from 130 bars.
      for (const { period, series } of averages)
        series.setData((usesDefaultMa ? ema : sma)(source, period).filter(point => point.time >= visible[0]!.time)
          .map(point => ({ ...point, time: point.time as UTCTimestamp })));
      volume?.setData(visible.map(bar => ({ time: bar.time as UTCTimestamp, value: bar.volume,
        color: `${bar.close >= bar.open ? up : down}99` })));
      if (changedBoundary) chart.timeScale().applyOptions({}); // expire formatted marks after a backfilled boundary
      drawnRef.current = source;
    };
    const source = barsRef.current ?? bars;
    const keeper = keeperRef.current = keepRangeOnResize(chart);
    paint(source);
    paintRef.current = (next) => {
      const previous = drawnRef.current ?? bars;
      const range = chart.timeScale().getVisibleLogicalRange();
      const shift = (interactive ? next.length - previous.length : 0);
      paint(next);
      if (range) keeper.move({ from: range.from + shift, to: range.to + shift });
    };
    // Press and hold (or hover) reads a candle; the cursor stays until the next tap.
    const detachReadout = interactive && readoutRef.current ? attachMiniChartReadout({
      chart, candles, averages, volume, symbol, output: readoutRef.current, colors: { up, down },
      latestClose: () => drawnRef.current?.at(-1)?.close ?? lastClose,
    }) : undefined;
    const scale = chart.timeScale();
    let rangeFrame = 0;
    const showRange = () => {
      cancelAnimationFrame(rangeFrame);
      rangeFrame = requestAnimationFrame(() => {
        // Native pan/pinch updates the readout without React or persistence on
        // pointer movement. The range remains owned by Lightweight Charts.
        const range = scale.getVisibleLogicalRange();
        if (countRef.current && range)
          countRef.current.value = String(Math.min(barsRef.current?.length ?? bars.length, Math.round(range.to - range.from + 1)));
      });
    };
    if (interactive) {
      scale.subscribeVisibleLogicalRangeChange(showRange);
      const view = viewRef.current?.symbol === symbol ? viewRef.current.range : null;
      keeper.move(view && view.to < source.length + 10 ? view : { from: miniChartStart(source, initialMonths), to: source.length - 1 });
      // A chart that already fits every candle reports no range change of its own.
      showRange();
    } else keeper.show(() => scale.fitContent());
    return () => {
      viewRef.current = { symbol, range: scale.getVisibleLogicalRange() };
      detachReadout?.();
      keeper.stop();
      keeperRef.current = null;
      cancelAnimationFrame(rangeFrame);
      scale.unsubscribeVisibleLogicalRangeChange(showRange);
      chartRef.current = null;
      paintRef.current = null;
      drawnRef.current = null;
      chart.remove();
    };
  }, [bars, colors, maKey, usesDefaultMa, interactive, drawVolume, wheelZoom, initialMonths, marketMonthTicks]);
  useEffect(() => {
    if (displayMonths === undefined || !bars?.length) return;
    const current = barsRef.current ?? bars;
    keeperRef.current?.move({ from: miniChartStart(current, displayMonths), to: current.length - 1 });
  }, [bars, displayMonths, symbol]);
  const zoom = (factor: number) => {
    const scale = chartRef.current?.timeScale();
    const range = scale?.getVisibleLogicalRange();
    const current = barsRef.current;
    if (!range || !scale || !current?.length) return;
    const count = Math.min(current.length, Math.max(20, Math.round((range.to - range.from + 1) * factor)));
    const from = Math.max(0, Math.min(current.length - count, (range.from + range.to + 1 - count) / 2));
    keeperRef.current?.move({ from, to: from + count - 1 });
  };
  return (
    <div ref={ref} className={`mini-chart${interactive ? ' mini-chart-interactive' : ''}`} style={{ height: `var(--mini-chart-height, ${height}px)` }} data-status={status} data-ma-periods={maKey} role={ariaLabel ? "group" : undefined} aria-label={ariaLabel} title={sourceNote}>
      {interactive && <div className="mini-chart-controls" role="group" aria-label={`${symbol} 圖表縮放`}>
        <span title={drawVolume && symbol === '^TWII' ? TWII_SOURCE_VOLUME_NOTE : undefined}>日 K{volumeUnverified ? ' · 量能無法驗證' : drawVolume ? ' · ' + (symbol === '^TWII' ? TWII_VOLUME_LABEL : '成交量') : ''}</span>
        <button type="button" aria-label="縮小圖表" title="縮小（顯示更多 K 線）" disabled={status !== 'ready'} onClick={() => zoom(1.5)}>−</button>
        <button type="button" aria-label="放大圖表" title="放大（顯示較少 K 線）" disabled={status !== 'ready'} onClick={() => zoom(2 / 3)}>＋</button>
        <button type="button" disabled={status !== 'ready'} onClick={() => {
          const current = barsRef.current;
          if (current?.length) keeperRef.current?.move({ from: miniChartStart(current, displayMonths ?? initialMonths), to: current.length - 1 });
        }}>重設</button>
        <output ref={countRef} aria-label="顯示 K 線根數">—</output><span>根</span>
      </div>}
      {status === 'ready' ? (
        <>
          <div ref={hostRef} className="mini-chart-canvas" aria-hidden="true" />
          {interactive && <div ref={readoutRef} className="mini-chart-readout" data-testid="mini-chart-readout" />}
        </>
      ) : status === 'error' && blocked && 'login' in blocked ? (
        <div className="mini-chart-login"><MarketLoginPrompt compact /></div>
      ) : status === 'error' ? (
        <span className="mini-chart-empty">
          {blocked && 'message' in blocked ? blocked.message : '暫無圖表資料'}
          {!blocked && <button type="button" className="text-button" onClick={() => setAttempt(value => value + 1)}>重試</button>}
        </span>
      ) : (
        <span className="skeleton mini-chart-skeleton" aria-hidden="true" />
      )}
    </div>
  );
}
