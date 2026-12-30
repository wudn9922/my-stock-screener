import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, it, vi } from 'vitest';
import { enrichTaiwanValuation } from '../scripts/taiwan-valuation-history';
import { mopsQuarters } from '../scripts/valuation-tw-verified-ttm';
import type { ValuationRecord } from '../scripts/valuation';
import { getPeFigures, getScreenerPeFigures } from '../src/fundamentals/peFigures';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { ValuationProvider } from '../src/fundamentals/ValuationProvider';
import { ttmPeText } from '../src/ui/MarketColumns';
import { formatRatio } from '../src/ui/format';
import { groupItemSchema } from '../src/report/schema';
import { createWatchlist, visitWatchlist } from '../src/watchlists/model';
import { explainWatchlistChanges } from '../src/watchlists/reasons';

const symbol = '9933.TW', day = '2026-12-30';
const quote: ValuationRecord = { epsTtm: 6.69, exchangePeTtm: 8.67, epsAnnual: 1.91,
  epsAnnualRestated: 1.8742, fiscalYear: 2025, source: 'TWSE', asOf: day };
const financial = {
  version: 1, symbol, market: 'TW', currency: 'TWD', fyEndMonth: 12, stockDividends: { events: [{ exDate: '2026-09-08', perShare: .190764 }] },
  quarterly: { end: ['2025-12-31', '2026-03-31', '2026-06-30', '2026-09-30'],
    fy: [2025, 2026, 2026, 2026], fq: [4, 1, 2, 3], src: Array<string>(4).fill('finmind'),
    values: { epsBasic: [2.14, 1, 1.70, 2.17], netIncome: [1895955000, 892046000, 1566256000, 2072522000] } },
};
const mops = { version: 1, fields: ['rev','eps','ni'], seasons: ['2025Q3','2025Q4','2026Q1','2026Q2','2026Q3'],
  data: { '9933': [[67659529,-.23,-204594],[91848234,1.91,1691361],[17199079,1,892046],[37719993,2.71,2458302],[59573857,4.86,4530824]] } };

const history = () => {
  const parsed = parseFinancials(financial);
  if (parsed.status !== 'ok') throw Error('invalid fixture: ' + parsed.message);
  return parsed.data;
};

it('builds one current-share EPS for screener, stock header, market table and a watchlist reason from the actual 9933 periods', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'atlas-b45-9933-'));
  try {
    await writeFile(join(dir, symbol + '.json'), JSON.stringify(financial));
    const records = { [symbol]: quote }, official = mopsQuarters(mops);
    const build = (input: Record<string, ValuationRecord>, mode: 'fresh' | 'retained') =>
      enrichTaiwanValuation(input, dir, day, undefined, undefined, mode, official);
    const items = await build(records, 'fresh');
    expect(items[symbol]).toMatchObject({ exchangePeTtm: 8.67, epsTtm: 6.69, epsTtmCalculated: 6.9194,
      epsTtmCalculation: 'restated', epsAnnualRestated: 1.8742 });
    expect(await build(records, 'retained')).toEqual(items);
    expect(await build(items, 'retained')).toEqual(items);
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ version: 1, market: 'TW', twTtmBasis: 'published-v1', items })));
    const provider = new ValuationProvider('/valuation/', { fetcher });
    const item = groupItemSchema.parse({ symbol, name: '中鼎', close: 58, maList: [20], maValues: { '20': 57 } });
    const pe = (await getScreenerPeFigures([item, { symbol: '6152.TW', close: 17.25 }], 'TW', provider))!;
    expect(fetcher).toHaveBeenCalledTimes(1); // one valuation file, never one financial file per row
    const stock = await getPeFigures(symbol, 58, provider.getValuation.bind(provider), { priceDay: day, history: history() });
    expect(stock).toMatchObject({ peTtm: 8.38, pe: 30.95 });
    expect(pe[symbol]!.peTtm).toBe(stock.peTtm);
    expect(ttmPeText(pe[symbol])).toBe('8.4');
    expect(formatRatio(stock.pe)).toBe('31.0');
    const list = createWatchlist({ name: '八倍附近', market: 'TW', group: 'tw_all', filters: 'pe:8:9' });
    const visit = visitWatchlist(visitWatchlist(list, [], '2026-12-29', 1).list, [{ symbol, name: '中鼎' }], day, 2);
    expect(explainWatchlistChanges(visit, list, [item], { market: 'TW', pe }).entered[symbol].conditions[0])
      .toMatchObject({ passed: true, value: '本益比 8.4 倍' });
    // A subsequent file with a different figure must not change just the header.
    const newer = history(); newer.quarterly.values.epsBasic[3] = 5;
    const different = await getPeFigures(symbol, 58, provider.getValuation.bind(provider), { priceDay: day, history: newer });
    expect(different.peTtm).toBe(8.38);
    expect(different.ttmExplanation).toContain('EPS 6.92');
  } finally { await rm(dir, { recursive: true, force: true }); }
});

it('does not publish an unproven disagreement, ambiguous basis, or later restatement of a retained price date', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'atlas-b45-eps-proof-'));
  try {
    await writeFile(join(dir, symbol + '.json'), JSON.stringify(financial));
    const altered = structuredClone(mops); altered.data['9933'][4]![2]! += 100;
    const changedEps = structuredClone(mops); changedEps.data['9933'][4]![1]! += .5;
    const records = { [symbol]: quote };
    for (const source of [null, altered, changedEps]) {
      const items = await enrichTaiwanValuation(records, dir, day, undefined, undefined, 'fresh', mopsQuarters(source));
      expect(items[symbol]).not.toHaveProperty('epsTtmCalculated');
      const provider = new ValuationProvider('/v/', {fetcher: async () => new Response(JSON.stringify({version:1, market:'TW', twTtmBasis:'published-v1', items}))});
      const sourceFn = provider.getValuation.bind(provider);
      expect((await getPeFigures(symbol,58,sourceFn)).peTtm).toBe(8.67);
      expect((await getPeFigures(symbol,58,sourceFn,{priceDay:day,history:history()})).peTtm).toBe(8.67);
    }
    const old = { [symbol]: { ...quote, asOf: '2026-09-01' } };
    const kept = await enrichTaiwanValuation(old, dir, day, undefined, undefined, 'retained', mopsQuarters(mops));
    expect(kept[symbol]).not.toHaveProperty('epsTtmCalculated');
    await writeFile(join(dir, symbol + '.json'), JSON.stringify({ ...financial, quarterly: {
      ...financial.quarterly, yearBasis: [null,null,null,{epsDiluted:'2025-12-31'}] } }));
    const annualBasis = await enrichTaiwanValuation(records, dir, day, undefined, undefined, 'fresh', mopsQuarters(mops));
    expect(annualBasis[symbol]).not.toHaveProperty('epsTtmCalculated');
  } finally { await rm(dir, { recursive: true, force: true }); }
});

// The same unproven, later-arriving stock file must not create two TTM answers after
// the market builder already selected the exchange figure. Old unmarked files retain
// their historical behavior when a newer stock price has independently corroborated EPS.
it('honours a new published exchange decision, retains legacy repricing and ignores the marker for US', async () => {
  const stock = history();
  stock.stockDividends = [];
  stock.quarterly.values.epsBasic = [2.14, 1, 1.70, 2.17];
  const input = { ...quote, asOf: '2026-12-29', epsTtm: 7.01, exchangePeTtm: 8.13 };
  for (const marker of [undefined, 'published-v1'] as const) {
    const provider = new ValuationProvider('/v/', { fetcher: async () => new Response(JSON.stringify({version:1,
      market:'TW', twTtmBasis:marker, items:{ [symbol]: input }})) });
    const source = provider.getValuation.bind(provider);
    const list = await getPeFigures(symbol, 58, source);
    const detail = await getPeFigures(symbol, 58, source, {priceDay:day, history:stock});
    expect(list.peTtm).toBe(8.13);
    expect(detail.peTtm).toBe(marker ? list.peTtm : 8.27);
  }
  const provider = new ValuationProvider('/v/', { fetcher: async () => new Response(JSON.stringify({version:1,
    market:'US', twTtmBasis:'published-v1', items:{ AAPL:{epsTtm:2, epsAnnual:3, source:'Yahoo Finance'} }})) });
  expect(await provider.getValuation('AAPL')).not.toHaveProperty('twTtmBasis');
  expect((await getPeFigures('AAPL', 10, provider.getValuation.bind(provider))).peTtm).toBe(5);
});
