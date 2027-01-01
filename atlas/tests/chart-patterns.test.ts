import { describe, expect, it } from 'vitest';
import { activeChips, applyFilters, parseFilters, removeFilter, serializeFilters } from '../src/pages/screenerFilters';
import { breakoutDistanceText, matchingPatterns, nearBreakouts, parseChartPatterns, patternDetail, patternsOf, patternText } from '../src/report/chartPatterns';
import { breakoutSparkGeometry } from '../src/pages/BreakoutSpark';
import { sortNear } from '../src/pages/NearBreakoutList';
import { patternPill } from '../src/pages/screenerItems';
import { groupItemSchema } from '../src/report/schema';
import { evaluateWatchlist, watchlistSchema } from '../src/watchlists/model';

const near = { pattern: 'w', status: 'forming', note: '兩底等高，前段跌 53%', low: 42, level: 53.8, distPct: 1.32, near: true };
const report = { version: 1, markets: { TW: { asOf: '2026-12-24', scanned: 1995, rows: [
  { symbol: '2388.TW', ...near },
  { symbol: '2388.TW', pattern: 'flat', status: 'forming', note: '橫盤 88 週', low: 30, level: 60, distPct: 13, near: false },
  { symbol: '6470.TWO', pattern: 'flat', status: 'broken', note: '橫盤 20 週', low: 40, level: 48.2, distPct: -9.91, days: 2 },
  { symbol: '3708.TW', pattern: 'flatbox', status: 'forming', note: '橫盤 20 週', low: 50, level: 60, distPct: 8, near: false },
  { symbol: '3708.TW', pattern: 'v', status: 'forming', note: '跌 40% 後反彈，小箱未成形', low: 50 },
] } } };
const file = parseChartPatterns(report);
const items = ['2388.TW', '6470.TWO', '3708.TW', '2330.TW'].map(symbol => groupItemSchema.parse({ symbol, name: symbol, status: 'matched', close: 10, changePct: 0 }));
const shown = (f: string, source: typeof file | undefined = file) =>
  applyFilters(items, parseFilters(f), { market: 'TW', chartPatterns: source }).map(row => row.symbol);

describe('chart patterns', () => {
  it('rejects a malformed report', () => {
    expect(parseChartPatterns({ ...report, version: 2 })).toBeNull();
    expect(parseChartPatterns({ version: 1, markets: { TW: { asOf: '2026-12-24', rows: [{ symbol: 'A', ...near, status: 'broken' }] } } })).toBeNull();
  });
  it('round-trips the condition and drops unknown names', () => {
    for (const text of ['kp:all', 'kp:all:near', 'kp:box,w', 'kp:flat:broken', 'kp:flatbox']) expect(serializeFilters(parseFilters(text))).toBe(text);
    expect(serializeFilters(parseFilters('kp:w,box,nope:soon'))).toBe('kp:box,w');
    expect(parseFilters('kp:nope').kp).toBeUndefined();
    expect(activeChips(parseFilters('kp:box,w:near'))[0]?.label).toBe('型態 箱型、W底／ABC・快突破');
    expect(serializeFilters(removeFilter(parseFilters('kp:box'), 'kp'))).toBe('');
  });
  it('matches any chosen pattern in the chosen stage and fails closed', () => {
    expect(shown('kp:all')).toEqual(['2388.TW', '6470.TWO', '3708.TW']);
    expect(shown('kp:all:near')).toEqual(['2388.TW']);
    expect(shown('kp:flat:near')).toEqual([]); // near belongs to the W, not to the flat line
    expect(shown('kp:flat,v')).toEqual(['2388.TW', '6470.TWO', '3708.TW']);
    expect(shown('kp:all:broken')).toEqual(['6470.TWO']);
    expect(shown('kp:flatbox')).toEqual(['3708.TW']);
    expect(patternsOf('US')).toEqual(['box', 'vcp', 'vbox', 'v', 'w']);
    expect(shown('kp:all', null)).toEqual([]);
    expect(applyFilters(items, parseFilters('kp:all'), { market: 'US', chartPatterns: file })).toEqual([]);
  });
  it('lists each near stock once at its closest breakout price, closest first', () => {
    const row = (symbol: string, distPct: number, extra = {}) => ({ symbol, ...near, distPct, ...extra });
    const file = parseChartPatterns({ version: 1, markets: { TW: { asOf: '2026-12-24', rows: [
      row('B.TW', 2), row('A.TW', 2.4, { pattern: 'flat', level: 60 }), row('A.TW', 0.5), row('C.TW', 0.1, { near: false }),
    ] } } });
    const rows = nearBreakouts(file, 'TW');
    expect(rows.map(entry => [entry.symbol, entry.pattern, entry.distPct])).toEqual([['A.TW', 'w', 0.5], ['B.TW', 'w', 2]]);
    expect(nearBreakouts(file, 'US')).toEqual([]);
    expect(nearBreakouts(null, 'TW')).toEqual([]);
    const item = (rsRank: number) => groupItemSchema.parse({ symbol: 'B.TW', name: 'B', status: 'matched', close: 1, changePct: 0, maList: [20], maValues: { 20: 1 }, asOf: '2026-12-24', metrics: { rsRank } });
    expect(sortNear([rows[0]!, { ...rows[1]!, item: item(90) }], 'strong').map(entry => entry.symbol)).toEqual(['B.TW', 'A.TW']);
  });

  it('compares exact, above and below closes with legal levels, including legacy medians', () => {
    const source = (value: number, pct: number) => parseChartPatterns({ version: 1, markets: { US: {
      asOf: '2026-12-31', rows: [{ symbol: 'PBF', ...near, level: value, distPct: pct }],
    } } });
    const list = (value: number) => nearBreakouts(source(64.795, -0.42), 'US', () => value)[0]!;
    expect(list(65.07).level).toBe(64.8);
    expect(breakoutDistanceText(list(65.07))).toBe('已突破 +0.4%');
    expect(breakoutDistanceText(list(64.8))).toBe('到價');
    expect(breakoutDistanceText(list(64.6))).toBe('0.3%');
    expect(breakoutDistanceText(nearBreakouts(source(64.8, 0), 'US')[0]!)).toBe('收盤待核對');
    expect(breakoutDistanceText(list(64.81))).toBe('已突破 <0.1%');
    const current = parseChartPatterns({ version: 1, markets: { US: { asOf: '2026-12-31', rows: [
      { symbol: 'PBF', ...near, level: 64.8, distPct: -0.42, close: 65.07 },
    ] } } });
    expect(breakoutDistanceText(nearBreakouts(current, 'US', () => 64)[0]!)).toBe('已突破 +0.4%');
  });

  it('draws the breakout price on the scale of the closes', () => {
    const above = breakoutSparkGeometry([10, 12, 11], 13), inside = breakoutSparkGeometry([10, 12, 11], 11);
    expect(above.level).toBe(3);
    expect(above.last.y).toBeGreaterThan(above.level);
    expect(inside.last.y).toBe(inside.level);
    expect(breakoutSparkGeometry([5, 5], 5).line).not.toContain('NaN');
  });

  it('labels a row with the pattern nearest to a breakout first', () => {
    const rows = matchingPatterns(file, 'TW', '2388.TW', { kinds: [], stage: null });
    expect(patternPill(rows)).toMatchObject({ text: 'W底／ABC 差1.3% ＋1', tone: 'flat' });
    expect(patternDetail(rows[0]!)).toBe('W底／ABC 差1.3%：突破價 53.8，型態低點 42，兩底等高，前段跌 53%');
    expect(matchingPatterns(file, 'TW', '6470.TWO', { kinds: [], stage: null }).map(patternText)).toEqual(['一字型 突破第2天']);
    expect(matchingPatterns(file, 'TW', '3708.TW', { kinds: [], stage: null }).map(patternText)).toEqual(['準一字型-大箱型 差8.0%', 'V轉整理']);
    expect(patternPill([])).toBeNull();
  });
  it('re-evaluates a saved list and keeps its baseline while the source is missing', () => {
    const list = watchlistSchema.parse({ id: '7f6a7c36-6f0f-4d5e-9a63-0d5a2a3f1c11', name: '快突破', kind: 'rules', market: 'TW', group: 'universe-tw', filters: 'kp:all:near', maList: [20], updatedAt: 1 });
    const evaluate = (source: typeof file) => evaluateWatchlist(list, items, undefined, undefined, undefined, undefined, undefined, undefined, source);
    expect(evaluate(file).map(row => row.symbol)).toEqual(['2388.TW']);
    expect(() => evaluate(null)).toThrow('保留上次清單');
  });
});
