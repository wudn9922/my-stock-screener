import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { IndicatorInstance } from '../src/indicators/IndicatorRegistry';
import type { Timeframe } from '../src/market-data/MarketDataProvider';
import type { IndexedDBStore } from '../src/storage/IndexedDBStore';
import type { IndexMaRow } from '../src/cloud/indexMaParameters';

const backend = vi.hoisted(() => ({ rows: [] as Record<string, unknown>[], calls: [] as [string, Record<string, unknown>][], fail: false,
  report: null as unknown }));
vi.mock('../src/cloud/settingsApi', () => ({
  settingsApi: async (action: string, payload: Record<string, unknown> = {}) => {
    backend.calls.push([action, payload]);
    if (backend.fail) throw new Error('測試連線失敗');
    if (action === 'admin.index.list') return structuredClone(backend.rows);
    if (action === 'admin.index.save') {
      const mas = payload.mas as number[];
      const previous = backend.rows.find(row => row.ticker === payload.ticker);
      const row = { ticker: payload.ticker, name: payload.name, ma1: mas[0] ?? 0, ma2: mas[1] ?? 0, ma3: mas[2] ?? 0, ma4: mas[3] ?? 0,
        timeframe_mas: payload.timeframeMas === undefined ? previous?.timeframe_mas ?? null : payload.timeframeMas };
      backend.rows = [...backend.rows.filter(entry => entry.ticker !== payload.ticker), row];
      return undefined;
    }
    throw new Error(`unexpected ${action}`);
  },
}));
vi.mock('../src/cloud/useStockParameters', () => ({ stockParametersChanged: () => {} }));
vi.mock('../src/auth/storage', () => ({ getStorageContextKey: () => 'account-a' }));
vi.mock('../src/report/loadReport', () => ({ loadReport: async () => backend.report ?? { status: 'error', message: 'x', url: '' } }));

import { AppStore } from '../src/app/AppStore';
import { decideSync, parameterSetProblem } from '../src/app/stockMaSync';
import { maSync, PARAMETER_SAVE_DELAY_MS } from '../src/app/useStockMaSync';
import { indexMaEditable, indexMaSource } from '../src/app/useIndexMaSync';
import { showsDefaultMovingAverage } from '../src/app/defaultMovingAverage';
import {
  fetchIndexMaRows, indexMaParameters, isManagedIndex, marketIndexPeriods, parseIndexList, reportIndexRows,
} from '../src/cloud/indexMaParameters';
import { INDEX_DAILY_REQUIRED_MESSAGE, INDEX_READ_ONLY_MESSAGE, minimumParameterMas, parameterLimitMessage } from '../src/cloud/stockTimeframeParameters';
import type { Report } from '../src/report/schema';

const storage = { saveSymbol: async () => {}, saveApp: async () => {} } as unknown as IndexedDBStore;
const sma = (symbol: string, id: string, period: number, timeframe: Timeframe = '1D', extra: Partial<IndicatorInstance> = {}): IndicatorInstance => ({
  id, symbol, type: 'SMA', period, source: 'close', visible: true, locked: false, lineWidth: 2, widthMode: 'pixels',
  color: '#8e99f3', scope: { timeframe }, ...extra,
});
const indexRow = (ticker: string, daily: number[], timeframe_mas: IndexMaRow['timeframe_mas'] = null, name = `${ticker} 名稱`) =>
  ({ ticker, name, ma1: daily[0] ?? 0, ma2: daily[1] ?? 0, ma3: daily[2] ?? 0, ma4: daily[3] ?? 0, timeframe_mas });
const periodsOf = (store: AppStore, symbol: string, timeframe: Timeframe) => store.symbol(symbol).indicators
  .filter(indicator => indicator.type === 'SMA' && indicator.scope.timeframe === timeframe).map(indicator => indicator.period).sort((a, b) => a - b);

describe('generalised sync rules for indices', () => {
  it('read-only viewers follow the shared set silently, and a later edit is reverted with a notice', () => {
    expect(decideSync({ aligned: false, pending: false, base: null, chart: [13], parameters: [20, 60], readOnly: true })).toBe('apply-parameters');
    expect(decideSync({ aligned: false, pending: true, base: null, chart: [], parameters: [20], readOnly: true })).toBe('apply-parameters');
    expect(decideSync({ aligned: true, pending: false, base: [20], chart: [20, 30], parameters: [20], readOnly: true })).toBe('revert-edit');
    expect(decideSync({ aligned: true, pending: false, base: [20], chart: [20], parameters: [30], readOnly: true })).toBe('apply-parameters');
    expect(decideSync({ aligned: false, pending: false, base: null, chart: [20], parameters: [20], readOnly: true })).toBe('in-sync');
    // The administrator gets PR1's two-way rules (one-time banner).
    expect(decideSync({ aligned: false, pending: false, base: null, chart: [13], parameters: [20, 60] })).toBe('ask');
  });
  it('an index daily set keeps at least one MA; weekly/monthly and stocks may be emptied', () => {
    expect(minimumParameterMas('index', '1D')).toBe(1);
    expect(minimumParameterMas('index', '1W')).toBe(0);
    expect(minimumParameterMas('stock', '1D')).toBe(0);
    expect(parameterSetProblem([], 1)).toBe('required');
    expect(parameterSetProblem([], 0)).toBeNull();
    expect(parameterSetProblem([1, 2, 3, 4, 5], 1)).toBe('limit');
    expect(parameterLimitMessage('index')).toBe('指數均線最多 4 條，請先刪除一條');
  });
  it('only the settled administrator with cloud storage may edit, and only managed index tickers are shared', () => {
    expect(indexMaEditable({ settled: true, isAdmin: true, storageMode: 'cloud' })).toBe(true);
    expect(indexMaEditable({ settled: false, isAdmin: true, storageMode: 'cloud' })).toBe(false);
    expect(indexMaEditable({ settled: true, isAdmin: true, storageMode: 'device' })).toBe(false);
    expect(indexMaEditable({ settled: true, isAdmin: false, storageMode: 'cloud' })).toBe(false);
    expect(isManagedIndex('^TWII')).toBe(true);
    expect(isManagedIndex('^VIX')).toBe(false);
    expect(isManagedIndex('AAPL')).toBe(false);
  });
});

describe('index.list parsing and fallback', () => {
  afterEach(() => { indexMaParameters.reset(); backend.report = null; });
  it('keeps ticker, daily and weekly/monthly sets and skips malformed rows', () => {
    expect(parseIndexList('nope')).toBeNull();
    expect(parseIndexList([
      { ticker: '^twii', ma1: 20, ma2: 60, ma3: 0, ma4: 0, timeframe_mas: { '1W': [10], '1M': 'bad', empty: ['1M'] } },
      { ticker: '^GSPC', ma1: 50, ma2: 50, ma3: 0, ma4: 0 },
      { ticker: '', ma1: 20 }, null, { ticker: '^SOX', ma1: -1 },
      { ticker: '^N225', ma1: 0, ma2: 0, ma3: 0, ma4: 0, timeframe_mas: null, secret: 'not copied' },
    ])).toEqual([
      { ticker: '^TWII', ma1: 20, ma2: 60, ma3: 0, ma4: 0, timeframe_mas: { '1W': [10], empty: ['1M'] } },
      { ticker: '^N225', ma1: 0, ma2: 0, ma3: 0, ma4: 0, timeframe_mas: null },
    ]);
  });
  it('reads index.list without a credential and fails clearly on an error answer', async () => {
    const requests: RequestInit[] = [];
    const ok = (async (_url: unknown, init: RequestInit) => {
      requests.push(init);
      return new Response(JSON.stringify({ ok: true, data: [indexRow('^TWII', [13, 34])] }));
    }) as unknown as typeof fetch;
    expect(await fetchIndexMaRows(ok)).toEqual([indexRow('^TWII', [13, 34])]);
    expect(JSON.parse(String(requests[0]!.body))).toEqual({ action: 'index.list' });
    expect(requests[0]!.headers).toEqual({ 'Content-Type': 'application/json' });
    const failing = (async () => new Response(JSON.stringify({ ok: false, error: 'x' }), { status: 500 })) as unknown as typeof fetch;
    await expect(fetchIndexMaRows(failing)).rejects.toThrow('大盤均線設定暫時無法讀取');
  });
  it('the Markets page uses the shared daily set, and the report maList while loading or after a failed read', async () => {
    const reported = [20, 60];
    expect(marketIndexPeriods({ status: 'loading', rows: [] }, '^TWII', reported)).toBe(reported);
    expect(marketIndexPeriods({ status: 'ready', rows: [indexRow('^TWII', [13, 34])] }, '^TWII', reported)).toEqual([13, 34]);
    expect(marketIndexPeriods({ status: 'ready', rows: [] }, '^TWII', reported)).toBe(reported);
    const report = { markets: [{ indices: [{ symbol: '^TWII', maList: [5, 10] }, { symbol: '^TWOII', maList: [] }] }],
      worldIndices: [{ symbol: '^TWII', maList: [99] }, { symbol: '^N225', maList: [25, 75] }] } as unknown as Report;
    expect(reportIndexRows(report).map(row => [row.ticker, row.ma1, row.ma2])).toEqual([['^TWII', 5, 10], ['^TWOII', 0, 0], ['^N225', 25, 75]]);
    backend.report = { status: 'ok', report, url: '' };
    const failing = (async () => { throw new TypeError('offline'); }) as unknown as typeof fetch;
    await indexMaParameters.load(failing);
    expect(indexMaParameters.getSnapshot().status).toBe('fallback');
    expect(marketIndexPeriods(indexMaParameters.getSnapshot(), '^TWII', reported)).toBe(reported);
    // No retry storm: a failure is retried at most once a minute.
    let calls = 0;
    const counting = (async () => { calls++; return new Response(JSON.stringify({ ok: true, data: [] })); }) as unknown as typeof fetch;
    await indexMaParameters.load(counting);
    expect(calls).toBe(0);
    await indexMaParameters.load(counting, Date.now() + 61_000);
    expect(calls).toBe(1);
    expect(indexMaParameters.getSnapshot()).toEqual({ status: 'ready', rows: [] });
    // An administrator save is shown at once.
    indexMaParameters.replace(indexRow('^TWII', [21]));
    expect(marketIndexPeriods(indexMaParameters.getSnapshot(), '^TWII', reported)).toEqual([21]);
  });
});

describe('index MA sync controller', () => {
  let store: AppStore;
  const rows = () => parseIndexList(structuredClone(backend.rows))!;
  const sync = (symbol: string, readOnly: boolean) => {
    for (const timeframe of ['1D', '1W', '1M'] as const) maSync.reconcile({ store, symbol, timeframe, source: indexMaSource(symbol, rows(), readOnly) });
  };
  const settle = async (symbol: string, readOnly = false) => {
    await vi.advanceTimersByTimeAsync(PARAMETER_SAVE_DELAY_MS + 10);
    sync(symbol, readOnly);
    await vi.advanceTimersByTimeAsync(10);
    sync(symbol, readOnly);
  };
  const saves = () => backend.calls.filter(([action]) => action === 'admin.index.save').map(([, payload]) => payload);
  beforeEach(() => {
    vi.useFakeTimers();
    backend.rows = []; backend.calls = []; backend.fail = false;
    indexMaParameters.reset();
    store = new AppStore(storage);
  });
  afterEach(() => vi.useRealTimers());

  it('the administrator saves daily edits into ma1–ma4 and weekly edits into timeframe_mas, keeping the other timeframe', async () => {
    backend.rows = [indexRow('^TWII', [20, 60])];
    sync('^TWII', false);
    expect(periodsOf(store, '^TWII', '1D')).toEqual([20, 60]);
    store.addIndicator(sma('^TWII', 'd120', 120));
    sync('^TWII', false);
    await settle('^TWII');
    expect(saves()).toEqual([{ ticker: '^TWII', name: '^TWII 名稱', mas: [20, 60, 120], timeframeMas: null }]);
    // The shared store (Markets page) follows the save at once.
    expect(marketIndexPeriods(indexMaParameters.getSnapshot(), '^TWII', [])).toEqual([20, 60, 120]);
    store.addIndicator(sma('^TWII', 'w10', 10, '1W'));
    sync('^TWII', false);
    await settle('^TWII');
    expect(saves().at(-1)).toEqual({ ticker: '^TWII', name: '^TWII 名稱', mas: [20, 60, 120], timeframeMas: { '1W': [10] } });
    // Emptying the weekly chart is an explicit choice; the daily set is untouched.
    store.updateSymbol('^TWII', state => ({ ...state, preferences: { ...state.preferences, timeframe: '1W' } }));
    store.removeIndicator('^TWII', 'w10');
    sync('^TWII', false);
    await settle('^TWII');
    expect(saves().at(-1)).toMatchObject({ mas: [20, 60, 120], timeframeMas: { empty: ['1W'] } });
    expect(showsDefaultMovingAverage(store.symbol('^TWII'), '1W')).toBe(false);
  });

  it('the administrator cannot empty the daily set: nothing is written and a notice explains why', async () => {
    backend.rows = [indexRow('^GSPC', [50])];
    sync('^GSPC', false);
    const daily = store.symbol('^GSPC').indicators.find(indicator => indicator.scope.timeframe === '1D')!;
    store.removeIndicator('^GSPC', daily.id);
    sync('^GSPC', false);
    await settle('^GSPC');
    expect(saves()).toHaveLength(0);
    expect(maSync.view('^GSPC', '1D')).toEqual({ kind: 'limit', message: INDEX_DAILY_REQUIRED_MESSAGE });
    expect(maSync.info('^GSPC', '1D')).toEqual({ kind: 'index', readOnly: false, minimum: 1 });
  });

  it('asks the administrator once when the chart differs from index_configs', async () => {
    backend.rows = [indexRow('^SOX', [20])];
    store.addIndicator(sma('^SOX', 'own', 13));
    sync('^SOX', false);
    expect(maSync.view('^SOX', '1D')).toEqual({ kind: 'ask', chart: [13], parameters: [20] });
    maSync.chooseChart('^SOX', '1D');
    await settle('^SOX');
    expect(saves()).toEqual([expect.objectContaining({ ticker: '^SOX', mas: [13] })]);
    expect(maSync.view('^SOX', '1D')).toBeNull();
  });

  it('viewers get the shared set read-only: local lines replaced (locked kept), edits reverted, nothing written, no banner', async () => {
    backend.rows = [indexRow('^N225', [25, 75], { '1W': [13] })];
    store.addIndicator(sma('^N225', 'own', 13));
    store.addIndicator(sma('^N225', 'locked', 200, '1D', { locked: true }));
    store.addIndicator(sma('^N225', 'hourly', 9, '1H'));
    sync('^N225', true);
    expect(maSync.view('^N225', '1D')).toBeNull();
    expect(periodsOf(store, '^N225', '1D')).toEqual([25, 75, 200]);
    expect(periodsOf(store, '^N225', '1W')).toEqual([13]);
    expect(periodsOf(store, '^N225', '1H')).toEqual([9]);
    // Nothing configured monthly: the display-only default MA20 shows.
    expect(showsDefaultMovingAverage(store.symbol('^N225'), '1M')).toBe(true);
    store.addIndicator(sma('^N225', 'extra', 30));
    sync('^N225', true);
    expect(periodsOf(store, '^N225', '1D')).toEqual([25, 75, 200]);
    expect(maSync.view('^N225', '1D')).toEqual({ kind: 'readonly', message: INDEX_READ_ONLY_MESSAGE });
    // A locally removed default MA20 comes back for viewers.
    store.setMovingAveragePreference('^N225', 'empty', '1M', true);
    sync('^N225', true);
    expect(showsDefaultMovingAverage(store.symbol('^N225'), '1M')).toBe(true);
    // The administrator's later change reaches the viewer's chart.
    backend.rows = [indexRow('^N225', [50], { '1W': [13] })];
    sync('^N225', true);
    expect(periodsOf(store, '^N225', '1D')).toEqual([50, 200]);
    await settle('^N225', true);
    expect(backend.calls).toEqual([]);
  });

  it('an index with nothing configured shows the default MA20 to viewers; an explicit empty weekly choice hides it', () => {
    backend.rows = [indexRow('^KS11', [20], { empty: ['1W'] })];
    sync('^KS11', true);
    sync('^RUT', true);
    expect(showsDefaultMovingAverage(store.symbol('^RUT'), '1D')).toBe(true);
    expect(showsDefaultMovingAverage(store.symbol('^KS11'), '1W')).toBe(false);
    expect(showsDefaultMovingAverage(store.symbol('^KS11'), '1M')).toBe(true);
  });

  it('keeps the administrator edit and offers a retry when the save fails (missing column answers 503)', async () => {
    backend.rows = [indexRow('^DJI', [20])];
    sync('^DJI', false);
    backend.fail = true;
    store.addIndicator(sma('^DJI', 'w', 10, '1W'));
    sync('^DJI', false);
    await settle('^DJI');
    expect(maSync.view('^DJI', '1W')).toMatchObject({ kind: 'error', message: expect.stringContaining('指數均線同步失敗') });
    expect(periodsOf(store, '^DJI', '1W')).toEqual([10]);
    backend.fail = false;
    maSync.retry('^DJI', '1W');
    await settle('^DJI');
    expect(backend.rows[0]).toMatchObject({ ma1: 20, timeframe_mas: { '1W': [10] } });
    expect(maSync.view('^DJI', '1W')).toBeNull();
  });
});
