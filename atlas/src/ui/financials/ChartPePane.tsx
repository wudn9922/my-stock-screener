import { palette } from '../../app/palette';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createTextWatermark, LineSeries, type IChartApi, type ISeriesApi, type MouseEventParams, type Time, type UTCTimestamp } from 'lightweight-charts';
import { alignPePane, pePaneStrokes, tradedPeCandles } from '../../chart/PePaneData';
import { loadFinancials, type FinancialsLoadResult } from '../../fundamentals/FinancialHistory';
import { buildPeRiver } from '../../fundamentals/peRiver';
import { marketCalendar } from '../../market-data/MarketCalendar';
import type { Bar, BarResult } from '../../market-data/MarketDataProvider';
import { getMarketProfile } from '../../market-data/MarketProfile';
import { loadWeeklyPrices, type PriceLoad } from './PeRiverCard';

const TITLE = '歷史本益比 · 週收盤（倍）';
const COLOR = palette.accent;

async function loadDailyEvidence(symbol: string): Promise<Bar[] | null> {
  try {
    const { getDailyBarResult } = await import('../../app/dataSources');
    return tradedPeCandles((await getDailyBarResult(symbol)).bars);
  } catch { return null; }
}

export default function ChartPePane({ symbol, timeframe, result, chart }: {
  symbol: string; timeframe: '1D' | '1W'; result: BarResult; chart: IChartApi;
}) {
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<{ financials: FinancialsLoadResult; prices: PriceLoad; dailyEvidence: readonly Bar[] | null }>();
  const [failed, setFailed] = useState(false);
  const readout = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const abort = new AbortController();
    void Promise.all([
      loadFinancials(symbol, attempt > 0),
      loadWeeklyPrices(symbol, abort.signal),
      timeframe === '1W' ? loadDailyEvidence(symbol) : Promise.resolve([]),
      marketCalendar.ensure(Date.now()),
    ]).then(([financials, prices, dailyEvidence]) => {
      if (!abort.signal.aborted) setLoaded({ financials, prices, dailyEvidence });
    }).catch(() => {
      if (!abort.signal.aborted) setFailed(true);
    });
    return () => abort.abort();
  }, [symbol, timeframe, attempt]);
  const model = useMemo(() => loaded?.financials.status === 'ok' && loaded.prices.status === 'ok'
    ? buildPeRiver(loaded.financials.data, loaded.prices.bars, { asOfSec: loaded.prices.asOfSec, priceBasis: loaded.prices.priceBasis })
    : null, [loaded]);
  const segments = useMemo(() => model?.status === 'ok' && loaded?.prices.status === 'ok'
    ? alignPePane(model.model.points, timeframe === '1D' ? tradedPeCandles(result.bars) : result.bars, timeframe, getMarketProfile(symbol),
      Math.min(loaded.prices.asOfSec, result.asOf ?? Infinity, Date.now() / 1000), marketCalendar, loaded.dailyEvidence ?? undefined)
    : [], [model, loaded, result, timeframe, symbol]);
  const hasData = segments.length > 0;
  const paneRef = useRef<{
    watermark: ReturnType<typeof createTextWatermark<Time>>;
    trend: ISeriesApi<'Line'>;
    dots: ISeriesApi<'Line'>;
  } | null>(null);
  useLayoutEffect(() => {
    if (!hasData) return;
    const pane = chart.addPane();
    const common = { color: COLOR, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
    const trend = chart.addSeries(LineSeries, { ...common, lineWidth: 2, pointMarkersVisible: false }, pane.paneIndex());
    const dots = chart.addSeries(LineSeries, { ...common, lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 2 }, pane.paneIndex());
    pane.setStretchFactor(chart.panes()[0]!.getStretchFactor() * 0.30);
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
    const state = paneRef.current;
    if (!state) return;
    const { line, isolated } = pePaneStrokes(segments);
    state.trend.setData(line.map(point => ({ ...point, time: point.time as UTCTimestamp })));
    state.dots.setData(isolated.map(point => ({ ...point, time: point.time as UTCTimestamp })));
    const points = segments.flat();
    const byTime = new Map(points.map(point => [point.time, point]));
    let lastValue = '';
    const render = (event?: MouseEventParams) => {
      const point = typeof event?.time === 'number' ? byTime.get(event.time) : points.at(-1);
      const value = point ? `${point.label} · ${point.value.toFixed(1)} 倍` : '該 K 棒無週收盤值';
      if (value === lastValue) return;
      lastValue = value;
      state.watermark.applyOptions({ lines: [{ text: TITLE, fontSize: 11, color: COLOR }, { text: value, fontSize: 11, color: COLOR }] });
      if (readout.current) readout.current.textContent = value;
    };
    const showAt = (event: MouseEventParams) => render(event);
    render();
    chart.subscribeCrosshairMove(showAt);
    chart.subscribeClick(showAt);
    return () => {
      chart.unsubscribeCrosshairMove(showAt);
      chart.unsubscribeClick(showAt);
    };
  }, [chart, segments]);
  if (hasData) return <span className="sr-only" data-testid="pe-history-pane">{TITLE} <span ref={readout} /></span>;
  const error = failed || loaded?.dailyEvidence === null || (loaded && loaded.financials.status !== 'ok' && loaded.financials.status !== 'missing') || loaded?.prices.status === 'error';
  const message = error ? '歷史本益比暫時無法載入。'
    : !loaded ? '載入歷史本益比…'
    : loaded.financials.status !== 'ok' || loaded.prices.status !== 'ok' ? '此標的尚無歷史本益比資料。'
    : model?.status === 'unavailable' ? model.message
    : '此 K 線區間沒有可對齊的週收盤本益比。';
  return <div className="muted small" role="status" data-testid="pe-history-pane-status">
    {message}
    {error && <button type="button" className="ghost-button" onClick={() => { setLoaded(undefined); setFailed(false); setAttempt(value => value + 1); }}>重試</button>}
  </div>;
}
