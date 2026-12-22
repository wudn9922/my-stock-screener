import { describe, expect, it, vi } from 'vitest';
import type { BarResult } from '../src/market-data/MarketDataProvider';

const h = vi.hoisted(() => ({ api: vi.fn(), bars: vi.fn() }));
vi.mock('../src/holdings/contextApi', () => ({ holdingsContextApi: h.api }));
vi.mock('../src/app/dataSources', () => ({ getDailyBarResult: h.bars }));
import { brokerReviewRow, buildReviewInput, contractReviewRow, median, periodStart, priceFacts, reviewHash, reviewMarket, validateReviewInput,
  type BrokerRow, type ContractRow, type DayBar, type PriceFacts, type ReviewRow, type ReviewTrade } from '../src/holdings/tradeReviewStats';
import { comparableBars, loadPriceFacts, loadReviewRows } from '../src/holdings/tradeReviewData';
import type { HoldingAccount } from '../src/holdings/model';

const tw = { id: 'tw', kind: 'tw-broker' } as HoldingAccount, perp = { id: 'mx', kind: 'crypto-exchange', broker: 'mexc' } as HoldingAccount;
const broker = (over: Partial<BrokerRow> = {}): BrokerRow => ({ key: 'k', symbol: '2330.TW', currency: 'TWD', opened: '2026-11-02', closed: '2026-11-10',
  quantity: '10', buyAvg: '100', sellAvg: '110', profit: '95', days: 8, reliable: true, ...over });
const contract = (over: Partial<ContractRow> = {}): ContractRow => ({ id: 'p', symbol: 'BTC_USDT', side: 'short', leverage: '10', quantity: '5', entryPrice: '100',
  exitPrice: '90', realized: '5', fees: null, funding: null, openedAt: '2026-11-01T20:00:00Z', closedAt: '2026-11-03T21:00:00Z', updatedAt: '2026-11-04T00:00:00Z', ...over });
const trade = (over: Partial<ReviewTrade> = {}): ReviewTrade => ({ key: 'k', symbol: 'X', market: 'TW', direction: 1, opened: '', closed: '2026-11-10',
  days: 5, entry: 100, exit: 110, returnPct: 10, ...over });
const returns = (values: number[]): ReviewRow[] => values.map((returnPct, index) => {
  const closed = `2026-10-${String(index + 1).padStart(2, '0')}`;
  return { market: 'TW', closed, trade: trade({ key: `k${index}`, closed, returnPct, days: index + 1 }) };
});

describe('closed records to review rows', () => {
  it('uses net profit over cost, and counts what cannot be used', () => {
    expect(brokerReviewRow(tw, broker())).toMatchObject({ market: 'TW', trade: { returnPct: 9.5, days: 8, direction: 1 } });
    expect(brokerReviewRow(tw, broker({ buyAvg: null, profit: null, opened: null, days: null }))).toEqual({ market: 'TW', closed: '2026-11-10', excluded: 'cost' });
    expect(brokerReviewRow(tw, broker({ reliable: false }))).toMatchObject({ excluded: 'unreliable' });
    expect(brokerReviewRow(tw, broker({ currency: 'USD' }))).toMatchObject({ excluded: 'cost' });
  });
  it('signs a short by its direction and never guesses a missing close time', () => {
    const row = contractReviewRow(perp, contract());
    expect(row).toMatchObject({ market: 'PERP', closed: '2026-11-03', trade: { opened: '2026-11-01', days: 2, direction: -1 } });
    expect('trade' in row && row.trade.returnPct).toBeCloseTo(10);
    expect(contractReviewRow(perp, contract({ closedAt: null }))).toEqual({ market: 'PERP', closed: '2026-11-04', excluded: 'date' });
  });
  it('clamps period starts to real dates', () => {
    expect(periodStart('3m', '2026-05-31')).toBe('2026-02-28');
    expect(periodStart('1y', '2024-02-29')).toBe('2023-02-28');
    expect(periodStart('3m', '2026-01-15')).toBe('2025-10-15');
    expect(periodStart('all', '2026-01-15')).toBeNull();
  });
});

describe('statistics', () => {
  it('computes the basic numbers for one market only', () => {
    const rows: ReviewRow[] = [...returns([10, -4, -6, 0, -5, 20]), { market: 'US', closed: '2026-10-01', trade: trade({ key: 'us', market: 'US', returnPct: -90 }) },
      { market: 'TW', closed: '2026-10-01', excluded: 'cost' }, { market: 'TW', closed: '2026-10-01', excluded: 'cost' }, { market: 'TW', closed: '2026-10-01', excluded: 'unreliable' }];
    const { stats, exclusions } = reviewMarket('TW', rows, new Map());
    expect(exclusions).toEqual({ cost: 2, unreliable: 1 });
    expect(stats).toMatchObject({ trades: 6, excluded: 3, avgWin: 15, avgLoss: -5, payoff: 3, expectancy: 2.5, winDays: 3.5, lossDays: 3, maxLoss: -6, lossRun: 2,
      compared: 0, after5: null, breakoutTrades: 0, breakoutWinRate: null });
    expect(stats.winRate).toBeCloseTo(100 / 3);
  });
  it('leaves impossible ratios empty', () => {
    expect(reviewMarket('TW', returns([5]), new Map()).stats).toMatchObject({ winRate: 100, avgLoss: null, payoff: null, maxLoss: null, lossRun: 0, lossDays: null });
    expect(reviewMarket('TW', [{ market: 'TW', closed: '', excluded: 'cost' }], new Map()).stats).toMatchObject({ trades: 0, excluded: 1, winRate: null, expectancy: null });
    expect(median([])).toBeNull();
  });
  it('separates entry types and compares the same losers', () => {
    const fact = (over: Partial<PriceFacts>): PriceFacts => ({ after5: null, after10: null, worst: null, giveBack: null, entryType: 'other', ...over });
    const { stats } = reviewMarket('TW', returns([10, -4, -8, -20]), new Map([
      ['k0', fact({ entryType: 'breakout', after5: 6, giveBack: 3 })], ['k1', fact({ entryType: 'breakout', worst: -10, after5: 2 })],
      ['k2', fact({ entryType: 'ma', worst: -12 })], ['k3', null]]));
    expect(stats).toMatchObject({ trades: 4, compared: 3, after5: 4, giveBack: 3, loserWorst: -11, loserFinal: -6,
      breakoutTrades: 2, breakoutWinRate: 50, breakoutExpectancy: 3, maTrades: 1, maExpectancy: -8, otherTrades: 0 });
  });
});

describe('daily bar comparison', () => {
  const day = (index: number) => new Date(Date.UTC(2026, 0, 1 + index)).toISOString().slice(0, 10);
  const bars: DayBar[] = Array.from({ length: 45 }, (_, i) => ({ date: day(i), open: 100, high: 101, low: 99, close: 100 }));
  bars[20] = { date: day(20), open: 100, high: 106, low: 80, close: 105 };
  bars[21] = { date: day(21), open: 105, high: 120, low: 95, close: 118 };
  bars[22] = { date: day(22), open: 116, high: 130, low: 108, close: 110 };
  bars[27] = { date: day(27), open: 121, high: 121, low: 121, close: 121 };
  bars[32] = { date: day(32), open: 99, high: 99, low: 99, close: 99 };
  const held = trade({ opened: day(20), closed: day(22), entry: 100, exit: 110 });
  it('reads follow-through, drawdown, give-back and a 20-day breakout', () => {
    const facts = priceFacts(held, bars)!;
    // Entry-day low 80 and exit-day high 130 may be outside the holding period, so they are not used.
    expect(facts.entryType).toBe('breakout');
    expect(facts.worst).toBeCloseTo(-5); expect(facts.giveBack).toBeCloseTo(10);
    expect(facts.after5).toBeCloseTo(10); expect(facts.after10).toBeCloseTo(-10);
  });
  it('mirrors a short, and knows what a same-day trade cannot show', () => {
    const short = priceFacts({ ...held, direction: -1 }, bars)!;
    expect(short.worst).toBeCloseTo(-20); expect(short.after5).toBeCloseTo(-10); expect(short.entryType).toBe('other');
    expect(priceFacts({ ...held, opened: day(22) }, bars.map((bar) => bar.date === day(22) ? { ...bar, low: 99 } : bar))).toMatchObject({ worst: null, giveBack: null });
  });
  it('leaves later sessions, short history, missing days and another split basis empty', () => {
    expect(priceFacts(held, bars.slice(0, 26))).toMatchObject({ after5: null, after10: null });
    expect(priceFacts(held, bars.slice(5))).toMatchObject({ entryType: 'unknown' });
    expect(priceFacts(held, bars.filter((bar) => bar.date !== day(22)))).toBeNull();
    expect(priceFacts(held, bars.map((bar) => ({ ...bar, open: bar.open / 2, high: bar.high / 2, low: bar.low / 2, close: bar.close / 2 })))).toBeNull();
    // Both averages fit the range but neither matches its own day.
    expect(priceFacts({ ...held, entry: 119, exit: 96 }, bars)).toBeNull();
    expect(priceFacts(trade({ opened: day(25), closed: day(26), entry: 100, exit: 100 }), bars)?.entryType).toBe('ma');
  });
  it('accepts only completed, verified split-adjusted bars', () => {
    const bar = (date: string) => ({ time: Date.parse(date + 'T01:00:00Z') / 1000, open: 1, high: 1, low: 1, close: 1, volume: 1 });
    const result = { bars: [bar('2026-12-21'), bar('2026-12-22')], source: '', session: 'regular', delayed: true, adjusted: true, priceBasis: 'split-adjusted' } as BarResult;
    const now = Date.parse('2026-12-22T03:00:00Z');
    expect(comparableBars('2330.TW', result, now).map(({ date }) => date)).toEqual(['2026-12-21']);
    for (const bad of [{ priceBasis: 'unknown' }, { priceBasis: undefined }, { dataState: 'simulated' }, { archive: { lastDate: '', status: 'split' } },
      { archive: { lastDate: '', status: 'archive', incomplete: true } }] as Partial<BarResult>[])
      expect(comparableBars('2330.TW', { ...result, ...bad }, now)).toEqual([]);
  });
});

describe('loading', () => {
  it('pages each account and stops at the period start', async () => {
    h.api.mockReset().mockImplementation(async (_context: string, action: string, payload: { page?: number; after?: string | null }) =>
      action === 'holdings.mexc.closed' ? { rows: payload.page ? [contract({ id: 'old', closedAt: '2026-01-02T00:00:00Z' })] : [contract()], more: true }
        : payload.after ? { rows: [broker({ key: 'b', closed: '2026-11-01' })], next: null } : { rows: [broker()], next: 'cursor' });
    const { rows, capped } = await loadReviewRows('ctx', [tw, perp], '2026-10-01', () => true);
    expect(rows.map((row) => 'trade' in row && row.trade.key)).toEqual(['tw:k', 'tw:b', 'mx:p']);
    expect(capped).toBe(false);
    expect(h.api).toHaveBeenCalledTimes(4);
  });
  it('reports the page cap instead of reading forever', async () => {
    h.api.mockReset().mockResolvedValue({ rows: [broker()], next: 'again' });
    expect(await loadReviewRows('ctx', [tw], null, () => true)).toMatchObject({ capped: true, rows: { length: 25 } });
  });
  it('reads each symbol once, four at a time, and marks failures as uncompared', async () => {
    let running = 0, peak = 0;
    h.bars.mockReset().mockImplementation(async () => { peak = Math.max(peak, ++running); await new Promise((done) => setTimeout(done, 1)); running--; throw new Error('offline'); });
    const facts = await loadPriceFacts(Array.from({ length: 20 }, (_, i) => trade({ key: `t${i}`, symbol: `S${i % 10}` })), new AbortController().signal);
    expect(h.bars).toHaveBeenCalledTimes(10);
    expect(peak).toBe(4);
    expect([...facts.values()]).toEqual(Array(20).fill(null));
  });
});

it('builds a request the server accepts, without anything identifying', () => {
  const rows = [brokerReviewRow(tw, broker({ symbol: 'SECRET.TW', quantity: '777' })), contractReviewRow(perp, contract({ symbol: 'HIDDEN_USDT' })), { market: 'TW', closed: '', excluded: 'cost' } as const];
  const trades = rows.flatMap((row) => 'trade' in row ? [row.trade] : []);
  const input = buildReviewInput('3m', (['TW', 'US', 'PERP'] as const).map((market) => reviewMarket(market, rows, new Map())), trades, new Map());
  expect(validateReviewInput(JSON.parse(JSON.stringify(input)))).toEqual(input);
  expect(input.groups.map(({ market }) => market)).toEqual(['TW', 'PERP']);
  expect(JSON.stringify(input)).not.toMatch(/SECRET|HIDDEN|777|2026|"tw|mx/);
  expect(reviewHash(input)).toBe(reviewHash(structuredClone(input)));
  expect(reviewHash({ ...input, period: 'all' })).not.toBe(reviewHash(input));
});
