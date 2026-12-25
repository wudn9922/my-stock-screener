import { palette } from '../../app/palette';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createTextWatermark, LineSeries, type IChartApi, type ISeriesApi, type Time, type UTCTimestamp } from 'lightweight-charts';
import { peObservationTime, pePaneSegments, pePaneStrokes, tradedPeCandles, type PeTimeframe } from '../../chart/PePaneData';
import { loadFinancials, type FinancialsLoadResult } from '../../fundamentals/FinancialHistory';
import { peAtPrices } from '../../fundamentals/peRiver';
import type { BarResult } from '../../market-data/MarketDataProvider';
import { chartReadoutSession } from '../foreignSessionSelection';
import { useCompactForeignFlow } from '../mobileForeignFlow';
import { marketCalendar } from '../../market-data/MarketCalendar';
import { getMarketProfile } from '../../market-data/MarketProfile';
import type { PeSessionCalendar } from '../../market-data/peSessionTiming';

const TITLES = { '1D': '歷史本益比 · 日收盤（倍）', '1W': '歷史本益比 · 週收盤（倍）', '1M': '歷史本益比 · 月收盤（倍）' } as const;
const COLOR = palette.accent;

export default function ChartPePane({ symbol, timeframe, result, chart }: {
  symbol: string; timeframe: PeTimeframe; result: BarResult; chart: IChartApi;
}) {
  const title = TITLES[timeframe];
  const [attempt, setAttempt] = useState(0);
  const [financials, setFinancials] = useState<FinancialsLoadResult>();
  const [failed, setFailed] = useState(false);
  const readout = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    let cancelled = false;
    const calendar = getMarketProfile(symbol).market === 'US' || timeframe === '1M' ? marketCalendar.ensure(Date.now()) : Promise.resolve();
    void Promise.all([loadFinancials(symbol, attempt > 0), calendar]).then(([loaded]) => {
      if (!cancelled) setFinancials(loaded);
    }).catch(() => {
      if (!cancelled) setFailed(true);
    });
    return () => { cancelled = true; };
  }, [symbol, timeframe, attempt]);
  const series = useMemo(() => {
    if (financials?.status !== 'ok') return null;
    const market = getMarketProfile(symbol);
    const asOf = Math.min(Date.now() / 1000, ...[result.quote?.asOf, result.asOf].filter((value): value is number => typeof value === 'number' && value > 0));
    // Weekly and monthly candles keep the old rule (any non-placeholder period); daily closes must be real trades.
    const candles = timeframe === '1D' ? tradedPeCandles(result.bars) : result.bars.filter(bar => !bar.noTrade);
    const calendar: PeSessionCalendar = { sessionForDate: (exchange, day) =>
      result.closedSessions?.includes(day) ? null : marketCalendar.sessionForDate(exchange, day) };
    const prices = candles.map(bar => ({
      time: bar.time, close: bar.close, observedAt: peObservationTime(bar.time, timeframe, market, asOf, timeframe === '1M' ? calendar : marketCalendar),
    }));
    return peAtPrices(financials.data, prices, result.priceBasis);
  }, [financials, result, timeframe, symbol]);
  const segments = useMemo(() => series?.status === 'ok'
    ? pePaneSegments(series.points, timeframe, getMarketProfile(symbol))
    : [], [series, timeframe, symbol]);
  const hasData = segments.length > 0;
  const compact = useCompactForeignFlow();
  const paneRef = useRef<{
    watermark: ReturnType<typeof createTextWatermark<Time>>;
    trend: ISeriesApi<'Line'>;
    dots: ISeriesApi<'Line'>;
  } | null>(null);
  useLayoutEffect(() => {
    if (!hasData) return;
    const pane = chart.addPane();
    const common = { color: COLOR, priceScaleId: 'right', priceLineVisible: false,
      lastValueVisible: false, crosshairMarkerVisible: false,
      priceFormat: { type: 'price' as const, precision: 1, minMove: 0.1 } };
    const trend = chart.addSeries(LineSeries, { ...common, lineWidth: 2, pointMarkersVisible: false }, pane.paneIndex());
    const dots = chart.addSeries(LineSeries, { ...common, lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 2 }, pane.paneIndex());
    trend.priceScale().applyOptions({ scaleMargins: { top: 0.26, bottom: 0.12 } });
    const watermark = createTextWatermark(pane, { horzAlign: 'left', vertAlign: 'top', lines: [] });
    paneRef.current = { watermark, trend, dots };
    return () => {
      paneRef.current = null;
      watermark.detach();
      chart.removeSeries(dots);
      chart.removeSeries(trend);
    };
  }, [chart, hasData]);
  useLayoutEffect(() => {
    const pane = paneRef.current?.trend.getPane();
    // Phones share their fixed viewport with foreign flow and independent
    // volume. Keep price the clear majority without remounting any pane.
    pane?.setStretchFactor(chart.panes()[0]!.getStretchFactor() * (compact ? 0.26 : 0.30));
  }, [chart, compact, hasData]);
  useLayoutEffect(() => {
    const state = paneRef.current;
    if (!state) return;
    const { line, isolated } = pePaneStrokes(segments);
    state.trend.setData(line.map(point => ({ ...point, time: point.time as UTCTimestamp })));
    state.dots.setData(isolated.map(point => ({ ...point, time: point.time as UTCTimestamp })));
    const points = segments.flat();
    const byTime = new Map(points.map(point => [point.time, point]));
    let lastValue = '';
    const session = chartReadoutSession(chart);
    const render = () => {
      const time = session.get();
      // Never present the previous valid P/E as the latest when the current EPS is a loss.
      const candle = time ?? result.bars.at(-1)?.time;
      const point = candle === undefined ? undefined : byTime.get(candle);
      const label = point?.label.replaceAll('-', '/');
      const value = point ? `${label} · ${point.value.toFixed(1)} 倍` : '該 K 棒沒有本益比（虧損或沒有已公布的 EPS）';
      if (value === lastValue) return;
      lastValue = value;
      // Keep the label next to the relevant plot instead of growing an extra row.
      state.watermark.applyOptions({ lines: [
        { text: title, fontSize: 11, color: COLOR },
        { text: point ? '本益比 ' + point.value.toFixed(1) + ' · ' + label : '本益比 無資料', fontSize: 11, color: COLOR },
      ] });
      if (readout.current) readout.current.textContent = value;
    };
    return session.subscribe(render);
  }, [chart, segments, title, result.bars]);
  if (hasData) return <span className="sr-only" data-testid="pe-history-pane">{title} <span ref={readout} /></span>;
  const error = failed || (financials && financials.status !== 'ok' && financials.status !== 'missing');
  const message = error ? '歷史本益比暫時無法載入。'
    : !financials ? '載入歷史本益比…'
    : financials.status !== 'ok' ? '此標的尚無歷史本益比資料。'
    : series?.status === 'unavailable' ? series.message
    : '此 K 線區間沒有可計算的本益比（虧損或沒有已公布的 EPS）。';
  return <div className="muted small" role="status" data-testid="pe-history-pane-status">
    {message}
    {error && <button type="button" className="ghost-button" onClick={() => { setFinancials(undefined); setFailed(false); setAttempt(value => value + 1); }}>重試</button>}
  </div>;
}
