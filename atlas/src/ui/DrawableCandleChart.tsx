import {
  type ReactNode,
  type ComponentProps,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { chartEngineIndicators } from '../app/defaultMovingAverage';
import type { SymbolState } from '../storage/schema';
import { ChartEngine } from "../chart/ChartEngine";
import { getChartStore, initializeChartStore } from "../app/chartStore";
import { canPersist } from "../auth/storage";
import { sitePreferences, upDownColors } from "../app/sitePreferences";
import { aggregateBars } from "../market-data/StaticSeriesProvider";
import {
  getMarketProfile,
  type Bar,
  type Timeframe,
} from "../market-data/MarketDataProvider";
import { toolNames, type ActiveTool } from "../drawing/DrawingModel";
import "./drawableCandles.css";
import { researchDrawingSymbol } from "../report/researchCandles";
import { formatMarketVolume } from './format';
import type { DrawingToolPicker } from './DrawingToolPicker';

export type CandleWorkspaceParts = {
  identity: string;
  symbol: string;
  calendar: string;
  ohlc: ReactNode;
  plot: ReactNode;
  status: ReactNode;
  selectedActions: ReactNode;
  volumeIndicator: { available: boolean; visible: boolean; setVisible: (visible: boolean) => void };
  priceMas?: { visible: boolean; available: boolean; setVisible: (visible: boolean) => void };
  drawing: Omit<ComponentProps<typeof DrawingToolPicker>, 'mode' | 'onClose'>;
};

type PriceStudies = boolean | 'pair-moving-averages';
function drawableStudies(mode: PriceStudies, state: SymbolState, timeframe: Timeframe) {
  // World assets keep their existing saved studies. MEXC uses the synthetic
  // pair's own MAs (never stock preferences), plus the ordinary display-only
  // default when none were configured. Its exchange-volume switch stays independent.
  return mode === 'pair-moving-averages' ? chartEngineIndicators(state, timeframe).filter(i => i.type !== 'Volume')
    : mode ? state.indicators : [];
}

/** The research instrument owns its date punctuation, not its trading timezone. */
export function lastDrawableDay(identity: string, seconds: number, timeZone: string): string {
  const day = new Intl.DateTimeFormat("sv-SE", { timeZone }).format(new Date(seconds * 1000));
  return identity.startsWith("world:") ? day.replaceAll("-", "/") : day;
}

export function DrawableCandleChart({
  identity,
  renderWorkspace,
  bars,
  source,
  unit,
  precision = 2,
  priceFormatter,
  plotLabel,
  dailyOnly = false,
  onTimeframeChange,
  calendar = 'regular',
  marketSymbol,
  showVolume = false,
  showIndicators = false,
  loading,
  error,
}: {
  identity: string;
  renderWorkspace?: (parts: CandleWorkspaceParts) => ReactNode;
  bars: Bar[];
  source: string;
  unit: string;
  precision?: number;
  priceFormatter?: (price: number) => string;
  plotLabel?: string;
  dailyOnly?: boolean;
  onTimeframeChange?: (timeframe: Timeframe) => void;
  calendar?: 'regular' | 'continuous-utc';
  marketSymbol?: string;
  showVolume?: boolean;
  showIndicators?: PriceStudies;
  loading?: boolean;
  error?: string;
}) {
  const store = getChartStore();
  const symbol = useMemo(() => researchDrawingSymbol(identity), [identity]);
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const prefs = useSyncExternalStore(
    sitePreferences.subscribe,
    sitePreferences.get,
  );
  const saved = store.symbol(symbol);
  const [timeframe, setTimeframe] = useState<Timeframe>(
    !dailyOnly && ["1D", "1W", "1M"].includes(saved.preferences.timeframe)
      ? saved.preferences.timeframe
      : "1D",
  );
  // The MEXC workspace can show its exchange-native volume/MA20 without
  // changing stock indicator preferences or fetching its prices again.
  const [workspaceVolume, setWorkspaceVolume] = useState(false);
  const [pairMasVisible, setPairMasVisible] = useState(true);
  const [tool, setTool] = useState<ActiveTool>("select");
  const [selected, setSelected] = useState<string | null>(null);
  const host = useRef<HTMLDivElement>(null),
    header = useRef<HTMLDivElement>(null),
    hiddenSource = useRef<HTMLDivElement>(null), volumeNote = useRef<HTMLSpanElement>(null),
    maNote = useRef<HTMLSpanElement>(null);
  const engine = useRef<ChartEngine | null>(null);
  const restored = useRef(false);
  const market = useMemo(() => getMarketProfile(marketSymbol), [marketSymbol]);
  const shown = useMemo(
    () =>
      timeframe === "1D"
        ? bars
        : aggregateBars(bars, timeframe as "1W" | "1M", market),
    [bars, timeframe, market],
  );
  const volumeAvailable = !!renderWorkspace && shown.some(bar => bar.volume > 0);
  const drawVolume = showVolume || (volumeAvailable && workspaceVolume);
  useEffect(() => {
    void initializeChartStore(store);
  }, []);
  useEffect(() => {
    if (
      !state.ready ||
      !host.current ||
      !header.current ||
      !hiddenSource.current
    )
      return;
    const chart = new ChartEngine(
      host.current,
      header.current,
      hiddenSource.current,
      {
        inspectVolume: (value, average, prices) => {
          if (!volumeNote.current) return;
          const display = (n: number | null) => n === null ? '—' : n.toLocaleString('zh-TW',{ maximumSignificantDigits: 10 });
          volumeNote.current.textContent = '成交量 ' + display(value) + ' · MA20 量 ' + display(average);
          const studies = maNote.current;
          if (!studies) return;
          prices.forEach((study, index) => {
            const part = studies.children.item(index) as HTMLSpanElement | null ?? studies.appendChild(document.createElement('span'));
            const value = study.name + ' ' + study.text;
            if (part.textContent !== value) part.textContent = value;
            if (part.title !== value) part.title = value;
            part.style.color = study.color;
          });
          while (studies.childElementCount > prices.length) studies.lastElementChild!.remove();
        },
        defaults: (kind) => store.getSnapshot().app.drawingDefaults[kind] ?? {},
        commit: (id, drawings, label, tf) =>
          store.commitDrawings(id, drawings, label, tf),
        selection: setSelected,
        tool: setTool,
        view: (id, tf, range) =>
          store.updateSymbol(id, (s) => ({
            ...s,
            preferences: {
              ...s.preferences,
              views: { ...s.preferences.views, [tf]: range },
            },
          })),
      },
    );
    engine.current = chart;
    return () => {
      chart.destroy();
      engine.current = null;
    };
  }, [state.ready]);
  useEffect(() => {
    if (state.ready && !restored.current) {
      restored.current = true;
      const tf = store.symbol(symbol).preferences.timeframe;
      if (!dailyOnly && ["1D", "1W", "1M"].includes(tf)) setTimeframe(tf);
    }
  }, [state.ready, symbol, dailyOnly]);
  useEffect(() => {
    onTimeframeChange?.(timeframe);
  }, [timeframe, onTimeframeChange]);
  useEffect(() => {
    const chart = engine.current;
    if (!chart || !shown.length) return;
    const s = store.symbol(symbol);
    // Volume points carry resolved colours and must be painted with this convention on first load, too.
    chart.setUpDownColors(upDownColors(prefs.colors));
    chart.load(
      symbol,
      timeframe,
      {
        bars: shown,
        source,
        session: "regular",
        delayed: true,
        adjusted: false,
        priceBasis: "unknown",
        dataState: "delayed",
        market,
      },
      s.drawings,
      drawableStudies(showIndicators, s, timeframe),
      s.preferences.views[timeframe],
      showVolume,
      calendar,
      priceFormatter ? value => `${priceFormatter(value)} ${unit}` : undefined,
    );
    chart.setPricePrecision(precision, priceFormatter);
    if (showVolume) {
      // Drawing identity is synthetic; volume units belong to the real ticker.
      const priceFormat = { type: 'custom' as const, minMove: 1,
        formatter: (value: number) => formatMarketVolume(value, marketSymbol ?? symbol) };
      chart.volume.applyOptions({ priceFormat });
      chart.volumeAverage.applyOptions({ priceFormat });
    }
  }, [state.ready, symbol, timeframe, shown, source, market, marketSymbol, precision, priceFormatter, unit, calendar, showVolume, showIndicators, prefs.colors]);
  useEffect(() => {
    engine.current?.sync(
      saved.drawings,
      drawableStudies(showIndicators === 'pair-moving-averages' && !pairMasVisible ? false : showIndicators, saved, timeframe),
      saved.preferences.magnet,
      tool,
      drawVolume,
    );
  }, [
    saved.drawings,
    saved.indicators,
    saved.preferences.maEmpty,
    pairMasVisible,
    showIndicators,
    saved.preferences.magnet,
    tool,
    prefs.colors,
    state.ready,
    shown,
    timeframe,
    drawVolume,
  ]);
  const changeTimeframe = (tf: Timeframe) => {
    engine.current?.flushView();
    setSelected(null);
    setTool("select");
    setTimeframe(tf);
    store.updateSymbol(symbol, (s) => ({
      ...s,
      preferences: { ...s.preferences, timeframe: tf },
    }));
  };
  const selectedDrawing = saved.drawings.find((d) => d.id === selected);
  const mutate = (remove: boolean) => {
    if (!selectedDrawing || (remove && selectedDrawing.locked)) return;
    const next = remove
      ? saved.drawings.filter((d) => d.id !== selected)
      : saved.drawings.map((d) =>
          d.id === selected ? { ...d, locked: !d.locked } : d,
        );
    store.commitDrawings(
      symbol,
      next,
      remove ? "delete" : selectedDrawing.locked ? "unlock" : "lock",
      timeframe,
    );
    if (remove) setSelected(null);
  };
  const selectedActions = selectedDrawing && (
    <>
      <button onClick={() => mutate(false)}>
        {selectedDrawing.locked ? "解鎖" : "鎖定"}
      </button>
      <button
        disabled={selectedDrawing.locked}
        onClick={() => mutate(true)}
      >
        刪除畫線
      </button>
    </>
  );
  const ohlc = <><div ref={header} className={renderWorkspace ? 'candle-ohlc ohlc-header' : 'candle-ohlc'} aria-live="off" />
    {renderWorkspace && <div className="mexc-inspect-studies"><span ref={volumeNote} className="mexc-inspect-volume" title="MEXC 原始 K 棒成交量；不換算為股票股數或張數。" />
      <span ref={maNote} className="mexc-inspect-ma" /><button type="button" className="inspection-more" hidden /></div>}
  </>;
  const plot = <>
    <div
      ref={host}
      className={renderWorkspace ? 'candle-host chart-host' : 'candle-host'}
      role={plotLabel ? 'img' : undefined}
      aria-label={plotLabel}
      data-testid="research-candle-host"
    />
    <div ref={hiddenSource} hidden />
  </>;
  const status = <p className="source-note">
    {source} · {unit} · {shown.length} 根K線 · 最後日K{" "}
    {bars.at(-1)
      ? lastDrawableDay(identity, bars.at(-1)!.time, marketSymbol ? market.timezone : "UTC")
      : "—"}{" "}
    · 畫線
    {!canPersist() ? '僅本次瀏覽暫存' : state.storageError
      ? `儲存失敗：${state.storageError}`
      : state.saving
        ? "儲存中…"
        : "已儲存"}
    {tool !== "select" && ` · ${toolNames[tool]}：依原圖表操作方式畫線`}
  </p>;
  if (renderWorkspace) return renderWorkspace({ identity, symbol, calendar, ohlc, plot, status, selectedActions,
    ...(showIndicators === 'pair-moving-averages' ? { priceMas: {
      visible: pairMasVisible, available: drawableStudies(showIndicators, saved, timeframe).some(i => i.visible && (!i.scope.timeframe || i.scope.timeframe === timeframe)),
      setVisible: setPairMasVisible,
    } } : {}),
    volumeIndicator: { available: volumeAvailable, visible: workspaceVolume && volumeAvailable, setVisible: setWorkspaceVolume },
    drawing: {
    activeTool: tool, canUndo: store.history(symbol, timeframe).canUndo, canRedo: store.history(symbol, timeframe).canRedo, magnetEnabled: saved.preferences.magnet,
    onChooseTool: setTool, onUndo: () => store.undo(symbol, timeframe), onRedo: () => store.redo(symbol, timeframe),
    onToggleMagnet: () => store.updateSymbol(symbol, s => ({ ...s, preferences: { ...s.preferences, magnet: !s.preferences.magnet } })),
    onZoomIn: () => engine.current?.zoom(0.8), onZoomOut: () => engine.current?.zoom(1.25),
    onResetView: () => engine.current?.resetView(), onShowFuture: () => engine.current?.futureArea(),
  } });
  return (
    <section
      className="drawable-candles"
      data-chart-identity={identity}
      data-session-calendar={calendar}
      data-drawing-symbol={symbol}
      data-show-volume={showVolume}
      aria-label={`${source}可畫線K線圖`}
    >
      <div className="candle-toolbar">
        {!dailyOnly && <div role="group" aria-label="K線週期">
          {(["1D", "1W", "1M"] as const).map((tf) => (
            <button
              key={tf}
              aria-pressed={timeframe === tf}
              onClick={() => changeTimeframe(tf)}
            >
              {{ "1D": "日K", "1W": "週K", "1M": "月K" }[tf]}
            </button>
          ))}
        </div>}
        <label>
          繪圖
          <select
            aria-label="繪圖工具"
            value={tool}
            onChange={(e) => setTool(e.target.value as ActiveTool)}
          >
            <option value="select">選取／平移</option>
            {Object.entries(toolNames).map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <button
          aria-label="復原畫線"
          disabled={!store.history(symbol, timeframe).canUndo}
          onClick={() => store.undo(symbol, timeframe)}
        >
          復原
        </button>
        <button
          aria-label="重做畫線"
          disabled={!store.history(symbol, timeframe).canRedo}
          onClick={() => store.redo(symbol, timeframe)}
        >
          重做
        </button>
        <button
          aria-label="磁吸"
          aria-pressed={saved.preferences.magnet}
          onClick={() =>
            store.updateSymbol(symbol, (s) => ({
              ...s,
              preferences: { ...s.preferences, magnet: !s.preferences.magnet },
            }))
          }
        >
          磁吸
        </button>
        <button onClick={() => engine.current?.resetView()}>重設視圖</button>
        {selectedActions}
      </div>
      {ohlc}{plot}
      {(loading || error || !bars.length) && (
        <p role="status">
          {error ??
            (loading
              ? "載入K線資料中…"
              : "暫無有效K線資料；不以單一價格推造開高低收。")}
        </p>
      )}
      {status}
      {showVolume && <p className="source-note" data-testid="research-volume-value">
        {shown.some(bar => bar.volume > 0) ? `成交量 ${formatMarketVolume(shown.at(-1)!.volume, marketSymbol ?? symbol)} · 隨 K 線週期加總` : '無成交量資料'}
      </p>}
    </section>
  );
}
