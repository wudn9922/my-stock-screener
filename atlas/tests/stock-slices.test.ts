// @vitest-environment node
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { chipsForSymbol, foreignShareChipsForSymbol, parseTwChips } from '../src/report/twChips';
import { monthlyRevenueCoverageNotice, monthlyYoYs, parseMonthlyRevenue } from '../src/report/monthlyRevenue';

const days = ['2026-10-06', '2026-10-07', '2026-10-08'];
const source = { label: '來源', asOf: '2026-10-08', status: 'ok', message: null };
const stock = (pct: number) => ({
  foreign: { pct, asOf: '2026-10-08', d1: 0.1, d1Date: '2026-10-07', m1: -1.25, m1Date: '2026-10-06', series: [pct - 0.2, null, pct] },
  holders: { count: 1_234_567, asOf: '2026-10-08', wow: -7, wowDate: '2026-10-07', series: [1_234_574, 1_234_567] },
  largeHolders: [{ date: '2026-10-08', count: 9, totalShares: 25_932_733_242, over400: { pct: 88.1, people: 3, shares: 7 }, over1000: { pct: 80, people: 1, shares: 5 } }],
});
const chips = {
  version: 1, generatedAt: '2026-10-08T12:00:00+08:00',
  sources: { twse: source, tpex: { ...source, status: 'stale', message: '沿用前次' }, tdcc: source, tpexShares: source },
  axes: { foreign: { twse: days, tpex: days.slice(1) }, holders: days.slice(1), foreignShares: days },
  stocks: {
    '2330.TW': stock(73.01), '1130.TW': { foreign: 'broken' }, '2317.TW': stock(40.5),
    '6488.TWO': { ...stock(30.66), foreignShares: { count: 161_958_404, asOf: '2026-10-08', series: [160_604_105, null, 161_958_404] } },
  },
};
const row = (month: string, yoy: number | null) => ({ month, revenue: -689_729_000, priorMonthRevenue: null, priorYearRevenue: 1000, flags: [], reported: true, mom: 0.123456789, yoy });
const revenue = {
  version: 1, unit: 'TWD', asOf: '2026-10', generatedAt: '2026-11-05T00:00:00Z', coverage: { month: '2026-10', reported: 30, expected: 100 },
  items: {
    '2330.TW': { rows: [row('2026-08', 10.5), row('2026-10', 12)], yoy3: 11.2 },
    '1130.TW': { rows: [row('2026-12', 1)], yoy3: null }, // Newer than asOf: dropped from the full file as well.
    '2317.TW': { rows: [row('2026-10', null)], yoy3: null },
    '6488.TWO': { rows: [{ ...row('2026-10', 1), revenue: 1.5 }], yoy3: null }, // The only record in its slice is corrupt.
  },
};
const symbols = ['2330.TW', '1130.TW', '2317.TW', '6488.TWO', '9930.TW', '9999.TW'];

let report: string;
const served = (path: string) => join(report, path);
const read = (path: string) => JSON.parse(readFileSync(served(path), 'utf8')) as unknown;
beforeAll(() => {
  report = mkdtempSync(join(tmpdir(), 'stock-slices-'));
  writeFileSync(served('tw-chips.json'), JSON.stringify(chips));
  writeFileSync(served('tw-monthly-revenue.json'), JSON.stringify(revenue));
  // The real writer that Pages assembly runs, so both sides of the path and format contract are covered.
  execFileSync('python3', ['-c', 'import pathlib, sys; from generated_branch import write_stock_slices; write_stock_slices(pathlib.Path(sys.argv[1]))', report],
    { env: { ...process.env, PYTHONPATH: resolve(import.meta.dirname, '../../scripts'), PYTHONDONTWRITEBYTECODE: '1' } });
});
afterAll(() => rmSync(report, { recursive: true, force: true }));

let requests: string[];
let answer: (path: string) => Response | Promise<Response>;
const fromDisk = (path: string) => existsSync(served(path)) ? new Response(readFileSync(served(path))) : new Response('not found', { status: 404 });
const load = async () => ({ chips: await import('../src/report/twChips'), revenue: await import('../src/report/monthlyRevenue') });
beforeEach(() => {
  vi.resetModules();
  requests = [];
  answer = fromDisk;
  vi.stubGlobal('fetch', async (url: string | URL) => {
    const path = new URL(url).pathname.replace(/^\/report\//, '');
    requests.push(path);
    return answer(path);
  });
});
afterEach(() => vi.unstubAllGlobals());

const fullChips = () => {
  const result = parseTwChips(read('tw-chips.json'));
  if (result.status !== 'ok') throw new Error('fixture');
  return result.data;
};

describe('per-stock slices', () => {
  it.each(symbols)('%s reads the same chips and dates as from the full file', async symbol => {
    const full = fullChips();
    const result = await (await load()).chips.loadStockChips(symbol);
    if (result.status !== 'ok') throw new Error(result.message);
    expect(chipsForSymbol(result.data, symbol)).toEqual(chipsForSymbol(full, symbol));
    expect(foreignShareChipsForSymbol(result.data, symbol)).toEqual(foreignShareChipsForSymbol(full, symbol));
    expect({ ...result.data, stocks: null }).toEqual({ ...full, stocks: null });
  });
  it.each(symbols)('%s reads the same monthly revenue and month as from the full file', async symbol => {
    const full = parseMonthlyRevenue(read('tw-monthly-revenue.json'))!;
    const file = (await (await load()).revenue.loadStockMonthlyRevenue(symbol))!;
    expect(file.items[symbol]).toEqual(full.items[symbol]);
    expect({ ...file, items: null }).toEqual({ ...full, items: null });
    expect(monthlyYoYs(file, symbol, 24)).toEqual(monthlyYoYs(full, symbol, 24));
    expect(monthlyRevenueCoverageNotice(file)).toBe(monthlyRevenueCoverageNotice(full));
  });
  it('downloads one slice per file, shared by stocks and components that use it', async () => {
    const { chips, revenue } = await load();
    await Promise.all([chips.loadStockChips('2330.TW'), chips.loadStockChips('2330.TW'), revenue.loadStockMonthlyRevenue('2330.TW')]);
    await Promise.all([chips.loadStockChips('1130.TW'), revenue.loadStockMonthlyRevenue('1130.TW')]);
    expect(requests.sort()).toEqual(['tw-chips/30.json', 'tw-monthly-revenue/30.json']);
  });
  it('uses a full file that is loading or loaded and never a slice beside it', async () => {
    const { chips, revenue } = await load();
    await Promise.all([chips.loadTwChips(), chips.loadStockChips('2330.TW'), revenue.loadMonthlyRevenue(), revenue.loadStockMonthlyRevenue('2330.TW')]);
    await Promise.all([chips.loadStockChips('2317.TW'), revenue.loadStockMonthlyRevenue('2317.TW')]);
    expect(requests.sort()).toEqual(['tw-chips.json', 'tw-monthly-revenue.json']);
  });
  it.each([
    ['missing', () => new Response('not found', { status: 404 })],
    ['HTML', () => new Response('<!doctype html>')],
    ['another format', () => Response.json([])],
    ['empty', () => Response.json({ ...revenue, stocks: {}, items: {} })],
    ['unreachable', () => Promise.reject(new TypeError('network'))],
  ])('falls back to the full file once when slices are %s', async (_, slice) => {
    answer = path => path.includes('/') ? slice() : fromDisk(path);
    const { chips, revenue } = await load();
    const first = await chips.loadStockChips('2330.TW');
    expect(first.status === 'ok' && first.data).toEqual(fullChips());
    expect(await revenue.loadStockMonthlyRevenue('2330.TW')).toEqual(parseMonthlyRevenue(read('tw-monthly-revenue.json')));
    await chips.loadStockChips('2317.TW');
    await revenue.loadStockMonthlyRevenue('2317.TW');
    expect(requests).toEqual(['tw-chips/30.json', 'tw-chips.json', 'tw-monthly-revenue/30.json', 'tw-monthly-revenue.json']);
  });
  it('retries after both the slice and the full file failed', async () => {
    answer = () => Promise.reject(new TypeError('network'));
    const { chips, revenue } = await load();
    expect((await chips.loadStockChips('2330.TW')).status).toBe('error');
    expect(await revenue.loadStockMonthlyRevenue('2330.TW')).toBeNull();
    answer = fromDisk;
    expect((await chips.loadStockChips('2330.TW', true)).status).toBe('ok');
    expect((await revenue.loadStockMonthlyRevenue('2330.TW'))?.asOf).toBe('2026-10');
    expect(requests.slice(4)).toEqual(['tw-chips/30.json', 'tw-monthly-revenue/30.json']);
  });
});
