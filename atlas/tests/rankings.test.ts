// @vitest-environment node
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { activeChips, applyFilters, filterAvailability, insiderMarketCapUnavailable, parseFilters, removeFilter, serializeFilters } from '../src/pages/screenerFilters';
import { foreignSteadyNotice, foreignSteadyPill, parseForeignRanking, rankForeign, loadForeignRanking } from '../src/report/foreignRanking';
import { insiderConditionStatus, isInsiderManager, parseInsiderBuys } from '../src/report/insiderBuys';
import { holderName, insiderRoles, rankInsiders } from '../src/report/insiderRanking';
import { groupItemSchema, type GroupItem } from '../src/report/schema';
import { createWatchlist, evaluateWatchlist } from '../src/watchlists/model';

const item = (symbol: string, marketCap: number | null, metrics: Record<string, number>): GroupItem => ({
  ...groupItemSchema.parse({ symbol, name: symbol, status: 'matched', close: 10, changePct: 0, metrics: { turnover20: 1e9, ...metrics } }),
  profile: { sector: null, industry: null, marketCap },
});

/** The file as the real writer that Pages assembly runs makes it. */
function written(stocks: Record<string, (number | null)[]>, sessions = 64) {
  const axis = Array.from({ length: sessions }, (_, day) => new Date(Date.UTC(2026, 6, 1 + day)).toISOString().slice(0, 10));
  const folder = mkdtempSync(join(tmpdir(), 'rankings-'));
  try {
    writeFileSync(join(folder, 'tw-chips.json'), JSON.stringify({
      axes: { foreign: { twse: axis, tpex: axis.slice(-30) } },
      stocks: Object.fromEntries(Object.entries(stocks).map(([symbol, series]) => [symbol, { foreign: { series } }])),
    }));
    // No trades on record: every change is ranked as published (tests/test_generated_branch.py covers the days that are not trading).
    mkdirSync(join(folder, 'research'));
    writeFileSync(join(folder, 'research/none.json'), '[]');
    writeFileSync(join(folder, 'research/institutions.json'), JSON.stringify({ storage: { markets: Object.fromEntries(
      ['TW', 'TWO'].map(market => [market, { path: 'none.json', shapes: {}, records: {} }])) } }));
    execFileSync('python3', ['-c', 'import pathlib, sys; from rankings import write_rankings; write_rankings(pathlib.Path(sys.argv[1]))', folder],
      { env: { ...process.env, PYTHONPATH: resolve(import.meta.dirname, '../../scripts'), PYTHONDONTWRITEBYTECODE: '1' } });
    return parseForeignRanking(JSON.parse(readFileSync(join(folder, 'tw-foreign-ranking.json'), 'utf8')));
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
}
const ramp = (from: number, step: number, length = 64) => Array.from({ length }, (_, at) => Number((from + step * at).toFixed(2)));

describe('foreign ranking', () => {
  const file = written({
    '9933.TW': ramp(20, 0.1), '2330.TW': ramp(70, 0.01), '2317.TW': ramp(40, -0.05), '6488.TWO': ramp(10, 0.2, 30),
    '1101.TW': ramp(5, 1), '9999.TW': ramp(5, 1), '3008.TW': [...ramp(10, 1, 63), null],
  })!;
  const items = [
    item('9933.TW', 50e9, { r21: 5 }), item('2330.TW', 30e12, { r21: 1 }), item('2317.TW', 3e12, {}), item('6488.TWO', null, {}),
    item('1101.TW', 1e9, { turnover20: 1e6 }), item('3008.TW', 1e9, {}),
  ];
  const rank = (options: Partial<Parameters<typeof rankForeign>[2]> = {}) =>
    rankForeign(file, items, { direction: 'buy', horizon: 21, unit: 'points', ...options });

  it('reads what the assembly script writes and ranks by points, leaving out thin and stale stocks', () => {
    expect(file.days.twse.from[2]).toBe('2026-07-01');
    expect(file.days.tpex.from[2]).toBeNull();
    expect(rank().map(row => [row.symbol, row.points, row.sessions])).toEqual([['6488.TWO', 4.2, 21], ['9933.TW', 2.1, 21], ['2330.TW', 0.21, 21]]);
    expect(rank()[1]).toMatchObject({ pct: 26.3, value: 0.021 * 50e9, priceChange: 5 });
    expect(rank()[1]!.trend).toHaveLength(22);
    expect(rank({ direction: 'sell' }).map(row => [row.symbol, row.points, row.sessions])).toEqual([['2317.TW', -1.05, 21]]);
  });

  it('needs a full window for three months and a market value for money', () => {
    expect(rank({ horizon: 63 }).map(row => row.symbol)).toEqual(['9933.TW', '2330.TW']);
    expect(rank({ unit: 'value' }).map(row => row.symbol)).toEqual(['2330.TW', '9933.TW']);
  });

  it('tells a file that is not published yet from a broken one', async () => {
    const answer = (body: unknown, status = 200) => (async () => Response.json(body, { status })) as unknown as typeof fetch;
    expect(await loadForeignRanking(answer(null, 404))).toEqual({ status: 'missing' });
    expect(await loadForeignRanking(answer({ version: 2 }))).toEqual({ status: 'error' });
    expect(await loadForeignRanking(answer(file))).toEqual({ status: 'ok', file });
  });
});

describe('Taiwan foreign 13-week buying filter', () => {
  const days = 100;
  // Buying that speeds up (a straight line fits it badly), that stopped five weeks ago, and that is half sold back every other week.
  const faster = ramp(20, 0, days).map((value, at) => value + 6 * (at / days) ** 6);
  const stopped = ramp(20, 0, days).map((value, at) => value + Math.min(at, 64) * 0.05);
  const choppy = ramp(20, 0.03, days).map((value, at) => value + (Math.floor((at + 2) / 7) % 2 ? 0.8 : 0));
  const file = written({
    '9933.TW': ramp(20, 0.03, days), '1101.TW': ramp(20, 0.03, days), '2330.TW': ramp(70, 0.01, days), '2317.TW': faster, '2412.TW': stopped, '2454.TW': choppy,
    '2303.TW': ramp(40, -0.03, days), '2308.TW': [...Array<null>(30).fill(null), ...ramp(10, 0.05, 70)],
  }, days)!;
  const items = ['9933.TW', '1101.TW', '2330.TW', '2317.TW', '2412.TW', '2454.TW', '2303.TW', '2308.TW', '8299.TW']
    .map(symbol => item(symbol, 1e9, symbol === '1101.TW' ? { turnover20: 19e6 } : {}));
  const steady = parseFilters('fb:13');
  const symbols = (rows: readonly { symbol: string }[]) => rows.map(row => row.symbol);

  it('keeps only liquid stocks bought far enough, with few falls between and still bought lately', () => {
    expect(file.stocks['2412.TW']!.buying!.slice(1)).toEqual([1, 0]);
    expect(file.stocks['2454.TW']!.buying![0]).toBeGreaterThan(1.5);
    expect(file.stocks['2454.TW']!.buying![1]).toBeLessThan(0.6);
    expect(symbols(applyFilters(items, steady, { market: 'TW', foreignRanking: file }))).toEqual(['9933.TW', '2317.TW']);
    expect(serializeFilters(steady)).toBe('fb:13');
    expect(activeChips(steady).map(chip => chip.label)).toEqual(['外資 13 週持續買進']);
    expect(serializeFilters(removeFilter(steady, 'fbuy'))).toBe('');
    for (const other of ['fb:26', 'fb:13:2', 'fb:13:3:1', 'fb:8:3']) expect(parseFilters(other).fbuy).toBe(false);
    expect(foreignSteadyPill(file, '9933.TW')?.text).toMatch(/^外資 \+2\.\d\d 點$/);
  });

  it('can ask for three points instead', () => {
    const more = parseFilters('fb:13:3');
    expect(file.stocks['2317.TW']!.buying![0]).toBeGreaterThan(3);
    expect(symbols(applyFilters(items, more, { market: 'TW', foreignRanking: file }))).toEqual(['2317.TW']);
    expect(serializeFilters(more)).toBe('fb:13:3');
    expect(activeChips(more).map(chip => chip.label)).toEqual(['外資 13 週持續買進 ≥3 點']);
    expect(serializeFilters(removeFilter(more, 'fbuy'))).toBe('');
  });

  it('can ask for a straight rise over 8 weeks instead', () => {
    const straight = parseFilters('fb:8');
    expect(file.stocks['9933.TW']!.line![0]).toBeCloseTo(1.6, 0);
    expect(file.stocks['9933.TW']!.line![1]).toBeGreaterThan(0.99);
    expect(file.stocks['2317.TW']!.line![1]).toBeLessThan(0.9); // Speeds up: kept by the 13-week rule, not straight.
    expect(file.stocks['2303.TW']!.line![1]).toBeGreaterThan(0.99); // Straight down is not buying.
    expect(file.stocks['2308.TW']!.line).toBeNull();
    expect(symbols(applyFilters(items, straight, { market: 'TW', foreignRanking: file }))).toEqual(['9933.TW']);
    expect(serializeFilters(straight)).toBe('fb:8');
    expect(activeChips(straight).map(chip => chip.label)).toEqual(['外資 8 週穩定買進']);
    expect(serializeFilters(removeFilter(straight, 'fbuy'))).toBe('');
    expect(foreignSteadyPill(file, '9933.TW', '8w')?.text).toMatch(/^外資 8 週 \+1\.\d\d 點$/);
  });

  it('says which stocks cannot be judged, and blocks without figures instead of showing an unfiltered list', () => {
    expect(foreignSteadyNotice(file)).toContain('1 檔未滿 13 週');
    const older = parseForeignRanking({ ...file, stocks: Object.fromEntries(Object.entries(file.stocks).map(([symbol, { buying: _, ...rest }]) => [symbol, rest])) });
    for (const [context, reason] of [
      [{ market: 'TW', foreignRanking: undefined }, '載入中'], [{ market: 'TW', foreignRanking: null }, '無法取得'],
      [{ market: 'TW', foreignRanking: older }, '不滿 13 週'], [{ market: 'US', foreignRanking: file }, '僅適用台股'],
    ] as const) {
      expect(filterAvailability(items, context).fbuy).toContain(reason);
      expect(applyFilters(items, steady, context)).toEqual([]);
    }
    expect(filterAvailability(items, { market: 'TW', foreignRanking: file }).fbuy).toBeNull();
  });

  it('keeps a saved-list member without 13 weeks of figures while the others still move', () => {
    const list = createWatchlist({ name: '外資', market: 'TW', group: 'tw_all', filters: 'fb:13' });
    const members = (previous: string[], foreignRanking: typeof file | null) => symbols(evaluateWatchlist(
      { ...list, lastViewed: { date: '2026-10-08', members: previous.map(symbol => ({ symbol, name: symbol })) } },
      items, null, undefined, undefined, undefined, undefined, undefined, undefined, foreignRanking));
    expect(members([], file)).toEqual(['9933.TW', '2317.TW']);
    expect(members(['2308.TW', '2303.TW'], file)).toEqual(['9933.TW', '2317.TW', '2308.TW']);
    expect(() => members([], null)).toThrow('無法取得');
  });
});

describe('US insider ranking and filter', () => {
  const day = '2026-12-18';
  const person = (name: string, title: string, amount: number) => ({ name, title, amount, lastDate: day });
  const stock = (...insiders: ReturnType<typeof person>[]) => ({
    insiderCount: insiders.length, totalAmount: insiders.reduce((sum, owner) => sum + owner.amount, 0), lastDate: day, clusterBuy: false, insiders });
  const file = parseInsiderBuys({ version: 1, source: 'SEC Form 4', asOf: day, stocks: {
    MTDR: stock(person('A', 'President & CEO', 100_000), person('B', '董事', 30_000), person('C', 'EVP, Chief Financial Officer', 50_000), person('D', '董事', 1_000)),
    NNI: stock(person('E', 'Executive Chairman of Board', 9_000_000)),
    DAL: stock(person('BERKSHIRE HATHAWAY INC', '持股逾一成股東', 8_000_000), person('BUFFETT WARREN E', '持股逾一成股東', 8_000_000)),
    UTI: stock(person('Doe Jane / COLISEUM CAPITAL PARTNERS, L.P.', '董事', 7_000_000)),
    LONA: stock(person('F', '董事', 900_000_000)),
    THIN: stock(person('G', 'CEO', 500_000), person('H', 'CFO', 500_000)),
  } })!;
  const items = ['MTDR', 'NNI', 'DAL', 'UTI', 'LONA', 'THIN', 'AAPL'].map(symbol => item(symbol, 1e9, symbol === 'THIN' ? { turnover20: 5e5 } : { r21: 2 }));

  it('counts directors and officers buying for themselves, and lists funds and large holders apart', () => {
    expect(rankInsiders(file, items, 'people').rows).toEqual([expect.objectContaining({
      symbol: 'MTDR', count: 3, amount: 180_000, who: ['執行長', '財務長', '董事'], priceChange: 2, share: 0.00018 })]);
    const amount = rankInsiders(file, items, 'amount');
    expect(amount.rows.map(row => row.symbol)).toEqual(['NNI', 'MTDR']);
    expect(amount.implausible).toBe(1);
    expect(rankInsiders(file, items, 'holders').rows.map(row => [row.symbol, row.count, row.amount, row.who])).toEqual([
      ['DAL', 1, 8_000_000, ['BERKSHIRE HATHAWAY INC']], ['UTI', 1, 7_000_000, ['COLISEUM CAPITAL PARTNERS, L.P.']]]);
  });

  it('puts filed titles into plain roles', () => {
    expect(insiderRoles('Chairman, President & CEO')).toEqual(['董事長', '執行長']);
    expect(insiderRoles('Vice Chairman')).toEqual(['主管']);
    expect(insiderRoles('Executive Vice President')).toEqual(['主管']);
    expect(insiderRoles('President and CTO')).toEqual(['總裁']);
    expect(insiderRoles('President - Foot Locker Intl')).toEqual(['主管']);
    expect(insiderRoles('See Remarks')).toEqual(['主管']);
    expect(insiderRoles('董事 / 其他內部人')).toEqual(['董事']);
    expect(holderName('BAKER JULIAN / BAKER BROS. ADVISORS LP')).toBe('BAKER BROS. ADVISORS LP');
    expect(isInsiderManager({ name: 'A', title: '持股逾一成股東 / Chairman and CEO' })).toBe(true);
    expect(isInsiderManager({ name: 'A', title: '持股逾一成股東 / 其他內部人 / SEE REMARKS' })).toBe(false);
  });

  it('filters US stocks by one director or officer purchase with ib:2', () => {
    const state = parseFilters('ib:2');
    expect(serializeFilters(state)).toBe('ib:2');
    expect(serializeFilters(parseFilters('ib:4'))).toBe('');
    expect(applyFilters(items, state, { market: 'US', insiderBuys: file }).map(row => row.symbol)).toEqual(['MTDR', 'NNI', 'LONA', 'THIN']);
    expect(applyFilters(items, state, { market: 'TW', insiderBuys: file })).toEqual([]);
  });

  it('keeps only rising companies worth at most US$2 billion with ib:3, and says so when a list lacks those figures', () => {
    const state = parseFilters('ib:3');
    expect(serializeFilters(state)).toBe('ib:3');
    const sized = [item('MTDR', 2e9, { r126: 10 }), item('NNI', 2.1e9, { r126: 30 }), item('THIN', null, { r126: 30 }), item('AAPL', 1e9, { r126: 30 }), item('DAL', 1e9, { r126: 30 })];
    const context = { market: 'US' as const, insiderBuys: file };
    expect(applyFilters(sized, state, context).map(row => row.symbol)).toEqual(['MTDR']);
    expect(sized.map(row => insiderConditionStatus(file, row, 'small'))).toEqual([true, false, null, false, false]);
    expect([item('MTDR', 1e9, { r126: 9.9 }), item('MTDR', 1e9, {}), item('MTDR', null, { r126: -5 })].map(row => insiderConditionStatus(file, row, 'small'))).toEqual([false, null, false]);
    expect(insiderMarketCapUnavailable('small', sized)).toBeNull();
    expect(insiderMarketCapUnavailable('small', [item('MTDR', null, {})])).toContain('沒有市值或近半年漲跌資料');
    expect(insiderMarketCapUnavailable('buy', [item('MTDR', null, {})])).toBeNull();
    const list = createWatchlist({ name: '小公司', market: 'US', group: 'us_all', filters: 'ib:3' });
    const evaluate = (rows: GroupItem[]) => evaluateWatchlist(list, rows, undefined, undefined, undefined, undefined, undefined, file).map(row => row.symbol);
    expect(evaluate(sized)).toEqual(['MTDR']);
    expect(() => evaluate([item('MTDR', null, {})])).toThrow('沒有市值或近半年漲跌資料');
  });
});
