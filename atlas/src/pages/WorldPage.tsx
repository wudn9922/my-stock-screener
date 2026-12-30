import { chartDayLabel, chartMonthLabel, indexSeriesHue } from '../ui/marketPresentation';
import { palette } from '../app/palette';
import { keepRangeOnResize, type RangeKeeper } from '../ui/keepRangeOnResize';
import { PageFooterNote } from '../ui/PageFooterNote';
import { chartList } from '../app/listContext';
import { serializeRoute } from '../app/routes';
import { HelpDisclosure } from '../ui/HelpDisclosure';
import { lazy, Suspense, useEffect, useId, useMemo, useRef, useState } from 'react';
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react';
import {
  ColorType,
  CrosshairMode,
  LineSeries,
  LineStyle,
  TickMarkType,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type MouseEventParams,
  type Time,
  type UTCTimestamp,
} from 'lightweight-charts';
import type { PageProps } from './pageProps';
import { ChartAttribution, ReportGate, TrendBadge } from './ReportGate';
import type { IndexStatus, Report } from '../report/schema';
import { getWorldIndexHistory } from '../app/dataSources';
import { liveQuotes, type LiveDaily } from '../market-data/LiveQuotes';
import { usePageActive } from '../app/pageActivity';
import { marketCalendar } from '../market-data/MarketCalendar';
import {
  WINDOWS,
  actualReturnRange,
  mapWithConcurrency,
  overlayRange,
  performanceRow,
  rebase,
  repeatedDailyCandle,
  usesWorldIndexClose,
  worldClosedIndexQuote,
  worldCloseDayFloor,
  latestConfirmedWorldIndexPrint,
  sortRows,
  windowStart,
  worldIndexClose,
  worldIndexDayReturn,
  worldRoundedDailyMove,
  formatWorldDayMove,
  withWorldConfirmedClose,
  worldSessionDay,
  type CloseBar,
  type PerformanceRow,
  type PerformanceWindow,
  type SortKey,
} from './worldPerformance';
import type { Bar } from '../market-data/MarketDataProvider';
import { formatDateTime, formatPercent, formatPrice, toneClass } from '../ui/format';
import { PageState } from '../ui/PageState';
import './worldPage.css';

// The rates research view loads only when opened; it has its own data and does not use the daily report.
const JapanRatesView = lazy(() => import('./JapanRatesView'));
const RatesView = lazy(async () => {
  const [{ default: RatesBody }, { loadRates }] = await Promise.all([import('./RatesView'), import('../report/rates')]);
  type Failure = Exclude<Awaited<ReturnType<typeof loadRates>>, { status: 'ok' }>;
  // The header and body join the same inflight request (or the same session cache).
  // Retry both readers together, including when no daily report is available.
  function DatedRates({ onDate, ...props }: Pick<PageProps, 'navigate' | 'openChart'> & { onDate: (day: string | null) => void }) {
    const [attempt, setAttempt] = useState(0);
    const [failure, setFailure] = useState<Failure | null>(null);
    useEffect(() => {
      let active = true;
      void loadRates().then(result => {
        if (!active) return;
        if (result.status === 'ok') onDate(result.data.asOf);
        else setFailure(result);
      });
      return () => { active = false; onDate(null); };
    }, [onDate, attempt]);
    if (failure) {
      const missing = failure.status === 'missing';
      return <PageState kind={missing ? 'empty' : 'error'} title={missing ? '資料尚未產生' : '美債利率資料暫時無法顯示'}
        message={missing ? '美債與利率資料還沒有產生，每日排程執行後就會出現。' : failure.message}
        onRetry={() => { setFailure(null); setAttempt(value => value + 1); }} />;
    }
    return <RatesBody {...props} />;
  }
  return { default: DatedRates };
});
const WorldAssetsView = lazy(() => import('./WorldAssetsView'));

/** Categorical slots validated for the dark chart surface (fixed order; color follows the index). */
export const SERIES_COLORS = [palette.accent, palette.orange, palette.green, palette.warn, palette.rose, palette.lime, palette.violet, palette.red];
const DEFAULT_VISIBLE = ['^TWII', '^GSPC', '^IXIC', '^SOX', '^N225', '^KS11'];
const VISIBLE_KEY = 'atlas.world.indices.visible.v1';
function readVisibleIndices(): Set<string> {
  try {
    const raw = localStorage.getItem(VISIBLE_KEY);
    const saved: unknown = raw === null ? null : JSON.parse(raw);
    // An empty selection is intentional. Unknown symbols are simply absent from this report.
    if (Array.isArray(saved) && saved.every((value): value is string => typeof value === 'string')) return new Set(saved);
  } catch { /* Storage may be disabled or contain a malformed preference. */ }
  return new Set(DEFAULT_VISIBLE);
}
const LEGEND_COLLAPSED = 8;
const CONCURRENCY = 4;
// index_trend.py uses the two Dow states, not the MA score or a fixed return window.
const trendBasis = '道氏波段：大趨勢、小走勢分別以前後各 30、5 根日 K 確認波峰與波谷。未確認反轉前延續原狀態，大趨勢收盤突破前 756 根最高價也轉多。因此近一週、一月下跌仍可能是多頭。';

type Load<B extends CloseBar = Bar> = { status: 'loading' } | { status: 'ready'; bars: readonly B[]; archiveDate?: string } | { status: 'error' };

function seriesStyle(index: number, symbol?: string) {
  return {
    color: indexSeriesHue(symbol, SERIES_COLORS[index % SERIES_COLORS.length]!),
    // Past eight indices the hue repeats with a dashed line as the second encoding.
    dashed: index >= SERIES_COLORS.length,
  };
}

function OverlayChart({
  indices,
  loads,
  visible,
  window,
  onHover,
}: {
  indices: readonly IndexStatus[];
  loads: Record<string, Load<CloseBar>>;
  visible: ReadonlySet<string>;
  window: PerformanceWindow;
  onHover: (values: Record<string, number> | null, time: number | null) => void;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const viewRef = useRef<RangeKeeper | null>(null);
  const seriesRef = useRef(new Map<string, ISeriesApi<'Line'>>());
  const firstDateRef = useRef(0);
  const hoverRef = useRef(onHover);
  hoverRef.current = onHover;
  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const chart = createChart(host, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: palette.bg },
        textColor: palette.axis,
        fontSize: 11,
        fontFamily: '"IBM Plex Mono", ui-monospace, monospace',
        attributionLogo: false,
      },
      grid: { vertLines: { visible: false }, horzLines: { color: palette.grid } },
      crosshair: {
        mode: CrosshairMode.Magnet,
        vertLine: { color: palette.crosshair, labelBackgroundColor: palette.label },
        horzLine: { color: palette.crosshair, labelBackgroundColor: palette.label },
      },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.08, bottom: 0.08 } },
      timeScale: { borderVisible: false, rightOffset: 3, tickMarkFormatter: (time: Time, kind: TickMarkType) => kind <= TickMarkType.Month || time === firstDateRef.current ? chartMonthLabel(time) : '' },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: false },
      localization: {
        locale: 'zh-TW',
        timeFormatter: chartDayLabel,
        priceFormatter: (value: number) => `${value > 0 ? '+' : ''}${value.toFixed(1)}%`,
      },
    });
    chartRef.current = chart;
    const view = viewRef.current = keepRangeOnResize(chart);
    const series = seriesRef.current;
    const move = (param: MouseEventParams) => {
      if (!param.time || !param.point) {
        hoverRef.current(null, null);
        return;
      }
      const values: Record<string, number> = {};
      for (const [symbol, line] of series) {
        const point = param.seriesData.get(line) as { value?: number } | undefined;
        if (point && typeof point.value === 'number') values[symbol] = point.value;
      }
      hoverRef.current(values, Number(param.time));
    };
    chart.subscribeCrosshairMove(move);
    return () => {
      view.stop();
      viewRef.current = null;
      chart.unsubscribeCrosshairMove(move);
      chart.remove();
      chartRef.current = null;
      series.clear();
    };
  }, []);
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const series = seriesRef.current;
    for (const line of series.values()) chart.removeSeries(line);
    series.clear();
    const ready = indices.filter((index) => visible.has(index.symbol) && loads[index.symbol]?.status === 'ready');
    const latest = Math.max(
      0,
      ...ready.map((index) => (loads[index.symbol] as { bars: readonly CloseBar[] }).bars.at(-1)?.time ?? 0),
    );
    if (!latest) return;
    const start = windowStart(window, latest);
    const times = new Set<number>();
    indices.forEach((index, position) => {
      const load = loads[index.symbol];
      if (!visible.has(index.symbol) || load?.status !== 'ready') return;
      const { color, dashed } = seriesStyle(position, index.symbol);
      const line = chart.addSeries(LineSeries, {
        color,
        lineWidth: 2,
        lineStyle: dashed ? LineStyle.Dashed : LineStyle.Solid,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerRadius: 4,
        title: '',
      });
      const points = rebase(load.bars, start);
      points.forEach(point => times.add(point.time));
      line.setData(points.map((point) => ({ time: point.time as UTCTimestamp, value: point.value })));
      series.set(index.symbol, line);
    });
    const first = series.values().next().value;
    first?.createPriceLine({ price: 0, color: palette.crosshair, lineWidth: 1, lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: '' });
    // Room for the full first month label and the right crosshair; no synthetic bars.
    if (times.size) {
      firstDateRef.current = Math.min(...times);
      const timeScale = chart.timeScale();
      viewRef.current?.show(() => timeScale.setVisibleLogicalRange(
        overlayRange(times.size, timeScale.width() || (hostRef.current?.clientWidth ?? 0))));
    }
  }, [indices, loads, visible, window]);
  return <div ref={hostRef} className="overlay-chart" role="img" aria-label="世界指數相對表現走勢圖（起點為 0%）" />;
}

const COLUMNS: { key: SortKey; label: string; numeric: boolean }[] = [
  { key: 'name', label: '指數', numeric: false },
  { key: 'last', label: '收盤快照', numeric: true },
  { key: 'r1d', label: '1日快照', numeric: true },
  { key: 'r1w', label: '1週', numeric: true },
  { key: 'r1m', label: '1月', numeric: true },
  { key: 'ytd', label: '今年', numeric: true },
];

function WorldView({ report, openChart }: { report: Report } & Pick<PageProps, 'openChart'>) {
  const indices = report.worldIndices;
  const [loads, setLoads] = useState<Record<string, Load>>(() =>
    Object.fromEntries(indices.map((index) => [index.symbol, { status: 'loading' } as Load])),
  );
  const active = usePageActive();
  const [prints, setPrints] = useState<Record<string, LiveDaily>>({});
  useEffect(() => {
    if (!active) return;
    let attached = true;
    const unsubscribe = indices.filter(index => usesWorldIndexClose(index.symbol)).map(index =>
      liveQuotes().subscribe(index.symbol, print => {
        const accept = () => {
          if (!attached) return;
          setPrints(previous => {
            const next = latestConfirmedWorldIndexPrint(index.symbol, previous[index.symbol], print);
            return next && next !== previous[index.symbol] ? { ...previous, [index.symbol]: next } : previous;
          });
        };
        // Cold quote batches can arrive before the shared public session calendar.
        if (index.symbol === '^AXJO') void marketCalendar.ensure(Date.now()).then(accept);
        else accept();
      }));
    return () => { attached = false; unsubscribe.forEach(stop => stop()); };
  }, [active, indices]);
  const [window, setWindow] = useState<PerformanceWindow>('3M');
  const [visible, setVisible] = useState(readVisibleIndices);
  const [sort, setSort] = useState<{ key: SortKey; direction: 'asc' | 'desc' }>({ key: 'ytd', direction: 'desc' });
  const [legendExpanded, setLegendExpanded] = useState(false);
  const legendId = useId();
  const [hover, setHover] = useState<{ values: Record<string, number> | null; time: number | null }>({ values: null, time: null });
  useEffect(() => {
    let live = true;
    setLoads(Object.fromEntries(indices.map((index) => [index.symbol, { status: 'loading' } as Load])));
    void mapWithConcurrency(indices, CONCURRENCY, async (index) => {
      try {
        const history = await getWorldIndexHistory(index.symbol);
        if (live) setLoads((previous) => ({ ...previous, [index.symbol]: history.bars.length ? { status: 'ready', ...history } : { status: 'error' } }));
      } catch {
        if (live) setLoads((previous) => ({ ...previous, [index.symbol]: { status: 'error' } }));
      }
    });
    return () => {
      live = false;
    };
  }, [indices]);
  const marketData = useMemo(() => Object.fromEntries(indices.map(index => {
    const load = loads[index.symbol];
    const history = load?.status === 'ready' ? performanceRow(load.bars) : null;
    const archiveDate = load?.status === 'ready' ? load.archiveDate : undefined;
    const final = worldClosedIndexQuote(index.symbol, worldCloseDayFloor(index, history, archiveDate), prints[index.symbol]);
    const comparison: Load<CloseBar> | undefined = load?.status === 'ready'
      ? { ...load, bars: withWorldConfirmedClose(index.symbol, load.bars, final) } : load;
    return [index.symbol, { load, history, archiveDate, final, comparison }] as const;
  })), [indices, loads, prints]);
  const comparisonLoads = useMemo(() => Object.fromEntries(Object.entries(marketData)
    .flatMap(([symbol, value]) => value.comparison ? [[symbol, value.comparison] as const] : [])), [marketData]);

  const rows = useMemo(() => {
    const base = indices.map((index, position) => {
      const { load, history, archiveDate, final, comparison } = marketData[index.symbol]!;
      const perf: PerformanceRow | null = comparison?.status === 'ready' ? performanceRow(comparison.bars) : null;
      const performanceDay = worldSessionDay(index.symbol, perf?.asOf);
      const close = worldIndexClose(index, history, archiveDate);
      // Compare the two displayed observations, not the archive manifest or the page's report date.
      // A missing close has no day, even if the report carries an asOf for another field.
      const closeDay = final?.day ?? (close.last == null ? null : worldCloseDayFloor(index, history, archiveDate));
      const bars = load?.status === 'ready' ? load.bars : [];
      const repeated = !final && ['^STOXX50E','^BSESN'].includes(index.symbol) &&
        repeatedDailyCandle(bars.at(-2), bars.at(-1));
      return {
        index,
        position,
        name: index.name,
        status: load?.status ?? 'loading',
        ...close,
        ...worldIndexDayReturn(index, history, archiveDate),
        ...(final ? { ...final, dayStamp: final.stamp } : repeated ? { r1d: null, dayStamp: null }
          : worldRoundedDailyMove(index, history, archiveDate, repeated) ?? {}),
        closeTitle: final && 'sourceDayOnly' in final ? `完成日 K 資料日 ${formatDateTime(final.day, false)} · 更新 ${formatDateTime(final.retrievedAt)}（台北）` : final ? `收盤報價 ${formatDateTime(final.asOf)} · 更新 ${formatDateTime(final.retrievedAt)}（台北）` : undefined,
        repeated,
        performanceThrough: performanceDay && closeDay && performanceDay !== closeDay && [perf?.r1w, perf?.r1m, perf?.ytd].some(value => value != null) ? performanceDay : null,
        r1w: perf?.r1w ?? null,
        r1m: perf?.r1m ?? null,
        ytd: perf?.ytd ?? null,
      };
    });
    return sortRows(base, sort.key, sort.direction);
  }, [indices, marketData, sort]);
  const indexList = useMemo(() => chartList('世界指數', rows.map((row) => ({ symbol: row.index.symbol, name: row.name, maList: row.index.maList }))), [rows]);
  const windowReturns = useMemo(() => {
    const out: Record<string, { value: number | null; range: ReturnType<typeof actualReturnRange> }> = {};
    // Match OverlayChart's window anchor: only the series that are actually shown.
    const ready = indices.filter((index) => visible.has(index.symbol) && comparisonLoads[index.symbol]?.status === 'ready');
    const latest = Math.max(0, ...ready.map((index) => (comparisonLoads[index.symbol] as { bars: readonly CloseBar[] }).bars.at(-1)?.time ?? 0));
    for (const index of ready) {
      const series = rebase((comparisonLoads[index.symbol] as { bars: readonly CloseBar[] }).bars, windowStart(window, latest));
      out[index.symbol] = { value: series.at(-1)?.value ?? null, range: actualReturnRange(index.symbol, series) };
    }
    return out;
  }, [indices, comparisonLoads, visible, window]);
  const toggle = (symbol: string) => {
    const next = new Set(visible);
    if (next.has(symbol)) next.delete(symbol);
    else next.add(symbol);
    setVisible(next);
    try { localStorage.setItem(VISIBLE_KEY, JSON.stringify([...next])); }
    catch { /* The in-memory choice still works when storage is unavailable. */ }
  };
  const sortBy = (key: SortKey) =>
    setSort((previous) =>
      previous.key === key
        ? { key, direction: previous.direction === 'desc' ? 'asc' : 'desc' }
        : { key, direction: key === 'name' ? 'asc' : 'desc' },
    );
  if (!indices.length)
    return (
      <div className="page-state empty" role="status">
        <b>報告沒有世界指數資料</b>
      </div>
    );
  const loadingCount = rows.filter(row => row.status === 'loading').length;
  return (
    <>
      <section className="card world-chart-card" aria-label="相對表現">
        <header className="card-head">
          <h2>
            相對表現
            <small>{hover.time ? formatDateTime(hover.time, false) : `起點 = 0%`}</small>
          </h2>
          <div className="segmented compact" role="group" aria-label="比較區間">
            {WINDOWS.map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={window === value}
                className={window === value ? 'active' : ''}
                onClick={() => setWindow(value)}
              >
                {value === 'YTD' ? '今年' : value.replace('M', '個月').replace('1Y', '1年')}
              </button>
            ))}
          </div>
        </header>
        <div className="overlay-wrap">
          <OverlayChart
            indices={indices}
            loads={comparisonLoads}
            visible={visible}
            window={window}
            onHover={(values, time) => setHover({ values, time })}
          />
          {loadingCount > 0 && <span className="overlay-loading">載入中 {indices.length - loadingCount}/{indices.length}</span>}
        </div>
        <p className="source-note">依日曆回溯，採起算日當天或之前最近可用收盤；各指數起點可能不同。</p>
        <ul className="series-legend" aria-label="圖例（點選顯示或隱藏）">
          {indices.map((index, position) => {
            // Collapsed: the first rows plus every series currently drawn.
            if (!legendExpanded && position >= LEGEND_COLLAPSED && !visible.has(index.symbol)) return null;
            const { color, dashed } = seriesStyle(position, index.symbol);
            const status = loads[index.symbol]?.status ?? 'loading';
            const fullRange = windowReturns[index.symbol]?.range;
            const value = hover.values ? hover.values[index.symbol] : windowReturns[index.symbol]?.value;
            const on = visible.has(index.symbol);
            const valueId = `${legendId}-${position}`;
            const valueLabel = status === 'error' ? '暫無資料'
              : !on ? '已隱藏'
              : status === 'loading' ? '載入中'
              : value != null && Number.isFinite(value) ? formatPercent(value, 1) : '暫無資料';
            return (
              <li key={index.symbol}>
                <button
                  type="button"
                  aria-label={index.name}
                  aria-pressed={on}
                  aria-describedby={valueId}
                  className={on ? 'on' : ''}
                  disabled={status === 'error'}
                  onClick={() => toggle(index.symbol)}
                  title={status === 'error' ? '暫無資料' : on ? '點選隱藏' : '點選顯示'}
                  data-status={status}
                >
                  <i className={dashed ? 'dashed' : ''} style={{ borderColor: color, background: dashed ? 'transparent' : color }} aria-hidden="true" />
                  <span className="legend-name">{index.name}</span>
                  <span id={valueId} className={`legend-value ${on ? toneClass(value) : 'flat'}`}>
                    {valueLabel}
                  </span>
                </button>
                {on && fullRange && (
                  <small className="world-legend-range" data-start={fullRange.start} data-through={fullRange.through}>
                    起點 <time dateTime={fullRange.start}>{formatDateTime(fullRange.start, false)}</time> · 至 <time dateTime={fullRange.through}>{formatDateTime(fullRange.through, false)}</time>
                  </small>
                )}
              </li>
            );
          })}
        </ul>
        {indices.length > LEGEND_COLLAPSED && (
          <button type="button" className="text-button legend-more" onClick={() => setLegendExpanded(!legendExpanded)}>
            {legendExpanded ? '收合指數清單' : `顯示全部 ${indices.length} 個指數`}
          </button>
        )}
      </section>
      <section className="card world-table-card" aria-label="世界指數表現">
        <p className="source-note">這是收盤快照，不是即時報價。亞洲市場已確認的當日收盤優先，未確認時沿用日報或日 K 並標資料日；收盤與 1 日漲跌日期相同時只標一次；週、月、今年報酬使用歷史日 K。</p>
        <p className="world-order" role="status">目前依 {COLUMNS.find(column => column.key === sort.key)?.label}排序（{sort.direction === 'asc' ? '升序' : '降序'}） · 預設今年報酬由高到低</p>
        <p className="world-scroll-hint">可左右滑動查看全部欄位，指數名稱固定在左側。</p>
        <div className="table-scroll" role="region" tabIndex={0} aria-label="世界指數比較表，可左右捲動">
          <table className="data-table">
            <thead>
              <tr>
                {COLUMNS.map((column) => (
                  <th
                    key={column.key}
                    scope="col"
                    className={`${column.numeric ? 'num' : ''} ${sort.key === column.key ? 'world-sort-selected' : ''}`}
                    aria-sort={sort.key === column.key ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
                  >
                    <button type="button" onClick={() => sortBy(column.key)}>
                      {column.label}
                      {sort.key === column.key ? (
                        sort.direction === 'asc' ? <ArrowUp size={12} /> : <ArrowDown size={12} />
                      ) : (
                        <ArrowUpDown size={12} className="sort-idle" />
                      )}
                    </button>
                  </th>
                ))}
                <th scope="col">趨勢</th>
              </tr>
            </thead>
            <tbody aria-busy={loadingCount > 0}>
              {loadingCount ? <tr><td colSpan={COLUMNS.length + 1} role="status">正在核對各指數日 K…</td></tr> : rows.map((row) => (
                <tr key={row.index.symbol}>
                  <th scope="row">
                    <span className="row-name">
                      <i style={{ background: seriesStyle(row.position, row.index.symbol).color }} aria-hidden="true" />
                      <span>
                        <b>{row.name}</b>
                        <small>{row.index.symbol}</small>
                        {row.performanceThrough && <small>週月年報酬算到 <time dateTime={row.performanceThrough}>{formatDateTime(row.performanceThrough, false)}</time></small>}
                      </span>
                    </span>
                  </th>
                  <td className="num">{formatPrice(row.last)}
                    {row.stamp && <small className="index-price-stamp" title={row.closeTitle}>{row.stamp.replaceAll('-', '/')}</small>}
                  </td>
                  {row.status === 'error' ? (
                    <>
                      <td className={`num ${toneClass(row.r1d)}`}>{formatWorldDayMove(row.r1d)}
                        {row.dayStamp && row.dayStamp !== row.stamp && <small className="index-price-stamp">{row.dayStamp.replaceAll('-', '/')}</small>}
                      </td>
                      <td className="num no-data" colSpan={3}>
                        暫無資料
                      </td>
                    </>
                  ) : (
                    (['r1d', 'r1w', 'r1m', 'ytd'] as const).map((key) => (
                      <td key={key} className={`num ${toneClass(row[key])}`}>
                        {row.status === 'loading' && key !== 'r1d' ? <span className="skeleton inline" /> : key === 'r1d' ? row.repeated ? '資料缺漏' : formatWorldDayMove(row.r1d) : formatPercent(row[key])}
                        {key === 'r1d' && row.dayStamp && row.dayStamp !== row.stamp && <small className="index-price-stamp">{row.dayStamp.replaceAll('-', '/')}</small>}
                        {key !== 'r1d' && row[key] != null && row.performanceThrough &&
                          <small className="index-price-stamp">至 {row.performanceThrough.slice(5).replace('-', '/')}</small>}
                      </td>
                    ))
                  )}
                  <td>
                    <TrendBadge trend={row.index.trend} label={row.index.trendLabel} />
                    <a className="world-chart-link"
                      title={`日報${row.index.asOf ? ' ' + formatDateTime(row.index.asOf, false) : ''} · ${trendBasis}`}
                      href={serializeRoute({ page: 'chart', symbol: row.index.symbol, tf: '1D' })}
                      aria-label={`${row.name}，開啟圖表`}
                      onClick={event => {
                        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                        event.preventDefault();
                        openChart({ symbol: row.index.symbol, name: row.name, tf: '1D', maList: row.index.maList, list: indexList });
                      }}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <HelpDisclosure label="報酬計算說明">
          報酬率以每日收盤價計算（1週／1月取該日或之前最近一個交易日；今年＝相對去年最後一個交易日）。週、月、今年報酬和收盤快照不同日時，另列報酬計算到哪一天。封存日期比日報新時，收盤與 1 日漲跌優先採用封存日 K，缺值的欄位沿用日報。趨勢標籤來自每日報告。{trendBasis}
        </HelpDisclosure>
      </section>
    </>
  );
}

export default function WorldPage({ report, reload, navigate, openChart, view }: PageProps & { view?: 'indices' | 'commodities' | 'fx' | 'jp-bonds' }) {
  // US Treasuries and rates are the default view; `view: 'indices'` shows the world indices.
  const rates = !view;
  const [ratesDay, setRatesDay] = useState<string | null>(null);
  const [japanDay, setJapanDay] = useState<string | null>(null);
  const assets = view === 'commodities' || view === 'fx';
  const reportDay = report.status === 'ok' ? report.report.reportDate : null;
  const treasuryDay = rates ? ratesDay : view === 'jp-bonds' ? japanDay : null;
  return (
    <div className="page world-page">
      <div className="page-head world-page-head">
        <div>
          <h2 className="page-title world-view-title">{rates ? '美債與利率' : view === 'jp-bonds' ? '日本國債利差' : view === 'commodities' ? '原物料' : view === 'fx' ? '匯率' : '世界指數'}</h2>
          {view !== 'indices' && (treasuryDay || reportDay) && (
            <p className="page-sub">
              {treasuryDay && <>{rates ? '美債資料日' : '日債資料日'} <time dateTime={treasuryDay}>{treasuryDay.replaceAll('-', '/')}</time></>}
              {treasuryDay && reportDay && treasuryDay !== reportDay && ' · '}
              {reportDay && reportDay !== treasuryDay && <>每日報告日 <time dateTime={reportDay}>{formatDateTime(reportDay, false)}</time></>}
            </p>
          )}
          {view === 'indices' && report.status === 'ok' && (
            <PageFooterNote><p className="page-sub">
              報告日 {formatDateTime(report.report.reportDate, false)} · 延遲行情
            </p></PageFooterNote>
          )}
        </div>
        <div className="segmented compact research-world-tabs" role="group" aria-label="世界頁面">
          <button type="button" className={rates ? 'active' : ''} aria-pressed={rates} onClick={() => navigate({ page: 'world' })}>
            美債
          </button>
          <button
            type="button"
            className={view === 'indices' ? 'active' : ''}
            aria-pressed={view === 'indices'}
            onClick={() => navigate({ page: 'world', view: 'indices' })}
          >
            指數
          </button>
          <button type="button" title="日本國債利差" className={view === 'jp-bonds' ? 'active' : ''} aria-pressed={view === 'jp-bonds'} onClick={() => navigate({ page: 'world', view: 'jp-bonds' })}>日債</button>
          {(['commodities','fx'] as const).map(option => <button key={option} type="button" aria-pressed={view === option} className={view === option ? 'active' : ''} onClick={() => navigate({page:'world',view:option})}>{option === 'commodities' ? '原物料' : '匯率'}</button>)}
        </div>
      </div>
      {view === 'jp-bonds' ? <Suspense fallback={<PageState kind="loading" title="載入日本國債…" />}><JapanRatesView onDate={setJapanDay} /></Suspense> : assets ? (
        <Suspense fallback={<PageState kind="loading" title="載入研究資料…" />}><WorldAssetsView key={view} view={view} openChart={openChart} /></Suspense>
      ) : rates ? (
        // Outside ReportGate: the rates data is separate from the daily report.
        <Suspense fallback={<PageState kind="loading" title="載入中…" />}>
          <RatesView navigate={navigate} openChart={openChart} onDate={setRatesDay} />
        </Suspense>
      ) : (
        <ReportGate report={report} reload={reload}>
          {(data) => <WorldView report={data} openChart={openChart} />}
        </ReportGate>
      )}
      <footer className="page-foot">
        <HelpDisclosure label="資料備註">{rates || view === 'jp-bonds' ? '利率資料為每日更新，僅供研究參考，非投資建議。' : '延遲行情，僅供研究參考，非投資建議。'}</HelpDisclosure>
        <ChartAttribution />
      </footer>
    </div>
  );
}
