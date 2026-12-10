import { useEffect, useSyncExternalStore } from 'react';
import type { AppStore } from './AppStore';
import type { Timeframe } from '../market-data/MarketDataProvider';
import type { SymbolState } from '../storage/schema';
import { getStorageContextKey } from '../auth/storage';
import { settingsApi, type ParameterStock } from '../cloud/settingsApi';
import { stockParameterRows } from '../cloud/stockParameters';
import { saveStockParameters, StockParameterCleanupError } from '../cloud/saveStockParameters';
import {
  isParameterTimeframe, samePeriods, PARAMETER_TIMEFRAMES, stockMaParameters, timeframeMasPayload, withTimeframePeriods,
  INDEX_DAILY_REQUIRED_MESSAGE, INDEX_READ_ONLY_MESSAGE, MA_PARAMETER_LABEL, minimumParameterMas, parameterLimitMessage, parameterRangeMessage,
  type MaParameterKind, type MaParameterRow, type ParameterTimeframe, type StockMaParameters,
} from '../cloud/stockTimeframeParameters';
import { applyParameterPeriods, decideSync, parameterChartPeriods, parameterSetProblem } from './stockMaSync';

export const PARAMETER_SAVE_DELAY_MS = 1000;

export type StockMaSyncView =
  | { kind: 'ask'; chart: number[]; parameters: number[] }
  | { kind: 'error'; message: string }
  | { kind: 'cleanup'; failure: StockParameterCleanupError }
  | { kind: 'limit'; message: string }
  /** A read-only viewer's edit was put back (index MAs are set by the administrator). */
  | { kind: 'readonly'; message: string };

/**
 * Where a chart's shared MA set lives. Stocks: the account's stocks rows (two-way). Indices: index_configs,
 * written only by the administrator; everyone else follows it read-only.
 */
export interface MaSyncSource<Fresh = unknown> {
  kind: MaParameterKind;
  readOnly: boolean;
  /** The stored row as currently loaded; undefined when nothing is stored for the symbol. */
  row: MaParameterRow | undefined;
  /** Fresh read right before a write, so other timeframes saved elsewhere are kept. */
  fetch(): Promise<{ row: MaParameterRow | undefined; fresh: Fresh }>;
  /** Store the merged 1D/1W/1M set. */
  write(next: StockMaParameters, fresh: Fresh): Promise<void>;
}
/** Info the panels need about a synced chart timeframe. */
export interface MaSyncInfo { kind: MaParameterKind; readOnly: boolean; minimum: number }

/** A stock's parameters: the account's stocks rows, saved through the shared stock parameter write path. */
export function stockMaSource(symbol: string, stocks: readonly ParameterStock[]): MaSyncSource<ParameterStock[]> {
  return {
    kind: 'stock', readOnly: false, row: stockParameterRows(stocks, symbol)[0],
    fetch: async () => {
      const rows = stockParameterRows(await settingsApi<ParameterStock[]>('stocks.list'), symbol);
      return { row: rows[0], fresh: rows };
    },
    write: (next, rows) => saveStockParameters(symbol, next['1D'], rows[0], undefined, rows, timeframeMasPayload(next)),
  };
}

interface Input { store: AppStore; symbol: string; timeframe: ParameterTimeframe; source: MaSyncSource }
interface Memory {
  base: number[] | null;
  /** Parameter periods read before our last save: ignored until the reload delivers the new row. */
  stale?: number[];
  saving?: boolean;
  failed?: string;
  scheduled?: string;
  /** The removed default was already written as an explicit empty choice once this session (no retry loop). */
  emptyStored?: boolean;
  timer?: ReturnType<typeof setTimeout>;
  input?: Input;
}

const problemMessage = (kind: MaParameterKind, problem: 'limit' | 'range' | 'required') =>
  problem === 'limit' ? parameterLimitMessage(kind) : problem === 'required' ? INDEX_DAILY_REQUIRED_MESSAGE : `${parameterRangeMessage(kind)}，請調整後再同步`;

/**
 * Keeps a symbol's 1D/1W/1M chart SMAs and its shared MA set equal. Outside React: timers and
 * per-session agreement state survive re-renders, symbol and timeframe switches.
 */
class MaSyncController {
  private memory = new Map<string, Memory>();
  private views = new Map<string, StockMaSyncView>();
  private parameterPeriods = new Map<string, number[]>();
  private infos = new Map<string, MaSyncInfo>();
  private revision = 0;
  private listeners = new Set<() => void>();
  subscribe = (listener: () => void) => { this.listeners.add(listener); return () => { this.listeners.delete(listener); }; };
  getRevision = () => this.revision;
  private key = (symbol: string, timeframe: Timeframe) => `${getStorageContextKey()}|${symbol}|${timeframe}`;
  private notify() { this.revision++; this.listeners.forEach(listener => listener()); }
  private setView(key: string, view: StockMaSyncView | null) {
    const current = this.views.get(key);
    if (!view && !current) return;
    if (view && current && JSON.stringify(view) === JSON.stringify(current) && view.kind !== 'cleanup') return;
    if (view) this.views.set(key, view); else this.views.delete(key);
    this.notify();
  }
  private mem(key: string) {
    let memory = this.memory.get(key);
    if (!memory) { memory = { base: null }; this.memory.set(key, memory); }
    return memory;
  }
  view(symbol: string, timeframe: Timeframe) { return this.views.get(this.key(symbol, timeframe)) ?? null; }
  /** The stored parameter periods for a synced chart timeframe; null when that chart is not synced. */
  parameters(symbol: string, timeframe: Timeframe) { return this.parameterPeriods.get(this.key(symbol, timeframe)) ?? null; }
  info(symbol: string, timeframe: Timeframe) { return this.infos.get(this.key(symbol, timeframe)) ?? null; }
  disable(symbol: string, timeframes: readonly Timeframe[] = PARAMETER_TIMEFRAMES) {
    let changed = false;
    for (const timeframe of timeframes) {
      const key = this.key(symbol, timeframe);
      changed = this.parameterPeriods.delete(key) || changed;
      this.infos.delete(key);
    }
    if (changed) this.notify();
  }

  reconcile(input: Input) {
    const { store, symbol, timeframe, source } = input;
    const key = this.key(symbol, timeframe), memory = this.mem(key);
    memory.input = input;
    const row = source.row;
    const parameters = stockMaParameters(row);
    const periods = parameters[timeframe];
    const explicitEmpty = parameters.empty.includes(timeframe);
    const minimum = minimumParameterMas(source.kind, timeframe);
    const info: MaSyncInfo = { kind: source.kind, readOnly: source.readOnly, minimum };
    const infoChanged = JSON.stringify(this.infos.get(key)) !== JSON.stringify(info);
    if (infoChanged) this.infos.set(key, info);
    if (!samePeriods(this.parameterPeriods.get(key) ?? [-1], periods) || infoChanged) { this.parameterPeriods.set(key, periods); this.notify(); }
    if (source.readOnly) { this.cancel(memory); this.follow(key, memory, input, periods, explicitEmpty); return; }
    if (memory.saving) return;
    if (memory.stale && samePeriods(memory.stale, periods) && !samePeriods(memory.base ?? [], periods)) return;
    memory.stale = undefined;
    const state = store.symbol(symbol);
    const chart = parameterChartPeriods(state.indicators, timeframe, periods);
    const aligned = store.movingAveragePreference(symbol, 'aligned', timeframe);
    const pending = store.movingAveragePreference(symbol, 'pending', timeframe);
    const chartAtBase = memory.base ? parameterChartPeriods(state.indicators, timeframe, memory.base) : chart;
    const decision = decideSync({ aligned, pending, base: memory.base, chart, chartAtBase, parameters: periods });
    if (decision === 'ask') { this.setView(key, { kind: 'ask', chart, parameters: periods }); return; }
    if (decision === 'save-chart') {
      const edited = memory.base ? chartAtBase : chart;
      const problem = parameterSetProblem(edited, minimum);
      if (problem) { this.cancel(memory); this.setView(key, { kind: 'limit', message: problemMessage(source.kind, problem) }); return; }
      store.setMovingAveragePreference(symbol, 'pending', timeframe, true);
      if (memory.failed === edited.join(',')) return;
      this.schedule(key, memory, edited);
      if (this.views.get(key)?.kind !== 'cleanup') this.setView(key, null);
      return;
    }
    this.cancel(memory);
    memory.failed = undefined;
    if (decision === 'adopt-parameters' || decision === 'apply-parameters') {
      const next = applyParameterPeriods(symbol, state.indicators, timeframe, periods);
      if (JSON.stringify(next) !== JSON.stringify(state.indicators)) store.updateSymbol(symbol, value => ({ ...value, indicators: next }));
      store.setMovingAveragePreference(symbol, 'empty', timeframe, explicitEmpty);
    } else if (!chart.length && explicitEmpty) {
      store.setMovingAveragePreference(symbol, 'empty', timeframe, true);
    } else if (!chart.length && minimum) {
      // An index's daily set cannot be emptied: like every other viewer, show the default MA20.
      store.setMovingAveragePreference(symbol, 'empty', timeframe, false);
    } else if (!chart.length && row && !memory.emptyStored && store.movingAveragePreference(symbol, 'empty', timeframe)
      && !state.indicators.some(indicator => indicator.type !== 'Volume' && indicator.scope.timeframe === timeframe)) {
      // The display-only default was removed on purpose: store that choice beside the existing parameters.
      this.schedule(key, memory, chart, true);
    }
    if (chart.length) memory.emptyStored = false;
    memory.base = periods;
    // Two empty lists need no recorded choice (a later saved set is simply adopted): opening untouched
    // charts writes nothing to the symbol's stored state.
    if (periods.length || chart.length) store.setMovingAveragePreference(symbol, 'aligned', timeframe, true);
    store.setMovingAveragePreference(symbol, 'pending', timeframe, memory.scheduled !== undefined);
    if (this.views.get(key)?.kind !== 'cleanup') this.setView(key, null);
  }

  /** Read-only: the chart always shows the shared set (locked lines kept), including its explicit-empty choice. */
  private follow(key: string, memory: Memory, { store, symbol, timeframe }: Input, periods: number[], explicitEmpty: boolean) {
    const state = store.symbol(symbol);
    const chart = parameterChartPeriods(state.indicators, timeframe, periods);
    const chartAtBase = memory.base ? parameterChartPeriods(state.indicators, timeframe, memory.base) : chart;
    const decision = decideSync({ aligned: true, pending: false, base: memory.base, chart, chartAtBase, parameters: periods, readOnly: true });
    if (decision !== 'in-sync') {
      const next = applyParameterPeriods(symbol, state.indicators, timeframe, periods);
      if (JSON.stringify(next) !== JSON.stringify(state.indicators)) store.updateSymbol(symbol, value => ({ ...value, indicators: next }));
    }
    store.setMovingAveragePreference(symbol, 'empty', timeframe, explicitEmpty);
    memory.base = periods;
    if (decision === 'revert-edit') this.setView(key, { kind: 'readonly', message: INDEX_READ_ONLY_MESSAGE });
  }

  private cancel(memory: Memory) {
    if (memory.timer) clearTimeout(memory.timer);
    memory.timer = undefined;
    memory.scheduled = undefined;
  }
  private schedule(key: string, memory: Memory, chart: readonly number[], emptyChoice = false) {
    const target = `${chart.join(',')}${emptyChoice ? ':empty' : ''}`;
    if (memory.scheduled === target && memory.timer) return;
    this.cancel(memory);
    memory.scheduled = target;
    memory.timer = setTimeout(() => void this.save(key), PARAMETER_SAVE_DELAY_MS);
  }

  /** Write the chart's set for one timeframe, merged into the freshly read row (other timeframes kept). */
  private async save(key: string) {
    const memory = this.mem(key), input = memory.input;
    this.cancel(memory);
    if (!input || memory.saving || input.source.readOnly) return;
    const { store, symbol, timeframe, source } = input;
    memory.saving = true;
    // Also the failure key: reconcile must recognise the same unsaved edit even when the read fails.
    let chart = parameterChartPeriods(store.symbol(symbol).indicators, timeframe, memory.base ?? this.parameterPeriods.get(key) ?? []);
    try {
      const { row, fresh } = await source.fetch();
      if (this.key(symbol, timeframe) !== key) throw new Error('帳號或儲存權限已變更，請重新操作。');
      const current = stockMaParameters(row);
      chart = parameterChartPeriods(store.symbol(symbol).indicators, timeframe, memory.base ?? current[timeframe]);
      const problem = parameterSetProblem(chart, minimumParameterMas(source.kind, timeframe));
      if (problem) { this.setView(key, { kind: 'limit', message: problemMessage(source.kind, problem) }); return; }
      const next = withTimeframePeriods(current, timeframe, chart, true);
      const unchanged = row && samePeriods(next[timeframe], current[timeframe])
        && next.empty.includes(timeframe) === current.empty.includes(timeframe);
      if (!unchanged) await source.write(next, fresh);
      this.saved(key, memory, store, symbol, timeframe, chart, null);
    } catch (error) {
      if (error instanceof StockParameterCleanupError) this.saved(key, memory, store, symbol, timeframe, chart, error);
      else {
        memory.failed = chart.join(',');
        this.setView(key, { kind: 'error', message: `${MA_PARAMETER_LABEL[source.kind]}同步失敗，圖表保留你的變更：${error instanceof Error ? error.message : String(error)}` });
      }
    } finally {
      memory.saving = false;
      // Edits made while saving (or the reloaded parameters) are compared again now.
      if (memory.input && this.key(memory.input.symbol, memory.input.timeframe) === key) this.reconcile(memory.input);
    }
  }
  private saved(key: string, memory: Memory, store: AppStore, symbol: string, timeframe: ParameterTimeframe, chart: number[], cleanup: StockParameterCleanupError | null) {
    memory.stale = this.parameterPeriods.get(key);
    if (!chart.length) memory.emptyStored = true;
    memory.base = chart;
    memory.failed = undefined;
    store.setMovingAveragePreference(symbol, 'pending', timeframe, false);
    store.setMovingAveragePreference(symbol, 'aligned', timeframe, true);
    this.setView(key, cleanup ? { kind: 'cleanup', failure: cleanup } : null);
  }

  /** 「以圖表為準」: the chart's list becomes the parameter set. */
  chooseChart(symbol: string, timeframe: Timeframe) {
    const key = this.key(symbol, timeframe), memory = this.mem(key), input = memory.input;
    if (!input || input.source.readOnly || !isParameterTimeframe(timeframe)) return;
    const periods = this.parameterPeriods.get(key) ?? [];
    const chart = parameterChartPeriods(input.store.symbol(symbol).indicators, timeframe, periods);
    const problem = parameterSetProblem(chart, minimumParameterMas(input.source.kind, timeframe));
    if (problem) { this.setView(key, { kind: 'limit', message: problemMessage(input.source.kind, problem) }); return; }
    memory.base = periods;
    input.store.setMovingAveragePreference(symbol, 'aligned', timeframe, true);
    input.store.setMovingAveragePreference(symbol, 'pending', timeframe, true);
    this.setView(key, null);
    void this.save(key);
  }
  /** 「以參數為準」: rewrite the chart's SMAs from the parameter set. */
  chooseParameters(symbol: string, timeframe: Timeframe) {
    const key = this.key(symbol, timeframe), memory = this.mem(key), input = memory.input;
    if (!input || !isParameterTimeframe(timeframe)) return;
    const { store, source } = input;
    const parameters = stockMaParameters(source.row);
    const state = store.symbol(symbol);
    const next = applyParameterPeriods(symbol, state.indicators, timeframe, parameters[timeframe]);
    memory.base = parameters[timeframe];
    store.setMovingAveragePreference(symbol, 'aligned', timeframe, true);
    if (JSON.stringify(next) !== JSON.stringify(state.indicators)) store.updateSymbol(symbol, value => ({ ...value, indicators: next }));
    store.setMovingAveragePreference(symbol, 'empty', timeframe, parameters.empty.includes(timeframe));
    this.setView(key, null);
  }
  /** User-confirmed reset for this stock only, including all saved timeframes. */
  async resetStock(symbol: string) {
    const dailyKey = this.key(symbol, '1D');
    const source = this.mem(dailyKey).input?.source;
    const store = this.mem(dailyKey).input?.store;
    if (!source || !store || source.readOnly || source.kind !== 'stock')
      throw new Error('目前不能重設這檔股票的均線。');
    const entries = PARAMETER_TIMEFRAMES.map(tf => {
      const key = this.key(symbol, tf);
      return { tf, key, memory: this.mem(key) };
    });
    if (entries.some(({ memory }) => memory.saving))
      throw new Error('均線正在儲存，完成後再重設。');
    for (const { memory } of entries) { this.cancel(memory); memory.saving = true; }
    const assertContext = () => {
      if (this.key(symbol, '1D') !== dailyKey) throw new Error('帳號或儲存權限已變更，請重新操作。');
    };
    try {
      const { fresh } = await source.fetch();
      assertContext();
      // A watchlist can notify with its own MA defaults even without a stock row.
      // Persist suppression before clearing any chart settings; normal stock limits still apply.
      await source.write({ '1D': [], '1W': [], '1M': [], empty: [], resetDaily: true }, fresh);
      assertContext();
      for (const { tf, key, memory } of entries) {
        this.saved(key, memory, store, symbol, tf, [], null);
      }
      store.updateSymbol(symbol, state => ({
        ...state,
        indicators: state.indicators.filter(indicator => indicator.type === 'Volume'),
        preferences: { ...state.preferences, maEmpty: [] },
      }));
    } finally {
      for (const { memory } of entries) memory.saving = false;
    }
  }

  /** Retry a failed save with a fresh read; the chart edit is still there. */
  retry(symbol: string, timeframe: Timeframe) {
    const key = this.key(symbol, timeframe), memory = this.mem(key);
    memory.failed = undefined;
    this.setView(key, null);
    void this.save(key);
  }
  dismiss(symbol: string, timeframe: Timeframe) { this.setView(this.key(symbol, timeframe), null); }
}

/** One controller for stock and index charts (index symbols never collide with stock tickers). */
export const maSync = new MaSyncController();
export const stockMaSync = maSync;

/** Run the two-way sync for the active symbol's 1D/1W/1M charts; intraday timeframes stay independent. */
export function useStockMaSync(store: AppStore, symbol: string, state: SymbolState, stocks: readonly ParameterStock[], enabled: boolean) {
  useEffect(() => {
    if (!enabled) { if (!symbol.startsWith('^')) maSync.disable(symbol); return; }
    for (const timeframe of PARAMETER_TIMEFRAMES) maSync.reconcile({ store, symbol, timeframe, source: stockMaSource(symbol, stocks) });
  }, [store, symbol, state.indicators, state.preferences.maEmpty, state.preferences.maSync, stocks, enabled]);
}

export function useStockMaSyncState(symbol: string, timeframe: Timeframe) {
  useSyncExternalStore(maSync.subscribe, maSync.getRevision);
  return { view: maSync.view(symbol, timeframe), parameters: maSync.parameters(symbol, timeframe), info: maSync.info(symbol, timeframe) };
}
