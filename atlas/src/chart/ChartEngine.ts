import { INTRADAY_VOLUME_NOTE, isReconstructedIntradayIndexVolume, TWII_SOURCE_VOLUME_NOTE, TWII_VOLUME_LABEL } from '../market-data/IntradayVolume';
import { chartVolumeScope } from '../market-data/chartVolumeScope';
import { palette } from '../app/palette';
import { usGridMinutes, usGridStart } from '../market-data/usIntradayGrid';
import { isTaiwanNativeInterval } from '../market-data/taiwanIntradayClock';
import { indexCandleDay } from '../market-data/indexCandleDay';
import { foreignIndexDailyDate, indexUnit, indexZone } from '../market-data/foreignIndex';
import { worldAssetFor } from '../market-data/worldAssets';
import { chartQuoteStatus } from '../market-data/quoteStatus';
import { archivedTaiwanClose } from '../market-data/stockClosingQuote';
import {
  createChart,
  createSeriesMarkers,
  type ISeriesMarkersPluginApi,
  type Time,
  type SeriesMarker,
  CandlestickSeries,
  HistogramSeries,
  LineSeries,
  ColorType,
  CrosshairMode,
  TrackingModeExitMode,
  type IChartApi,
  type IPaneApi,
  type IPriceLine,
  type ISeriesPrimitive,
  type ISeriesPrimitiveAxisView,
  LineStyle,
  type ISeriesApi,
  type SeriesType,
  type UTCTimestamp,
  type MouseEventParams,
} from 'lightweight-charts';
import { bindInspectionDetails, fitInspectionChips } from './InspectionDetails';
import { indexVolumeShort, inspectionCorner, inspectionDate, inspectionVolume, renderInspectionHeader, setPhoneText } from './InspectionReadout';
import { CompactMaAxis, type MaBadge } from './CompactMaAxis';
import { dividendFactorAt, restoreDividends } from './dividendView';
import { restoredDrawing, tradedDrawing } from './dividendDrawings';
import { turnoverNote, turnoverTimeframe, withIndexTurnover, type IndexTurnoverView } from './indexTurnoverView';
import { CorporateEventRail, locateCorporateEvents, type ChartAction } from './CorporateEventRail';
import { captureViewRange, DEFAULT_RIGHT_BARS, latestViewRange, listedTailRange, restoreViewRange, type ViewRange } from './ChartPreferences';
import { applyChartDateRange, resolveChartDate, type DateJumpResult } from './ChartDateJump';
import { TimeMapper, type SessionCalendar } from './TimeMapper';
import { ChartTransform } from './ChartTransform';
import { DrawingStateMachine } from '../drawing/DrawingStateMachine';
import { DrawingPrimitive } from '../drawing/DrawingPrimitive';
import { DrawingController } from '../drawing/DrawingController';
import { IndicatorEngine } from '../indicators/IndicatorEngine';
import { DEFAULT_MA_RETURN_MIN_PERCENT, collectMaReturnEvents, formatMaReturnDistance, visibleReturnDistance } from './MaReturnExcursions';
import { MaReturnMarks, type ReturnMark } from './MaReturnMarks';
import { maReturnGaps } from './MaReturnCoverage';
import { closedBars } from '../market-data/MarketTiming';
import { marketCalendar } from '../market-data/MarketCalendar';
import {
  drawingVisible,
  controlAnchors,
  type ToolKind,
  type DrawingStyle,
  type ActiveTool,
  type Drawing,
  type Point,
} from '../drawing/DrawingModel';
import { DEFAULT_MA_INDICATOR_ID, type IndicatorInstance } from '../indicators/IndicatorRegistry';
import type { Bar, BarResult, Timeframe } from '../market-data/MarketDataProvider';
import type { StrategyResult } from '../strategy';
import type { FilingEvent } from '../events/FilingEvents';
import { coloredVolume, setVolumeColors, volumeSma } from '../indicators/Volume';
import { averageTrueRange } from '../indicators/AverageTrueRange';
import { calendarDate, getMarketProfile, isPublishedIndex, TAIWAN_INDEX_EXCHANGES, TAIWAN_SYMBOL_REGEX, US_SYMBOL_REGEX, type MarketProfile } from '../market-data/MarketProfile';
import { chartReadoutSession } from '../ui/foreignSessionSelection';
import { PressInspectionGate } from './PressInspection';
import { PinnedCrosshairTouch, type PinSpot } from './PinnedCrosshair';
import { RightEdgeTicks } from './RightEdgeTicks';
import { chartTimeZone, marketTimeOptions, taipeiChartLabel } from './MarketTimeLabels';
import { AXIS_FONT_FAMILY, AXIS_TEXT_COLOR, axisFontSize, compactAxisPrice, CrosshairTickMask } from './AxisAppearance';
import { formatCandleChange, formatDateTime, formatPrice, formatStockMove, formatStockPrice, type StockPriceMarket, formatMarketVolume, formatMarketVolumeDetail, formatVolumeAxis, marketVolumeUnit, TURNOVER_UNIT } from '../ui/format';
import { hasUnverifiedChartVolume } from './RutVolumePresentation';
export interface InspectedPriceStudy { name: string; text: string; color: string }
export interface ChartCallbacks {
  defaults?: (type: ToolKind) => Partial<DrawingStyle>;
  horizontalPrice?: (symbol: string, price: number) => number;
  commit: (symbol: string, drawings: Drawing[], label: string, timeframe: Timeframe) => void;
  selection: (id: string | null, point?: Point) => void;
  /** Optional exchange-native inspection values; never format crypto volume as stock shares/lots. */
  inspectVolume?: (volume: number | null, volumeMA20: number | null, prices: readonly InspectedPriceStudy[]) => void;
  tool: (t: ActiveTool) => void;
  view: (symbol: string, timeframe: Timeframe, range: ViewRange) => void;
}
interface PinnedCursor { time: number; pane: number; price: number | null }
interface LogicalSpan { from: number; to: number }
const TOUCH_EVENTS = ['touchstart', 'touchmove', 'touchend', 'touchcancel'] as const;
const HOVER_EVENTS = ['pointerdown', 'pointermove', 'mousemove'] as const;
const MOUSE_CURSOR_EVENTS = ['mouseenter', 'mousemove'] as const;
/** v5 forgets to release the finger of a cancelled touch (system gesture, alert)
 * and then ignores the next one. Finish that touch for it. */
function resetNativeTouch(event: TouchEvent) {
  if (typeof document === 'undefined' || !document.documentElement || !event.changedTouches?.length) return;
  document.documentElement.dispatchEvent(Object.assign(new Event('touchend'), {
    touches: event.touches, targetTouches: event.targetTouches, changedTouches: event.changedTouches,
  }));
}
export class ChartEngine {
  readonly chart: IChartApi;
  readonly candles: ISeriesApi<'Candlestick'>;
  private latestCandleLine: IPriceLine | null = null;
  private latestPrice: number | null = null;
  private crosshairAxisY: number | null = null;
  private tickFrame = 0;
  private tickMeter?: CanvasRenderingContext2D | null;
  private readonly edgeTicks = new RightEdgeTicks<Time>(
    time => this.chart.timeScale().timeToCoordinate(time), () => this.chart.timeScale().width(), label => {
      this.tickMeter ??= this.host.ownerDocument.createElement('canvas').getContext('2d');
      if (!this.tickMeter) return label.length * axisFontSize();
      // LWC draws the highest-weight marks bold (e.g. a year). Measure in CSS px, not physical px.
      this.tickMeter.font = `bold ${this.chart.options().layout.fontSize}px ${AXIS_FONT_FAMILY}`;
      return this.tickMeter.measureText(label).width;
    },
  );
  private readonly crosshairTicks = new CrosshairTickMask(price => this.candles.priceToCoordinate(price), axisFontSize);
  private readonly latestAxisView: ISeriesPrimitiveAxisView = {
    coordinate: () => -10_000,
    fixedCoordinate: () => this.latestAxisY() ?? undefined,
    text: () => this.latestPrice === null ? '' : this.axisPrice(this.latestPrice),
    textColor: () => palette.bg,
    backColor: () => palette.crosshair,
    tickVisible: () => false,
    visible: () => this.compactScale() && this.latestAxisY() !== null,
  };
  private readonly latestAxisViews = [this.latestAxisView];
  private readonly latestAxisBadge: ISeriesPrimitive<Time> = { priceAxisViews: () => this.latestAxisViews };

  private readonly compactMaAxis = new CompactMaAxis({
    height: () => this.chart.panes()[0]?.getHeight() ?? 0,
    latestY: () => this.latestAxisY(),
    y: price => this.candles.priceToCoordinate(price),
    format: price => this.axisPrice(price),
    fontSize: axisFontSize,
  });
  private readonly maAxisLines = new Map<string, IPriceLine>();
  private postAxisLine: IPriceLine | null = null;
  readonly volume: ISeriesApi<'Histogram'>;
  readonly volumeAverage: ISeriesApi<'Line'>;
  readonly indicators: IndicatorEngine;
  private markers: ISeriesMarkersPluginApi<Time>;
  private researchMarkers: SeriesMarker<Time>[] = [];
  private eventMarkers: SeriesMarker<Time>[] = [];
  private corporateActions: readonly ChartAction[] = [];
  private corporateRail?: CorporateEventRail;
  /** Total-return candles for viewing only. The app, alerts and saved drawings keep the traded prices in `tradedResult`. */
  private dividendView = false;
  private anchorFactor: ((time: number) => number) | null = null;
  private shownById = new Map<string, { raw: Drawing; view: Drawing }>();
  private turnover: IndexTurnoverView | null = null;
  private dividendDaily: readonly Bar[] = [];
  private tradedResult: BarResult | null = null;
  private maReturnMarks = new MaReturnMarks();
  private maReturnMin = DEFAULT_MA_RETURN_MIN_PERCENT;
  private maReturnTotal = 0;
  private excursionEnabled = false;
  private wickEnabled = false;
  private maReturnReadout: HTMLElement | null = null;
  private loadedResult: BarResult | null = null;
  private maReturnDetails = new Map<number, string[]>();
  private maReturnSelectedTime: number | null = null;
  private maReturnSignature = '';
  controller: DrawingController | null = null;
  mapper: TimeMapper | null = null;
  private symbol = '';
  private pricePrecision = 2;
  private priceFormatter?: (price: number) => string;
  private stockReadoutMarket?: { symbol: string; market: StockPriceMarket | null };
  private timeframe: Timeframe = '1D';
  private bars: Bar[] = [];
  private atr: number | null = null;
  private revision = 0;
  private barIndices = new Map<number, number>();
  private allDrawings: Drawing[] = [];
  private ohlcRaf = 0;
  private suppressCrosshairReadout = false;
  private readonly gate = new PressInspectionGate();
  private releaseFrame = 0;
  /** The candle a finger's long press is reading, and the one it left pinned. */
  private touchCursor: { time: number; pane: number; y: number } | null = null;
  private pinned: PinnedCursor | null = null;
  private pinQueued = false;
  private readonly pinTouch = new PinnedCrosshairTouch({
    pinned: () => this.pinned !== null,
    onPlot: target => this.plotCells().some(cell => target instanceof Node && cell.contains(target)),
    spot: () => this.pinSpot(),
    move: spot => this.movePin(spot),
    dismiss: () => this.restoreLatestReadout(true),
  });
  /** A range handed to the chart that its next frame has yet to apply. */
  private pendingRange: LogicalSpan | null = null;
  /** Where the legend sits during the current press or hover; null at rest. */
  private inspectionSpot: { x: number; y: number } | null = null;
  private readonly compactPhone = typeof window.matchMedia === 'function' ? window.matchMedia('(max-width: 480px)') : undefined;
  private ohlcBar: Bar | null = null;
  private legacyVolumeValues = new Map<number, number>();
  private legacyVolumeAverageValues = new Map<number, number>();
  private legacyVolumeVisible = false;
  private savedListedView?: ViewRange;
  private dailyVolumePane: IPaneApi<Time> | null = null;
  private readonly shortPhone = typeof window.matchMedia === 'function'
    ? window.matchMedia('(max-width: 600px) and (max-height: 730px)')
    : undefined;
  private indicatorInstances: readonly IndicatorInstance[] = [];
  private activePointers = new Set<number>();
  private viewTimer: ReturnType<typeof setTimeout> | null = null;
  private header: HTMLElement;
  private sourceLabel: HTMLElement;
  private legend: HTMLElement | null;
  private readonly inspectionDetails: ReturnType<typeof bindInspectionDetails>;
  private upDown = { up: palette.red, down: palette.green };
  constructor(
    readonly host: HTMLElement,
    header: HTMLElement,
    sourceLabel: HTMLElement,
    private callbacks: ChartCallbacks,
    legend?: HTMLElement,
  ) {
    this.header = header;
    this.inspectionDetails = bindInspectionDetails(host, header);
    this.sourceLabel = sourceLabel;
    this.legend = legend ?? null;
    this.chart = createChart(host, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: palette.bg },
        textColor: AXIS_TEXT_COLOR,
        fontFamily: AXIS_FONT_FAMILY,
        fontSize: axisFontSize(),
        attributionLogo: true,
      },
      grid: { vertLines: { color: palette.grid }, horzLines: { color: palette.grid } },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: palette.crosshair, width: 1, labelBackgroundColor: palette.label },
        horzLine: { color: palette.crosshair, width: 1, labelBackgroundColor: palette.label },
      },
      rightPriceScale: {
        alignLabels: true, // Native collision layout keeps close, MA and post-price badges readable.
        borderColor: palette.border,
        minimumWidth: 0,
        entireTextOnly: true, // Never a price cut in half by a pane's edge.
        scaleMargins: { top: this.priceTopMargin(), bottom: 0.22 },
      },
      timeScale: {
        borderColor: palette.border,
        rightOffset: DEFAULT_RIGHT_BARS,
        barSpacing: 6,
        timeVisible: true,
        secondsVisible: false,
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: true,
      },
      handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
      localization: { locale: 'en-US' },
    });
    this.candles = this.chart.addSeries(CandlestickSeries, {
      priceFormat: { type: 'custom', minMove: 0.01, formatter: compactAxisPrice },
      upColor: this.upDown.up,
      downColor: this.upDown.down,
      borderVisible: false,
      wickUpColor: this.upDown.up,
      wickDownColor: this.upDown.down,
      // The native axis badge is the last *visible* close, even if priceLineSource is LastBar.
      lastValueVisible: false,
      priceLineVisible: false,
    });
    this.markers = createSeriesMarkers(this.candles, [], { autoScale: false });
    this.candles.attachPrimitive(this.maReturnMarks);
    this.candles.attachPrimitive(this.compactMaAxis);
    this.candles.attachPrimitive(this.latestAxisBadge);
    this.volume = this.chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
      priceLineVisible: false,
      lastValueVisible: false,
    });
    this.volume.priceScale().applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });
    this.volumeAverage = this.chart.addSeries(LineSeries, {
      color: palette.average,
      lineWidth: 2,
      priceScaleId: 'volume',
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
      visible: false,
      title: '',
    });
    this.indicators = new IndicatorEngine(this.chart);
    this.chart.subscribeCrosshairMove(this.crosshair);
    for (const type of TOUCH_EVENTS) host.addEventListener(type, this.touchInput, { capture: true, passive: false });
    for (const type of MOUSE_CURSOR_EVENTS) host.addEventListener(type, this.strayMouse, true);
    for (const type of HOVER_EVENTS) host.addEventListener(type, this.hoverInput, { capture: true, passive: true });
    host.addEventListener('mouseleave', this.hoverLeave);
    window.addEventListener('blur', this.blurInspection);
    host.addEventListener('pointerup', this.scheduleView);
    host.addEventListener('pointerdown', this.pointerDown);
    host.addEventListener('pointermove', this.pointerMove, { passive: true });
    host.addEventListener('pointerup', this.pointerEnd);
    host.addEventListener('pointercancel', this.pointerEnd);
    host.addEventListener('lostpointercapture', this.pointerEnd);
    host.addEventListener('wheel', this.scheduleView, { passive: true });
    host.addEventListener('wheel', this.scaleInput, { passive: true });
    window.addEventListener('pointerup', this.pointerEnd, { passive: true });
    window.addEventListener('pointercancel', this.pointerEnd, { passive: true });
    window.addEventListener('blur', this.clearActivePointers);
    this.shortPhone?.addEventListener?.('change', this.fitDailyVolume);
    this.compactPhone?.addEventListener?.('change', this.updateCompactAxis);
    this.chart.timeScale().subscribeVisibleLogicalRangeChange(this.logicalRangeChanged);
    this.chart.timeScale().subscribeSizeChange(this.scaleSizeChanged);
  }
  /** Candle, volume and OHLC readout colors (e.g. 紅漲綠跌). Volume recolors on the next load. */
  setUpDownColors(colors: { up: string; down: string }) {
    this.upDown = { ...colors };
    setVolumeColors(colors.up, colors.down);
    this.candles.applyOptions({
      upColor: colors.up,
      downColor: colors.down,
      wickUpColor: colors.up,
      wickDownColor: colors.down,
    });
    this.renderHeader();
  }
  setPricePrecision(digits: number, formatter?: (price: number) => string) {
    this.priceFormatter = formatter;
    this.pricePrecision = Math.max(0, Math.min(formatter ? 18 : 8, Math.trunc(digits)));
    // A global localization.priceFormatter also overrides every unrelated pane's tick labels.
    // Keep exact integer bases for sub-1e-8 quotes, but scope the format to the candle scale.
    const price = new Intl.NumberFormat('en-US', {
      minimumFractionDigits: this.pricePrecision, maximumFractionDigits: this.pricePrecision,
    });
    this.candles.applyOptions({ priceFormat: {
      type: 'custom', base: 10 ** this.pricePrecision,
      // Checked while painting: the crosshair label must not widen a phone's index axis with cents.
      formatter: (value: number) => {
        const digits = this.indexDigits();
        return digits !== null ? formatPrice(value, digits) : (formatter ?? price.format)(value);
      },
      tickmarksFormatter: (values: readonly number[]) => this.crosshairTicks.format(values, value => {
        // Pane margins can extend below zero. Hide impossible stock-price ticks without moving the volume overlay.
        if (value < 0 && (US_SYMBOL_REGEX.test(this.symbol) || TAIWAN_SYMBOL_REGEX.test(this.symbol))) return '';
        // Suppress the whole tick, rather than painting over half its text.
        const y = this.compactScale() ? this.candles.priceToCoordinate(value) : null;
        return y !== null && this.nearLatestAxis(y) ? '' : compactAxisPrice((formatter ?? price.format)(value));
      }),
    } });
    this.renderHeader();
  }
  /** Taiwan stocks and every index share the narrow phone axis with its own volume pane. */
  private compactScale() {
    return !!this.compactPhone?.matches && (/\.TWO?$/.test(this.symbol) || isPublishedIndex(this.symbol));
  }
  /** Decimals of an index level on a phone, where cents only cost width: 38,667 and 290.9.
   * Null keeps the normal precision (^VIX 16.42, stocks, wider screens). */
  private indexDigits(): number | null {
    const level = Math.abs(this.latestPrice ?? 0);
    return !this.compactPhone?.matches || level < 100 || !isPublishedIndex(this.symbol) ? null : level >= 1000 ? 0 : 1;
  }
  private axisPrice(price: number) {
    const digits = this.indexDigits();
    return digits !== null ? formatPrice(price, digits) : this.priceFormatter?.(price) ?? formatPrice(price, this.pricePrecision);
  }
  private latestAxisY() {
    if (this.latestPrice === null) return null;
    const y = this.candles.priceToCoordinate(this.latestPrice);
    const height = this.chart.panes()[0]?.getHeight() ?? 0;
    return y !== null && y >= 0 && y < height ? y : null;
  }
  private nearLatestAxis(y: number) {
    const last = this.latestAxisY();
    return last !== null && Math.abs(y - last) < axisFontSize() + 6;
  }
  private syncTouchTracking() {
    // v5's own tracking mode lasts only while the finger is down. Lifting it
    // hands the read candle to our pinned cursor (see PinnedCrosshair), which
    // any pane can dismiss and a reload cannot leave half switched on.
    this.chart.applyOptions({ trackingMode: { exitMode: TrackingModeExitMode.OnTouchEnd } });
  }
  private updateCompactAxis = () => {
    this.syncTouchTracking();
    const showNormalBadge = !this.compactScale();
    this.latestCandleLine?.applyOptions({ axisLabelVisible: showNormalBadge });
    this.syncMaAxis(this.indicatorInstances, this.bars);
    this.syncVolumePane(this.indicatorInstances);
    this.scheduleVisualFrame();
  };
  private setLatestCandleLine(bar?: Bar) {
    this.latestPrice = bar?.close ?? null;
    if (!bar) {
      if (this.latestCandleLine) this.candles.removePriceLine(this.latestCandleLine);
      this.latestCandleLine = null;
    } else if (this.latestCandleLine) {
      this.latestCandleLine.applyOptions({ price: bar.close, axisLabelVisible: !this.compactScale() });
    } else {
      this.latestCandleLine = this.candles.createPriceLine({
        // Always on the chart, so dotted: dashes are reserved for the held crosshair.
        price: bar.close, color: palette.crosshair, lineWidth: 1, lineStyle: LineStyle.Dotted,
        axisLabelVisible: !this.compactScale(), axisLabelTextColor: palette.bg, title: '',
      });
    }
  }
  setPostPrice(symbol: string, price: number | null) {
    if (symbol !== this.symbol) return;
    if (price === null || !Number.isFinite(price) || price <= 0 || !this.bars.length) {
      if (this.postAxisLine) this.candles.removePriceLine(this.postAxisLine);
      this.postAxisLine = null;
    } else if (this.postAxisLine) {
      this.postAxisLine.applyOptions({ price });
    } else {
      this.postAxisLine = this.candles.createPriceLine({
        price, color: palette.violet, lineVisible: false, axisLabelVisible: true, title: '',
      });
    }
  }
  clear() {
    this.setPostPrice(this.symbol, null);
    for (const line of this.maAxisLines.values()) this.candles.removePriceLine(line);
    this.maAxisLines.clear();
    this.compactMaAxis.set([]);
    this.setLatestCandleLine();
    delete this.host.dataset.awayFromLatest;
    this.flushView();
    this.cancelOhlcFrame();
    this.activePointers.clear();
    this.endInspection();
    this.ohlcBar = null;
    this.bars = [];
    this.atr = null;
    this.barIndices.clear();
    this.indicatorInstances = [];
    this.allDrawings = [];
    this.legacyVolumeValues.clear();
    this.legacyVolumeAverageValues.clear();
    this.legacyVolumeVisible = false;
    this.detachController();
    this.indicators.clear();
    this.setListedFlowLayout(false);
    this.placeDailyVolume(false);
    this.suppressCrosshairReadout = true;
    this.chart.clearCrosshairPosition();
    chartReadoutSession(this.chart).select(undefined);
    this.suppressCrosshairReadout = false;
    this.researchMarkers = [];
    this.eventMarkers = [];
    this.tradedResult = null;
    this.dividendDaily = [];
    this.corporateActions = [];
    this.corporateRail?.set([]);
    this.clearMaReturnData();
    this.markers.setMarkers([]);
    this.candles.setData([]);
    this.volume.setData([]);
    this.volumeAverage.setData([]);
    this.mapper = null;
    this.renderHeader();
    this.clearLegendReadouts();
    this.header.textContent = '載入行情…';
    this.sourceLabel.textContent = '';
    this.sourceLabel.removeAttribute('title');
  }
  /** What the candles show: the traded prices, or the same bars with later cash dividends taken out. */
  private displayed(result: BarResult): BarResult {
    this.anchorFactor = null;
    const turnover = this.shownTurnover;
    if (turnover) result = withIndexTurnover(result, turnover, this.timeframe);
    if (!this.dividendView) return result;
    const market = result.market ?? getMarketProfile(this.symbol);
    const bars = restoreDividends(result.bars, this.corporateActions, this.timeframe, market, this.dividendDaily);
    this.anchorFactor = dividendFactorAt(result.bars, this.corporateActions, this.timeframe, market, this.dividendDaily);
    return bars === result.bars ? result : { ...result, bars };
  }
  private get shownTurnover(): IndexTurnoverView | null {
    return this.turnover?.symbol === this.symbol && turnoverTimeframe(this.timeframe) ? this.turnover : null;
  }
  /** Show an index's market money under its candles; null returns to the source's own volume. */
  setIndexTurnover(view: IndexTurnoverView | null) {
    if (this.turnover === view) return;
    this.turnover = view;
    this.redrawTraded();
    this.syncVolumePane(this.indicatorInstances);
  }
  private shownDrawings(drawings: readonly Drawing[]) {
    const visible = drawings.filter(d => drawingVisible(d, this.symbol, this.timeframe));
    if (!this.anchorFactor) { this.shownById.clear(); return visible; }
    const shown = visible.map(raw => ({ raw, view: this.shownDrawing(raw) }));
    this.shownById = new Map(shown.map(pair => [pair.raw.id, pair]));
    return shown.map(pair => pair.view);
  }
  /** A saved drawing at the prices this chart shows. */
  shownDrawing(drawing: Drawing): Drawing {
    return restoredDrawing(drawing, this.anchorFactor);
  }
  private refreshDrawings() {
    const machine = this.controller?.machine;
    if (machine && !machine.gesture && !machine.placed.length) machine.drawings = this.shownDrawings(this.allDrawings);
  }
  /** Bars at the prices this chart shows, for readers outside the canvas. */
  shownBars(result: BarResult): BarResult['bars'] {
    return this.dividendView
      ? restoreDividends(result.bars, this.corporateActions, this.timeframe, result.market ?? getMarketProfile(this.symbol), this.dividendDaily) : result.bars;
  }
  /** Switch the candles and their averages in place; the viewport and all saved data stay as they are.
   * Without `daily`, the days already known for this chart stay. */
  setDividendView(on: boolean, daily: readonly Bar[] = this.dividendDaily) {
    if (this.dividendView === on && this.dividendDaily === daily) return;
    this.dividendView = on;
    this.dividendDaily = daily;
    if (this.controller) {
      this.controller.cancel();
    }
    this.redrawTraded();
    if (this.bars.length) this.candles.priceScale().applyOptions({ autoScale: true });
  }
  private redrawTraded() {
    if (!this.tradedResult) return;
    const read = this.ohlcBar?.time;
    if (!this.patchBars(this.tradedResult) || read === undefined) return;
    // A held or pinned candle must not keep its previous price basis.
    this.ohlcBar = this.bars[this.barIndices.get(read) ?? -1] ?? this.ohlcBar;
    this.renderHeader();
  }
  load(
    symbol: string,
    timeframe: Timeframe,
    traded: BarResult,
    drawings: Drawing[],
    indicators: IndicatorInstance[],
    range?: ViewRange,
    legacyVolume = true,
    calendar: SessionCalendar = 'regular',
    drawingPriceFormatter?: (price: number) => string,
  ) {
    const sameSymbol = this.symbol === symbol;
    const contextChanged = !sameSymbol || this.timeframe !== timeframe;
    if (contextChanged) {
      this.setListedFlowLayout(false);
      this.setPostPrice(this.symbol, null);
    }
    this.cancelOhlcFrame();
    this.activePointers.clear();
    this.endInspection();
    this.ohlcBar = null;
    this.bars = [];
    this.atr = null;
    this.barIndices.clear();
    this.legacyVolumeValues.clear();
    this.legacyVolumeAverageValues.clear();
    this.legacyVolumeVisible = false;
    this.clearLegendReadouts();
    this.detachController();
    this.indicators.clear();
    this.researchMarkers = [];
    this.eventMarkers = [];
    // The same symbol keeps its known dividends, so a refresh or another interval does not flash traded prices.
    if (contextChanged) {
      if (!sameSymbol) this.corporateActions = [];
      this.dividendDaily = [];
    }
    this.corporateRail?.set([]);
    this.clearMaReturnData();
    this.markers.setMarkers([]);
    this.suppressCrosshairReadout = true;
    this.chart.clearCrosshairPosition();
    chartReadoutSession(this.chart).select(undefined);
    this.suppressCrosshairReadout = false;
    this.symbol = symbol;
    this.syncTouchTracking();
    const volumeFormat = calendar === 'continuous-utc'
      ? { type: 'volume' as const, minMove: 0.00000001 }
      : { type: 'custom' as const, minMove: 1, formatter: (value: number) => formatVolumeAxis(value, this.shownTurnover ? TURNOVER_UNIT : symbol, !!this.compactPhone?.matches) };
    this.volume.applyOptions({ priceFormat: volumeFormat });
    this.volumeAverage.applyOptions({ priceFormat: volumeFormat });
    this.timeframe = timeframe;
    this.tradedResult = traded;
    const result = this.displayed(traded);
    this.bars = result.bars;
    this.atr = averageTrueRange(result.bars);
    this.barIndices = new Map(result.bars.map((b, i) => [b.time, i]));
    this.indicatorInstances = indicators;
    this.allDrawings = drawings;
    this.revision++;
    const market = result.market ?? getMarketProfile(symbol);
    this.mapper = new TimeMapper(result.bars, timeframe, 500, market, calendar);
    const transform = new ChartTransform(this.chart, this.candles, this.mapper, this.atr, drawingPriceFormatter);
    this.candles.setData([
      ...result.bars.map((b) => ({ ...b, time: b.time as UTCTimestamp })),
      ...this.mapper.futureWhitespace().map((b) => ({ time: b.time as UTCTimestamp })),
    ]);
    this.setLatestCandleLine(result.bars.at(-1));
    this.syncVolumeData(result.bars);
    this.edgeTicks.clear();
    this.chart.applyOptions(marketTimeOptions(market, timeframe, calendar === 'regular'
      ? (time, label) => this.edgeTicks.format(time, label) : undefined));
    const visible = this.shownDrawings(drawings);
    const machine = new DrawingStateMachine(
      symbol,
      this.mapper,
      transform,
      visible,
      (next, label) => {
        // Preserve any future timeframe-scoped objects not visible in this view.
        const hidden = this.allDrawings.filter((d) => !drawingVisible(d, symbol, timeframe));
        this.callbacks.commit(symbol, [...hidden, ...next.map(d => tradedDrawing(d, this.anchorFactor, this.shownById.get(d.id)))], label, timeframe);
      },
      this.callbacks.selection,
      this.callbacks.defaults,
      price => this.callbacks.horizontalPrice?.(symbol, price) ?? price,
    );
    const primitive = new DrawingPrimitive(() => machine.scene(), transform);
    this.candles.attachPrimitive(primitive);
    this.controller = new DrawingController(
      this.host,
      this.chart,
      machine,
      primitive,
      this.callbacks.tool,
    );
    this.syncIndicators(indicators, result.bars, timeframe);
    this.loadedResult = result;
    this.refreshMaReturns();
    this.syncLegacyVolumeVisibility(indicators, legacyVolume);
    const viewport = restoreViewRange(range, result.bars.length, result.bars);
    // Only repair a persisted viewport on initial load, not a later live reload.
    this.savedListedView = contextChanged && range && !range.anchor && !drawings.length
      && timeframe === '1D' && symbol.endsWith('.TW') ? viewport : undefined;
    this.setRange(viewport);
    // A new dataset can change which candle is latest without changing the numeric viewport.
    this.updateLatestVisibility(viewport);
    // Native price-axis dragging disables autoscale on the reused series. That
    // manual scale belongs to the old symbol/timeframe, not the next instrument.
    if (contextChanged) this.candles.priceScale().applyOptions({ autoScale: true });
    this.ohlcBar = result.bars.at(-1) ?? null;
    this.renderHeader();
    this.scheduleVisualFrame();
    this.renderSource(result, market);
  }
  /** A pointer is down on the chart or a drawing gesture is in progress. */
  get interacting(): boolean {
    return this.activePointers.size > 0 || !!this.controller?.machine.gesture;
  }
  /**
   * Live refresh: when the bar times are unchanged (only the forming bar moved), redraws the data in
   * place and keeps drawings, tool, selection and the visible range. Returns false when a full
   * `load` is needed (a new bar appeared or history changed).
   */
  patchBars(traded: BarResult): boolean {
    const result = this.displayed(traded);
    const bars = result.bars;
    if (!this.mapper || !this.controller || bars.length !== this.bars.length || bars.some((bar, i) => bar.time !== this.bars[i]!.time)) return false;
    // A compact daily index gets a pane only for known volume. The official
    // turnover file can resolve after the candles without changing any times.
    const volumeAvailabilityChanged = this.timeframe === '1D' && this.compactScale() && isPublishedIndex(this.symbol)
      && this.bars.some(bar => bar.volume > 0) !== bars.some(bar => bar.volume > 0);
    const following = this.ohlcBar !== null && this.ohlcBar.time === this.bars.at(-1)?.time;
    const view = this.visibleRange();
    this.tradedResult = traded;
    this.bars = bars;
    this.atr = averageTrueRange(bars);
    this.revision++;
    this.candles.setData([
      ...bars.map((b) => ({ ...b, time: b.time as UTCTimestamp })),
      ...this.mapper.futureWhitespace().map((b) => ({ time: b.time as UTCTimestamp })),
    ]);
    this.setLatestCandleLine(bars.at(-1));
    this.refreshDrawings();
    this.syncVolumeData(bars);
    this.syncIndicators(this.indicatorInstances, bars, this.timeframe);
    if (volumeAvailabilityChanged) this.syncVolumePane(this.indicatorInstances);
    this.loadedResult = result;
    this.refreshMaReturns();
    if (view) this.setRange(view);
    if (following) this.ohlcBar = bars.at(-1)!;
    this.controller.refresh();
    this.renderHeader();
    this.scheduleVisualFrame();
    this.renderSource(result, result.market ?? getMarketProfile(this.symbol));
    return true;
  }
  /**
   * Live refresh that added a bar: a full load that keeps the research, filing and corporate-event
   * markers (they all sit on earlier bars, which a live refresh never changes).
   */
  reloadLive(
    result: BarResult,
    drawings: Drawing[],
    indicators: IndicatorInstance[],
    range?: ViewRange,
    legacyVolume = true,
    calendar: SessionCalendar = 'regular',
  ) {
    const kept = [this.researchMarkers, this.eventMarkers];
    const actions = this.corporateActions;
    const pinned = this.pinned;
    // Read the actual viewport: UI persistence is debounced and can lag a just-finished pan.
    const current = this.visibleRange();
    const view = current && this.bars.length ? captureViewRange(current, this.bars) : range;
    this.load(this.symbol, this.timeframe, result, drawings, indicators, view, legacyVolume, calendar);
    const valid = <T extends { time: unknown }>(markers: T[]) => markers.filter((marker) => this.barIndices.has(marker.time as number));
    this.researchMarkers = valid(kept[0]!);
    this.eventMarkers = valid(kept[1]!);
    this.setCorporateEvents(actions);
    this.refreshMarkers();
    const read = pinned && this.bars[this.barIndices.get(pinned.time) ?? -1];
    if (!read) return;
    // Keep reading the same candle; its place is known once the chart has drawn.
    this.pinned = pinned;
    this.applyInspection(read, true);
    this.releaseFrame = requestAnimationFrame(() => {
      this.releaseFrame = 0;
      this.applyPin();
    });
  }
  /** Refresh metadata even when the latest delayed OHLCV has not changed. */
  refreshSource(traded: BarResult) {
    this.tradedResult = traded;
    const result = this.displayed(traded);
    this.loadedResult = result;
    this.refreshMaReturns();
    this.renderSource(result, result.market ?? getMarketProfile(this.symbol));
  }
  private renderSource(result: BarResult, market: MarketProfile) {
    const state = result.dataState ?? (result.delayed ? 'delayed' : 'simulated');
    const stateText = state === 'simulated' ? '模擬' : state === 'live' ? '即時' : '延遲';
    const twInterval = isTaiwanNativeInterval(market, this.timeframe);
    const foreignDay = this.timeframe === '1D' ? foreignIndexDailyDate(this.symbol, result.bars.at(-1)?.time) : null;
    const cacheText = { fresh: twInterval || foreignDay ? '本次取得' : '最新', cached: '較早取得', stale: '舊資料' }[result.sourceStale ? 'stale' : result.cacheStatus ?? 'fresh'];
    const basisText = { 'split-adjusted': '分割已調整', unadjusted: '未調整', unknown: '調整方式未知' }[result.priceBasis ?? 'unknown'];
    const intraday = !['1D', '1W', '1M'].includes(this.timeframe);
    const time = (seconds: number) => new Date(seconds * 1000).toLocaleString('zh-TW', { hour12: false, timeZone: 'Asia/Taipei' }) + (twInterval ? ' 台北' : '');
    const asset = worldAssetFor(this.symbol);
    const lastTime = result.bars.at(-1)!.time;
    const lastCandle = asset ? new Date(lastTime * 1000).toISOString().slice(0, 10) : foreignDay ?? time(lastTime);
    const unit = indexUnit(this.symbol, result.quote?.indexObservation ?? result.indexObservation);
    const sessionText = indexZone(this.symbol) ? '指數行情' : asset ? asset.calendar === 'continuous-utc' ? '全天交易 UTC 日線' : '來源日 K（日曆標籤）' : result.session === 'regular' ? '一般交易時段' : '含盤前盤後';
    const status = asset ? stateText : chartQuoteStatus(this.symbol, result.quote ? { ...result.quote, closeSettled: archivedTaiwanClose(result, result.quote, market) } : { asOf: 0, dataState: state, indexObservation: result.indexObservation }, result.asOf ? result.asOf * 1000 : undefined);
    const provenance = status.startsWith('已收盤') ? result.source.replaceAll('Yahoo 延遲報價', 'Yahoo 報價').replaceAll('Yahoo 延遲行情', 'Yahoo 行情') : result.source;
    const minutes = usGridMinutes(this.timeframe);
    const uncertainUsTail = !asset && state !== 'simulated' && market.market === 'US'
      && minutes !== undefined && usGridStart(lastTime, this.timeframe) !== lastTime;
    const lastLabel = uncertainUsTail ? `最後一筆（非 ${minutes} 分鐘格點，未確認為 K 棒）` : '最後 K 棒';
    const dividendText = this.dividendView ? ' · 股利已還原' : '';
    this.sourceLabel.textContent = `${asset || (twInterval && !result.quote) ? '' : `${status} · `}${provenance} · ${asset?.unit ?? unit ?? market.currency} · ${sessionText}${intraday && !twInterval ? '（台北時間）' : ''} · ${status.startsWith('已收盤') ? (status.includes('尚待收盤價') ? '最近報價' : '收盤價') : stateText} · ${cacheText} · ${basisText}${dividendText} · 取得 ${result.asOf ? time(result.asOf) : '—'} · ${lastLabel} ${lastCandle}`;
    const observation = result.intradayQuoteObservation;
    if (observation && usGridStart(observation.time, this.timeframe) === lastTime) {
      const price = this.priceFormatter ?? ((value: number) => value.toFixed(this.pricePrecision));
      this.sourceLabel.textContent += ` · 盤中報價觀測 ${time(observation.time)} ${price(observation.price)}（不列入 K 棒）`;
    }
    if (result.sessionCloseObservations?.length) this.sourceLabel.textContent += ` · ${result.sessionCloseObservations.length} 筆收盤競價觀測點（瞬時樣本）`;
    const volumeScope = chartVolumeScope(result, this.symbol, result.bars.at(-1)?.time);
    if (volumeScope) this.sourceLabel.textContent += ` · ${volumeScope}`;
    this.sourceLabel.title = this.sourceLabel.textContent;
  }
  sync(
    drawings: Drawing[],
    indicators: IndicatorInstance[],
    magnet: boolean,
    tool: ActiveTool,
    legacyVolume = true,
  ) {
    if (!this.controller) return;
    this.allDrawings = drawings;
    this.indicatorInstances = indicators;
    const m = this.controller.machine;
    m.drawings = this.shownDrawings(drawings);
    m.magnetOn = magnet;
    if (m.tool !== tool) this.controller.setTool(tool);
    // A drawing tool needs the plot's touches, so it puts the cursor away.
    if (tool !== 'select' && this.pinned) this.restoreLatestReadout(true);
    if (m.selectedId && !m.drawings.some((d) => d.id === m.selectedId)) {
      m.select(null);
    }
    this.syncIndicators(indicators, this.bars, this.timeframe);
    this.refreshMaReturns();
    this.syncLegacyVolumeVisibility(indicators, legacyVolume);
    this.controller.refresh();
    this.renderHeader();
  }
  private syncVolumeData(bars: readonly Bar[]) {
    const unverified = hasUnverifiedChartVolume(this.symbol);
    const points = unverified ? [] : coloredVolume(bars);
    const average = unverified ? [] : volumeSma(bars);
    this.volume.setData(points.map((point) => ({ ...point, time: point.time as UTCTimestamp })));
    this.volumeAverage.setData(average.map((point) => ({ ...point, time: point.time as UTCTimestamp })));
    this.legacyVolumeValues = new Map(points.map((point) => [point.time, point.value]));
    this.legacyVolumeAverageValues = new Map(average.map((point) => [point.time, point.value]));
  }
  private syncIndicators(instances: readonly IndicatorInstance[], bars: readonly Bar[], timeframe: Timeframe) {
    this.indicators.volumeUnit = this.shownTurnover ? TURNOVER_UNIT : null;
    const display = hasUnverifiedChartVolume(this.symbol) ? instances.filter((i) => i.type !== 'Volume') : instances;
    this.indicators.sync(display, bars, timeframe, this.revision);
    this.syncMaAxis(display, bars);
  }
  private syncMaAxis(display: readonly IndicatorInstance[], bars: readonly Bar[]) {
    // Native series lastValueVisible follows the viewport. Key badges to the actual last candle,
    // not the last visible candle, the hovered candle or a volume moving average.
    const lastTime = bars.at(-1)?.time;
    const retained = new Set<string>();
    const compact: MaBadge[] = [];
    for (const i of display) {
      if (i.type === 'Volume' || !i.visible || i.symbol !== this.symbol || lastTime === undefined) continue;
      const price = this.indicators.valueAt(i.id, lastTime);
      if (price === null || !Number.isFinite(price)) continue; // warm-up or another timeframe
      if (this.compactScale()) { compact.push({ price, color: i.color }); continue; }
      retained.add(i.id);
      const line = this.maAxisLines.get(i.id);
      if (line) line.applyOptions({ price, color: i.color, axisLabelVisible: true });
      else this.maAxisLines.set(i.id, this.candles.createPriceLine({
        price, color: i.color, lineVisible: false, axisLabelVisible: true, title: '',
      }));
    }
    this.compactMaAxis.set(compact);
    for (const [id, line] of this.maAxisLines) {
      if (retained.has(id)) continue;
      this.candles.removePriceLine(line);
      this.maAxisLines.delete(id);
    }
  }
  private syncLegacyVolumeVisibility(instances: readonly IndicatorInstance[], enabled: boolean) {
    const hasExplicitVolume = instances.some((i) => i.type === 'Volume' && i.scope.timeframe === this.timeframe);
    this.legacyVolumeVisible = enabled && !hasExplicitVolume && !hasUnverifiedChartVolume(this.symbol);
    this.volume.applyOptions({ visible: this.legacyVolumeVisible });
    this.volumeAverage.applyOptions({ visible: this.legacyVolumeVisible });
    this.syncVolumePane(instances);
  }
  /** Only a mounted, populated TWSE pane opts in. A quote grant is not data. */
  setListedFlowLayout(active: boolean) {
    const enabled = active && this.symbol.endsWith('.TW') && this.timeframe === '1D';
    if (this.indicators.candlesOnlyScale === enabled) return;
    this.indicators.candlesOnlyScale = enabled;
    if (enabled) {
      const range = listedTailRange(this.savedListedView, this.visibleRange(), this.bars.length);
      this.savedListedView = undefined;
      if (range && !this.interacting && !this.allDrawings.length) this.setRange(range);
    }
    // The volume band now has its own pane; return its reserved space to price.
    this.candles.priceScale().applyOptions({ scaleMargins: { top: this.priceTopMargin(), bottom: enabled ? 0.05 : 0.22 } });
    this.syncVolumePane(this.indicatorInstances);
  }
  /** A phone's two-row legend sits over the top of the plot: start the candles below it. */
  private priceTopMargin() { return this.compactPhone?.matches ? 0.12 : 0.05; }
  private syncVolumePane(instances: readonly IndicatorInstance[]) {
    const visibleVolume = this.legacyVolumeVisible || instances.some(i => i.type === 'Volume' && i.visible
      && (!i.scope.timeframe || i.scope.timeframe === this.timeframe));
    this.placeDailyVolume(visibleVolume && this.timeframe === '1D'
      && (this.symbol.endsWith('.TWO') || this.indicators.candlesOnlyScale
        // An index only gets a pane when its displayed volume has a positive value.
        // Raw source quantities do not count while waiting for Taiwan's official turnover.
        || (this.compactScale() && (!isPublishedIndex(this.symbol) || this.bars.some(bar => bar.volume > 0)))
        || this.mapper?.calendar === 'continuous-utc'));
  }
  private placeDailyVolume(separate: boolean) {
    const compact = this.compactScale();
    this.host.toggleAttribute('data-compact-volume-pane', separate && compact);
    const bottom = separate && compact ? 0.06 : this.indicators.candlesOnlyScale ? 0.05 : 0.22;
    const top = this.priceTopMargin(), margins = this.candles.priceScale().options().scaleMargins;
    if (margins.top !== top || margins.bottom !== bottom) {
      this.candles.priceScale().applyOptions({ scaleMargins: { top, bottom } });
    }
    // A single native pane keeps price ticks out of the volume area. Use the
    // official series move API so view history, markers and crosshair stay shared.
    if (!separate && !this.dailyVolumePane) return;
    if (separate && !this.dailyVolumePane) {
      this.dailyVolumePane = this.chart.addPane(true);
      this.fitDailyVolume();
    }
    const pane = this.dailyVolumePane!;
    const next = separate ? pane.paneIndex() : 0;
    const legacyPane = this.legacyVolumeVisible ? next : 0;
    if (this.volume.getPane().paneIndex() !== legacyPane) {
      this.volume.moveToPane(legacyPane);
      this.volumeAverage.moveToPane(legacyPane);
      const priceScaleId = legacyPane ? 'right' : 'volume';
      this.volume.applyOptions({ priceScaleId });
      this.volumeAverage.applyOptions({ priceScaleId });
      this.volume.priceScale().applyOptions({
        scaleMargins: { top: legacyPane ? 0.12 : 0.8, bottom: 0 }, entireTextOnly: true,
      });
    }
    this.indicators.placeVolumeInPane(next);
    if (!separate) {
      this.chart.removePane(pane.paneIndex());
      this.dailyVolumePane = null;
    }
  }
  private fitDailyVolume = () => {
    // Preserve the price pane’s majority even with P/E and foreign flow. Only
    // a breakpoint change (not normal resize) resets the volume pane size.
    const fraction = this.compactScale() ? (this.shortPhone?.matches ? 0.085 : 0.15)
      : this.indicators.candlesOnlyScale ? 0.18 : this.shortPhone?.matches ? 0.085 : 0.14;
    this.dailyVolumePane?.setStretchFactor(this.chart.panes()[0]!.getStretchFactor() * fraction);
  };
  setStrategy(result: StrategyResult | null) {
    this.researchMarkers =
      result?.config.symbol === this.symbol && result.config.timeframe === this.timeframe
        ? result.markers
            .filter((m) => this.barIndices.has(m.time))
            .map((m) => ({
              time: m.time as UTCTimestamp,
              position:
                m.action === 'BUY' || m.action === 'COVER'
                  ? ('belowBar' as const)
                  : ('aboveBar' as const),
              color: m.action === 'BUY' || m.action === 'COVER' ? palette.entry : palette.exit,
              shape:
                m.action === 'BUY' || m.action === 'COVER'
                  ? ('arrowUp' as const)
                  : ('arrowDown' as const),
              text: m.action,
              id: `research-${m.time}-${m.action}`,
            }))
        : [];
    this.refreshMarkers();
  }
  private eventBar(time: number): number | null {
    if (this.timeframe === '1M') {
      const eventMonth = new Date(time * 1000);
      const key = eventMonth.getUTCFullYear() * 12 + eventMonth.getUTCMonth();
      const bar = this.bars.find(b => {
        const date = new Date(b.time * 1000);
        return date.getUTCFullYear() * 12 + date.getUTCMonth() === key;
      });
      return bar?.time ?? null;
    }
    if (
      !this.bars.length ||
      time < this.bars[0].time - 86400 ||
      time > this.bars.at(-1)!.time + 86400
    )
      return null;
    const day = Math.floor(time / 86400);
    let lo = 0,
      hi = this.bars.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (Math.floor(this.bars[mid].time / 86400) < day) lo = mid + 1;
      else hi = mid;
    }
    return this.bars[lo]?.time ?? null;
  }
  setFilings(events: readonly FilingEvent[]) {
    this.eventMarkers = events.flatMap((e) => {
      const time = this.eventBar(e.time);
      return time === null
        ? []
        : [
            {
              time: time as UTCTimestamp,
              position: 'aboveBar' as const,
              color: palette.violet,
              shape: 'circle' as const,
              text: `SEC ${e.form}`,
              id: e.accession,
            },
          ];
    });
    this.refreshMarkers();
  }
  setCorporateEvents(events: readonly ChartAction[]) {
    const changed = this.corporateActions !== events;
    this.corporateActions = events;
    if (changed && this.dividendView) {
      this.controller?.cancel();
      this.redrawTraded();
    }
    if (!events.length && !this.corporateRail) return;
    this.corporateRail ??= new CorporateEventRail(this.chart, this.host, () => this.compactScale());
    this.corporateRail.set(locateCorporateEvents(events, this.bars, this.timeframe, getMarketProfile(this.symbol)));
  }
  /** Optional, chart-local display. No alert, signal or preference mutation. */
  setMaReturnOverlay(readout: HTMLElement | null, excursionEnabled = false, wickEnabled = false) {
    if (this.maReturnReadout === readout && this.excursionEnabled === excursionEnabled && this.wickEnabled === wickEnabled) return;
    this.excursionEnabled = excursionEnabled;
    this.wickEnabled = wickEnabled;
    const previous = this.maReturnReadout;
    if (previous) this.chart.unsubscribeClick(this.maReturnClick);
    this.maReturnReadout = readout;
    this.maReturnMarks.set([]);
    this.maReturnTotal = 0;
    this.maReturnDetails.clear();
    this.maReturnSignature = '';
    this.maReturnSelectedTime = null;
    if (readout) {
      this.chart.subscribeClick(this.maReturnClick);
      this.refreshMaReturns();
      this.renderMaReturnReadout();
    } else if (previous) {
      previous.textContent = '';
    }
  }
  setMaReturnMin(percent: number) {
    if (!Number.isFinite(percent) || percent < 0 || percent === this.maReturnMin) return;
    this.maReturnMin = percent;
    this.refreshMaReturnCoverage();
  }
  refreshMaReturnCoverage() {
    if (!this.maReturnReadout) return;
    this.maReturnSignature = '';
    this.refreshMaReturns();
  }
  private clearMaReturnData() {
    this.loadedResult = null;
    this.maReturnMarks.set([]);
    this.maReturnTotal = 0;
    this.maReturnDetails.clear();
    this.maReturnSelectedTime = null;
    this.maReturnSignature = '';
  }
  private refreshMaReturns() {
    const result = this.loadedResult;
    if (!this.maReturnReadout || !result) return;
    // The display-only default MA20 is not analysed: the overlay covers the lines the user configured.
    const instances = this.indicatorInstances.filter(i => i.symbol === this.symbol && i.visible && i.id !== DEFAULT_MA_INDICATOR_ID &&
      (i.type === 'SMA' || i.type === 'EMA') && (!i.scope.timeframe || i.scope.timeframe === this.timeframe));
    const asOf = result.asOf ?? Math.floor(Date.now() / 1000);
    const signature = JSON.stringify([this.revision, asOf, result.closedSessions, result.sessionCloseObservations,
      instances.map(i => [i.id, i.type, i.period, i.source, i.color])]);
    if (signature === this.maReturnSignature) return;
    const market = result.market ?? getMarketProfile(this.symbol);
    const bars = instances.length ? closedBars({ ...result, market }, this.timeframe, asOf) : [];
    const gaps = maReturnGaps(bars, this.timeframe, market, new Set(result.closedSessions ?? []),
      date => marketCalendar.session(market, Date.parse(date + 'T12:00:00Z')));
    const observations = new Set(result.sessionCloseObservations ?? []);
    const events = collectMaReturnEvents(bars, instances, this.symbol, this.timeframe,
      (id, time) => observations.has(time) ? null : this.indicators.valueAt(id, time), gaps)
      .filter(event => event.kind === 'close' ? this.excursionEnabled : this.wickEnabled);
    const date = new Intl.DateTimeFormat('zh-TW', {
      timeZone: chartTimeZone(market, this.timeframe),
      year: 'numeric', month: '2-digit', day: '2-digit',
      ...(!['1D', '1W', '1M'].includes(this.timeframe) ? { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' } as const : {}),
    });
    const formatTime = (time: number) => date.format(new Date(time * 1000)) + (date.resolvedOptions().hour ? ' 台北' : '');
    this.maReturnDetails.clear();
    this.maReturnTotal = events.length;
    const marks: ReturnMark[] = [];
    for (const event of events) {
      if (!visibleReturnDistance(event.distance, this.maReturnMin)) continue;
      if (!this.barIndices.has(event.peakTime)) continue;
      const distance = formatMaReturnDistance(event.distance);
      const details = this.maReturnDetails.get(event.peakTime) ?? [];
      const above = event.side === 'above';
      const basis = event.kind === 'wick' ? (above ? '影線假突破' : '影線假跌破') :
        `${above ? '突破後最高點' : '跌破後最低點'}；${formatTime(event.startTime)} 穿越，${formatTime(event.returnTime)} 收回`;
      details.push(`${event.label} ${formatTime(event.peakTime)} ${distance}（${basis}）`);
      this.maReturnDetails.set(event.peakTime, details);
      marks.push({ time: event.peakTime, price: event.price, kind: event.kind, side: event.side,
        color: event.color, text: distance, distance: event.distance });
    }
    this.maReturnMarks.set(marks);
    if (this.maReturnSelectedTime !== null && !this.maReturnDetails.has(this.maReturnSelectedTime)) this.maReturnSelectedTime = null;
    this.maReturnSignature = signature;
    this.renderMaReturnReadout();
  }
  private maReturnClick = (param: MouseEventParams) => {
    if (!this.maReturnReadout) return;
    this.maReturnSelectedTime = typeof param.time === 'number' && this.maReturnDetails.has(param.time) ? param.time : null;
    this.scheduleVisualFrame();
  };
  private renderMaReturnReadout() {
    const element = this.maReturnReadout;
    if (!element) return;
    const count = this.maReturnTotal;
    const filter = this.maReturnMin > 0 ? ` · 幅度 ≥ ${this.maReturnMin}%：顯示 ${this.maReturnMarks.count} 筆` : '';
    const details = this.maReturnSelectedTime === null ? undefined : this.maReturnDetails.get(this.maReturnSelectedTime);
    const message = !this.loadedResult ? '等待 K 線資料…' :
      `已完成 ${count} 筆標記${filter}${details ? ' · ' + details.join('；') :
        this.maReturnMarks.count ? ' · 滑鼠移至或觸碰標記查看' : count ? ' · 均低於顯示門檻' : ' · 尚無符合區段。只分析本週期自行設定且顯示的均線；預設 EMA20 僅供顯示。'}`;
    if (element.textContent !== message) element.textContent = message;
  }
  private refreshMarkers() {
    this.markers.setMarkers(
      [...this.eventMarkers, ...this.researchMarkers].sort(
        (a, b) => Number(a.time) - Number(b.time),
      ),
    );
  }
  setSelection(id: string | null) {
    this.controller?.machine.select(id);
    this.controller?.refresh();
  }
  drawingVerticalBounds(id: string) {
    const machine = this.controller?.machine;
    const drawing = machine?.drawings.find(d => d.id === id);
    if (!machine || !drawing) return null;
    const ys = controlAnchors(drawing).map(anchor => machine.projection.toPoint(anchor)?.y)
      .filter((y): y is number => typeof y === 'number' && Number.isFinite(y));
    return ys.length ? { top: Math.min(...ys), bottom: Math.max(...ys) } : null;
  }
  /** The chart applies a new range on its next frame and reports the previous
   * one until then. A reload in between (cached weekly or monthly history) must
   * carry the range just asked for, not the one of the timeframe before it. */
  private setRange(range: LogicalSpan) {
    const pending = this.pendingRange = { from: range.from, to: range.to };
    this.chart.timeScale().setVisibleLogicalRange(range);
    requestAnimationFrame(() => { if (this.pendingRange === pending) this.pendingRange = null; });
  }
  private visibleRange(): LogicalSpan | null {
    return this.pendingRange ?? this.chart.timeScale().getVisibleLogicalRange();
  }
  returnToLatest() {
    const range = this.visibleRange();
    if (!range || !this.bars.length) return;
    this.setRange(latestViewRange(range, this.bars.length));
    this.scheduleView();
  }
  resetView() {
    this.setRange(restoreViewRange(undefined, this.bars.length));
    this.candles.priceScale().applyOptions({ autoScale: true });
    this.scheduleView();
  }
  futureArea() {
    const n = this.bars.length - 1;
    this.setRange({ from: Math.max(0, n - 80), to: n + 90 });
    this.scheduleView();
  }
  /** Pan to a real candle in the current buffer; never fetch, zoom or edit drawings. */
  jumpToDate(date: string): DateJumpResult {
    if (this.interacting) return { status: 'busy' };
    if (!this.mapper) return { status: 'unavailable' };
    const target = resolveChartDate(date, this.bars, this.timeframe, this.mapper.market, this.mapper.calendar, this.loadedResult);
    if (target.status !== 'ok') return target;
    if (!applyChartDateRange(this.chart.timeScale(), target.time)) return { status: 'unavailable' };
    this.scheduleView();
    return target;
  }
  zoom(factor: number) {
    const r = this.visibleRange();
    if (r) {
      const center = (r.from + r.to) / 2,
        half = ((r.to - r.from) / 2) * factor;
      this.setRange({ from: center - half, to: center + half });
      this.scheduleView();
    }
  }
  private cancelReleaseFrame() {
    if (this.releaseFrame) cancelAnimationFrame(this.releaseFrame);
    this.releaseFrame = 0;
  }
  private setInspecting(visible: boolean) {
    if (visible) this.host.toggleAttribute('data-inspecting', true);
    else {
      this.host.removeAttribute('data-inspecting');
      this.inspectionDetails.clear();
    }
  }
  private endInspection() {
    this.cancelReleaseFrame();
    this.crosshairAxisY = null;
    this.touchCursor = this.pinned = null;
    this.pinTouch.cancel();
    this.setInspecting(false);
  }
  private blurInspection = () => {
    if (this.bars.length) this.restoreLatestReadout();
    else this.endInspection();
  };
  private touchInput = (event: TouchEvent) => {
    this.gate.touch(event);
    // A finger already dragging a drawing keeps it; the cursor steps aside.
    if (this.pinned && event.type === 'touchstart' && this.controller?.machine.gesture) this.restoreLatestReadout(true);
    if (this.pinTouch.handle(event)) {
      event.stopImmediatePropagation();
      if (event.type !== 'touchstart' && event.cancelable) event.preventDefault();
      return;
    }
    this.cancelReleaseFrame();
    if (event.type === 'touchstart' && event.touches.length === 1) this.touchCursor = null;
    if (event.touches.length || (event.type !== 'touchend' && event.type !== 'touchcancel')) return;
    if (event.type === 'touchcancel') resetNativeTouch(event);
    else if (this.touchCursor && this.host.hasAttribute('data-inspecting')) this.pinned = this.cursorAt(this.touchCursor);
    this.touchCursor = null;
    // The library clears its cursor on touchend; put the pinned one back after
    // it. With nothing pinned (a system gesture, an alert), never leave one.
    this.releaseFrame = requestAnimationFrame(() => {
      this.releaseFrame = 0;
      if (this.pinned) this.applyPin();
      else if (!this.gate.allows() && this.host.hasAttribute('data-inspecting')) this.restoreLatestReadout(true);
    });
  };
  private plotCells(): HTMLElement[] {
    return this.chart.panes().flatMap(pane => {
      const row = pane.getHTMLElement();
      const cell = row?.tagName === 'TR' ? (row as HTMLTableRowElement).cells[1] : undefined;
      return cell ? [cell] : [];
    });
  }
  /** The series whose scale the horizontal line of a pane follows. */
  private paneSeries(pane: number): ISeriesApi<SeriesType> | null {
    if (pane === 0) return this.candles;
    return this.chart.panes()[pane]?.getSeries().find(series => (series.options().priceScaleId ?? 'right') === 'right') ?? null;
  }
  private cursorAt({ time, pane, y }: { time: number; pane: number; y: number }): PinnedCursor {
    const price = this.paneSeries(pane)?.coordinateToPrice(y) ?? null;
    return { time, pane, price: price === null || !Number.isFinite(price) ? null : price };
  }
  private pinSpot(): PinSpot | null {
    const pin = this.pinned;
    if (!pin) return null;
    const series = pin.price === null ? this.candles : this.paneSeries(pin.pane) ?? this.candles;
    const box = this.plotCells()[series === this.candles ? 0 : pin.pane]?.getBoundingClientRect();
    const x = this.chart.timeScale().timeToCoordinate(pin.time as UTCTimestamp);
    const close = this.bars[this.barIndices.get(pin.time) ?? -1]?.close;
    const price = pin.price ?? close;
    const y = price === undefined ? null : series.priceToCoordinate(price);
    return box && x !== null && y !== null ? { x: box.left + x, y: box.top + y } : null;
  }
  private movePin(spot: PinSpot) {
    const boxes = this.plotCells().map(cell => cell.getBoundingClientRect());
    if (!boxes.length || !this.bars.length) return;
    const below = boxes.findIndex(box => spot.y < box.bottom);
    const pane = below < 0 ? boxes.length - 1 : below, box = boxes[pane]!;
    const logical = this.chart.timeScale().coordinateToLogical(Math.max(0, Math.min(box.width - 1, spot.x - box.left)));
    if (logical === null) return;
    const bar = this.bars[Math.max(0, Math.min(this.bars.length - 1, Math.round(logical)))]!;
    this.pinned = this.cursorAt({ time: bar.time, pane, y: Math.max(0, Math.min(box.height - 1, spot.y - box.top)) });
    this.applyPin();
  }
  /** Draw the pinned cursor where its candle and price are now. */
  private applyPin() {
    const pin = this.pinned;
    const bar = pin && this.bars[this.barIndices.get(pin.time) ?? -1];
    if (!pin || !bar) return;
    const scale = this.chart.timeScale(), x = scale.timeToCoordinate(pin.time as UTCTimestamp);
    // Pinched, scrolled or jumped away from: it has nothing left to point at.
    if (x === null || x < 0 || x > scale.width()) { this.restoreLatestReadout(true); return; }
    const series = pin.price === null ? null : this.paneSeries(pin.pane);
    this.chart.setCrosshairPosition(series ? pin.price! : bar.close, pin.time as UTCTimestamp, series ?? this.candles);
    this.crosshairAxisY = !series || pin.pane === 0 ? this.candles.priceToCoordinate(series ? pin.price! : bar.close) : null;
    this.applyInspection(bar, true);
  }
  /** After the library's own handler has finished moving or clearing its cursor. */
  private queuePin() {
    if (this.pinQueued) return;
    this.pinQueued = true;
    queueMicrotask(() => {
      this.pinQueued = false;
      this.applyPin();
    });
  }
  /** WebKit replays a mouse move at the last tap when the page redraws. The library ignores it only
   * for half a second after a touch, so a finger holding still would lose the crosshair to that spot. */
  private strayMouse = (event: Event) => {
    if (this.gate.pressed) event.stopImmediatePropagation();
  };
  private hoverInput = (event: Event) => this.gate.pointer(event as PointerEvent);
  private hoverLeave = () => this.gate.leave();
  private applyInspection(bar: Bar | null, visible: boolean) {
    this.ohlcBar = bar;
    const inspecting = visible && !!bar;
    this.setInspecting(inspecting);
    // Foreign flow and P/E panes read the same candle as the price legend.
    chartReadoutSession(this.chart).select(inspecting ? bar!.time : undefined);
    this.scheduleVisualFrame();
  }
  private restoreLatestReadout(keepMaReturn = false) {
    this.endInspection();
    this.suppressCrosshairReadout = true;
    this.chart.clearCrosshairPosition();
    this.suppressCrosshairReadout = false;
    chartReadoutSession(this.chart).select(undefined);
    this.ohlcBar = this.bars.at(-1) ?? null;
    if (!keepMaReturn) this.maReturnSelectedTime = null;
    this.scheduleVisualFrame();
  }
  private crosshair = (param: MouseEventParams) => {
    if (this.suppressCrosshairReadout || !this.bars.length) return;
    if (this.pinned) {
      // A pinch, an axis drag, new data or the library's own clean-up moved the
      // native cursor. Keep ours on its candle, unless a real mouse takes over.
      if (!param.point || !this.gate.hovers) { this.queuePin(); return; }
      this.pinned = null;
    }
    if (param.point && !this.gate.allows()) {
      // A compatibility mouse event after a tap, not a held finger or a hovering mouse.
      this.restoreLatestReadout(true);
      return;
    }
    if (this.maReturnReadout && typeof param.time === 'number' && this.maReturnDetails.has(param.time)) {
      this.maReturnSelectedTime = param.time;
    }
    const data = param.seriesData.get(this.candles);
    // Missing point means the crosshair left the pane. A point with no candle is drawing space.
    const bar = typeof param.time === 'number' && data && 'open' in data
      ? this.bars[this.barIndices.get(param.time) ?? -1] ?? null : null;
    this.crosshairAxisY = bar && param.paneIndex === 0 ? param.point?.y ?? null : null;
    this.touchCursor = bar && param.point && this.gate.pressed
      ? { time: bar.time, pane: param.paneIndex ?? 0, y: param.point.y } : null;
    if (param.point && !bar) this.chart.clearCrosshairPosition();
    this.applyInspection(param.point ? bar : this.bars.at(-1) ?? null, !!param.point && !!bar);
  };
  private scheduleVisualFrame() {
    if (this.ohlcRaf) return;
    this.ohlcRaf = requestAnimationFrame(() => {
      this.ohlcRaf = 0;
      this.renderHeader();
    });
  }
  private refreshStrokeWidths() {
    this.indicators.refreshStrokeWidths(
      this.atr,
      this.bars.at(-1)?.close ?? Number.NaN,
      (price) => this.candles.priceToCoordinate(price),
    );
  }
  private hasAtrWidths() {
    const hasIndicator = this.indicatorInstances.some(
      (instance) =>
        instance.type !== 'Volume' &&
        instance.widthMode === 'atr' &&
        (!instance.scope.timeframe || instance.scope.timeframe === this.timeframe),
    );
    const drawings = this.controller?.machine.drawings ??
      this.allDrawings.filter((drawing) => drawingVisible(drawing, this.symbol, this.timeframe));
    return hasIndicator || drawings.some((drawing) => drawing.visible && drawing.style.widthMode === 'atr');
  }
  private scheduleStrokeRefresh() {
    if (this.hasAtrWidths()) this.scheduleVisualFrame();
  }
  private pointerDown = (event: PointerEvent) => {
    this.activePointers.add(event.pointerId);
  };
  private pointerMove = (event: PointerEvent) => {
    if (event.buttons !== 0 || this.activePointers.has(event.pointerId)) this.scheduleStrokeRefresh();
  };
  private pointerEnd = (event: PointerEvent) => {
    if (!this.activePointers.delete(event.pointerId)) return;
    // Releasing a pointer is not leaving a candle: v5 can leave a tracked
    // cursor on screen after touchend (and always after a mouse click).
    this.scheduleStrokeRefresh();
  };
  private clearActivePointers = () => {
    if (!this.activePointers.size) return;
    this.activePointers.clear();
    this.scheduleStrokeRefresh();
  };
  private scaleInput = () => this.scheduleStrokeRefresh();
  private updateLatestVisibility(range: { from: number; to: number } | null) {
    const last = this.bars.length - 1;
    const away = !!range && last >= 0 && (range.to < last || range.from > last);
    if (away !== ('awayFromLatest' in this.host.dataset)) {
      if (away) this.host.dataset.awayFromLatest = 'true';
      else delete this.host.dataset.awayFromLatest;
    }
  }
  private refreshEdgeTicks() {
    if (this.tickFrame || !this.edgeTicks.needsRefresh()) return;
    this.tickFrame = requestAnimationFrame(() => {
      this.tickFrame = 0;
      if (!this.edgeTicks.needsRefresh()) return;
      this.edgeTicks.clear();
      this.chart.timeScale().applyOptions({}); // invalidate only the cached formatted marks
    });
  }
  private logicalRangeChanged = (range: { from: number; to: number } | null) => {
    this.refreshEdgeTicks();
    this.updateLatestVisibility(range);
    // The idle legend is fixed and still describes the latest candle, so a plain
    // pan or pinch needs no text or layout work. Only a cursor's candle moves.
    if (this.pinned) this.queuePin();
    else if (this.host.hasAttribute('data-inspecting')) this.scheduleVisualFrame();
    else this.scheduleStrokeRefresh();
  };
  private syncInspectionBounds() {
    const frame = this.host.parentElement;
    if (!frame?.classList.contains('chart-plot-frame')) return;
    // The rendered pane may lag a scale visibility change by one layout pass.
    // LWC priceScale().width() can throw when the new axis widget isn't
    // mounted yet (e.g. licensed foreign-flow across a viewport breakpoint).
    // Read the mounted price pane's real gutters, not its pending options.
    const row = this.chart.panes()[0]?.getHTMLElement();
    if (row?.tagName !== 'TR') return;
    const cells = (row as HTMLTableRowElement).cells;
    if (cells.length !== 3 || !cells[1]?.offsetWidth) return;
    const gutters = [['left', cells[0]!.offsetWidth], ['right', cells[2]!.offsetWidth]] as const;
    for (const [axis, width] of gutters) {
      const property = '--chart-inspect-' + axis, inset = width + 'px';
      if (frame.style.getPropertyValue(property) !== inset) frame.style.setProperty(property, inset);
    }
  }
  /** The legend is always on the price pane (TradingView style). At rest it is
   * fixed at the top left, so panning, zooming and live prices never move it.
   * While inspecting it steps aside only if it would cover the read candle. */
  private placeInspection(bar: Bar | null) {
    const frame = this.host.parentElement, overlay = this.header.closest<HTMLElement>('.chart-overlay');
    if (!frame || !overlay || overlay.parentElement !== frame) return;
    this.syncInspectionBounds();
    const scale = this.chart.timeScale(), firstPane = this.chart.panes()[0];
    const read = this.host.hasAttribute('data-inspecting') ? bar : null;
    const x = read ? scale.timeToCoordinate(read.time as UTCTimestamp) : null;
    const high = read ? this.candles.priceToCoordinate(read.high) : null, low = read ? this.candles.priceToCoordinate(read.low) : null;
    const safeHeight = (firstPane?.getHeight() ?? 0) * (this.dailyVolumePane ? 1 : .78);
    this.inspectionSpot = !firstPane || x === null || high === null || low === null ? null
      : inspectionCorner(scale.width(), safeHeight, overlay.offsetWidth, overlay.offsetHeight,
        { x, top: Math.min(high, low), bottom: Math.max(high, low), halfBar: Math.max(1, scale.options().barSpacing / 2) },
        this.inspectionSpot);
    const point = this.inspectionSpot ?? { x: 3, y: 3 };
    for (const [key, value] of [['--inspect-x', point.x], ['--inspect-y', point.y]] as const) {
      const px = Math.round(value) + 'px';
      if (frame.style.getPropertyValue(key) !== px) frame.style.setProperty(key, px);
    }
  }
  private scaleSizeChanged = () => {
    this.refreshEdgeTicks();
    this.syncInspectionBounds();
    this.scheduleVisualFrame();
  };
  setStockReadoutMarket(symbol: string, market: StockPriceMarket | null) {
    if (this.stockReadoutMarket?.symbol === symbol && this.stockReadoutMarket.market === market) return;
    this.stockReadoutMarket = { symbol, market };
    // React calls this from a layout effect, sometimes while a ResizeObserver is
    // delivering. Repaint the legend on the next frame so its new width cannot
    // resize an observed element inside that delivery (WebKit reports a loop).
    if (this.symbol === symbol) this.scheduleVisualFrame();
  }
  private renderHeader() {
    // The floating legend must never tint price badges or axis ticks. Axis
    // sizes vary as price formats, pane series and crosshair labels change.
    this.host.toggleAttribute('data-has-bars', this.bars.length > 0);
    if (this.crosshairTicks.move(this.compactPhone?.matches ? this.crosshairAxisY : null)) {
      // Normal cursor movement only repaints LWC's top canvas. Invalidate the
      // base right scale when a tick needs to vanish or come back (not every move).
      this.candles.priceScale().applyOptions({});
    }
    this.renderMaReturnReadout();
    this.refreshStrokeWidths();
    const b = this.ohlcBar;
    this.callbacks.inspectVolume?.(b ? this.legacyVolumeValues.get(b.time) ?? null : null,
      b ? this.legacyVolumeAverageValues.get(b.time) ?? null : null,
      b ? this.indicatorInstances.flatMap(i => {
        if (!i.visible || i.type === 'Volume' || i.symbol !== this.symbol || (i.scope.timeframe && i.scope.timeframe !== this.timeframe)) return [];
        const value = this.indicators.valueAt(i.id, b.time);
        return value === null ? [] : [{ name: i.type + ' ' + i.period, text: this.priceFormatter?.(value) ?? formatPrice(value, this.pricePrecision), color: i.color }];
      }) : []);
    if (!b) {
      this.header.textContent = this.bars.length ? '此處無 K 棒' : '';
      this.header.style.color = '';
      this.header.removeAttribute('title');
      this.renderLegend();
      this.placeInspection(null);
      return;
    }
    const index = this.barIndices.get(b.time) ?? -1,
      previous = index > 0 ? this.bars[index - 1].close : b.open,
      change = b.close - previous;
    const market = this.stockReadoutMarket?.symbol === this.symbol ? this.stockReadoutMarket.market : null;
    const price = market ? (value: number) => formatStockPrice(value, market, b.close)
      : this.priceFormatter ?? ((value: number) => formatPrice(value, this.pricePrecision));
    const movePrice = market ? (value: number) => formatStockMove(value, market, b.close, previous) : price;
    const candleDay = indexCandleDay(this.symbol, this.timeframe, b.time)
      ?? (this.timeframe === '1D' ? foreignIndexDailyDate(this.symbol, b.time) : null);
    const dateLabel = candleDay ? formatDateTime(candleDay, false) + ' 日K' : this.mapper?.market.market === 'TW'
      ? taipeiChartLabel(b.time as UTCTimestamp, this.timeframe)
      : this.timeframe === '1D' && this.mapper ? calendarDate(b.time, this.mapper.market).replaceAll('-', '/') : '';
    const prices = [`O ${price(b.open)}`, `H ${price(b.high)}`, `L ${price(b.low)}`, `C ${price(b.close)}`];
    const move = formatCandleChange(change, previous, movePrice);
    let note = '';
    if (b.volumeSuspect) {
      const clock = new Date(b.time * 1000).toLocaleTimeString('en-GB', { timeZone: 'Asia/Taipei', hour: '2-digit', minute: '2-digit' });
      note = clock + ' 量柱與同場累計量不符，疑似來源異常，保留原量';
    }
    const compact = !!this.compactPhone?.matches && !!this.header.closest('.chart-overlay');
    const year = compact && this.mapper ? calendarDate(Date.now() / 1000, this.mapper.market).slice(0,4) : '';
    const shownDate = compact ? inspectionDate(dateLabel, year) : dateLabel;
    const digits = compact ? this.indexDigits() : null;
    const points = (value: number) => formatPrice(value, digits ?? 2);
    renderInspectionHeader(this.header, shownDate, prices, move, note,
      [dateLabel, prices.join('   '), move, note].filter(Boolean).join(' · '),
      digits !== null ? {
        date: shownDate.replace(' 日K', ''),
        prices: [`O ${points(b.open)}`, `H ${points(b.high)}`, `L ${points(b.low)}`, `C ${points(b.close)}`],
        change: formatCandleChange(change, previous, Math.abs(change) < 10 ? price : points),
      } : undefined);
    this.header.style.color = change >= 0 ? this.upDown.up : this.upDown.down;
    this.renderLegend();
    const studies = this.legend ?? this.header.parentElement?.querySelector<HTMLElement>('.mexc-inspect-studies');
    if (studies) fitInspectionChips(studies);
    this.placeInspection(b);
  }
  private renderLegend() {
    if (!this.legend) return;
    const bar = this.ohlcBar;
    // This readout is always about the latest session, not the crosshair day.
    this.legend.toggleAttribute('data-historical-candle', bar?.time !== this.bars.at(-1)?.time);
    const turnover = this.shownTurnover;
    const taiwanWeighted = this.symbol === '^TWII' && !turnover;
    const reconstructed = taiwanWeighted && isReconstructedIntradayIndexVolume(bar);
    const auctionWithoutSize = !!bar && this.loadedResult?.sessionCloseObservations?.includes(bar.time) && bar.volume === 0;
    const volumeScope = this.loadedResult && chartVolumeScope(this.loadedResult, this.symbol, bar?.time);
    const compactVolume = !!this.compactPhone?.matches && this.legend.classList.contains('indicator-chips');
    const setValue = (
      target: Element | null,
      value: number | null,
      format: 'number' | 'volume',
      hidden = false,
    ) => {
      if (!target) return;
      const average = target.hasAttribute('data-volume-average');
      const volumeSymbol = turnover ? TURNOVER_UNIT : this.symbol;
      const taiwanLots = format === 'volume' && marketVolumeUnit(volumeSymbol) === '張';
      const name = target.parentElement?.querySelector('[data-indicator-volume-label]');
      // Before a candle loads, React knows the selected source but the engine may not know its symbol yet.
      if (format === 'volume' && !average && name && bar) {
        const label = turnover ? '成交金額' : taiwanWeighted ? TWII_VOLUME_LABEL : '成交量';
        if (name.textContent !== label) name.textContent = label;
      }
      target.textContent = hidden
        ? 'Hidden'
        : value === null
          ? 'N/A'
          : format === 'volume'
            ? compactVolume ? inspectionVolume(value, volumeSymbol, average) : formatMarketVolume(value, volumeSymbol, average && marketVolumeUnit(volumeSymbol) === '股' ? 0 : 3)
            : formatPrice(value, 2);
      const digits = this.indexDigits();
      const short = hidden || value === null || !compactVolume ? null
        : format === 'volume' ? indexVolumeShort(value, volumeSymbol, average)
        : digits !== null ? formatPrice(value, digits) : null;
      const measured = format === 'volume' && !hidden && value !== null;
      const observation = measured && auctionWithoutSize && !target.hasAttribute('data-volume-average');
      const unknownTaiwanIndex = format === 'volume' && !hidden && !target.hasAttribute('data-volume-average') && !!bar
        && Object.hasOwn(TAIWAN_INDEX_EXCHANGES, this.symbol)
        && (bar.volumeUnknown || bar.volume === 0 || this.loadedResult?.missingVolumeAt?.includes(bar.time));
      const incompleteOtcAverage = (turnover || this.symbol === '^TWOII' && this.timeframe === '1D') && !hidden
        && !!bar && format === 'volume' && target.hasAttribute('data-volume-average') && value === null;
      if (unknownTaiwanIndex || incompleteOtcAverage) target.textContent = '—';
      else if (observation) target.textContent = '量未提供';
      setPhoneText(target, unknownTaiwanIndex || incompleteOtcAverage || observation ? null : short);
      const fullVolume = measured ? formatMarketVolume(value, volumeSymbol) : '';
      const exact = measured && taiwanLots && Math.abs(value) >= 1000 ? formatMarketVolumeDetail(value, volumeSymbol) : '';
      const title = turnover && format === 'volume' && !hidden && bar
        ? value !== null ? average ? `近 20 根的平均成交金額。${turnover.notice}` : turnoverNote(turnover, bar.time, this.timeframe, this.mapper?.market ?? getMarketProfile(this.symbol))
          : average ? '近 20 根沒有完整的成交金額，無法計算 MA20。' : '交易所的成交金額還沒公布，或這段期間不在已發布的資料內（2021 年起）。'
        : incompleteOtcAverage ? '近 20 個交易日沒有完整、同口徑的成交量，無法計算 MA20。'
        : measured && taiwanWeighted ? (reconstructed && !average ? `${INTRADAY_VOLUME_NOTE}。` : '') + TWII_SOURCE_VOLUME_NOTE
        : unknownTaiwanIndex ? '指數來源未提供這根 K 棒的成交量，並非零成交。'
        : observation ? '來源僅提供收盤價，未提供競價成交量；不代表零成交。'
        : measured ? [exact, compactVolume && fullVolume !== target.textContent ? fullVolume : null, volumeScope].filter(Boolean).join(' · ') : '';
      if (title) target.setAttribute('title', title);
      else target.removeAttribute('title');
    };
    // The display-only default MA20 chip is not a configured indicator, but its readout works the same way.
    const rows = this.legend.querySelectorAll<HTMLElement>('[data-indicator-id], [data-default-indicator-id]');
    for (const row of rows) {
      const id = row.dataset.indicatorId ?? row.dataset.defaultIndicatorId,
        instance = this.indicatorInstances.find((item) => item.id === id),
        inScope =
          !!instance && (!instance.scope.timeframe || instance.scope.timeframe === this.timeframe),
        hidden = !!instance && (!instance.visible || !inScope),
        value = id && bar && instance && inScope ? this.indicators.valueAt(id, bar.time) : null;
      setValue(
        row.querySelector('[data-indicator-value]'),
        bar ? value : null,
        instance?.type === 'Volume' ? 'volume' : 'number',
        hidden,
      );
      const averageTarget = row.querySelector('[data-volume-average]');
      if (averageTarget) {
        const average =
          id && bar && instance?.type === 'Volume' && inScope
            ? this.indicators.volumeAverageAt(id, bar.time)
            : null;
        setValue(averageTarget, bar ? average : null, 'volume', hidden);
      }
    }
    const legacyRow = this.legend.querySelector('[data-legacy-volume]'),
      legacyValue = bar ? (this.legacyVolumeValues.get(bar.time) ?? null) : null,
      legacyAverage = bar ? (this.legacyVolumeAverageValues.get(bar.time) ?? null) : null;
    setValue(
      legacyRow?.querySelector('[data-volume-value]') ?? null,
      legacyValue,
      'volume',
      !this.legacyVolumeVisible,
    );
    setValue(
      legacyRow?.querySelector('[data-volume-average]') ?? null,
      legacyAverage,
      'volume',
      !this.legacyVolumeVisible,
    );
  }
  private clearLegendReadouts() {
    this.legend
      ?.querySelectorAll('[data-indicator-value], [data-volume-average], [data-volume-value]')
      .forEach((target) => {
        target.textContent = 'N/A';
        setPhoneText(target, null);
        target.removeAttribute('title');
      });
  }
  private cancelOhlcFrame() {
    if (this.ohlcRaf) cancelAnimationFrame(this.ohlcRaf);
    this.ohlcRaf = 0;
  }
  private scheduleView = () => {
    if (this.viewTimer) clearTimeout(this.viewTimer);
    this.viewTimer = setTimeout(() => {
      this.viewTimer = null;
      this.saveView();
    }, 350);
  };
  private saveView() {
    if (this.bars.length) {
      const r = this.visibleRange();
      if (r)
        this.callbacks.view(this.symbol, this.timeframe, captureViewRange(r, this.bars));
    }
  }
  flushView() {
    if (this.viewTimer) {
      clearTimeout(this.viewTimer);
      this.viewTimer = null;
      this.saveView();
    }
  }
  private detachController() {
    if (this.controller) {
      this.controller.destroy();
      this.candles.detachPrimitive(this.controller.primitive);
      this.controller = null;
    }
  }
  destroy() {
    this.corporateRail?.destroy();
    this.setMaReturnOverlay(null);
    this.clearMaReturnData();
    this.flushView();
    this.detachController();
    this.cancelOhlcFrame();
    this.activePointers.clear();
    this.endInspection();
    this.ohlcBar = null;
    this.barIndices.clear();
    this.bars = [];
    this.atr = null;
    this.indicatorInstances = [];
    this.legacyVolumeValues.clear();
    this.legacyVolumeAverageValues.clear();
    this.legacyVolumeVisible = false;
    this.indicators.clear();
    this.volume.setData([]);
    this.volumeAverage.setData([]);
    this.renderHeader();
    this.clearLegendReadouts();
    this.inspectionDetails.dispose();
    this.legend = null;
    window.removeEventListener('blur', this.blurInspection);
    this.host.removeEventListener('pointerup', this.scheduleView);
    this.host.removeEventListener('pointerdown', this.pointerDown);
    this.host.removeEventListener('pointermove', this.pointerMove);
    this.host.removeEventListener('pointerup', this.pointerEnd);
    this.host.removeEventListener('pointercancel', this.pointerEnd);
    this.host.removeEventListener('lostpointercapture', this.pointerEnd);
    this.host.removeEventListener('wheel', this.scheduleView);
    this.host.removeEventListener('wheel', this.scaleInput);
    window.removeEventListener('pointerup', this.pointerEnd);
    window.removeEventListener('pointercancel', this.pointerEnd);
    window.removeEventListener('blur', this.clearActivePointers);
    this.shortPhone?.removeEventListener?.('change', this.fitDailyVolume);
    this.compactPhone?.removeEventListener?.('change', this.updateCompactAxis);
    this.activePointers.clear();
    this.chart.timeScale().unsubscribeVisibleLogicalRangeChange(this.logicalRangeChanged);
    this.chart.timeScale().unsubscribeSizeChange(this.scaleSizeChanged);
    for (const type of TOUCH_EVENTS) this.host.removeEventListener(type, this.touchInput, true);
    for (const type of MOUSE_CURSOR_EVENTS) this.host.removeEventListener(type, this.strayMouse, true);
    for (const type of HOVER_EVENTS) this.host.removeEventListener(type, this.hoverInput, true);
    this.host.removeEventListener('mouseleave', this.hoverLeave);
    this.chart.unsubscribeCrosshairMove(this.crosshair);
    this.candles.detachPrimitive(this.maReturnMarks);
    this.candles.detachPrimitive(this.compactMaAxis);
    this.candles.detachPrimitive(this.latestAxisBadge);
    if (this.tickFrame) cancelAnimationFrame(this.tickFrame);
    this.edgeTicks.clear();
    this.chart.remove();
  }
}
