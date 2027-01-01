import { afterEach, describe, expect, it, vi } from 'vitest';
import { getPeFigures, getScreenerPeFigures, screenerPeValue } from '../src/app/dataSources';
import { ValuationProvider } from '../src/fundamentals/ValuationProvider';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';

// Record shapes as deployed in docs/atlas/valuation/{us,tw}.json (2026-10-09), plus 2317.TW after the
// annual EPS supplement (annualSource) has been merged.
const files: Record<string, unknown> = {
  '/valuation/us.json': {
    version: 1,
    market: 'US',
    items: {
      AAPL: { epsTtm: 8.72, epsAnnual: 7.46, fiscalYear: 2025, asOf: '2026-10-09', source: 'Yahoo Finance', annualPeriodEnd: '2025-09-30' },
      LOSS: { epsTtm: -0.8, epsAnnual: -1.1, fiscalYear: 2025, asOf: '2026-10-09', source: 'Yahoo Finance' },
      TSM: {
        epsTtm: 13.76, epsAnnual: 10.2465, fiscalYear: 2025, asOf: '2026-10-09', source: 'Yahoo Finance',
        method: 'net income / ADR count', annualPeriodEnd: '2025-12-31', annualCheckedAt: '2026-10-09',
      },
    },
  },
  '/valuation/tw.json': {
    version: 1,
    market: 'TW',
    items: {
      // Negative annual EPS is evidence for annual loss only; TTM is unknown.
      '1101.TW': { epsTtm: null, epsAnnual: -1.6, fiscalYear: 2025, annualSource: 'Yahoo Finance', exchangePeTtm: null, asOf: '2026-10-08', source: 'TWSE' },
      // Blank exchange P/E with a profitable last full year: TTM is unknown.
      '2002.TW': { epsTtm: null, epsAnnual: 1.2, fiscalYear: 2025, annualSource: 'Yahoo Finance', exchangePeTtm: null, asOf: '2026-10-08', source: 'TWSE' },
      '2330.TW': { epsTtm: 86.27, epsAnnual: null, fiscalYear: null, exchangePeTtm: 29.56, asOf: '2026-10-08', source: 'TWSE' },
      '2317.TW': {
        epsTtm: 15.17, epsAnnual: 12.5, fiscalYear: 2025, annualSource: 'Yahoo Finance', exchangePeTtm: 16.41,
        asOf: '2026-10-08', source: 'TWSE',
      },
    },
  },
};

describe('getPeFigures (chart header / screener P/E)', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('shows P/E for US stocks, ADRs and Taiwan stocks from the deployed record shapes', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input);
        return Object.hasOwn(files, path) ? new Response(JSON.stringify(files[path])) : new Response('', { status: 404 });
      }),
    );
    expect(await getPeFigures('AAPL', 223.8)).toMatchObject({ pe: 30, peTtm: 25.67, annualEpsUsed: 7.46, reason: null });
    expect(await getPeFigures('TSM', 301.1)).toMatchObject({ pe: 29.39, peTtm: 21.88, reason: null, fiscalYear: 2025 });
    // Exchange P/E (TTM) needs no price; annual P/E needs annual EPS.
    expect(await getPeFigures('2330.TW', 2550)).toMatchObject({ pe: null, peTtm: 29.56, reason: '暫無 EPS 資料' });
    expect(await getPeFigures('2317.TW', 249)).toMatchObject({ pe: 19.92, peTtm: 16.41, reason: null, fiscalYear: 2025 });
    expect(await getPeFigures('^TWII', 20000)).toMatchObject({ pe: null, peTtm: null, reason: '指數不適用本益比' });
  });

  it('flags loss-making stocks so the UI can show 虧損 instead of a dash', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const path = String(input);
        return Object.hasOwn(files, path) ? new Response(JSON.stringify(files[path])) : new Response('', { status: 404 });
      }),
    );
    expect(await getPeFigures('LOSS', 12)).toMatchObject({ pe: null, peTtm: null, peLoss: true, peTtmLoss: true, reason: '虧損，本益比不適用' });
    expect(await getPeFigures('1101.TW', 22)).toMatchObject({ pe: null, peTtm: null, peLoss: true, peTtmLoss: false, reason: '近四季 EPS 資料不足' });
    const missing = await getPeFigures('2002.TW', 22);
    expect(missing).toMatchObject({ pe: 18.33, peLoss: false, peTtmLoss: false, peTtm: null, reason: '近四季 EPS 資料不足' });
    expect(missing.peTtmMissing).toBe(true);
    expect(screenerPeValue(missing)).toBeNull();
    // The flag, not the presentation text, controls screening.
    expect(screenerPeValue({ ...missing, reason: null })).toBeNull();
    expect(await getPeFigures('AAPL', 223.8)).toMatchObject({ peLoss: false, peTtmLoss: false });
  });
});

it('uses optional build-time financial EPS for all consumers and preserves legacy positive exchange P/E', async () => {
  const provider = new ValuationProvider('/valuation/', { fetcher: (async () => new Response(JSON.stringify({ version: 1, market: 'TW', items: {
    '2755.TWO': { epsTtm: 6.42, epsAnnual: 6.44, exchangePeTtm: 12.3, epsTtmCalculated: 5.7437, epsTtmCalculation: 'restated', epsAnnualRestated: 5.1666, epsNote: '近四季 EPS 公告 6.42 → 還原 5.74', source: 'TPEx' },
    '1101.TW': { epsTtm: null, epsAnnual: 3, exchangePeTtm: null, epsTtmCalculated: -2, epsTtmCalculation: 'reported', source: 'TWSE' },
    '2330.TW': { epsTtm: 10, epsAnnual: 5, exchangePeTtm: 12, source: 'TWSE' },
  } }))) as typeof fetch });
  const source = provider.getValuation.bind(provider);
  const adjusted = await getPeFigures('2755.TWO', 100, source);
  expect(adjusted).toMatchObject({ pe: 19.36, peTtm: 17.41, epsNote: '近四季 EPS 公告 6.42 → 還原 5.74' });
  expect(screenerPeValue(adjusted)).toBe(17.41);
  const loss = await getPeFigures('1101.TW', 100, source);
  expect(loss).toMatchObject({ peTtm: null, peTtmLoss: true, reason: '虧損，本益比不適用' });
  expect(loss.peTtmMissing).toBe(false);
  expect(screenerPeValue(loss)).toBeNull();
  const legacy = await getPeFigures('2330.TW', 100, source);
  expect(legacy).toMatchObject({ pe: 20, peTtm: 12, reason: null });
  expect(legacy.peTtmMissing).toBe(false);
  expect(screenerPeValue(legacy)).toBe(12);
});

it('uses the published US sign decision for a stock header and the whole screener, never the annual fallback', async () => {
  const asOf = '2026-12-26';
  const block = { epsTtm: null, epsAnnual: 4, asOf, source: 'Yahoo Finance', fiscalYear: 2025 };
  const unavailable = { status: 'unavailable', periodEnd: '2026-09-30', reason: 'source-quality', yahooEps: .41 };
  const provider = new ValuationProvider('/valuation/', { fetcher: async () => new Response(JSON.stringify({ version: 1, market: 'US', items: {
    FLY: { ...block, ttmSign: { ...unavailable, yahooEps: .69 } },
    HLIT: { ...block, ttmSign: unavailable },
    RDZN: { ...block, ttmSign: { ...unavailable, yahooEps: .2 } },
    AMBQ: { ...block, epsTtm: -1.69, ttmSign: { ...unavailable, status: 'verified', reason: 'opposite-sign', yahooEps: .06 } },
    ADRLOSS: { ...block, ttmSign: { ...unavailable, status: 'verified-loss', reason: 'opposite-sign' } },
    PD: { ...block, epsTtm: 2.02 },
  } })) });
  const items = ['FLY', 'HLIT', 'RDZN', 'AMBQ', 'ADRLOSS', 'PD'].map(symbol => ({ symbol, close: 100 }));
  const listed = await getScreenerPeFigures(items, 'US', provider);
  for (const { symbol, close } of items) {
    // Even a separately loaded four-quarter history must not re-introduce an
    // unverified sign/annual fallback after the producer publishes its decision.
    const local = parseFinancials({ symbol, market: 'US', currency: 'USD', quarterly: {
      end: ['2025-12-31', '2026-03-31', '2026-06-30', '2026-09-30'],
      fy: [2025, 2026, 2026, 2026], fq: [4, 1, 2, 3], src: ['sec', 'sec', 'sec', 'sec'],
      values: { epsDiluted: [.9, .9, .9, .9] },
    } });
    if (local.status !== 'ok') throw new Error(local.status);
    const { peTtm, peTtmLoss, peTtmMissing } = await getPeFigures(symbol, close, provider.getValuation.bind(provider),
      { priceDay: '2026-12-24', history: symbol === 'PD' ? null : local.data });
    const row = listed?.[symbol];
    expect(row).toMatchObject({ peTtm, peTtmLoss, peTtmMissing });
    if (symbol === 'PD') expect(screenerPeValue(row)).toBe(49.50);
    else expect(screenerPeValue(row)).toBeNull();
    if (symbol === 'AMBQ' || symbol === 'ADRLOSS') expect(row).toMatchObject({ peTtmLoss: true, peTtmMissing: false });
    else if (symbol !== 'PD') expect(row).toMatchObject({ pe: 25, peTtmLoss: false, peTtmMissing: true, reason: '近四季 EPS 來源不一致' });
  }
});

it('uses the reviewed US full-year period for header and screener and explains a withheld denominator', async () => {
  const base = { source: 'Yahoo Finance', fiscalYear: 2025, annualPeriodEnd: '2025-12-31', epsTtm: 1 };
  const provider = new ValuationProvider('/valuation/', { fetcher: async () => new Response(JSON.stringify({version: 1, market: 'US', items: {
    WNW: { ...base, epsAnnual: null, annualAssessment: { status: 'loss', reason: 'filed-loss' }, ttmRangeEps: -1555.09 },
    EST: { ...base, epsAnnual: 2, annualAssessment: { status: 'estimated', reason: 'income-shares' } },
    NONE: { ...base, epsAnnual: null, annualAssessment: { status: 'missing', reason: 'missing-eps' } },
    SPLIT: { ...base, epsAnnual: null, annualAssessment: { status: 'review', reason: 'share-basis' } },
    EDGE: { ...base, epsAnnual: 201, epsTtm: -10001 },
    AAPL: { ...base, epsAnnual: 8.98, epsTtm: 8.98 },
  } })) });
  const source = provider.getValuation.bind(provider);
  const wnw = await getPeFigures('WNW', 5.25, source);
  expect(wnw).toMatchObject({ fiscalYear: 2025, peLoss: true, pe: null, peTtmMissing: true, ttmShareReview: true });
  expect(screenerPeValue(wnw)).toBeNull();
  expect(await getPeFigures('EST', 40, source)).toMatchObject({ pe: 20, annualEstimated: true, annualExplanation: expect.stringContaining('依淨利和股數推算') });
  expect(await getPeFigures('NONE', 40, source)).toMatchObject({ fiscalYear: 2025, pe: null, peLoss: false,
    annualExplanation: expect.stringContaining('缺少') });
  expect(await getPeFigures('SPLIT', 40, source)).toMatchObject({ pe: null, peLoss: false, annualShareReview: true });
  expect(await getPeFigures('EDGE', 100, source)).toMatchObject({ pe: null, peTtm: null, annualShareReview: true, ttmShareReview: true });
  expect(await getPeFigures('AAPL', 224.5, source)).toMatchObject({ pe: 25, peTtm: 25, annualEpsUsed: 8.98 });
});
