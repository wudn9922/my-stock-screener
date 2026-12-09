import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { IndicatorInstance } from '../src/indicators/IndicatorRegistry';
import type { ParameterStock } from '../src/cloud/settingsApi';
import type { Timeframe } from '../src/market-data/MarketDataProvider';
import type { IndexedDBStore } from '../src/storage/IndexedDBStore';

const backend = vi.hoisted(() => ({ stocks: [] as ParameterStock[], calls: [] as [string, Record<string, unknown>][], fail: false, nextId: 100 }));
vi.mock('../src/cloud/settingsApi', () => ({
  settingsApi: async (action: string, payload: Record<string, unknown> = {}) => {
    backend.calls.push([action, payload]);
    if (action === 'stocks.list') return structuredClone(backend.stocks);
    if (backend.fail) throw new Error('測試連線失敗');
    if (action === 'stocks.save') {
      const mas = payload.mas as number[];
      const row: ParameterStock = { id: Number(payload.id ?? backend.nextId++), ticker: String(payload.ticker), group_id: String(payload.groupId),
        ma1: mas[0] ?? 0, ma2: mas[1] ?? 0, ma3: mas[2] ?? 0, ma4: mas[3] ?? 0 };
      const previous = backend.stocks.find(entry => entry.id === row.id);
      row.timeframe_mas = payload.timeframeMas === undefined ? previous?.timeframe_mas ?? null : payload.timeframeMas as ParameterStock['timeframe_mas'];
      backend.stocks = [...backend.stocks.filter(entry => entry.id !== row.id), row];
      return [{ id: row.id }];
    }
    if (action === 'stocks.delete') { backend.stocks = backend.stocks.filter(entry => entry.id !== payload.id); return [{ id: payload.id }]; }
    return [];
  },
}));
vi.mock('../src/cloud/useStockParameters', () => ({ stockParametersChanged: () => {} }));
vi.mock('../src/auth/storage', () => ({ getStorageContextKey: () => 'account-a' }));

import { AppStore } from '../src/app/AppStore';
import { applyParameterPeriods, canAddParameterSma, decideSync, isForeignLockedSma, parameterChartPeriods } from '../src/app/stockMaSync';
import { stockMaSource, stockMaSync, PARAMETER_SAVE_DELAY_MS } from '../src/app/useStockMaSync';
import { chartEngineIndicators, DEFAULT_MA_ID, previewMovingAverages, showsDefaultMovingAverage } from '../src/app/defaultMovingAverage';
import {
  parseTimeframeMas, readTimeframeMas, stockMaParameters, timeframeMasPayload, withTimeframePeriods, PARAMETER_LIMIT_MESSAGE,
} from '../src/cloud/stockTimeframeParameters';
import { LocalParameters } from '../src/cloud/localParameters';

const sma = (id: string, period: number, timeframe: Timeframe = '1D', extra: Partial<IndicatorInstance> = {}): IndicatorInstance => ({
  id, symbol: 'AAPL', type: 'SMA', period, source: 'close', visible: true, locked: false, lineWidth: 2, widthMode: 'pixels',
  color: '#8e99f3', scope: { timeframe }, ...extra,
});
const row = (ticker: string, daily: number[], extra: Partial<ParameterStock> = {}): ParameterStock => ({ id: 1, ticker, group_id: 'ungrouped',
  ma1: daily[0] ?? 0, ma2: daily[1] ?? 0, ma3: daily[2] ?? 0, ma4: daily[3] ?? 0, ...extra });
const periodsOf = (indicators: readonly IndicatorInstance[], timeframe: Timeframe) =>
  indicators.filter(indicator => indicator.type === 'SMA' && indicator.scope.timeframe === timeframe).map(indicator => indicator.period).sort((a, b) => a - b);

describe('pure chart ↔ parameter reconciliation', () => {
  it('derives the parameter set from unlocked SMAs plus locked SMAs already in the set', () => {
    const indicators = [sma('a', 20), sma('b', 60), sma('locked-own', 34, '1D', { locked: true }), sma('locked-param', 120, '1D', { locked: true }),
      sma('weekly', 10, '1W'), { ...sma('ema', 50), type: 'EMA' as const }, sma('intraday', 13, '1H')];
    expect(parameterChartPeriods(indicators, '1D', [20, 120])).toEqual([20, 60, 120]);
    expect(parameterChartPeriods(indicators, '1W', [])).toEqual([10]);
    expect(isForeignLockedSma(indicators[2]!, [20, 120])).toBe(true);
    expect(isForeignLockedSma(indicators[3]!, [20, 120])).toBe(false);
  });

  it('adds, deletes and changes periods while keeping colors, widths, locked lines, EMAs and other timeframes', () => {
    const custom = sma('mine', 20, '1D', { color: '#ffffff', lineWidth: 3 });
    const locked = sma('locked', 34, '1D', { locked: true });
    const others = [sma('weekly', 10, '1W'), sma('monthly', 12, '1M'), sma('hourly', 13, '1H'), { ...sma('ema', 50), type: 'EMA' as const }];
    const start = [custom, sma('extra', 99), sma('dupe', 20), locked, ...others];
    const next = applyParameterPeriods('AAPL', start, '1D', [20, 60]);
    expect(next).toContainEqual(custom);
    expect(next).toContainEqual(locked);
    for (const other of others) expect(next).toContainEqual(other);
    expect(next.find(indicator => indicator.id === 'extra')).toBeUndefined();
    expect(next.find(indicator => indicator.id === 'dupe')).toBeUndefined();
    expect(next.filter(indicator => indicator.scope.timeframe === '1D' && indicator.type === 'SMA' && !indicator.locked).map(indicator => indicator.period)).toEqual([20, 60]);
    expect(next.at(-1)).toMatchObject({ id: 'atlas-parameter-ma:AAPL:60', period: 60, lineWidth: 2, locked: false });
    // Idempotent, and a locked line counts as present.
    expect(applyParameterPeriods('AAPL', next, '1D', [20, 60])).toEqual(next);
    expect(periodsOf(applyParameterPeriods('AAPL', next, '1D', [34]), '1D')).toEqual([34]);
    // Weekly/monthly ids carry the timeframe and never touch the daily lines.
    const weekly = applyParameterPeriods('AAPL', next, '1W', [10, 40]);
    expect(weekly.find(indicator => indicator.period === 40)).toMatchObject({ id: 'atlas-parameter-ma:AAPL:1W:40', scope: { timeframe: '1W' } });
    expect(periodsOf(weekly, '1D')).toEqual(periodsOf(next, '1D'));
    expect(periodsOf(weekly, '1M')).toEqual([12]);
    expect(periodsOf(applyParameterPeriods('AAPL', next, '1H', []), '1H')).toEqual([]);
  });

  it('limits a parameter timeframe to 4 SMAs without counting foreign locked lines', () => {
    const four = [sma('a', 5), sma('b', 10), sma('c', 20), sma('d', 60)];
    expect(canAddParameterSma(four, '1D', [5, 10, 20, 60], 120)).toBe(false);
    expect(canAddParameterSma(four, '1D', [5, 10, 20, 60], 20)).toBe(true);
    expect(canAddParameterSma([...four.slice(0, 3), sma('own', 99, '1D', { locked: true })], '1D', [5, 10, 20], 120)).toBe(true);
    expect(canAddParameterSma(four, '1W', [], 120)).toBe(true);
  });

  it('decides the direction from what changed and asks once when the lists differ on first open', () => {
    expect(decideSync({ aligned: false, pending: false, base: null, chart: [20], parameters: [20] })).toBe('in-sync');
    expect(decideSync({ aligned: false, pending: false, base: null, chart: [], parameters: [20, 60] })).toBe('adopt-parameters');
    expect(decideSync({ aligned: false, pending: false, base: null, chart: [13], parameters: [20, 60] })).toBe('ask');
    expect(decideSync({ aligned: false, pending: false, base: null, chart: [13], parameters: [] })).toBe('ask');
    // After the choice: a change elsewhere wins on the next open, an unsaved local edit is retried.
    expect(decideSync({ aligned: true, pending: false, base: null, chart: [13], parameters: [20] })).toBe('apply-parameters');
    expect(decideSync({ aligned: true, pending: true, base: null, chart: [13], parameters: [20] })).toBe('save-chart');
    expect(decideSync({ aligned: true, pending: false, base: [20], chart: [20, 60], parameters: [20] })).toBe('save-chart');
    expect(decideSync({ aligned: false, pending: false, base: [], chart: [20], parameters: [] })).toBe('save-chart');
    expect(decideSync({ aligned: true, pending: false, base: [20], chart: [20], parameters: [30] })).toBe('apply-parameters');
    // A locked line leaving the set elsewhere is not a chart edit.
    expect(decideSync({ aligned: true, pending: false, base: [20, 99], chart: [20], chartAtBase: [20, 99], parameters: [13] })).toBe('apply-parameters');
  });
});

describe('stored timeframe parameters', () => {
  it('reads absent/null/malformed columns as daily-only and writes explicit empties', () => {
    expect(stockMaParameters(row('AAPL', [20, 60]))).toEqual({ '1D': [20, 60], '1W': [], '1M': [], empty: [] });
    expect(stockMaParameters(row('AAPL', [20], { timeframe_mas: null }))['1W']).toEqual([]);
    expect(readTimeframeMas({ '1W': 'x', '1M': [12], empty: ['1D', '5m'] })).toEqual({ '1M': [12], empty: ['1D'] });
    expect(stockMaParameters(row('AAPL', [20], { timeframe_mas: { empty: ['1D', '1W'] } })).empty).toEqual(['1W']);
    const base = stockMaParameters(row('AAPL', [20, 60], { timeframe_mas: { '1W': [10] } }));
    const cleared = withTimeframePeriods(base, '1W', []);
    expect(cleared).toEqual({ '1D': [20, 60], '1W': [], '1M': [], empty: ['1W'] });
    expect(timeframeMasPayload(cleared)).toEqual({ empty: ['1W'] });
    expect(timeframeMasPayload(withTimeframePeriods(cleared, '1W', [30, 10]))).toEqual({ '1W': [10, 30] });
    expect(timeframeMasPayload(withTimeframePeriods(base, '1W', [], false))).toBeNull();
    expect(parseTimeframeMas({ '1W': [10], empty: [] })).toEqual({ '1W': [10] });
    for (const bad of [{ '1W': [10, 10] }, { '1W': [1, 2, 3, 4, 5] }, { x: [] }, { empty: ['5m'] }, [1]]) expect(() => parseTimeframeMas(bad)).toThrow();
  });

  it('mirrors the shape in device storage and keeps it when older callers omit it', () => {
    const map = new Map<string, string>();
    const api = new LocalParameters({ getItem: key => map.get(key) ?? null, setItem: (key, value) => { map.set(key, value); } });
    api.call('stocks.save', { ticker: 'AAPL', groupId: 'ungrouped', mas: [], timeframeMas: { '1W': [10], empty: ['1D'] } });
    expect(api.call('stocks.list', {})).toEqual([expect.objectContaining({ ma1: 0, timeframe_mas: { '1W': [10], empty: ['1D'] } })]);
    api.call('stocks.save', { id: 1, ticker: 'AAPL', groupId: 'ungrouped', mas: [20] });
    expect(api.call('stocks.list', {})).toEqual([expect.objectContaining({ ma1: 20, timeframe_mas: { '1W': [10], empty: ['1D'] } })]);
    expect(() => api.call('stocks.save', { id: 1, ticker: 'AAPL', groupId: 'ungrouped', mas: [], timeframeMas: null })).toThrow();
    expect(() => api.call('stocks.save', { id: 1, ticker: 'AAPL', groupId: 'ungrouped', mas: [20], timeframeMas: { '1W': [0] } })).toThrow();
    api.call('stocks.save', { id: 1, ticker: 'AAPL', groupId: 'ungrouped', mas: [20], timeframeMas: null });
    expect((api.call('stocks.list', {}) as ParameterStock[])[0]).not.toHaveProperty('timeframe_mas');
  });
});

const storage = { saveSymbol: async () => {}, saveApp: async () => {} } as unknown as IndexedDBStore;

describe('default MA20 is display-only', () => {
  it('shows EMA 20 on any empty chart, never stores it and stays off after an explicit empty choice', () => {
    const store = new AppStore(storage);
    expect(showsDefaultMovingAverage(store.symbol('^TWII'), '5m')).toBe(true);
    const drawn = chartEngineIndicators(store.symbol('AAPL'), '1W');
    expect(drawn).toEqual([expect.objectContaining({ id: DEFAULT_MA_ID, type: 'EMA', period: 20, scope: { timeframe: '1W' } })]);
    expect(store.symbol('AAPL').indicators).toEqual([]);
    store.addIndicator(sma('ema', 50, '1D', { type: 'EMA' }));
    expect(showsDefaultMovingAverage(store.symbol('AAPL'), '1D')).toBe(false);
    store.removeIndicator('AAPL', 'ema');
    expect(store.symbol('AAPL').preferences.maEmpty).toEqual(['1D']);
    expect(showsDefaultMovingAverage(store.symbol('AAPL'), '1D')).toBe(false);
    expect(showsDefaultMovingAverage(store.symbol('AAPL'), '1W')).toBe(true);
    store.addIndicator(sma('again', 10, '1D'));
    expect(store.symbol('AAPL').preferences.maEmpty).toBeUndefined();
    expect(previewMovingAverages([])).toEqual([20]);
    expect(previewMovingAverages([13, 34])).toEqual([13, 34]);
  });
});

describe('stock MA parameter sync controller', () => {
  let store: AppStore;
  const sync = (symbol: string) => { for (const timeframe of ['1D', '1W', '1M'] as const) stockMaSync.reconcile({ store, symbol, timeframe, source: stockMaSource(symbol, structuredClone(backend.stocks)) }); };
  const settle = async (symbol: string) => {
    await vi.advanceTimersByTimeAsync(PARAMETER_SAVE_DELAY_MS + 10);
    sync(symbol);
    await vi.advanceTimersByTimeAsync(10);
    sync(symbol);
  };
  const add = (symbol: string, period: number, timeframe: Timeframe = '1D') =>
    store.addIndicator({ ...sma(`${symbol}-${timeframe}-${period}`, period, timeframe), symbol });
  const saves = () => backend.calls.filter(([action]) => action === 'stocks.save').map(([, payload]) => payload);
  beforeEach(() => {
    vi.useFakeTimers();
    backend.stocks = []; backend.calls = []; backend.fail = false; backend.nextId = 100;
    store = new AppStore(storage);
  });
  afterEach(() => vi.useRealTimers());

  it('keeps the daily reset when editing weekly periods, and ends it on a new daily SMA', () => {
    const reset = stockMaParameters(row('AAPL', [], { timeframe_mas: { resetDaily: true } }));
    const weekly = withTimeframePeriods(reset, '1W', [10]);
    expect(timeframeMasPayload(weekly)).toEqual({ '1W': [10], resetDaily: true });
    expect(timeframeMasPayload(withTimeframePeriods(weekly, '1D', [35]))).toEqual({ '1W': [10] });
  });

  it('leaves the saved MA and chart intact if a guarded reset is refused', async () => {
    backend.stocks = [row('AAPL', [25])];
    sync('AAPL');
    backend.fail = true;
    await expect(stockMaSync.resetStock('AAPL')).rejects.toThrow('測試連線失敗');
    expect(periodsOf(store.symbol('AAPL').indicators, '1D')).toEqual([25]);
    expect(backend.stocks[0]).toMatchObject({ ma1: 25 });
  });

  it('persists a reset for a saved EMA even when the stock has no parameter row', async () => {
    const symbol = 'EMAONLY';
    sync(symbol);
    store.addIndicator({ ...sma('saved-ema', 50, '1D', { type: 'EMA' }), symbol });
    expect(backend.stocks).toEqual([]);
    backend.fail = true;
    await expect(stockMaSync.resetStock(symbol)).rejects.toThrow('測試連線失敗');
    expect(store.symbol(symbol).indicators.map(i => i.id)).toEqual(['saved-ema']);
    backend.fail = false;
    await stockMaSync.resetStock(symbol);
    expect(backend.stocks).toEqual([expect.objectContaining({
      ticker: symbol, group_id: 'ungrouped', ma1: 0, ma2: 0, ma3: 0, ma4: 0,
      timeframe_mas: { resetDaily: true },
    })]);
    expect(store.symbol(symbol).indicators).toEqual([]);
    expect(showsDefaultMovingAverage(store.symbol(symbol), '1D')).toBe(true);
  });

  it('resets just one stock, keeps membership and volume, and never saves the display EMA', async () => {
    backend.stocks = [row('AAPL', [25], { group_id: 'us_g1', timeframe_mas: { '1W': [60], '1M': [10] } }),
      row('MSFT', [50], { id: 2 })];
    sync('AAPL');
    store.addIndicator(sma('local-ema', 13, '1D', { type: 'EMA' }));
    store.addIndicator(sma('volume', 1, '1D', { type: 'Volume' }));
    await stockMaSync.resetStock('AAPL');
    sync('AAPL');
    expect(backend.stocks.find(s => s.ticker === 'AAPL')).toMatchObject({
      group_id: 'us_g1', ma1: 0, ma2: 0, ma3: 0, ma4: 0, timeframe_mas: { resetDaily: true },
    });
    expect(backend.stocks.find(s => s.ticker === 'MSFT')).toMatchObject({ ma1: 50 });
    expect(store.symbol('AAPL').indicators.map(i => i.id)).toEqual(['volume']);
    expect(chartEngineIndicators(store.symbol('AAPL'), '1D').find(i => i.id === DEFAULT_MA_ID)).toMatchObject({
      type: 'EMA', period: 20,
    });
    expect(backend.calls.filter(([action]) => action === 'stocks.save')).toHaveLength(1);
  });

  it('adds, deletes and changes daily SMAs into ma1–ma4 after a debounce; intraday and EMAs stay independent', async () => {
    sync('S1');
    add('S1', 20);
    sync('S1');
    await vi.advanceTimersByTimeAsync(PARAMETER_SAVE_DELAY_MS / 2);
    add('S1', 60);
    sync('S1');
    expect(saves()).toHaveLength(0);
    await settle('S1');
    expect(saves()).toEqual([{ ticker: 'S1', groupId: 'ungrouped', mas: [20, 60], timeframeMas: null }]);
    store.updateIndicator('S1', 'S1-1D-20', { period: 25 });
    store.addIndicator({ ...sma('S1-hourly', 13, '1H'), symbol: 'S1' });
    store.addIndicator({ ...sma('S1-ema', 50, '1D', { type: 'EMA' }), symbol: 'S1' });
    sync('S1');
    await settle('S1');
    expect(saves().at(-1)).toMatchObject({ id: 100, mas: [25, 60] });
    store.removeIndicator('S1', 'S1-1D-60');
    sync('S1');
    await settle('S1');
    expect(saves().at(-1)).toMatchObject({ mas: [25] });
    expect(saves()).toHaveLength(3);
    expect(periodsOf(store.symbol('S1').indicators, '1H')).toEqual([13]);
  });

  it('keeps weekly and monthly sets independent in timeframe_mas and stores an explicit empty choice', async () => {
    backend.stocks = [row('S2', [20, 60], { id: 7 })];
    sync('S2');
    expect(periodsOf(store.symbol('S2').indicators, '1D')).toEqual([20, 60]);
    add('S2', 10, '1W');
    sync('S2');
    await settle('S2');
    expect(saves().at(-1)).toMatchObject({ id: 7, mas: [20, 60], timeframeMas: { '1W': [10] } });
    add('S2', 12, '1M');
    sync('S2');
    await settle('S2');
    expect(saves().at(-1)).toMatchObject({ mas: [20, 60], timeframeMas: { '1W': [10], '1M': [12] } });
    store.updateSymbol('S2', state => ({ ...state, preferences: { ...state.preferences, timeframe: '1W' } }));
    store.removeIndicator('S2', 'S2-1W-10');
    sync('S2');
    await settle('S2');
    expect(saves().at(-1)).toMatchObject({ mas: [20, 60], timeframeMas: { '1M': [12], empty: ['1W'] } });
    expect(store.symbol('S2').preferences.maEmpty).toEqual(['1W']);
    expect(showsDefaultMovingAverage(store.symbol('S2'), '1W')).toBe(false);
  });

  it('refuses a fifth SMA with a notice and never drops one', async () => {
    sync('S3');
    for (const period of [5, 10, 20, 60]) add('S3', period);
    sync('S3');
    await settle('S3');
    expect(saves().at(-1)).toMatchObject({ mas: [5, 10, 20, 60] });
    add('S3', 120);
    sync('S3');
    await settle('S3');
    expect(saves()).toHaveLength(1);
    expect(stockMaSync.view('S3', '1D')).toEqual({ kind: 'limit', message: PARAMETER_LIMIT_MESSAGE });
    expect(periodsOf(store.symbol('S3').indicators, '1D')).toEqual([5, 10, 20, 60, 120]);
    store.removeIndicator('S3', 'S3-1D-5');
    sync('S3');
    await settle('S3');
    expect(saves().at(-1)).toMatchObject({ mas: [10, 20, 60, 120] });
    expect(stockMaSync.view('S3', '1D')).toBeNull();
  });

  it('applies parameter changes made elsewhere and keeps locked lines, marking them as not parameters', async () => {
    backend.stocks = [row('S4', [20, 60], { id: 8 })];
    sync('S4');
    add('S4', 99);
    sync('S4');
    await settle('S4');
    expect(saves().at(-1)).toMatchObject({ mas: [20, 60, 99] });
    // Locking a parameter line keeps it in the set.
    store.updateIndicator('S4', 'S4-1D-99', { locked: true });
    sync('S4');
    await settle('S4');
    expect(saves()).toHaveLength(1);
    backend.stocks = [row('S4', [13, 34], { id: 8, timeframe_mas: { '1W': [10] } })];
    sync('S4');
    const indicators = store.symbol('S4').indicators;
    expect(periodsOf(indicators, '1D')).toEqual([13, 34, 99]);
    expect(periodsOf(indicators, '1W')).toEqual([10]);
    expect(isForeignLockedSma(indicators.find(indicator => indicator.period === 99)!, [13, 34])).toBe(true);
    await settle('S4');
    expect(saves()).toHaveLength(1);
  });

  it('asks once when an existing chart differs; 以圖表為準 writes the chart and 以參數為準 rewrites it', async () => {
    backend.stocks = [row('S5', [20, 60], { id: 9 })];
    store.addIndicator({ ...sma('S5-own', 13), symbol: 'S5' });
    store.addIndicator({ ...sma('S5-week', 30, '1W'), symbol: 'S5' });
    sync('S5');
    expect(stockMaSync.view('S5', '1D')).toEqual({ kind: 'ask', chart: [13], parameters: [20, 60] });
    expect(stockMaSync.view('S5', '1W')).toEqual({ kind: 'ask', chart: [30], parameters: [] });
    await settle('S5');
    expect(saves()).toHaveLength(0);
    stockMaSync.chooseParameters('S5', '1D');
    sync('S5');
    expect(periodsOf(store.symbol('S5').indicators, '1D')).toEqual([20, 60]);
    expect(stockMaSync.view('S5', '1D')).toBeNull();
    stockMaSync.chooseChart('S5', '1W');
    await settle('S5');
    expect(saves()).toEqual([expect.objectContaining({ id: 9, mas: [20, 60], timeframeMas: { '1W': [30] } })]);
    // Both choices are recorded; the untouched monthly chart (both lists empty) writes nothing.
    expect(store.symbol('S5').preferences.maSync?.aligned?.sort()).toEqual(['1D', '1W']);
    // A later change elsewhere is applied without asking again.
    backend.stocks = [row('S5', [21], { id: 9, timeframe_mas: { '1W': [30] } })];
    sync('S5');
    expect(periodsOf(store.symbol('S5').indicators, '1D')).toEqual([21]);
    expect(stockMaSync.view('S5', '1D')).toBeNull();
  });

  it('keeps the chart edit and offers a retry when saving fails; the default removal is stored beside an existing row', async () => {
    backend.stocks = [row('S6', [20], { id: 11 })];
    sync('S6');
    backend.fail = true;
    add('S6', 60);
    sync('S6');
    await settle('S6');
    expect(stockMaSync.view('S6', '1D')).toMatchObject({ kind: 'error' });
    expect(periodsOf(store.symbol('S6').indicators, '1D')).toEqual([20, 60]);
    expect(store.movingAveragePreference('S6', 'pending', '1D')).toBe(true);
    backend.fail = false;
    stockMaSync.retry('S6', '1D');
    await settle('S6');
    expect(backend.stocks[0]).toMatchObject({ ma1: 20, ma2: 60 });
    expect(stockMaSync.view('S6', '1D')).toBeNull();
    expect(store.movingAveragePreference('S6', 'pending', '1D')).toBe(false);
    // Removing the display-only default on the monthly chart is an explicit choice.
    expect(showsDefaultMovingAverage(store.symbol('S6'), '1M')).toBe(true);
    store.setMovingAveragePreference('S6', 'empty', '1M', true);
    sync('S6');
    await settle('S6');
    expect(saves().at(-1)).toMatchObject({ mas: [20, 60], timeframeMas: { empty: ['1M'] } });
  });
});
