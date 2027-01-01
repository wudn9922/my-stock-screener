import 'fake-indexeddb/auto';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AppStore } from '../src/app/AppStore';
import { IndexedDBStore } from '../src/storage/IndexedDBStore';
import {
  fetchMaRecommendation,
  maRecommendationUrl,
  maMetaParts,
  hasComparableMaWindow,
  maReferenceDescription,
  maInstrumentKind,
  maSelectorLink,
  maSelectorTicker,
  parseMaRecommendation,
  recommendedPeriods,
  v2Periods,
} from '../src/report/maRecommendation';
import withSecond from './fixtures/ma-selector/2330.TW.with-second.json';
import noSecond from './fixtures/ma-selector/2330.TW.no-second.json';
import version5 from './fixtures/ma-selector/TWII.version5.json';
import { MA_ODDS_MAIN, MA_ODDS_MORE, maOddsCell } from '../src/report/maBreakoutOdds';
import { WORLD_ASSETS } from '../src/market-data/worldAssets';
import { MaBreakoutOdds } from '../src/ui/MaBreakoutOdds';
import { MaBacktestMetrics, MaPriceBasisNote, MaMetaLine, MaRangeNotes, appliedDailySmaPeriods, applyRecommended, missingRecommended, selectableCandidates, toggleRecommended } from '../src/ui/MaRecommendation';

// Shape written by ma-selector scripts/build_recommendations.py (core/recommend.py).
const file = (ticker = '2330.TW') => ({
  version: 1,
  ticker,
  kind: 'SMA',
  asof: '2026-10-17',
  bars: 1210,
  limited: false,
  referenceAsof: '2026-10-01',
  suitability: { short: 66.4, long: 99.4 },
  ranges: [
    { key: 'short', label: '短期', min: 15, max: 33, windowYears: 1, final: 24, best: 70.2, candidates: [
      { period: 20, score: 70.2, sarReturn: 0.12, sarDrawdown: -0.08, sarWinRate: 0.5, sarTrades: 10 },
      { period: 24, score: 69.1, sarReturn: 0.15, sarDrawdown: -0.05, sarWinRate: null, sarTrades: 8 },
    ] },
    { key: 'medium', label: '中期', min: 34, max: 45, windowYears: 2, final: 34, best: 60, candidates: [{ period: 34, score: 60, sarReturn: 0.3, sarDrawdown: -0.1, sarWinRate: 0.4, sarTrades: 12 }] },
    { key: 'long', label: '長期', min: 46, max: 110, windowYears: 3, final: 89, best: 99, candidates: [] },
  ],
});
const response = (status: number, body: string) => Promise.resolve(new Response(body, { status }));

describe('ma-selector recommendations', () => {
  it('reads files next to the screener report and links to the Streamlit app', () => {
    expect(maRecommendationUrl('BRK-B', '/my-stock-screener/atlas/', undefined, 'https://wudn9922.github.io')).toBe(
      'https://wudn9922.github.io/my-stock-screener/report/ma-selector/BRK-B.json',
    );
    expect(maRecommendationUrl('6488.TWO', '/my-stock-screener/atlas/', undefined, 'https://x.io')).toBe('https://x.io/my-stock-screener/report/ma-selector/6488.TWO.json');
    expect(maSelectorLink('2330.TW', 'https://ma.example.app/')).toBe('https://ma.example.app/?ticker=2330.TW');
  });

  it('parses a valid file, tolerates nulls and returns short/medium/long finals', () => {
    const result = parseMaRecommendation(file(), '2330.tw');
    expect(result.status).toBe('ok');
    if (result.status !== 'ok') return;
    expect(recommendedPeriods(result.data)).toEqual([24, 34, 89]);
    expect(result.data.ranges[0]!.candidates[1]!.sarWinRate).toBeNull();
    expect(selectableCandidates(result.data.ranges[0]!).map((candidate) => candidate.period)).toEqual([20, 24]);
    expect(selectableCandidates(result.data.ranges[2]!).map((candidate) => candidate.period)).toEqual([89]);
    expect(selectableCandidates({ ...result.data.ranges[0]!, final: 30 }).map((candidate) => candidate.period)).toEqual([20, 24, 30]);
  });

  it('rejects malformed files, missing ranges and another ticker', () => {
    expect(parseMaRecommendation({ ...file(), ranges: file().ranges.slice(0, 2) }, '2330.TW').status).toBe('invalid');
    expect(parseMaRecommendation({ ...file(), kind: 'EMA' }, '2330.TW').status).toBe('invalid');
    expect(parseMaRecommendation(file('AAPL'), '2330.TW')).toMatchObject({ status: 'invalid', message: expect.stringContaining('不符') });
    expect(parseMaRecommendation(null, '2330.TW').status).toBe('invalid');
  });

  it('maps 404, SPA fallback HTML, HTTP and network errors to friendly states', async () => {
    expect((await fetchMaRecommendation('2330.TW', 'u', () => response(404, ''))).status).toBe('missing');
    expect((await fetchMaRecommendation('2330.TW', 'u', () => response(200, '<!doctype html>'))).status).toBe('missing');
    expect(await fetchMaRecommendation('2330.TW', 'u', () => response(503, ''))).toMatchObject({ status: 'error', message: expect.stringContaining('503') });
    expect((await fetchMaRecommendation('2330.TW', 'u', () => Promise.reject(new Error('offline')))).status).toBe('error');
    expect((await fetchMaRecommendation('2330.TW', 'u', () => response(200, JSON.stringify(file())))).status).toBe('ok');
  });

  it('adds only the missing daily SMAs and switches the chart to daily', async () => {
    const store = new AppStore(new IndexedDBStore('ma-reco-' + crypto.randomUUID()));
    await store.initialize();
    store.updateSymbol('2330.TW', (s) => ({ ...s, preferences: { ...s.preferences, timeframe: '1W' } }));
    const base = { symbol: '2330.TW', source: 'close', visible: true, locked: false, lineWidth: 1, widthMode: 'pixels', color: '#ffffff' } as const;
    store.addIndicator({ ...base, id: 'a', type: 'SMA', period: 34, scope: { timeframe: '1D' } });
    store.addIndicator({ ...base, id: 'b', type: 'SMA', period: 24, scope: { timeframe: '1W' } });
    store.addIndicator({ ...base, id: 'c', type: 'EMA', period: 89, scope: { timeframe: '1D' } });
    expect(missingRecommended(store.symbol('2330.TW').indicators, [24, 34, 89])).toEqual([24, 89]);
    expect(applyRecommended(store, '2330.TW', [24, 34, 89])).toEqual([24, 89]);
    const state = store.symbol('2330.TW');
    expect(state.preferences.timeframe).toBe('1D');
    expect(state.indicators.filter((i) => i.type === 'SMA' && i.scope.timeframe === '1D').map((i) => i.period).sort()).toEqual([24, 34, 89]);
    expect(state.indicators.filter((indicator) => indicator.id !== 'a' && indicator.type === 'SMA' && indicator.scope.timeframe === '1D'))
      .toEqual(expect.arrayContaining([expect.objectContaining({ lineWidth: 2, widthMode: 'pixels' })]));
    expect(state.indicators.find((indicator) => indicator.id === 'a')!.lineWidth).toBe(1);
    expect(applyRecommended(store, '2330.TW', [24, 34, 89])).toEqual([]);
    expect(store.symbol('2330.TW').indicators).toHaveLength(5);
  });

  it('applies a non-recommended candidate alone and fixes only the applied daily SMAs', async () => {
    const store = new AppStore(new IndexedDBStore('ma-candidate-' + crypto.randomUUID()));
    await store.initialize();
    expect(appliedDailySmaPeriods(store.symbol('2330.TW').indicators)).toEqual([]);
    const result = parseMaRecommendation(file(), '2330.TW');
    if (result.status !== 'ok') throw new Error('Invalid fixture');
    const candidate = selectableCandidates(result.data.ranges[0]!).find((value) => value.period === 20)!;
    expect(applyRecommended(store, '2330.TW', [candidate.period])).toEqual([20]);
    expect(store.symbol('2330.TW').indicators).toHaveLength(1);
    const applied = store.symbol('2330.TW').indicators[0]!;
    expect(applied).toMatchObject({ type: 'SMA', period: 20, lineWidth: 2, widthMode: 'pixels', scope: { timeframe: '1D' } });
    store.addIndicator({ ...applied, id: 'weekly', period: 89, scope: { timeframe: '1W' } });
    store.addIndicator({ ...applied, id: 'ema', type: 'EMA', period: 34 });
    store.addIndicator({ ...applied, id: 'duplicate', period: 20 });
    expect(appliedDailySmaPeriods(store.symbol('2330.TW').indicators)).toEqual([20]);
    expect(missingRecommended(store.symbol('2330.TW').indicators, recommendedPeriods(result.data))).toEqual([24, 34, 89]);
  });

  it('toggles a candidate off and back on without changing other periods, types, symbols or timeframe scopes', async () => {
    const database = 'ma-toggle-' + crypto.randomUUID();
    const store = new AppStore(new IndexedDBStore(database));
    await store.initialize();
    expect(toggleRecommended(store, '2330.TW', 20)).toEqual({ added: true, removed: 0, locked: 0 });
    const applied = store.symbol('2330.TW').indicators[0]!;
    store.addIndicator({ ...applied, id: 'weekly', scope: { timeframe: '1W' } });
    store.addIndicator({ ...applied, id: 'other-period', period: 34 });
    store.addIndicator({ ...applied, id: 'ema', type: 'EMA' });
    store.addIndicator({ ...applied, id: 'locked', period: 89, locked: true });
    store.addIndicator({ ...applied, id: 'other-symbol', symbol: 'AAPL' });
    const retained = store.symbol('2330.TW').indicators.slice(1);
    const otherSymbol = store.symbol('AAPL');
    store.updateSymbol('2330.TW', (state) => ({ ...state, preferences: { ...state.preferences, timeframe: '1W' } }));
    expect(toggleRecommended(store, '2330.TW', 20)).toEqual({ added: false, removed: 1, locked: 0 });
    expect(store.symbol('2330.TW').indicators).toEqual(retained);
    expect(store.symbol('2330.TW').preferences.timeframe).toBe('1D');
    expect(store.symbol('AAPL')).toEqual(otherSymbol);
    await store.flush();
    const restored = new AppStore(new IndexedDBStore(database));
    await restored.initialize();
    expect(restored.symbol('2330.TW').indicators).toEqual(retained);
    expect(toggleRecommended(restored, '2330.TW', 20)).toEqual({ added: true, removed: 0, locked: 0 });
    expect(appliedDailySmaPeriods(restored.symbol('2330.TW').indicators)).toEqual([20, 34, 89]);
  });

  it('removes only unlocked duplicate SMAs and leaves a locked candidate unchanged on further clicks', async () => {
    const store = new AppStore(new IndexedDBStore('ma-toggle-lock-' + crypto.randomUUID()));
    await store.initialize();
    applyRecommended(store, '2330.TW', [24]);
    const applied = store.symbol('2330.TW').indicators[0]!;
    const locked = { ...applied, id: 'locked', locked: true };
    store.addIndicator(locked);
    expect(toggleRecommended(store, '2330.TW', 24)).toEqual({ added: false, removed: 1, locked: 1 });
    expect(store.symbol('2330.TW').indicators).toEqual([locked]);
    store.updateSymbol('2330.TW', (state) => ({ ...state, preferences: { ...state.preferences, timeframe: '1W' } }));
    const before = store.symbol('2330.TW');
    expect(toggleRecommended(store, '2330.TW', 24)).toEqual({ added: false, removed: 0, locked: 1 });
    expect(store.symbol('2330.TW')).toEqual(before);
  });
});

// Fixtures are real ma-selector output (VERSION 2, synthetic prices): recommend() with ranking, 2-year scores and selector v2.
describe('ma-selector VERSION 2 extras (ranking, 2-year score, selector v2)', () => {
  it('parses ranking, 2-year scores and v2 from real batch output', () => {
    const result = parseMaRecommendation(withSecond, '2330.TW');
    expect(result.status).toBe('ok');
    if (result.status !== 'ok') return;
    const [short, medium, long] = result.data.ranges;
    expect(short!.rank).toMatchObject({ n: 83, pct: expect.any(Number), best: expect.any(Number) });
    expect(short!.candidates.every((c) => c.score2y !== null)).toBe(true);
    expect(medium!.candidates.every((c) => c.score2y !== null)).toBe(true);
    expect(long!.candidates.every((c) => c.score2y === null)).toBe(true);
    const v2 = result.data.v2!;
    expect(v2.short).toMatchObject({ min: 15, max: 45, final1: 34, final2: 15, secondSource: 'cands' });
    expect(v2.medium).toMatchObject({ min: 46, max: 70 });
    expect(v2.long.final).toBe(long!.final);
    expect(v2.rank).toMatchObject({ short2y: { n: 83 }, short1y: { n: 83 }, mid3y: { n: 83 } });
    expect(v2Periods(v2)).toEqual([34, 15, v2.medium.final, long!.final]);
    // The current picks are unchanged by the extras.
    expect(recommendedPeriods(result.data)).toEqual([33, 36, 66]);
  });

  it('keeps a missing second line as null and drops it from the v2 periods', () => {
    const result = parseMaRecommendation(noSecond, '2330.TW');
    expect(result.status).toBe('ok');
    if (result.status !== 'ok') return;
    expect(result.data.v2!.short.final2).toBeNull();
    expect(v2Periods(result.data.v2!)).not.toContain(null);
  });

  it('ignores a broken extra instead of rejecting the recommendation, and reads VERSION 1 files unchanged', () => {
    const broken = { ...withSecond, v2: { short: { final1: 'x' } }, ranges: withSecond.ranges.map((r) => ({ ...r, rank: { pct: 'high' } })) };
    const result = parseMaRecommendation(broken, '2330.TW');
    expect(result.status).toBe('ok');
    if (result.status !== 'ok') return;
    expect(result.data.v2).toBeNull();
    expect(result.data.ranges.every((r) => r.rank === null)).toBe(true);
    const v1 = parseMaRecommendation(file(), '2330.TW');
    expect(v1.status === 'ok' && v1.data.v2 === null && v1.data.ranges.every((r) => r.rank === null)).toBe(true);
  });
});

// VERSION 3 adds optional fields (market, costPct, referencePool, adjusted, scoring; per range unsuitable, held, previousFinal, computedFinal).
describe('ma-selector VERSION 3 optional fields', () => {
  const v3Ranges = () => file().ranges.map((range) => ({ ...range, unsuitable: false, held: false, previousFinal: range.final, computedFinal: range.final }));
  const v3 = (overrides: Record<string, unknown> = {}) => ({
    ...file(),
    version: 3,
    market: 'TW',
    costPct: 0.585,
    referencePool: 'US',
    adjusted: true,
    scoring: 'structure-v3',
    ranges: v3Ranges(),
    ...overrides,
  });
  const parse = (data: unknown) => {
    const result = parseMaRecommendation(data, '2330.TW');
    if (result.status !== 'ok') throw new Error(`expected ok, got ${result.status}`);
    return result.data;
  };
  const html = (node: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(node);
  const notes = (range: ReturnType<typeof parse>['ranges'][number]) => html(createElement(MaRangeNotes, { range }));
  const meta = (data: ReturnType<typeof parse>) => html(createElement(MaMetaLine, { data }));

  it('reads a VERSION 2 file as before: defaults everywhere and nothing extra rendered', () => {
    for (const fixture of [withSecond, noSecond]) {
      const data = parse(fixture);
      expect(data).toMatchObject({ market: null, costPct: null, referencePool: null, adjusted: false, scoring: null });
      for (const range of data.ranges) {
        expect(range).toMatchObject({ unsuitable: false, held: false, previousFinal: null, computedFinal: range.final });
        expect(notes(range)).toBe('');
      }
      expect(maMetaParts(data)).toEqual([]);
      expect(meta(data)).toBe('');
    }
    expect(recommendedPeriods(parse(withSecond))).toEqual([33, 36, 66]);
  });

  it('reads the VERSION 4 short-range rule and stays readable without it', () => {
    const version4 = parse({ ...v3(), version: 4, shortRule: 'noise25+cross35+keep10x12m' });
    expect(version4.shortRule).toBe('noise25+cross35+keep10x12m');
    expect(version4.ranges).toEqual(parse(v3()).ranges);
    expect(hasComparableMaWindow(version4)).toBe(hasComparableMaWindow(parse(v3())));
    expect(parse(v3()).shortRule).toBeNull();
    expect(parse({ ...v3(), shortRule: 4 }).shortRule).toBeNull();
  });

  it('parses a VERSION 3 file with every new field', () => {
    const ranges = v3Ranges().map((range, index) => (index === 0 ? { ...range, unsuitable: true, held: true, previousFinal: 24, computedFinal: 20, final: 24 } : range));
    const data = parse(v3({ ranges }));
    expect(data).toMatchObject({ market: 'TW', costPct: 0.585, referencePool: 'US', adjusted: true, scoring: 'structure-v3' });
    expect(data.ranges[0]).toMatchObject({ unsuitable: true, held: true, previousFinal: 24, computedFinal: 20, final: 24 });
    expect(data.ranges[1]).toMatchObject({ unsuitable: false, held: false, previousFinal: 34, computedFinal: 34 });
    expect(recommendedPeriods(data)).toEqual([24, 34, 89]);
    expect(maMetaParts(data)).toEqual(['回測成本 來回 0.585%', '基準池：美股', '已還原股利']);
    expect(meta(data)).toContain('回測成本 來回 0.585% · 基準池：美股 · 已還原股利');
  });

  it('tolerates each new top-level field being absent on its own', () => {
    const full = parse(v3());
    for (const key of ['market', 'costPct', 'referencePool', 'adjusted', 'scoring'] as const) {
      const input: Record<string, unknown> = v3();
      delete input[key];
      const data = parse(input);
      expect(data[key]).toBe(key === 'adjusted' ? false : null);
      expect(data.ranges).toEqual(full.ranges);
    }
    expect(maMetaParts(parse({ ...v3(), costPct: undefined }))).toEqual(['基準池：美股', '已還原股利']);
    expect(maMetaParts(parse({ ...v3(), referencePool: undefined }))).toEqual(['回測成本 來回 0.585%', '已還原股利']);
    expect(maMetaParts(parse({ ...v3(), adjusted: undefined }))).toEqual(['回測成本 來回 0.585%', '基準池：美股']);
    expect(maMetaParts(parse({ ...v3(), referencePool: 'TW', costPct: 0.1, adjusted: false }))).toEqual(['回測成本 來回 0.1%', '基準池：台股']);
  });

  it('tolerates each new per-range field being absent on its own', () => {
    for (const key of ['unsuitable', 'held', 'previousFinal', 'computedFinal'] as const) {
      const ranges = v3Ranges().map((range) => {
        const copy: Record<string, unknown> = { ...range };
        delete copy[key];
        return copy;
      });
      const data = parse(v3({ ranges }));
      expect(data.ranges.map((range) => range[key])).toEqual(
        key === 'previousFinal' ? [null, null, null] : key === 'computedFinal' ? [24, 34, 89] : [false, false, false],
      );
      expect(data.ranges.map((range) => range.final)).toEqual([24, 34, 89]);
    }
    const noPrevious = parse(v3({ ranges: v3Ranges().map((range) => ({ ...range, previousFinal: null })) }));
    expect(noPrevious.ranges.map((range) => range.previousFinal)).toEqual([null, null, null]);
  });

  it('drops invalid optional values instead of rejecting the file', () => {
    const data = parse(v3({
      market: 'JP', costPct: 'x', referencePool: 5, adjusted: 'yes', scoring: 7,
      ranges: v3Ranges().map((range) => ({ ...range, unsuitable: 'true', held: 1, previousFinal: 1.5, computedFinal: 0 })),
    }));
    expect(data).toMatchObject({ market: null, costPct: null, referencePool: null, adjusted: false, scoring: null });
    expect(data.ranges.map((range) => [range.unsuitable, range.held, range.previousFinal, range.computedFinal])).toEqual([
      [false, false, null, 24], [false, false, null, 34], [false, false, null, 89],
    ]);
  });

  it('shows the caution on an unsuitable range without hiding the recommended period', () => {
    const range = parse(v3({ ranges: v3Ranges().map((r, i) => (i === 1 ? { ...r, unsuitable: true } : r)) })).ranges[1]!;
    expect(notes(range)).toContain('反手回測為負，此區間均線僅供參考');
    expect(notes(range)).not.toContain('沿用舊線');
    expect(range.final).toBe(34);
    expect(notes(parse(v3()).ranges[1]!)).toBe('');
  });

  it('shows the held note only when held and computedFinal differs from final', () => {
    const held = (extra: Record<string, unknown>) =>
      parse(v3({ ranges: v3Ranges().map((r, i) => (i === 0 ? { ...r, ...extra } : r)) })).ranges[0]!;
    expect(notes(held({ held: true, previousFinal: 24, computedFinal: 20 }))).toContain('沿用舊線（本次試算 MA20，差距未達換線門檻）');
    expect(notes(held({ held: true, computedFinal: 24 }))).toBe('');
    expect(notes(held({ held: true, computedFinal: undefined }))).toBe('');
    expect(notes(held({ held: false, computedFinal: 20 }))).toBe('');
    expect(notes(held({ unsuitable: true, held: true, computedFinal: 20 }))).toContain('反手回測為負');
  });

  it('does not gate on the version number: later additive versions keep reading', () => {
    for (const version of [1, 2, 3, 4]) expect(parseMaRecommendation({ ...v3(), version }, '2330.TW').status).toBe('ok');
  });
});


describe('corrected recommendation windows and price basis', () => {
  const parse = (extra: Record<string, unknown> = {}) => {
    const result = parseMaRecommendation({ ...file(), ...extra }, '2330.TW');
    if (result.status !== 'ok') throw new Error('invalid fixture');
    return result.data;
  };
  const metrics = (data: ReturnType<typeof parse>) => renderToStaticMarkup(createElement(MaBacktestMetrics, {
    range: data.ranges[0]!, comparable: hasComparableMaWindow(data),
  }));

  it('keeps old files useful without presenting legacy drawdown or trade counts as corrected metrics', () => {
    for (const extra of [{}, { windowMode: 'legacy_exit', scoring: 'period+range+legacy_exit' },
      { windowMode: 'mark_to_market', scoring: 'structure-v3' },
      { scoring: 'period+range+mark_to_market' }, { windowMode: 7 }]) {
      const data = parse(extra);
      expect(hasComparableMaWindow(data)).toBe(false);
      expect(metrics(data)).toContain('+15.0%');
      expect(metrics(data)).not.toContain('最大回撤');
      expect(metrics(data)).not.toContain('交易');
    }
  });

  it('shows corrected drawdown and trade counts only with both new accounting identifiers', () => {
    const data = parse({ version: 4, windowMode: 'mark_to_market', scoring: 'period+range+mark_to_market' });
    expect(data.windowMode).toBe('mark_to_market');
    expect(metrics(data)).toContain('最大回撤 -5.0%');
    expect(metrics(data)).toContain('交易 8 次');
  });

  it('uses the supplied reference pool size and a clear fallback for legacy files', () => {
    expect(maReferenceDescription(parse())).toBe('基準股票（檔數未提供）');
    const ranges = file().ranges.map(range => ({ ...range, rank: { n: 127, pct: 80, best: 65 } }));
    expect(maReferenceDescription(parse({ ranges, referencePool: 'US' }))).toBe('127 檔美股基準股票');
    expect(maReferenceDescription(parse({ ranges: ranges.map((range, index) => ({ ...range, rank: { ...range.rank, n: 127 + index } })) })))
      .toBe('基準股票（檔數依各區間排名標示）');
  });

  it('explains that applying an SMA period does not align the selector and chart price bases', () => {
    const adjusted = renderToStaticMarkup(createElement(MaPriceBasisNote, { adjusted: true }));
    expect(adjusted).toContain('選線使用已還原股利價格');
    expect(adjusted).toContain('拆股調整、未還原股利');
    expect(adjusted).toContain('除息附近可能不同');
    expect(renderToStaticMarkup(createElement(MaPriceBasisNote, { adjusted: true, restored: true }))).toContain('圖表均線也已還原股利。套用');
    expect(renderToStaticMarkup(createElement(MaPriceBasisNote, { adjusted: false }))).toContain('選線資料未標示');
  });
});

describe('VERSION 5: 突破後機率, indices and commodities', () => {
  const asset = (id: string) => WORLD_ASSETS.find((entry) => entry.id === id)!.symbol;
  const parse = (value: unknown, symbol = '^TWII') => {
    const result = parseMaRecommendation(value, symbol);
    if (result.status !== 'ok') throw new Error(result.message);
    return result.data;
  };

  it('maps chart symbols to ma-selector tickers for the file and the link', () => {
    expect(['2330.TW', 'BRK-B', '^TWII', '^n225', asset('gold'), asset('wti'), asset('btcusdt')].map(maSelectorTicker))
      .toEqual(['2330.TW', 'BRK-B', '^TWII', '^N225', 'GC=F', 'CL=F', 'BTC-USD']);
    // Currencies, other indices and synthetic research charts have no file.
    expect([asset('usdtwd'), '^AXJO', '^R1ABCDEFGH'].map(maSelectorTicker)).toEqual([null, null, null]);
    expect(['2330.TW', '^TWII', asset('gold'), asset('btcusdt')].map(maInstrumentKind)).toEqual([null, '指數', '商品', '加密貨幣']);
    expect(maRecommendationUrl(asset('gold'), '/my-stock-screener/atlas/', undefined, 'https://x.io')).toBe('https://x.io/my-stock-screener/report/ma-selector/GC%3DF.json');
    expect(maRecommendationUrl('^TWII', '/my-stock-screener/atlas/', undefined, 'https://x.io')).toBe('https://x.io/my-stock-screener/report/ma-selector/%5ETWII.json');
    expect(maSelectorLink(asset('gold'), 'https://ma.example.app/')).toBe('https://ma.example.app/?ticker=GC%3DF');
  });

  it('accepts an asset file under the chart symbol and names the instrument when a file is missing', async () => {
    expect(parse({ ...version5, ticker: 'GC=F' }, asset('gold')).ticker).toBe('GC=F');
    expect(parseMaRecommendation(version5, asset('gold')).status).toBe('invalid');
    expect(await fetchMaRecommendation('^TWII', 'u', () => response(404, ''))).toMatchObject({ status: 'missing', message: '這個指數還沒有建議均線（每月更新一次）。' });
  });

  it('reads every listed odds key and formats one or two percentages', () => {
    const range = parse(version5).ranges[0]!;
    const keys = [...MA_ODDS_MAIN, ...MA_ODDS_MORE].flatMap((row) => row.second ? [row.key, row.second] : [row.key]).sort();
    expect(keys).toEqual(Object.keys(range.oddsAll!).sort());
    for (const candidate of range.candidates) expect(Object.keys(candidate.odds!).sort()).toEqual(keys);
    expect(maOddsCell({ ok: [13, 29] }, { key: 'ok' })).toBe('45% (29)');
    expect(maOddsCell({ e3: [16, 30], e5: [12, 29] }, { key: 'e3', second: 'e5' })).toBe('53/41% (30)');
    expect(maOddsCell({ e3: [1, 2], e5: [0, 0] }, { key: 'e3', second: 'e5' })).toBe('50% (2)');
    expect([maOddsCell({ ok: [0, 0] }, { key: 'ok' }), maOddsCell(null, { key: 'ok' })]).toEqual(['—', '—']);
  });

  it('shows the pick first, then 全體, then every other candidate; older files show nothing', () => {
    const data = parse(version5);
    const html = renderToStaticMarkup(createElement(MaBreakoutOdds, { ranges: data.ranges }));
    const range = data.ranges[0]!;
    const headers = [...html.split('</thead>')[0]!.matchAll(/<th scope="col">([^<]*)</g)].map((match) => match[1]);
    expect(headers).toEqual(['突破後', `★MA${range.final}`, '全體', ...range.candidates.filter((c) => c.period !== range.final).map((c) => `MA${c.period}`)]);
    expect(html.match(/<details/g)).toHaveLength(4);
    expect(renderToStaticMarkup(createElement(MaBreakoutOdds, { ranges: parse(file(), '2330.TW').ranges }))).toBe('');
    // A damaged value hides that line's odds only.
    const broken = structuredClone(version5) as { ranges: { candidates: { odds: Record<string, unknown> }[] }[] };
    broken.ranges[0]!.candidates[0]!.odds.ok = [5, 2];
    expect(parse(broken).ranges[0]!.candidates[0]!.odds).toBeNull();
    expect(parse(broken).ranges[0]!.candidates[1]!.odds).not.toBeNull();
  });

  it('warns that the rules are not validated outside stocks', () => {
    const note = (kind: '指數' | null) => renderToStaticMarkup(createElement(MaPriceBasisNote, { adjusted: false, kind }));
    expect(note('指數')).toContain('用在指數還沒有驗證');
    expect(note(null)).toContain('圖表均線使用拆股調整');
  });
});
