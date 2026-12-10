import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { LineSeries, type IChartApi, type ISeriesApi, type MouseEventParams, type UTCTimestamp } from 'lightweight-charts';
import type { Bar } from '../market-data/MarketDataProvider';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import './foreignOwnershipTrend.css';
import { foreignShareChipsForSymbol, formatCount, isForeignStale, loadTwChips, type ForeignShareChips, type TwChipsLoadResult } from '../report/twChips';

const source = 'https://data.gov.tw/dataset/20214';
const title = '外資及陸資總持股（股）';
const lineColor = '#2784c6';
type Point = { time: UTCTimestamp; value: number; date: string };

/** A missing observation lifts the pen. Only dates that already belong to the daily candle axis are plotted. */
export function ownershipSegments(bars: readonly Pick<Bar, 'time'>[], holding: ForeignShareChips, symbol: string): Point[][] {
  const market = getMarketProfile(symbol);
  const snapshots = new Map(holding.dates.map((date, i) => [date, holding.series[i]]));
  const segments: Point[][] = [];
  let segment: Point[] | undefined;
  for (const { time } of bars) {
    const date = sessionDate(time, market);
    const value = snapshots.get(date);
    if (value === null || value === undefined) {
      segment = undefined;
      continue;
    }
    if (!segment) segments.push(segment = []);
    segment.push({ time: time as UTCTimestamp, date, value });
  }
  return segments;
}

type Props = {
  symbol: string;
  bars: Bar[];
  chart: IChartApi;
  histogram: ISeriesApi<'Histogram'> | null;
};

export default function ForeignOwnershipTrend({ symbol, bars, chart, histogram }: Props) {
  const [report, setReport] = useState<TwChipsLoadResult>();
  const [enabled, setEnabled] = useState(false);
  const readout = useRef<HTMLOutputElement>(null);
  const selectedTime = useRef<number | undefined>(undefined);
  useEffect(() => {
    let active = true;
    void loadTwChips().then(result => { if (active) setReport(result); });
    return () => { active = false; };
  }, []);
  const holding = useMemo(() => report?.status === 'ok' ? foreignShareChipsForSymbol(report.data, symbol) : null, [report, symbol]);
  const segments = useMemo(() => holding ? ownershipSegments(bars, holding, symbol) : [], [bars, holding, symbol]);
  const points = useMemo(() => segments.flat(), [segments]);
  const hasTrend = segments.some(segment => segment.length >= 2);
  const canPlot = Boolean(histogram) && hasTrend;
  useLayoutEffect(() => {
    const pane = histogram?.getPane();
    if (!pane || !enabled || !canPlot) return;
    // Use a private overlay scale so neither the net-flow axis nor the main chart is rescaled.
    const lines = segments.map(segment => {
      const series = chart.addSeries(LineSeries, {
        priceScaleId: 'foreign-holding-shares', color: lineColor, lineWidth: 2,
        lastValueVisible: false, priceLineVisible: false, pointMarkersVisible: segment.length === 1,
        priceFormat: { type: 'price', precision: 0, minMove: 1 },
      }, pane.paneIndex());
      series.priceScale().applyOptions({ scaleMargins: { top: 0.12, bottom: 0.12 } });
      series.setData(segment.map(({ time, value }) => ({ time, value })));
      return series;
    });
    const byTime = new Map(points.map(point => [Number(point.time), point]));
    const update = (event?: MouseEventParams) => {
      if (event) selectedTime.current = event.time === undefined ? undefined : Number(event.time);
      if (!readout.current) return;
      const point = selectedTime.current === undefined ? points.at(-1) : byTime.get(selectedTime.current);
      readout.current.value = point ? `${point.date} · ${formatCount(point.value)} 股` : '該交易日無總持股紀錄';
    };
    update();
    chart.subscribeCrosshairMove(update);
    chart.subscribeClick(update);
    return () => {
      chart.unsubscribeCrosshairMove(update);
      chart.unsubscribeClick(update);
      lines.forEach(line => chart.removeSeries(line));
    };
  }, [chart, histogram, canPlot, enabled, points, segments]);

  const stale = holding && (report?.status !== 'ok' || report.data.sources.tpexShares?.status !== 'ok' || isForeignStale(holding.asOf));
  const latest = holding && `${formatCount(holding.count)} 股（${holding.asOf}${stale ? '，較舊快照' : ''}）`;
  // An invisible grid measuring cell reserves the widest real amount and full date before toggling.
  // Switching to the hover/keyboard readout must not add a legend row and shrink the main chart.
  const widestCount = useMemo(() => holding?.series.reduce<number>((max, value) => Math.max(max, value ?? 0), 0), [holding]);
  const active = canPlot && enabled;
  return <span className="foreign-position">
    <a href={source} target="_blank" rel="noreferrer">櫃買中心 · {title}</a>
    {' '}{holding ? <>
      <span className="foreign-ownership-value" data-measure={`${formatCount(widestCount ?? holding.count)} 股（${holding.asOf}，較舊快照）`}>
        {active ? <output aria-label={title} ref={readout} tabIndex={0}
          aria-description="按左右方向鍵切換已收錄日期" onKeyDown={event => {
            if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
            event.preventDefault();
            event.stopPropagation();
            const index = selectedTime.current === undefined ? points.length - 1 : points.findIndex(point => Number(point.time) === selectedTime.current);
            const point = points[Math.max(0, Math.min(points.length - 1, index + (event.key === 'ArrowLeft' ? -1 : 1)))];
            if (!point) return;
            selectedTime.current = Number(point.time);
            event.currentTarget.value = `${point.date} · ${formatCount(point.value)} 股`;
          }} /> : <span>{latest}</span>}
      </span>
      {canPlot ? <>{' '}<button type="button" aria-pressed={active} title="藍線用總持股股數的獨立刻度"
        onClick={() => { selectedTime.current = undefined; setEnabled(value => !value); }}>
        總持股趨勢
      </button></>
      : <>{' '}<small>{points.length < 2 ? '目前區間不足兩筆快照，尚無趨勢' : !hasTrend ? '快照之間有缺漏，尚無連續趨勢' : '買賣超圖表尚無資料'}</small></>}
    </> : report ? '尚無已收錄快照' : '讀取中…'}
  </span>;
}
