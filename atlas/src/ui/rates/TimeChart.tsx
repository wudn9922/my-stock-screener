import { chartDayLabel } from '../marketPresentation';
import { palette } from '../../app/palette';
import { useEffect, useRef } from 'react';
import './timeChart.css';
import { keepRangeOnResize, type RangeKeeper } from '../keepRangeOnResize';
import { TimeBands, type TimeBand } from './TimeBands';
import {
  BaselineSeries,
  ColorType,
  CrosshairMode,
  LineSeries,
  LineStyle,
  PriceScaleMode,
  TickMarkType,
  createChart,
  createSeriesMarkers,
  type LogicalRange,
  type SeriesMarker,
  type IChartApi,
  type ISeriesApi,
  type MouseEventParams,
  type SeriesType,
  type Time,
} from 'lightweight-charts';

/**
 * Categorical slots validated for the dark chart surface (same order as the world overlay chart;
 * duplicated here so the lazily loaded rates view does not import the world page module).
 */
export const RATES_COLORS = [palette.accent, palette.orange, palette.green, palette.warn, palette.rose, palette.violet] as const;
/** Warning hue for inverted spreads (a state, not a price direction, so it ignores 紅漲綠跌). */
export const WARN_COLOR = palette.warn;

export interface ChartLine {
  id: string;
  color: string;
  /** `baseline`: filled above / below zero (spreads); the area below zero uses WARN_COLOR. */
  kind?: 'line' | 'baseline';
  width?: 1 | 2 | 3;
  dashed?: boolean;
  scale?: 'left' | 'right';
  markers?: readonly SeriesMarker<Time>[];
  /** Ascending YYYY-MM-DD dates; null values leave a gap. */
  points: { time: string; value: number | null }[];
}

export interface ChartScale {
  format?: (value: number) => string;
  logarithmic?: boolean;
  range?: { min: number; max: number };
}

/** `2024-01-05`, a business-day object or a UTC timestamp → `2024-01-05`. */
export function timeKey(time: Time | undefined): string | null {
  if (time === undefined) return null;
  if (typeof time === 'string') return time;
  if (typeof time === 'number') return new Date(time * 1000).toISOString().slice(0, 10);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${time.year}-${pad(time.month)}-${pad(time.day)}`;
}

const RIGHT_OFFSET = 2;

/** Cards build their lines while rendering; equal lines must not redraw the chart and drop the reader's zoom. */
export function sameLines(a: readonly ChartLine[], b: readonly ChartLine[]) {
  return a === b || a.length === b.length && a.every((line, i) => {
    const next = b[i]!;
    return line.id === next.id && line.color === next.color && line.kind === next.kind && line.width === next.width
      && line.dashed === next.dashed && line.scale === next.scale && line.markers === next.markers
      && (line.points === next.points || line.points.length === next.points.length
        && line.points.every((point, j) => point.time === next.points[j]!.time && point.value === next.points[j]!.value));
  });
}

function fitTimeRange(chart: IChartApi, leftPaddingBars: number, points: number) {
  const time = chart.timeScale();
  if (leftPaddingBars && points) time.setVisibleLogicalRange({ from: -leftPaddingBars, to: points - 1 + RIGHT_OFFSET });
  else time.fitContent();
}

/** A small lightweight-charts time-series chart in the site's dark style. */
export function TimeChart({
  lines: givenLines,
  format,
  ariaLabel,
  zeroLine = false,
  onHover, onPick,
  className = 'rates-time-chart',
  zoom = false,
  bands = [],
  leftScale,
  rightScale,
  showLastValues = true,
  zoomTitle,
  hideLatestLabel = false,
  leftPaddingBars = 0,
  fullYearTicks = false,
  alignTimeAxisEdges = false,
  countUnit = '點',
}: {
  lines: readonly ChartLine[];
  format: (value: number) => string;
  ariaLabel: string;
  zeroLine?: boolean;
  onPick?: (date: string) => void;
  onHover?: (values: Record<string, number> | null, time: string | null) => void;
  className?: string;
  zoom?: boolean;
  bands?: readonly TimeBand[];
  leftScale?: ChartScale;
  rightScale?: ChartScale;
  showLastValues?: boolean;
  zoomTitle?: string;
  hideLatestLabel?: boolean;
  leftPaddingBars?: number;
  fullYearTicks?: boolean;
  alignTimeAxisEdges?: boolean;
  countUnit?: string;
}) {
  const linesRef = useRef(givenLines);
  if (!sameLines(linesRef.current, givenLines)) linesRef.current = givenLines;
  const lines = linesRef.current;
  const hostRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const viewRef = useRef<RangeKeeper | null>(null);
  const seriesRef = useRef(new Map<string, ISeriesApi<SeriesType>>());
  const countRef = useRef<HTMLSpanElement>(null);
  const hoverOutput = useRef<HTMLSpanElement>(null);
  const pointsRef = useRef(0);
  const scaleRef = useRef({ leftScale, rightScale });
  scaleRef.current = { leftScale, rightScale };
  const pickRef = useRef(onPick);
  pickRef.current = onPick;
  const hoverRef = useRef(onHover);
  hoverRef.current = onHover;
  const formatRef = useRef(format);
  formatRef.current = format;
  const firstTickDay = fullYearTicks ? lines.reduce<string | null>((earliest, line) => {
    const day = timeKey(line.points[0]?.time);
    return day != null && (earliest == null || day < earliest) ? day : earliest;
  }, null) : null;
  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const chart = createChart(host, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: palette.bg },
        textColor: palette.axis,
        fontSize: 11,
        fontFamily: 'system-ui, -apple-system, "Segoe UI", sans-serif',
        attributionLogo: false,
      },
      grid: { vertLines: { visible: false }, horzLines: { color: palette.grid } },
      crosshair: {
        mode: CrosshairMode.Magnet,
        vertLine: { color: palette.crosshair, labelBackgroundColor: palette.label },
        horzLine: { color: palette.crosshair, labelBackgroundColor: palette.label },
      },
      leftPriceScale: { visible: false, borderVisible: false, scaleMargins: { top: 0.1, bottom: 0.08 } },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.1, bottom: 0.08 } },
      // A low minimum spacing lets fitContent show 20+ years of weekly points on a phone.
      timeScale: { borderVisible: false, rightOffset: RIGHT_OFFSET, minBarSpacing: 0.05,
        // Only opt-in cards align the first and last tick within the canvas.
        ...(alignTimeAxisEdges ? { fixLeftEdge: true, fixRightEdge: true } : {}),
        // Native edge alignment gives the full year space without adding fake bars.
        ...(fullYearTicks ? { fixLeftEdge: true, tickMarkFormatter: (time: Time, type: TickMarkType) => {
          const day = timeKey(time);
          return day && (day === firstTickDay || type === TickMarkType.Year)
            ? `\u2002${day.slice(0, 4)}\u2002` : null;
        } } : {}),
      },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: zoom, pinch: true, axisPressedMouseMove: zoom },
      localization: { locale: 'zh-TW', timeFormatter: chartDayLabel, ...(!scaleRef.current.leftScale && !scaleRef.current.rightScale ? { priceFormatter: (value: number) => formatRef.current(value) } : {}) },
    });
    chartRef.current = chart;
    const view = viewRef.current = keepRangeOnResize(chart);
    const series = seriesRef.current;
    const move = (param: MouseEventParams) => {
      if (!param.time || !param.point) {
        hoverRef.current?.(null, null);
        if (hoverOutput.current) hoverOutput.current.textContent = '';
        return;
      }
      const values: Record<string, number> = {};
      for (const [id, line] of series) {
        const point = param.seriesData.get(line) as { value?: number } | undefined;
        if (point && typeof point.value === 'number') values[id] = point.value;
      }
      hoverRef.current?.(values, timeKey(param.time));
      if (hoverOutput.current) hoverOutput.current.textContent = [timeKey(param.time), ...Object.entries(values).map(([id, value]) => {
        const api = series.get(id);
        const side = api?.options().priceScaleId === 'left' ? 'left' : 'right';
        const formatter = (side === 'left' ? scaleRef.current.leftScale : scaleRef.current.rightScale)?.format ?? formatRef.current;
        return id + ' ' + formatter(value);
      })].join(' · ');
    };
    const pick = (param: MouseEventParams) => {
      const day = timeKey(param.time);
      if (day) pickRef.current?.(day);
    };
    chart.subscribeClick(pick);
    chart.subscribeCrosshairMove(move);
    const updateRange = (range: LogicalRange | null) => {
      if (countRef.current && range) countRef.current.textContent = String(Math.min(pointsRef.current, Math.max(0, Math.min(pointsRef.current - 1, Math.floor(range.to)) - Math.max(0, Math.ceil(range.from)) + 1)));
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(updateRange);
    return () => {
      view.stop();
      viewRef.current = null;
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(updateRange);
      chart.unsubscribeClick(pick);
      chart.unsubscribeCrosshairMove(move);
      chart.remove();
      chartRef.current = null;
      series.clear();
    };
  }, [zoom, fullYearTicks, firstTickDay, alignTimeAxisEdges]);
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const series = seriesRef.current;
    for (const line of series.values()) chart.removeSeries(line);
    series.clear();
    chart.applyOptions({
      leftPriceScale: { visible: lines.some(line => line.scale === 'left'), mode: leftScale?.logarithmic ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal },
      rightPriceScale: { visible: lines.some(line => line.scale !== 'left'), mode: rightScale?.logarithmic ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal },
    });
    pointsRef.current = new Set(lines.flatMap(line => line.points.map(point => point.time))).size;
    for (const line of lines) {
      const scale = line.scale === 'left' ? leftScale : rightScale;
      const formatter = scale?.format ?? (leftScale || rightScale ? formatRef.current : undefined);
      const range = scale?.range;
      const common = {
        lineWidth: line.width ?? 2,
        lineStyle: line.dashed ? LineStyle.Dashed : LineStyle.Solid,
        priceLineVisible: false,
        lastValueVisible: showLastValues && !hideLatestLabel,
        crosshairMarkerRadius: 4,
        title: '',
        ...(line.scale ? { priceScaleId: line.scale } : {}),
        ...(formatter ? { priceFormat: { type: 'custom' as const, formatter, minMove: .01 } } : {}),
        ...(range ? { autoscaleInfoProvider: () => ({ priceRange: { minValue: range.min, maxValue: range.max } }) } : {}),
      } as const;
      const api: ISeriesApi<SeriesType> =
        line.kind === 'baseline'
          ? chart.addSeries(BaselineSeries, {
              ...common,
              baseValue: { type: 'price', price: 0 },
              topLineColor: line.color,
              topFillColor1: `${line.color}38`,
              topFillColor2: `${line.color}08`,
              bottomLineColor: WARN_COLOR,
              bottomFillColor1: `${WARN_COLOR}08`,
              bottomFillColor2: `${WARN_COLOR}55`,
            })
          : chart.addSeries(LineSeries, { ...common, color: line.color });
      api.setData(line.points.map((point) => (point.value === null ? { time: point.time } : { time: point.time, value: point.value })));
      if (line.markers?.length) createSeriesMarkers(api, [...line.markers]);
      series.set(line.id, api);
    }
    if (zeroLine) {
      const first = series.values().next().value;
      first?.createPriceLine({ price: 0, color: palette.crosshair, lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: '' });
    }
    viewRef.current?.show(() => fitTimeRange(chart, leftPaddingBars, pointsRef.current));
    if (countRef.current) countRef.current.textContent = String(pointsRef.current);
  }, [lines, zeroLine, leftScale, rightScale, zoom, showLastValues, hideLatestLabel, leftPaddingBars, fullYearTicks, firstTickDay, alignTimeAxisEdges]);
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !bands.length) return;
    const pane = chart.panes()[0];
    if (!pane) return;
    const overlay = new TimeBands(bands);
    pane.attachPrimitive(overlay);
    return () => { if (chartRef.current === chart) pane.detachPrimitive(overlay); };
  }, [bands, zoom, fullYearTicks, firstTickDay, alignTimeAxisEdges]);
  const changeZoom = (factor: number) => {
    const scale = chartRef.current?.timeScale();
    const range = scale?.getVisibleLogicalRange();
    const n = pointsRef.current;
    if (!scale || !range || !n) return;
    const count = Math.min(n, Math.max(Math.min(5, n), Math.round((range.to - range.from + 1) * factor)));
    const from = Math.max(0, Math.min(n - count, (range.from + range.to + 1 - count) / 2));
    viewRef.current?.move({ from, to: from + count - 1 });
  };
  const plot = <div ref={hostRef} className={className} role="img" aria-label={ariaLabel}
    data-chart-series={lines.map(line => line.id + ':' + (line.scale ?? 'right')).join('|')}
    data-chart-bands={bands.length} />;
  if (!zoom) return plot;
  const controls = <div className="time-chart-controls" role="group" aria-label={ariaLabel + ' 縮放'}>
      <button type="button" aria-label="縮小圖表" onClick={() => changeZoom(1.5)}>−</button>
      <button type="button" aria-label="放大圖表" onClick={() => changeZoom(2 / 3)}>＋</button>
      <button type="button" onClick={() => { const chart = chartRef.current; if (chart) viewRef.current?.show(() => fitTimeRange(chart, leftPaddingBars, pointsRef.current)); if (countRef.current) countRef.current.textContent = String(pointsRef.current); }}>重設</button>
      <span ref={countRef} aria-label="顯示資料點數">—</span><span>{countUnit}</span>
    </div>;
  return <div className="time-chart-interactive">
    {zoomTitle ? <div className="time-chart-heading"><h3>{zoomTitle}</h3>{controls}</div> : controls}
    {plot}
    {!onHover && <span ref={hoverOutput} className="time-chart-hover" aria-label="十字線數值" />}
  </div>;
}
