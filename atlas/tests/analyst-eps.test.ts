import { afterEach, describe, expect, it, vi } from 'vitest';
import { accessState } from '../src/auth/access';
import { marketProxyAccess } from '../src/market-data/marketProxyAccess';
import { analystEpsNext, analystEpsRows, loadAnalystEps } from '../src/report/analystEps';
import { issuerEpsFor } from '../src/report/issuerEps';

const amd = {
  symbol: 'AMD',
  quarters: [{ end: '2026-06-30', actual: 1.66, estimate: 1.61 }, { end: '2026-09-30', actual: 2.09, estimate: 1.9 }],
  next: [{ period: '+1y', end: '2027-12-31', estimate: 17.65, analysts: 49 }, { period: '0q', end: '2026-12-31', estimate: 2.94, analysts: null }],
};

describe('analyst EPS', () => {
  it('sets each quarter next to the filed one that ends near it, newest first', () => {
    const rows = analystEpsRows(amd, [{ end: '2026-06-27', eps: 1.38 }, { end: '2026-09-26', eps: 1.46 }]);
    expect(rows.map(({ end, actual, filed }) => [end, actual, filed])).toEqual([['2026-09-30', 2.09, 1.46], ['2026-06-30', 1.66, 1.38]]);
    expect(rows[0]!.surprise).toBeCloseTo(10);
  });
  it('leaves the filed EPS blank when no quarter or more than one is near', () => {
    expect(analystEpsRows(amd, [{ end: '2026-03-28', eps: 1 }]).every((row) => row.filed === null)).toBe(true);
    expect(analystEpsRows(amd, [{ end: '2026-09-26', eps: 1 }, { end: '2026-10-03', eps: 2 }])[0]!.filed).toBeNull();
  });
  it('counts a smaller loss as better than expected and does not divide by almost nothing', () => {
    const rows = (actual: number, estimate: number) => analystEpsRows({ quarters: [{ end: '2026-09-30', actual, estimate }] }, []);
    expect(rows(-0.5, -1)[0]!.surprise).toBeCloseTo(50);
    expect(rows(0.05, 0.01)[0]!.surprise).toBeNull();
  });
  it('adds the company\'s own figures only for quarters the analysts\' source does not have', () => {
    const issuer = [{ end: '2025-12-27', actual: 1.53 }, { end: '2026-06-27', actual: 1.7 }];
    const rows = analystEpsRows(amd, [{ end: '2025-12-27', eps: 0.92 }], issuer);
    expect(rows.map(({ end, actual, estimate, filed }) => [end, actual, estimate, filed]))
      .toEqual([['2026-09-30', 2.09, 1.9, null], ['2026-06-30', 1.66, 1.61, null], ['2025-12-27', 1.53, null, 0.92]]);
    expect(analystEpsRows({ quarters: [] }, [], issuer).map((row) => row.actual)).toEqual([1.7, 1.53]);
  });
  it('reads one company of the public file and nothing from a malformed one', () => {
    const file = { version: 1, stocks: { AMD: [['2026-09-26', 2.09]] } };
    expect(issuerEpsFor(file, 'AMD')).toEqual([{ end: '2026-09-26', actual: 2.09 }]);
    expect(issuerEpsFor(file, 'toString')).toEqual([]);
    expect(issuerEpsFor({ ...file, stocks: { AMD: [['2026-09-26', null]] } }, 'AMD')).toEqual([]);
    expect(issuerEpsFor(null, 'AMD')).toEqual([]);
  });
  it('orders the estimates', () => {
    expect(analystEpsNext(amd).map((item) => item.label)).toEqual(['下次公布', '下年度']);
  });
});

describe('loading analyst EPS', () => {
  afterEach(() => { vi.restoreAllMocks(); vi.unstubAllEnvs(); });
  function signedIn(epoch: number) {
    vi.stubEnv('VITE_MARKET_PROXY_URL', 'https://edge.test/functions/v1/market-chart');
    const initial = accessState.getSnapshot(), account = { epoch };
    vi.spyOn(accessState, 'getSnapshot').mockImplementation(() => ({ ...initial, epoch: account.epoch }));
    const may = vi.spyOn(marketProxyAccess, 'canRequest').mockReturnValue(true);
    return { account, may, request: vi.spyOn(marketProxyAccess, 'fetch'), signal: new AbortController().signal };
  }

  it('asks the proxy without any cache, and never as a visitor', async () => {
    const { account, may, request, signal } = signedIn(7001);
    request.mockResolvedValueOnce(Response.json(amd));
    expect(await loadAnalystEps('AMD', account.epoch, signal)).toEqual(amd);
    expect(request.mock.lastCall?.[1]).toBe('https://edge.test/functions/v1/market-chart?analystEps=AMD');
    expect(request.mock.lastCall?.[2]).toMatchObject({ cache: 'no-store', credentials: 'omit' });
    may.mockReturnValue(false);
    expect(await loadAnalystEps('AMD', account.epoch, signal)).toBeNull();
    expect(request).toHaveBeenCalledTimes(1);
  });
  it('asks a refused account once, and the next account again', async () => {
    const { account, request, signal } = signedIn(7101);
    request.mockResolvedValueOnce(new Response(null, { status: 403 }));
    expect(await loadAnalystEps('AMD', account.epoch, signal)).toBeNull();
    expect(await loadAnalystEps('CRM', account.epoch, signal)).toBeNull();
    expect(request).toHaveBeenCalledTimes(1);
    account.epoch++;
    request.mockResolvedValueOnce(Response.json(amd));
    expect(await loadAnalystEps('AMD', account.epoch, signal)).toEqual(amd);
  });
  it('drops an answer that arrives after the account changed, another company, and a malformed one', async () => {
    const { account, request, signal } = signedIn(7201);
    request.mockImplementationOnce(() => { account.epoch++; return Promise.resolve(Response.json(amd)); });
    expect(await loadAnalystEps('AMD', 7201, signal)).toBeNull();
    for (const body of [{ ...amd, symbol: 'CRM' }, { symbol: 'AMD', quarters: 'x', next: [] }]) {
      request.mockResolvedValueOnce(Response.json(body));
      expect(await loadAnalystEps('AMD', account.epoch, signal)).toBeNull();
    }
    request.mockResolvedValueOnce(new Response(null, { status: 503 }));
    expect(await loadAnalystEps('AMD', account.epoch, signal)).toBeNull();
    request.mockResolvedValueOnce(Response.json(amd));
    expect(await loadAnalystEps('AMD', account.epoch, signal)).toEqual(amd);
  });
});
