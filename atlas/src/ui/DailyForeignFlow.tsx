import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { HistogramSeries, LineStyle, type IChartApi, type ISeriesApi, type MouseEventParams, type UTCTimestamp } from 'lightweight-charts';
import { upDownColors, type ColorConvention } from '../app/sitePreferences';
import type { Bar } from '../market-data/MarketDataProvider';
import { getMarketProfile, sessionDate } from '../market-data/MarketProfile';
import { institutionsSchema, researchUrl, type Institutions } from '../report/research';
import { fetchMarketRecord } from '../report/researchStore';
import ForeignOwnershipTrend from './ForeignOwnershipTrend';
import { chipsForSymbol, isForeignStale, loadTwChips, type TwChipsLoadResult } from '../report/twChips';

type Props = { symbol: string; bars: Bar[]; chart: IChartApi; colors: ColorConvention };
const source = 'https://data.gov.tw/dataset/11856';
const signed = new Intl.NumberFormat('zh-TW', { signDisplay: 'exceptZero' });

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
function ForeignOwnership({ symbol }: { symbol: string }) {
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
  return <span className="foreign-position">
    <a href="https://data.gov.tw/dataset/20214" target="_blank" rel="noreferrer">外資及陸資持股比例</a>
    {' '}{position ? <>{position.pct.toFixed(2)}%（{position.asOf}{old ? '，較舊快照' : ''}）</> : !report ? '讀取中…'
      : report.status === 'ok' ? '未收錄' : <>暫無資料 <button type="button" onClick={() => setAttempt(n => n + 1)}>重讀持股比例</button></>}
  </span>;
}

export default function DailyForeignFlow({ symbol, bars, chart, colors }: Props) {
  const [data, setData] = useState<Institutions>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const label = useRef<HTMLSpanElement>(null);
  const selectedTime = useRef<number | undefined>(undefined);
  const histogram = useRef<ISeriesApi<'Histogram'> | null>(null);
  const [ownershipHistogram, setOwnershipHistogram] = useState<{ chart: IChartApi; series: ISeriesApi<'Histogram'> } | null>(null);
  useEffect(() => {
    const abort = new AbortController();
    setError('');
    void fetchMarketRecord('institutions', symbol, researchUrl, abort.signal).then(raw => {
      const record = institutionsSchema.parse(raw);
      if (record.market !== 'TWO' || record.symbol !== symbol) throw new Error('資料與股票代號不符');
      if (!abort.signal.aborted) setData(record);
    }).catch((cause: unknown) => {
      if (!abort.signal.aborted) setError(cause instanceof Error ? cause.message : '來源暫時無法讀取');
    });
    return () => abort.abort();
  }, [symbol, attempt]);
  useEffect(() => {
    if (!error) return;
    const retry = () => setAttempt(n => n + 1);
    window.addEventListener('online', retry);
    return () => window.removeEventListener('online', retry);
  }, [error]);
  const points = useMemo(() => data ? dailyFlow(bars, data.rows, symbol) : [], [bars, data, symbol]);
  const available = useMemo(() => points.filter((p): p is typeof p & { value: number } => p.value !== undefined), [points]);
  const hasValues = available.length > 0;
  useLayoutEffect(() => {
    if (!hasValues) {
      setOwnershipHistogram(null);
      return;
    }
    const series = chart.addSeries(HistogramSeries, {
      base: 0, priceLineVisible: false, lastValueVisible: false,
      priceFormat: { type: 'volume' },
    }, 1);
    series.getPane().setStretchFactor(chart.panes()[0]!.getStretchFactor() * 0.27);
    series.priceScale().applyOptions({ scaleMargins: { top: 0.12, bottom: 0.12 } });
    series.createPriceLine({ price: 0, color: '#8491a3', lineWidth: 1, lineStyle: LineStyle.Solid, axisLabelVisible: false });
    histogram.current = series;
    setOwnershipHistogram({ chart, series });
    return () => {
      chart.removeSeries(series);
      histogram.current = null;
    };
  }, [chart, hasValues]);
  useLayoutEffect(() => {
    const series = histogram.current, node = label.current;
    const { up, down } = upDownColors(colors);
    series?.setData(available.map(({ time, value }) => ({
      time, value, color: value === 0 ? '#8491a3' : value > 0 ? up : down,
    })));
    const byTime = new Map(points.map(p => [Number(p.time), p]));
    const latest = points.at(-1);
    const read = (event?: MouseEventParams) => {
      if (event) selectedTime.current = event.time === undefined ? undefined : Number(event.time);
      if (!node) return;
      const point = selectedTime.current === undefined ? latest : byTime.get(selectedTime.current);
      node.textContent = point ? `${point.date} · ${point.value === undefined ? '無資料' : signed.format(point.value) + ' 股'}` : '無對應交易日';
    };
    read();
    chart.subscribeCrosshairMove(read);
    chart.subscribeClick(read);
    return () => {
      chart.unsubscribeCrosshairMove(read);
      chart.unsubscribeClick(read);
    };
  }, [chart, colors, points, available]);
  return <>
    <a href={source} target="_blank" rel="noreferrer" title="櫃買中心 · 上櫃股票三大法人買賣明細資訊 · 政府資料開放授權條款第1版">櫃買中心 · 外資買賣超</a>
    <span>每日淨買賣股數（不含外資自營商）</span>
    <ForeignOwnership key={symbol} symbol={symbol} />
    <ForeignOwnershipTrend key={`shares:${symbol}`} symbol={symbol} bars={bars} chart={chart}
      histogram={hasValues && ownershipHistogram?.chart === chart ? ownershipHistogram.series : null} />
    {error ? <><span title={error}>{error.includes('尚未收錄') ? '此股尚無外資資料' : '資料無法取得'}</span><button type="button" onClick={() => setAttempt(n => n + 1)}>重試</button></>
      : !data ? <span>載入中…</span> : available.length ? <>
        <span ref={label} className="foreign-flow-value" />
        {points.at(-1)?.value === undefined && <span>最近有紀錄：{available.at(-1)!.date} · {signed.format(available.at(-1)!.value)} 股</span>}
        <small>{available[0]!.date} 至 {available.at(-1)!.date} · {available.length} 日{data.status !== 'ok' && ' · 沿用快照'}</small>
      </> : <span>目前 K 線區間無資料</span>}
  </>;
}
