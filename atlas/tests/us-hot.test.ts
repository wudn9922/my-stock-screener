import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';
import { parseSignalOutcomes } from '../src/report/signalOutcomes';
import { parseUniverse } from '../src/report/universe';
import { fetchUsHot, US_HOT_MISSING, usHotGroup, usHotNotes, usHotSchema, type UsHot } from '../src/report/usHot';

const row = (rank: number, symbol: string): UsHot['rows'][number] => ({
  rank, symbol, name: `${symbol} Inc.`, close: 10, changePct: 1, theme: null, industry: 'Semiconductors',
  reasons: ['成交金額是 20 日均的 2.0 倍'], trending: symbol === 'NVDA', state: '趨勢中',
});
const parsed = parseUniverse(JSON.parse(readFileSync(new URL('./fixtures/screener/universe.json', import.meta.url), 'utf8')));
if (parsed.status !== 'ok') throw new Error('fixture invalid');
const universe = parsed.universe.markets.US!;
const hot: UsHot = { version: 1, market: 'US', asOf: universe.asOf!, rows: [row(1, 'NVDA'), row(2, 'NOTFOUND'), row(3, 'AAPL')] };

it('keeps the published order and uses universe metrics only for the same data date', () => {
  const group = usHotGroup(hot, universe);
  expect(group).toMatchObject({ key: 'us-hot', kind: 'fixed', market: 'US', name: '美股熱門' });
  expect(group.items.map(item => item.symbol)).toEqual(['NVDA', 'NOTFOUND', 'AAPL']);
  expect(group.items[0]).toEqual(universe.items.find(item => item.symbol === 'NVDA'));
  expect(group.items[1]).toMatchObject({ close: 10, asOf: hot.asOf, metrics: null });
  const older = usHotGroup({ ...hot, asOf: '2000-01-03' }, universe);
  expect(older.items[0]).toMatchObject({ close: 10, asOf: '2000-01-03', metrics: null });
  expect(usHotGroup().items).toEqual([]);
});

it('builds the row note with the translated industry and the Yahoo flag', () => {
  expect(usHotNotes(hot).get('NVDA')).toEqual({ state: '趨勢中', trending: true, text: '成交金額是 20 日均的 2.0 倍 · 半導體' });
});

it('accepts a published file and explains a missing or broken one', async () => {
  expect(await fetchUsHot(undefined, async () => Response.json({ ...hot, extra: 1 }))).toEqual({ status: 'ok', data: hot });
  expect(await fetchUsHot(undefined, async () => new Response('', { status: 404 }))).toEqual({ status: 'missing', message: US_HOT_MISSING });
  for (const response of [new Response('<html>'), new Response('', { status: 503 })])
    expect((await fetchUsHot(undefined, async () => response)).status).toBe('error');
  expect(usHotSchema.safeParse({ ...hot, rows: [row(1, 'NVDA'), row(2, 'NVDA')] }).success).toBe(false);
});

it('reads signal outcomes with and without the hot-list cohort', () => {
  const horizon = { mature: 0, pending: 0, mean: null, median: null, winRate: null, benchmarkMean: null, insufficient: true };
  const window = { samples: 0, horizons: { '1': horizon, '5': horizon, '20': horizon }, mfe: null, mae: null };
  const signal = { startDate: '2026-12-21', lastSignalDate: '2026-12-21', capturedSessions: 1,
    windows: { '1': window, '3': window, '6': window } };
  const document = (signals: object) => ({ version: 1, generatedAt: '2026-12-22T00:00:00Z', minSample: 20,
    markets: { US: { observedThrough: '2026-12-21', asOf: '2026-12-21', benchmark: '^GSPC', signals } } });
  expect(parseSignalOutcomes(document({ 'daily-scan-v1': signal }))?.markets.US?.signals['us-hot-v1']).toBeUndefined();
  expect(parseSignalOutcomes(document({ 'us-hot-v1': signal }))?.markets.US?.signals['us-hot-v1']).toEqual(signal);
});
