import { palette } from '../app/palette';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { LineSeries, type IChartApi, type AutoscaleInfoProvider, type UTCTimestamp } from 'lightweight-charts';
import type { Bar } from '../market-data/MarketDataProvider';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { FLOW_UNIT, flowPeriodStart, type FlowTimeframe } from '../chart/ForeignFlowPeriods';
import './foreignOwnershipTrend.css';
import { useCompactForeignFlow, useNarrowForeignFlow } from './mobileForeignFlow';
import type { ForeignNet } from './DailyForeignFlow';
import type { ForeignSession } from './foreignSessionSelection';
import { bandAxisFormat, foreignBands, formatLots, holdingLegendLots, inForeignBand, nothingShown, toLots, type ForeignPaneLegend } from './ForeignPaneLegend';
import { chipsForSymbol, foreignShareChipsForSymbol, isForeignStale, loadStockChips, type ForeignShareChips, type TwChipsLoadResult } from '../report/twChips';

const title = '外資及陸資總持股（張）';
const lineColor = palette.accent;
type Point = { time: UTCTimestamp; value: number; date: string };

/** A missing observation lifts the pen. Only dates that already belong to the candle axis are plotted;
 * a week or month shows the last holding published inside it, never a sum. */
export function ownershipSegments(bars: readonly Pick<Bar, 'time'>[], holding: ForeignShareChips, symbol: string,
  timeframe: FlowTimeframe = '1D'): Point[][] {
  const market = getMarketProfile(symbol);
  const snapshots = new Map<string, Omit<Point, 'time'>>();
  holding.dates.forEach((date, i) => {
    const value = holding.series[i];
    if (value !== null && value !== undefined && Number.isFinite(value) && value >= 0)
      snapshots.set(flowPeriodStart(date, timeframe), { date, value });
  });
  const segments: Point[][] = [];
  let segment: Point[] | undefined;
  for (const { time } of bars) {
    const snapshot = snapshots.get(flowPeriodStart(sessionDate(time, market), timeframe));
    if (!snapshot) {
      segment = undefined;
      continue;
    }
    if (!segment) segments.push(segment = []);
    segment.push({ time: time as UTCTimestamp, ...snapshot });
  }
  return segments;
}

// Two or three observations can span only a few horizontal pixels. Give the
// private scale a minimum 5% window rather than stretching a <1% move to fill
// the whole pane. Don't inject any synthetic values into the time series.
export const sparseHoldingScale: AutoscaleInfoProvider = original => {
  const info = original();
  if (!info?.priceRange) return info;
  const { minValue, maxValue } = info.priceRange;
  const mid = (minValue + maxValue) / 2;
  const half = Math.max(mid * 0.025, 1);
  if (maxValue - minValue >= 2 * half) return info;
  return { ...info, priceRange: { minValue: Math.max(0, mid - half), maxValue: mid + half } };
};

type Props = {
  symbol: string;
  timeframe: FlowTimeframe;
  bars: Bar[];
  chart: IChartApi;
  selection: ForeignSession;
  net: ForeignNet | null;
  legend: ForeignPaneLegend | null;
};

export default function ForeignOwnershipTrend(props: Props) {
  const { symbol } = props;
  const [report, setReport] = useState<TwChipsLoadResult>();
  useEffect(() => {
    let active = true;
    void loadStockChips(symbol).then(result => { if (active) setReport(result); });
    return () => { active = false; };
  }, [symbol]);
  const holding = useMemo(() => {
    if (report?.status !== 'ok') return null;
    const shares = foreignShareChipsForSymbol(report.data, symbol);
    const ratio = chipsForSymbol(report.data, symbol)?.foreign;
    return shares && ratio && shares.asOf === ratio.asOf ? { ...shares, pct: ratio.pct } : shares;
  }, [report, symbol]);
  const stale = holding && (report?.status !== 'ok' || report.data.sources.tpexShares?.status !== 'ok' || isForeignStale(holding.asOf));
  return <OwnershipPlot {...props} holding={holding} stale={!!stale} missing={report ? '尚無已收錄快照' : '讀取中…'} />;
}

export function OwnershipPlot({ symbol, timeframe, bars, chart, net, legend, selection, holding, stale, missing, listed = false }:
  Props & { holding: (ForeignShareChips & { pct?: number | null }) | null; stale: boolean; missing: string; listed?: boolean }) {
  const compact = useCompactForeignFlow();
  const narrow = useNarrowForeignFlow();
  const caption = listed ? '外資總持股（張）' : title;
  // Shown by default; the button hides the line.
  const [enabled, setEnabled] = useState(true);
  const readout = useRef<HTMLOutputElement>(null);
  const segments = useMemo(() => holding ? ownershipSegments(bars, holding, symbol, timeframe) : [], [bars, holding, symbol, timeframe]);
  const points = useMemo(() => segments.flat(), [segments]);
  const hasTrend = segments.some(segment => segment.length >= 2);
  const canPlot = Boolean(net) && hasTrend;
  // A week/month point carries its last holding date; the range starts at the first one published.
  const firstHoldingDate = timeframe === '1D' ? points[0]?.date : holding?.dates.find((_, i) => holding.series[i] !== null);
  useLayoutEffect(() => {
    if (!net) return;
    const showHoldingSeries = enabled && segments.length > 0;
    // Own both series' scale decisions here. Parent and child layout effects can
    // arrive in either order when the same chart crosses the phone breakpoint.
    // On a phone only the right scale is visible; give it to holdings if drawn
    // (including isolated points), otherwise keep the net histogram scale visible.
    const netScale = compact ? (showHoldingSeries ? 'foreign-net' : 'right') : listed && narrow ? 'listed-net' : 'left';
    const pane = net.series.getPane();
    // On a phone the readout is drawn inside the pane, for a listed stock as well.
    const bands = () => foreignBands(pane.getHeight(), !compact && listed ? 'none' : compact && enabled && hasTrend ? 'two' : 'one', showHoldingSeries);
    const flow = nothingShown(), held = segments.map(nothingShown);
    net.series.applyOptions({ priceScaleId: netScale, priceFormat: bandAxisFormat([flow], false),
      autoscaleInfoProvider: inForeignBand(() => bands().net, net.autoscale, flow) });
    const scaleMargins = { top: 0, bottom: 0 };
    net.series.priceScale().applyOptions({
      entireTextOnly: true,
      // Edge labels belong to a scale that fills the pane. Under the holding line the net bars have about
      // half of it, so closer ticks are what still puts a number on both sides of zero.
      ...(!listed && !compact ? showHoldingSeries ? { ensureEdgeTickMarksVisible: false, tickMarkDensity: 1.15 }
        : { ensureEdgeTickMarksVisible: true, tickMarkDensity: 1.5 } : {}),
      scaleMargins,
    });
    if (!showHoldingSeries) return;
    const lines = segments.map((segment, i) => {
      const series = chart.addSeries(LineSeries, {
        priceScaleId: 'right', color: lineColor, lineWidth: 2,
        lastValueVisible: false, priceLineVisible: false, pointMarkersVisible: segment.length <= 3,
        pointMarkersRadius: 2.5,
        autoscaleInfoProvider: inForeignBand(() => bands().holding, segment.length <= 3 ? sparseHoldingScale : undefined, held[i]),
        priceFormat: bandAxisFormat(held, true),
      }, pane.paneIndex());
      series.priceScale().applyOptions({ entireTextOnly: true, scaleMargins, borderVisible: false });
      series.setData(segment.map(({ time, value }) => ({ time, value: toLots(value) })));
      return series;
    });
    return () => { lines.forEach(line => chart.removeSeries(line)); };
  }, [chart, net, enabled, segments, listed, compact, narrow, hasTrend]);
  // A phone's price axis is only as wide as its labels. Keep the width it had when the line is
  // hidden or shown, so the candles stay where they are; another stock starts afresh.
  const heldAxis = useRef<{ width: number; before: number } | null>(null);
  const holdAxisWidth = () => {
    if (!compact) return;
    const width = chart.priceScale('right').width(), { minimumWidth } = chart.options().rightPriceScale;
    heldAxis.current ??= { width, before: minimumWidth };
    heldAxis.current.width = Math.max(width, minimumWidth);
    chart.applyOptions({ rightPriceScale: { minimumWidth: heldAxis.current.width } });
  };
  useLayoutEffect(() => () => {
    const held = heldAxis.current;
    heldAxis.current = null;
    // Leave a width that the page has set since (a rotated phone) alone.
    if (held && chart.options().rightPriceScale.minimumWidth === held.width)
      chart.applyOptions({ rightPriceScale: { minimumWidth: held.before } });
  }, [chart, symbol, compact]);
  useLayoutEffect(() => {
    if (!enabled || !canPlot) return;
    const byTime = new Map(points.map(point => [Number(point.time), point]));
    const unsubscribe = selection.subscribe(() => {
      const time = selection.get();
      const point = time === undefined ? points.at(-1) : byTime.get(time);
      legend?.setHolding({ text: point
        ? `持股 ${holdingLegendLots(point.value)}${holding?.asOf === point.date && holding.pct != null ? `（${holding.pct.toFixed(2)}%）` : ''}`
        : '持股 無紀錄', date: point?.date, color: palette.text, swatch: lineColor });
      if (readout.current) readout.current.value = point ? `${point.date} · ${formatLots(point.value)}` : `該${timeframe === '1D' ? '交易日' : FLOW_UNIT[timeframe]}無總持股紀錄`;
    });
    return () => {
      unsubscribe();
      legend?.setHolding(null);
    };
  }, [selection, canPlot, enabled, points, legend, holding, timeframe]);

  const latest = holding && `${formatLots(holding.count)}（${holding.asOf}${stale ? '，較舊快照' : ''}）`;
  // An invisible grid measuring cell reserves the widest real amount and full date before toggling.
  // Switching to the hover/keyboard readout must not add a legend row and shrink the main chart.
  const widestCount = useMemo(() => holding?.series.reduce<number>((max, value) => Math.max(max, value ?? 0), 0), [holding]);
  const active = canPlot && enabled;
  return <span className="foreign-position">
    {holding ? <>
      <span className="foreign-ownership-value visually-quiet" data-measure={`${formatLots(widestCount ?? holding.count)}（${holding.asOf}，較舊快照）`}>
        {active ? <output aria-label={caption} ref={readout} tabIndex={0}
          aria-description="按左右方向鍵切換已收錄日期" onKeyDown={event => {
            if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
            event.preventDefault();
            event.stopPropagation();
            const time = selection.get() ?? points.at(-1)?.time;
            if (time === undefined) return;
            const next = event.key === 'ArrowLeft' ? [...points].reverse().find(p => p.time < time) : points.find(p => p.time > time);
            if (next) selection.select(Number(next.time));
          }} /> : <span>{latest}</span>}
      </span>
      {canPlot ? <>{' '}<button type="button" className="ghost-button foreign-holding-toggle" aria-pressed={active} title="藍線用總持股張數的獨立刻度"
        onClick={() => { holdAxisWidth(); setEnabled(value => !value); }}>
        總持股趨勢
      </button></>
      : <>{' '}<small>{points.length < 2 ? '目前區間不足兩筆快照，尚無趨勢' : !hasTrend ? '快照之間有缺漏，尚無連續趨勢' : '買賣超圖表尚無資料'}</small></>}
      {!listed && firstHoldingDate && <small className="foreign-holding-range" data-testid="otc-holding-range">
        {' '}持股自 {firstHoldingDate}{segments.length > 1 && ` · 缺${FLOW_UNIT[timeframe]}不連線`}
      </small>}
    </> : missing}
  </span>;
}
