import { palette } from '../app/palette';
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useDismissOutside } from './dismissOutside';
import { reserveForeignFlowSpace, retainForeignTimeWindow, useCompactForeignFlow, useNarrowForeignFlow, isCompactForeignFlow } from './mobileForeignFlow';
import { LineStyle, type AutoscaleInfoProvider, type IChartApi, type ISeriesApi, type UTCTimestamp } from 'lightweight-charts';
import { upDownColors, type ColorConvention } from '../app/sitePreferences';
import type { Bar } from '../market-data/MarketDataProvider';
import { closedMarketDates, loadMarketClosures } from '../market-data/MarketClosures';
import { marketCalendar } from '../market-data/MarketCalendar';
import { ForeignNetView } from '../chart/ForeignNetSeries';
import { FLOW_UNIT, foreignFlowPoints, type FlowPoint, type FlowTimeframe } from '../chart/ForeignFlowPeriods';
import { institutionsSchema, researchUrl, type Institutions } from '../report/research';
import { fetchMarketRecord } from '../report/researchStore';
import { chartReadoutSession, foreignSessionSelection } from './foreignSessionSelection';
import ForeignOwnershipTrend, { OwnershipPlot } from './ForeignOwnershipTrend';
import { ForeignPaneLegend, FOREIGN_INFO_SPACE, datedFlow, formatSignedLots, lotAxisFormat, toLots } from './ForeignPaneLegend';
import { ListedFlowLoading, type ListedResult } from './ForeignFlowRegion';
import { chipsForSymbol, isForeignStale, loadStockChips, type TwChipsLoadResult } from '../report/twChips';

type Props = { symbol: string; timeframe: FlowTimeframe; bars: Bar[]; chart: IChartApi; colors: ColorConvention; onListedPane?: (symbol?: string) => void };
/** The pane's net bars; `autoscale` keeps a few block trades from flattening them. */
export type ForeignNet = { series: ISeriesApi<'Custom'>; autoscale: AutoscaleInfoProvider };
const source = 'https://data.gov.tw/dataset/11856';

// PaneApi.moveTo checks painted widgets; on reload a newly mounted P/E pane can
// exist in the chart model before the first paint. Keep ordering in that model.
export function placeForeignPane(chart: Pick<IChartApi, 'swapPanes'>, paneIndex: number) {
  for (let i = paneIndex; i > 1; i--) chart.swapPanes(i, i - 1);
}

function otcShares(rows: Institutions['rows']) {
  return new Map(rows.flatMap(({ date, foreignExDealer: { buy, sell, net } }) =>
    Number.isSafeInteger(buy) && Number.isSafeInteger(sell) && buy - sell === net ? [[date, net] as const] : []));
}

/** Weekdays the exchange did not open, so a holiday week is not reported as missing days. */
function useClosedDays(symbol: string, needed: boolean) {
  const [closed, setClosed] = useState<(date: string) => boolean>();
  useEffect(() => {
    if (!needed) return;
    let active = true;
    const now = Date.now();
    void Promise.all([loadMarketClosures(fetch, now), marketCalendar.ensure(now)]).then(([policy]) => {
      const days = closedMarketDates(symbol, policy);
      if (active) setClosed(() => (date: string) => days.has(date) || marketCalendar.sessionForDate('TW', date) === null);
    });
    return () => { active = false; };
  }, [symbol, needed]);
  return closed;
}

const flowName = (timeframe: FlowTimeframe) => timeframe === '1D' ? '外資 ' : `外資（${FLOW_UNIT[timeframe]}）`;
/** The amount with what a week/month sum still lacks, e.g. 「+12,345 張（至 12/24）」. */
const flowAmount = ({ value, note }: Pick<FlowPoint, 'value' | 'note'>) =>
  value === undefined ? '無資料' : formatSignedLots(value) + (note && `（${note}）`);

/** TPEx publishes per-security percentages under OGDL (dataset 20214).
 * Never infer a position from trades or use the all-market TWSE ownership feed here. */
function useForeignOwnership(symbol: string) {
  const [report, setReport] = useState<TwChipsLoadResult>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    void loadStockChips(symbol, attempt > 0).then(result => { if (active) setReport(result); });
    return () => { active = false; };
  }, [symbol, attempt]);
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

const netTitle = (timeframe: FlowTimeframe) =>
  timeframe === '1D' ? '每日淨買賣張數（不含外資自營商）' : `每${FLOW_UNIT[timeframe]}淨買賣張數：加總已公布的每日資料（不含外資自營商）`;

const cutNote = '有缺口的柱子：量特別大，截短顯示';

export default function DailyForeignFlow(props: Props & { listed?: ListedResult }) {
  if (!props.symbol.endsWith('.TW')) return <OtcFlow {...props} />;
  return props.listed ? <ListedFlow {...props} {...props.listed} /> : <ListedFlowLoading />;
}

const listedSource = 'https://finmind.github.io/tutor/TaiwanMarket/Chip/';
const attribution = 'FinMind · 臺灣證券交易所（TWSE）· 僅供本人研究';

function ListedFlow({ data, retry, ...props }: Props & ListedResult) {
  const history = data;
  const shares = useMemo(() => new Map(history?.status === 'ok' ? history.flow.map(row => [row.date, row.net]) : []), [history]);
  const positions = history?.status === 'ok' ? history.holdings : null;
  const holding = useMemo(() => {
    if (!Array.isArray(positions)) return null;
    const last = positions.at(-1);
    return last ? { asOf: last.date, count: last.count, pct: last.pct,
      dates: positions.map(row => row.date), series: positions.map(row => row.count) } : null;
  }, [positions]);
  if (data === null) return <>
    <a href={listedSource} target="_blank" rel="noreferrer">{attribution}</a>
    <span>上市外資買賣超暫時無法讀取</span>
    <button type="button" onClick={retry}>重試</button>
  </>;
  if (data.status !== 'ok') return <>
    <a href={listedSource} target="_blank" rel="noreferrer">{attribution}</a>
    <span>{data.status === 'quota' ? '查詢額度不足，請稍後再試' : data.status === 'empty' ? '期間無外資買賣超紀錄' : '來源暫時無法讀取'}</span>
    {data.status === 'unavailable' && <button type="button" onClick={retry}>重試</button>}
  </>;
  const stale = !!holding && isForeignStale(holding.asOf);
  const ratio = holding?.pct != null ? `${holding.pct.toFixed(2)}%${stale ? '（較舊）' : ''}` : '未提供';
  const missing = positions === 'quota' ? '持股查詢額度不足' : positions === 'unavailable' ? '持股暫時無法讀取' : '期間無總持股紀錄';
  return <FlowPane {...props} shares={shares} ratio={ratio} market="上市" holdingDate={holding?.asOf}
    details={<a href={listedSource} target="_blank" rel="noreferrer">{attribution}</a>}
    trend={(selection, net, legend) => <OwnershipPlot {...props} listed holding={holding} stale={stale} missing={missing}
      selection={selection} net={net} legend={legend} />} />;
}

function OtcFlow(props: Props) {
  const { symbol } = props;
  const ownership = useForeignOwnership(symbol);
  const [data, setData] = useState<Institutions>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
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
  const { position, old, report } = ownership;
  const ratio = position ? `${position.pct.toFixed(2)}%${old ? '（較舊）' : ''}`
    : !report ? '讀取中' : report.status === 'ok' ? '未收錄' : '暫無資料';
  const shares = useMemo(() => data ? otcShares(data.rows) : null, [data]);
  return <FlowPane {...props} market="櫃買" shares={shares} ratio={ratio} error={error}
    stale={data?.status !== 'ok'} retry={() => setAttempt(n => n + 1)}
    details={<>
      <a href={source} target="_blank" rel="noreferrer" title="櫃買中心 · 上櫃股票三大法人買賣明細資訊 · 政府資料開放授權條款第1版">櫃買中心 · 外資買賣超</a>
      <span>{netTitle(props.timeframe)}</span>
      <ForeignOwnership {...ownership} />
    </>}
    trend={(selection, net, legend) => <ForeignOwnershipTrend key={`shares:${symbol}`} {...props}
      selection={selection} net={net} legend={legend} />} />;
}

function FlowPane({ symbol, timeframe, bars, chart, colors, shares, market, ratio, details, trend, stale, error, retry, holdingDate, onListedPane }: Props & {
  shares: Map<string, number> | null; market: '上市' | '櫃買'; ratio: string; details: ReactNode; holdingDate?: string;
  trend: (selection: ReturnType<typeof foreignSessionSelection>, net: ForeignNet | null,
    legend: ForeignPaneLegend | null) => ReactNode;
  stale?: boolean; error?: string; retry?: () => void;
}) {
  const narrow = useNarrowForeignFlow();
  const compact = useCompactForeignFlow();
  const listed = market === '上市';
  const [expanded, setExpanded] = useState(false);
  const detailsId = useId();
  const label = useRef<HTMLSpanElement>(null);
  const mirror = useRef<HTMLSpanElement>(null);
  const control = useRef<HTMLButtonElement>(null);
  // A card over the chart on phones; between 481 and 600px a row that takes room above the time axis.
  useDismissOutside(expanded, () => [control.current, document.getElementById(detailsId)], () => setExpanded(false), !compact);
  const legend = useRef<ForeignPaneLegend | null>(null);
  const selection = chartReadoutSession(chart);
  const histogram = useRef<{ series: ISeriesApi<'Custom'>; view: ForeignNetView } | null>(null);
  const [ownershipHistogram, setOwnershipHistogram] = useState<{
    chart: IChartApi; net: ForeignNet; legend: ForeignPaneLegend;
  } | null>(null);
  const daily = timeframe === '1D';
  const unit = FLOW_UNIT[timeframe];
  const closed = useClosedDays(symbol, !daily);
  // Bars are empty while another timeframe of this stock loads.
  const pending = !shares || !bars.length || (!daily && !closed);
  const points = useMemo(() => shares && (daily || closed) ? foreignFlowPoints(bars, shares, symbol, timeframe, closed) : [],
    [bars, shares, symbol, timeframe, daily, closed]);
  const available = useMemo(() => points.filter((p): p is typeof p & { value: number } => p.value !== undefined), [points]);
  const hasValues = available.length > 0;
  const byTime = useMemo(() => new Map(points.map(p => [Number(p.time), p])), [points]);
  const recorded = useMemo(() => [...(shares?.keys() ?? [])].sort(), [shares]);
  const newest = available.at(-1);
  // A week or month without any record says so; only a day may borrow the previous dated readout.
  const unpublished = daily && points.at(-1)?.value === undefined && newest !== undefined && points.at(-1)!.date > newest.date;
  const recent = unpublished ? newest : undefined;
  const model = useRef({ byTime, latest: points.at(-1), recent, colors, timeframe });
  const paint = useCallback(() => {
    const { byTime, latest, recent, colors, timeframe } = model.current;
    const selected = selection.get();
    const point = selected === undefined ? latest : byTime.get(selected);
    const fallback = selected === undefined ? recent : undefined;
    const value = fallback?.value ?? point?.value;
    const amount = point ? flowAmount(point) : '無資料';
    const name = flowName(timeframe);
    // The in-pane legend follows the crosshair (press and hold on a phone) like the price legend.
    const { up, down } = upDownColors(colors);
    legend.current?.setFlow(point ? {
      text: `${name}${fallback ? formatSignedLots(fallback.value) : amount}`, date: (fallback ?? point).date,
      period: timeframe === '1D' ? undefined : point.label,
      isDataDate: !!fallback,
      color: !value ? palette.secondary : value > 0 ? up : down,
    } : { text: `${name}無對應交易日`, color: palette.secondary });
    if (label.current) label.current.textContent = fallback ? `資料至 ${fallback.date} · ${formatSignedLots(fallback.value)}` : point ? `${point.label} · ${amount}` : '無對應交易日';
  }, [selection]);
  useLayoutEffect(() => {
    model.current = { byTime, latest: points.at(-1), recent, colors, timeframe };
    paint();
  }, [byTime, points, recent, colors, timeframe, paint]);
  useLayoutEffect(() => selection.subscribe(paint), [selection, paint]);
  useLayoutEffect(() => {
    if ((narrow || listed) && hasValues) return retainForeignTimeWindow(chart);
  }, [chart, narrow, listed, hasValues]);
  useLayoutEffect(() => {
    if (!listed || !hasValues) return;
    onListedPane?.(symbol);
    return () => onListedPane?.();
  }, [listed, symbol, hasValues, onListedPane]);
  useLayoutEffect(() => {
    if (!hasValues) {
      setOwnershipHistogram(null);
      return;
    }
    const pane = chart.addPane();
    const view = new ForeignNetView(chart);
    const series = chart.addCustomSeries(view, {
      priceScaleId: 'left', priceLineVisible: false, lastValueVisible: false,
      priceFormat: lotAxisFormat,
    }, pane.paneIndex());
    placeForeignPane(chart, pane.paneIndex());
    // The phone gets the same in-pane caption for both listed and OTC stocks.
    series.createPriceLine({ price: 0, color: palette.axis, lineWidth: 1, lineStyle: LineStyle.Solid, axisLabelVisible: false });
    const paneLegend = new ForeignPaneLegend(text => { if (mirror.current) mirror.current.textContent = text; },
      () => !listed || isCompactForeignFlow(), isCompactForeignFlow);
    const host = series.getPane();
    host.attachPrimitive(paneLegend);
    const name = host.getHTMLElement();
    if (name) {
      name.dataset.atlasPane = 'foreign';
      name.title = listed ? attribution : '櫃買中心 · 外資買賣超與總持股';
    }
    legend.current = paneLegend;
    histogram.current = { series, view };
    setOwnershipHistogram({ chart, net: { series, autoscale: view.autoscale }, legend: paneLegend });
    paint();
    return () => {
      legend.current = null;
      // lightweight-charts can reuse its table row for the next pane.
      const row = host.getHTMLElement() ?? name;
      if (row?.dataset.atlasPane === 'foreign') {
        delete row.dataset.atlasPane;
        row.removeAttribute('title');
      }
      host.detachPrimitive(paneLegend);
      chart.removeSeries(series);
      histogram.current = null;
      if (mirror.current) mirror.current.textContent = '';
    };
  }, [chart, hasValues, paint, market, listed, daily]);
  useLayoutEffect(() => {
    // Two bands (holdings over net bars) need room. On a phone with a P/E pane as well, price stays the clear majority.
    const pane = histogram.current?.series.getPane();
    if (!pane) return;
    let share = 0;
    const fit = () => {
      const next = !compact ? 0.3 : chart.panes().length > 3 ? 0.27 : 0.34;
      // Only another pane changes the share, so a height the user dragged survives a resize.
      if (next !== share) pane.setStretchFactor(chart.panes()[0]!.getStretchFactor() * (share = next));
    };
    fit();
    const price = compact && chart.panes()[0]!.getHTMLElement();
    if (!price) return;
    const observer = new ResizeObserver(fit);
    observer.observe(price);
    return () => observer.disconnect();
  }, [chart, hasValues, listed, daily, compact]);
  useLayoutEffect(() => {
    const { up, down } = upDownColors(colors);
    const net = available.map(({ time, value }) => ({
      time: time as UTCTimestamp, value: toLots(value), color: value === 0 ? palette.axis : value > 0 ? up : down,
    }));
    histogram.current?.view.setPoints(net);
    histogram.current?.series.setData(net);
    paint();
  }, [colors, available, paint]);
  useLayoutEffect(() => {
    if (!listed && narrow && !compact && histogram.current) return reserveForeignFlowSpace(chart, histogram.current.series);
  }, [chart, hasValues, narrow, compact, listed]);
  useLayoutEffect(() => {
    const drop = control.current?.closest<HTMLElement>('.foreign-flow-mobile');
    const pane = histogram.current?.series.getPane();
    const shell = drop?.parentElement;
    const plot = chart.chartElement();
    if (!compact || !drop || !shell || !pane) return;
    const measure = () => {
      const node = pane.getHTMLElement();
      if (!node) return;
      node.dataset.atlasPane = 'foreign';
      node.title = listed ? attribution : '櫃買中心 · 外資買賣超與總持股';
      const shellBounds = shell.getBoundingClientRect();
      const y = node.getBoundingClientRect().top - shellBounds.top;
      const rightGutter = shellBounds.right - plot.getBoundingClientRect().right + pane.priceScale('right').width();
      drop.style.setProperty('--foreign-pane-top', Math.round(y) + 'px');
      drop.style.setProperty('--foreign-pane-right', Math.ceil(rightGutter) + 'px');
      drop.style.setProperty('--foreign-info-space', FOREIGN_INFO_SPACE + 'px');
    };
    const observer = new ResizeObserver(measure);
    observer.observe(plot);
    chart.panes().forEach(p => { const row = p.getHTMLElement(); if (row) observer.observe(row); });
    chart.timeScale().subscribeSizeChange(measure);
    const frame = requestAnimationFrame(measure);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      chart.timeScale().unsubscribeSizeChange(measure);
      drop.style.removeProperty('--foreign-pane-top');
      drop.style.removeProperty('--foreign-pane-right');
      drop.style.removeProperty('--foreign-info-space');
    };
  }, [chart, compact, hasValues, listed]);
  // Keep the mobile header independent of the selected candle; pointer moves only
  // update the mounted detail readout, so they never reflow the price pane.
  const flowStatus = error ? (error.includes('尚未收錄') ? '未收錄' : '無法取得')
    : pending ? '載入中' : !hasValues ? '區間無資料' : !daily ? `${newest!.label} ${flowName(timeframe)}${flowAmount(newest!)}` : datedFlow(newest) ?? (stale ? '沿用快照' : '');
  return <>
    <span ref={mirror} className={listed && hasValues && !compact ? 'foreign-pane-readout listed-readout' : 'sr-only foreign-pane-readout'}
      data-native-pane={compact && hasValues || undefined} />
    {listed && unpublished && !compact && <span className="listed-report-date">
      外資資料日 {newest.date.slice(5).replace('-', '/')}，最新日 K {points.at(-1)!.date.slice(5).replace('-', '/')}
    </span>}
    <button ref={control} type="button" className="foreign-flow-disclosure"
      title={listed ? attribution : '櫃買中心 · 外資買賣超與總持股'} aria-label={`外資明細：${market}，持股 ${ratio}${flowStatus ? '，' + flowStatus : ''}`}
      aria-expanded={expanded} aria-controls={detailsId}
      onClick={() => setExpanded(value => !value)}>
      <strong>{market === '上市' ? 'FinMind ' : ''}{market}外資</strong><span>{hasValues ? listed && narrow ? '柱：買賣超 · 右：持股（張）' : '左：買賣超 · 右：持股（張）' : flowStatus}</span>
      <span className="foreign-flow-action">明細 {expanded ? '▴' : '▾'}</span>
      <span className="foreign-flow-native-info" aria-hidden="true">ⓘ</span>
    </button>
    {market === '櫃買' && recorded[0] && <span className="sr-only" data-testid="foreign-flow-history-start">資料自 {recorded[0]}</span>}
    <div id={detailsId} className="foreign-flow-details" data-expanded={expanded}>
      {market === '櫃買' && details}
      {error ? <><span title={error}>{error.includes('尚未收錄') ? '此股尚無外資資料' : '資料無法取得'}</span><button type="button" onClick={retry}>重試</button></>
        : pending ? <span>載入中…</span> : available.length ? <>
          <span ref={label} className="foreign-flow-value sr-only" />
          {market === '上市'
            ? <small className="foreign-listed-summary" data-testid="listed-flow-summary" title={`${netTitle(timeframe)}；資料日期採台北時間`}>
              {details}<span>{!daily && `資料自 ${recorded[0]} · `}資料至 {recorded.at(-1) ?? newest!.date} · {available.length} {unit}
                {holdingDate && ratio !== '未提供' && <> · 持股 {ratio}{holdingDate !== recorded.at(-1) && `（${holdingDate}）`}</>}
              </span>
            </small>
            : <small>{recorded[0] && `資料自 ${recorded[0]} · `}買賣超資料至 {recorded.at(-1) ?? newest!.date} · {available.length} {unit}{stale && ' · 沿用快照'}</small>}
          <small className="foreign-scale-key" title={cutNote}>{compact
            ? '柱：買賣超（張） · 右軸：有持股線時為持股張數，否則為買賣超張數'
            : <>{listed && narrow ? '柱：買賣超（移動十字線查看張數）' : '左軸：買賣超（張）'} · 右軸：持股（張）</>}{narrow && ` · ${cutNote}`}</small>
        </> : <span>目前 K 線區間無資料</span>}
      {market === '上市' && !hasValues && details}
      {trend(selection, hasValues && ownershipHistogram?.chart === chart ? ownershipHistogram.net : null,
        hasValues && ownershipHistogram?.chart === chart ? ownershipHistogram.legend : null)}
    </div>
  </>;
}
