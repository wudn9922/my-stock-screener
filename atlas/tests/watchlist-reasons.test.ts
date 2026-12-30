import { describe, expect, it } from 'vitest';
import { groupItemSchema } from '../src/report/schema';
import { createWatchlist, evaluateWatchlist, visitWatchlist } from '../src/watchlists/model';
import { explainWatchlistChanges } from '../src/watchlists/reasons';
import { ambushPreset, parseFilters, serializeFilters } from '../src/pages/screenerFilters';
import { parseReportGrowth, parseGrowthFile } from '../src/fundamentals/GrowthProvider';
import { readFileSync } from 'node:fs';

const row = (symbol: string, metrics: Record<string, unknown> = {}) => groupItemSchema.parse({ symbol, name: symbol, close: 100, maList: [20], maValues: { '20': 99 }, metrics: { rsRank: 90, volumeAvg20: 20_000, ema20: 1, ...metrics } });
const listOf = (filters = '', market: 'TW' | 'US' = 'US') => createWatchlist({ name: '測試清單', market, group: `universe-${market.toLowerCase()}`, filters });
const visit = (list: ReturnType<typeof listOf>, previous: string[], current: string[]) => visitWatchlist(
  visitWatchlist(list, previous.map(symbol => ({ symbol, name: symbol })), '2026-10-29', 1).list,
  current.map(symbol => ({ symbol, name: symbol })), '2026-10-30', 2,
);

describe('watchlist transition evidence', () => {
  it('explains current pass/fail with actual values and keeps the saved/cloud schema unchanged', () => {
    const list = listOf('rs:80;vol:10000');
    const items = [row('AAPL', { rsRank: 70 }), row('NVDA')];
    const members = evaluateWatchlist(list, items, undefined);
    const observed = visit(list, ['AAPL'], members.map(member => member.symbol));
    const before = JSON.stringify(observed.list);
    const reasons = explainWatchlistChanges(observed, list, items, { market: 'US' });
    expect(reasons.entered.NVDA.title).toContain('符合 2 項');
    expect(reasons.entered.NVDA.conditions.every(condition => condition.passed === true)).toBe(true);
    expect(reasons.exited.AAPL.title).toContain('RS');
    expect(reasons.exited.AAPL.conditions.find(condition => condition.label.startsWith('RS'))).toMatchObject({ passed: false, value: 'RS 百分位 70' });
    expect(JSON.stringify(observed.list)).toBe(before);
    expect(before).not.toContain('conditions');
  });
  it('uses fixed MA distance and Taiwan lots, keeping inclusive and strict comparison boundaries', () => {
    const list = listOf('ema20:-1:1;rs3:0;vol:10000', 'TW');
    const items = [row('2330.TW', { ema20: 10, rs63: 0 }), row('2317.TW', { rs63: 1 })];
    const fixedMAs = { '2330.TW': { period: 50, distance: 1 } };
    const reasons = explainWatchlistChanges(visit(list, ['2330.TW'], ['2317.TW']), list, items, { market: 'TW', fixedMAs });
    const checks = reasons.exited['2330.TW'].conditions;
    expect(checks.find(check => check.label.includes('乖離'))).toMatchObject({ passed: true, value: expect.stringContaining('MA50') });
    expect(checks.find(check => check.label.includes('3月'))?.passed).toBe(false);
    expect(checks.find(check => check.label.startsWith('20 日均量'))?.value).toBe('20 日平均成交量 20 張');
  });
  it('distinguishes source removal, manual removal and lists without numeric rules', () => {
    const rules = listOf();
    expect(explainWatchlistChanges(visit(rules, ['AAPL'], ['NVDA']), rules, [row('NVDA')], { market: 'US' }).exited.AAPL.title).toContain('來源名單');
    const manual = createWatchlist({ name: '手動', market: 'US', group: 'universe-us', filters: '', kind: 'manual', symbols: ['NVDA'] });
    const reasons = explainWatchlistChanges(visit(manual, ['AAPL'], ['NVDA']), manual, [row('AAPL'), row('NVDA')], { market: 'US' });
    expect(reasons.exited.AAPL.title).toContain('未列入手動');
    expect(reasons.entered.NVDA.title).toContain('本次在手動');
  });
  it('keeps every hand-picked symbol of an unfiltered list, also one outside the common-share market data', () => {
    const manual = createWatchlist({ name: '手動', market: 'TW', group: 'universe-tw', filters: '', kind: 'manual', symbols: ['2330.TW', '0050.TW'] });
    const items = [row('2317.TW'), { ...row('2330.TW'), name: '台積電' }];
    const members = evaluateWatchlist(manual, items, undefined);
    expect(members).toEqual([{ symbol: '2330.TW', name: '台積電' }, { symbol: '0050.TW', name: '0050.TW' }]);
    const reasons = explainWatchlistChanges(visit(manual, ['2330.TW'], members.map(member => member.symbol)), manual, items, { market: 'TW' });
    expect(reasons.entered['0050.TW'].title).toBe('本次在手動清單內');
    // With a condition, an unknown symbol still must not count as having left.
    expect(() => evaluateWatchlist({ ...manual, filters: 'rs:80' }, items, undefined)).toThrow('保留上次');
  });
  it('does not treat an individual missing metric as a passing condition', () => {
    const list = listOf('rs:80');
    const items = [row('AAPL', { rsRank: null }), row('NVDA')];
    const reasons = explainWatchlistChanges(visit(list, ['AAPL'], ['NVDA']), list, items, { market: 'US' });
    expect(reasons.exited.AAPL.conditions[0]).toMatchObject({ passed: false, value: 'RS 百分位 未提供' });
    expect(() => evaluateWatchlist(list, [row('AAPL', { rsRank: null })], undefined)).toThrow();
  });
  it('distinguishes missing Taiwan TTM from proven losses in watchlist exit reasons', () => {
    const list = listOf('pe:10:20', 'TW');
    const items = [row('2330.TW'), row('2317.TW'), row('2002.TW')];
    const base = { pe: 15, peTtm: null, peLoss: false, peTtmLoss: false, peTtmMissing: false, reason: null, fiscalYear: 2025, source: 'TWSE', asOf: '2026-10-30' };
    const context = { market: 'TW' as const, pe: {
      '2330.TW': { ...base, peTtmMissing: true, reason: '近四季 EPS 資料不足' },
      '2317.TW': { ...base, peTtmLoss: true, reason: '虧損，本益比不適用' },
      '2002.TW': { ...base, peTtm: 15 },
    } };
    const reasons = explainWatchlistChanges(visit(list, ['2330.TW', '2317.TW'], ['2002.TW']), list, items, context);
    expect(reasons.exited['2330.TW'].conditions[0]).toMatchObject({ passed: false, value: '近四季 EPS 資料不足' });
    expect(reasons.exited['2317.TW'].conditions[0]).toMatchObject({ passed: false, value: '近四季虧損，本益比不適用' });
    expect(reasons.entered['2002.TW'].conditions[0]).toMatchObject({ passed: true, value: '本益比 15 倍' });
  });
  it('explains repeated growth gates separately using the original shared evaluator', () => {
    const growth = parseGrowthFile(JSON.parse(readFileSync('tests/fixtures/screener/us-growth.json', 'utf8')))!;
    const record = growth.items.get('AAPL')!;
    const context = { market: 'US' as const, growth: { ...growth, items: new Map([['AAPL', { ...record, epsYoY: [20, 5] }]]) } };
    const state = parseFilters('');
    state.extraGates = [
      { kind: 'eps', gate: { quarters: 2, min: 10, share: 100 } },
      { kind: 'eps', gate: { quarters: 1, min: 10, share: 100 } },
      { kind: 'eps', gate: { quarters: 1, min: 30, share: 100 } },
    ];
    const list = listOf(serializeFilters(state));
    const items = [row('AAPL')];
    expect(evaluateWatchlist(list, items, context.growth)).toEqual([]);
    const checks = explainWatchlistChanges(visit(list, ['AAPL'], []), list, items, context).exited.AAPL.conditions;
    expect(checks.map(check => check.passed)).toEqual([false, true, false]);
    expect(checks[0].value).toContain('1／2');
  });
  it('labels missing growth retained by policy without claiming positive growth or past crossings', () => {
    const growth = parseGrowthFile(JSON.parse(readFileSync('tests/fixtures/screener/us-growth.json', 'utf8')))!;
    const context = { market: 'US' as const, growth: { ...growth, items: new Map([['NVDA', growth.items.get('NVDA')!]]) } };
    const list = listOf('eps:4:10:100;nd:keep');
    const items = [row('AAPL'), row('NVDA')];
    const reason = explainWatchlistChanges(visit(list, [], ['AAPL']), list, items, context).entered.AAPL;
    expect(reason.conditions[0].passed).toBe(true);
    expect(reason.conditions[0].value).toContain('資料不足，依設定保留');
  });
  it('saves the 「潛伏」 conditions as a strategy and explains near20, ATR% and range width with actual values', () => {
    const saved = listOf(serializeFilters(ambushPreset('TW').filters), 'TW');
    expect(saved.filters).toBe('tr:slope,near20;vol:1000000');
    const list = listOf('tr:near20;atr:3;rng:15', 'TW');
    expect(list.filters).toBe('tr:near20;atr:3;rng:15');
    const items = [
      row('2330.TW', { ma: { 20: 0.5 }, atrPct: 2, range20: 10 }),
      row('2317.TW', { ma: { 20: 4 }, atrPct: 5, range20: 20 }),
    ];
    const reasons = explainWatchlistChanges(visit(list, ['2317.TW'], ['2330.TW']), list, items, { market: 'TW' });
    expect(reasons.entered['2330.TW'].conditions.map(check => [check.passed, check.value])).toEqual([
      [true, expect.stringContaining('MA20 乖離')],
      [true, 'ATR% 2%'],
      [true, '20 日區間寬度 10%'],
    ]);
    expect(reasons.exited['2317.TW'].conditions.map(check => check.passed)).toEqual([false, false, false]);
  });
});


it('explains actual local turnover and quality independently', () => {
  const list = listOf('amt:1000000;fq:good;fqeps:1', 'TW');
  const items = [row('2330.TW',{turnover20:1000000}), row('2317.TW',{turnover20:999999})];
  const growth = parseReportGrowth({ version:1, fields:['symbol','lv','gQ'], rows:[['2330.TW','good',0],['2317.TW','limited',8]] })!;
  const reasons = explainWatchlistChanges(visit(list,['2317.TW'],['2330.TW']),list,items,{market:'TW',growth});
  expect(reasons.entered['2330.TW'].conditions.map(x => x.passed)).toEqual([true,true,true]);
  expect(reasons.exited['2317.TW'].conditions.map(x => x.passed)).toEqual([false,false,false]);
  expect(reasons.entered['2330.TW'].conditions[0]?.value).toContain('1 百萬元');
  expect(reasons.exited['2317.TW'].conditions[1]?.value).toContain('有限');
  expect(reasons.exited['2317.TW'].conditions[2]?.value).toContain('低信心');
});
