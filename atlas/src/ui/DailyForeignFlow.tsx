import { palette } from '../app/palette';
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { reserveForeignFlowSpace, retainForeignTimeWindow, useNarrowForeignFlow } from './mobileForeignFlow';
import { HistogramSeries, LineStyle, type IChartApi, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts';
import { upDownColors, type ColorConvention } from '../app/sitePreferences';
import type { Bar } from '../market-data/MarketDataProvider';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { institutionsSchema, researchUrl, type Institutions } from '../report/research';
import { fetchMarketRecord } from '../report/researchStore';
import { followForeignSession, foreignSessionSelection } from './foreignSessionSelection';
import ForeignOwnershipTrend from './ForeignOwnershipTrend';
import { chipsForSymbol, isForeignStale, loadTwChips, type TwChipsLoadResult } from '../report/twChips';

type Props = { symbol: string; bars: Bar[]; chart: IChartApi; colors: ColorConvention };
const source = 'https://data.gov.tw/dataset/11856';
const signed = new Intl.NumberFormat('zh-TW', { signDisplay: 'exceptZero' });

// PaneApi.moveTo checks painted widgets; on reload a newly mounted P/E pane can
// exist in the chart model before the first paint. Keep ordering in that model.
export function placeForeignPane(chart: Pick<IChartApi, 'swapPanes'>, paneIndex: number) {
  for (let i = paneIndex; i > 1; i--) chart.swapPanes(i, i - 1);
}

function dailyFlow(bars: Bar[], rows: Institutions['rows'], symbol: string) {
  const market = getMarketProfile(symbol);
  const shares = new Map(rows.flatMap(({ date, foreignExDealer: { buy, sell, net } }) =>
    Number.isSafeInteger(buy) && Number.isSafeInteger(sell) && buy - sell === net ? [[date, net] as const] : []));
  return bars.map(({ time }) => {
    const date = sessionDate(time, market);
    return { time: time as UTCTimestamp, date, value: shares.get(date) };
  });
}

/** TPEx publishes per-security percentages under OGDL (dataset 20214).
 * Never infer a position from trades or use the all-market TWSE ownership feed here. */
function useForeignOwnership(symbol: string) {
  const [report, setReport] = useState<TwChipsLoadResult>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    void loadTwChips(attempt > 0).then(result => { if (active) setReport(result); });
    return () => { active = false; };
  }, [attempt]);
  const stock = report?.status === 'ok' ? chipsForSymbol(report.data, symbol) : null;
  const position = stock?.foreign;
  const old = position && (stock?.foreignSource?.status !== 'ok' || isForeignStale(position.asOf));
  return { position, old, report, retry: () => setAttempt(n => n + 1) };
}

function ForeignOwnership({ position, old, report, retry }: ReturnType<typeof useForeignOwnership>) {
  return <span className="foreign-position">
    <a href="https://data.gov.tw/dataset/20214" target="_blank" rel="noreferrer">外資及陸資持股比例</a>
    {' '}{position ? <>{position.pct.toFixed(2)}%（{position.asOf}{old ? '，較舊快照' : ''}）</> : !report ? '讀取中…'
      : report.status === 'ok' ? '未收錄' : <>暫無資料 <button type="button" onClick={retry}>重讀持股比例</button></>}
  </span>;
}

export default function DailyForeignFlow({ symbol, bars, chart, colors }: Props) {
  const ownership = useForeignOwnership(symbol);
  const narrow = useNarrowForeignFlow();
  const [expanded, setExpanded] = useState(false);
  const detailsId = useId();
  const [data, setData] = useState<Institutions>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const label = useRef<HTMLSpanElement>(null);
  const selection = useMemo(foreignSessionSelection, [chart, symbol]);
  const histogram = useRef<ISeriesApi<'Histogram'> | null>(null);
  const [ownershipHistogram, setOwnershipHistogram] = useState<{ chart: IChartApi; series: ISeriesApi<'Histogram'> } | null>(null);
  useEffect(() => {
    const abort = new AbortController();
    // Connectivity can return before fetch rejects or React paints the error.
    // Coalesce these events for this request; a successful fetch needs no replay.
    let state: 'loading' | 'failed' | 'finished' = 'loading';
    let reconnectedWhileLoading = false;
    const onOnline = () => {
      if (state === 'loading') reconnectedWhileLoading = true;
      else if (state === 'failed') {
        state = 'finished';
        setAttempt(n => n + 1);
      }
    };
    window.addEventListener('online', onOnline);
    setError('');
    void fetchMarketRecord('institutions', symbol, researchUrl, abort.signal).then(raw => {
      const record = institutionsSchema.parse(raw);
      if (record.market !== 'TWO' || record.symbol !== symbol) throw new Error('資料與股票代號不符');
      if (abort.signal.aborted) return;
      state = 'finished';
      setData(record);
    }).catch((cause: unknown) => {
      if (abort.signal.aborted) return;
      state = 'failed';
      if (reconnectedWhileLoading) onOnline();
      else setError(cause instanceof Error ? cause.message : '來源暫時無法讀取');
    });
    return () => {
      window.removeEventListener('online', onOnline);
      abort.abort();
    };
  }, [symbol, attempt]);
  const points = useMemo(() => data ? dailyFlow(bars, data.rows, symbol) : [], [bars, data, symbol]);
  const available = useMemo(() => points.filter((p): p is typeof p & { value: number } => p.value !== undefined), [points]);
  const hasValues = available.length > 0;
  const byTime = useMemo(() => new Map(points.map(p => [Number(p.time), p])), [points]);
  const model = useRef({ byTime, latest: points.at(-1) });
  const paint = useCallback(() => {
    if (!label.current) return;
    const { byTime, latest } = model.current;
    const selected = selection.get();
    const point = selected === undefined ? latest : byTime.get(selected);
    label.current.textContent = point ? `${point.date} · ${point.value === undefined ? '無資料' : signed.format(point.value) + ' 股'}` : '無對應交易日';
  }, [selection]);
  useLayoutEffect(() => {
    model.current = { byTime, latest: points.at(-1) };
    paint();
  }, [byTime, points, paint]);
  useLayoutEffect(() => selection.subscribe(paint), [selection, paint]);
  useLayoutEffect(() => followForeignSession(chart, selection), [chart, selection]);
  useLayoutEffect(() => {
    if (narrow && hasValues) return retainForeignTimeWindow(chart);
  }, [chart, narrow, hasValues]);
  useLayoutEffect(() => {
    if (!hasValues) {
      setOwnershipHistogram(null);
      return;
    }
    const pane = chart.addPane();
    const series = chart.addSeries(HistogramSeries, {
      base: 0, priceLineVisible: false, lastValueVisible: false,
      priceFormat: { type: 'volume' },
    }, pane.paneIndex());
    placeForeignPane(chart, pane.paneIndex());
    pane.setStretchFactor(chart.panes()[0]!.getStretchFactor() * 0.27);
    series.priceScale().applyOptions({ scaleMargins: { top: 0.12, bottom: 0.12 } });
    series.createPriceLine({ price: 0, color: palette.axis, lineWidth: 1, lineStyle: LineStyle.Solid, axisLabelVisible: false });
    histogram.current = series;
    setOwnershipHistogram({ chart, series });
    return () => {
      chart.removeSeries(series);
      histogram.current = null;
    };
  }, [chart, hasValues]);
  useLayoutEffect(() => {
    const { up, down } = upDownColors(colors);
    histogram.current?.setData(available.map(({ time, value }) => ({
      time, value, color: value === 0 ? palette.axis : value > 0 ? up : down,
    })));
    paint();
  }, [colors, available, paint]);
  useLayoutEffect(() => {
    if (narrow && histogram.current) return reserveForeignFlowSpace(chart, histogram.current);
  }, [chart, hasValues, narrow]);
  // Keep the mobile header independent of the selected candle; pointer moves only
  // update the mounted detail readout, so they never reflow the price pane.
  const { position, old, report } = ownership;
  const ratio = position ? `${position.pct.toFixed(2)}%${old ? '（較舊）' : ''}`
    : !report ? '讀取中' : report.status === 'ok' ? '未收錄' : '暫無資料';
  const flowStatus = error ? (error.includes('尚未收錄') ? '未收錄' : '無法取得')
    : !data ? '載入中' : !hasValues ? '區間無資料' : points.at(-1)?.value === undefined ? '末筆無資料' : data.status !== 'ok' ? '沿用快照' : '';
  return <>
    <button type="button" className="foreign-flow-disclosure" aria-label={`外資明細：櫃買，持股 ${ratio}${flowStatus ? '，' + flowStatus : ''}`}
      aria-expanded={expanded} aria-controls={detailsId}
      onClick={() => setExpanded(value => !value)}>
      <strong>櫃買外資</strong><span>持股 {ratio}</span>{flowStatus && <span>{flowStatus}</span>}
      <span className="foreign-flow-action">明細 {expanded ? '▴' : '▾'}</span>
    </button>
    <div id={detailsId} className="foreign-flow-details" data-expanded={expanded}>
      <a href={source} target="_blank" rel="noreferrer" title="櫃買中心 · 上櫃股票三大法人買賣明細資訊 · 政府資料開放授權條款第1版">櫃買中心 · 外資買賣超</a>
      <span>每日淨買賣股數（不含外資自營商）</span>
      <ForeignOwnership {...ownership} />
      <ForeignOwnershipTrend key={`shares:${symbol}`} symbol={symbol} bars={bars} chart={chart} selection={selection}
        histogram={hasValues && ownershipHistogram?.chart === chart ? ownershipHistogram.series : null} />
      {error ? <><span title={error}>{error.includes('尚未收錄') ? '此股尚無外資資料' : '資料無法取得'}</span><button type="button" onClick={() => setAttempt(n => n + 1)}>重試</button></>
        : !data ? <span>載入中…</span> : available.length ? <>
          <span ref={label} className="foreign-flow-value" />
          {points.at(-1)?.value === undefined && <span>最近有紀錄：{available.at(-1)!.date} · {signed.format(available.at(-1)!.value)} 股</span>}
          <small>{available[0]!.date} 至 {available.at(-1)!.date} · {available.length} 日{data.status !== 'ok' && ' · 沿用快照'}</small>
        </> : <span>目前 K 線區間無資料</span>}
    </div>
  </>;
}
