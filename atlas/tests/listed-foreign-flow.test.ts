import { afterEach, expect, it, vi } from 'vitest';
import { accessState } from '../src/auth/access';
import { loadListedFlow, listedFlowDenied } from '../src/market-data/listedForeignFlow';
import { marketProxyAccess, MarketLoginRequiredError } from '../src/market-data/marketProxyAccess';

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllEnvs(); });

function activeSession(initialEpoch: number) {
  vi.stubEnv('VITE_MARKET_PROXY_URL', 'https://edge.test/functions/v1/market-chart');
  const initial = accessState.getSnapshot();
  const account = { epoch: initialEpoch };
  vi.spyOn(accessState, 'getSnapshot').mockImplementation(() => ({ ...initial, epoch: account.epoch }));
  vi.spyOn(marketProxyAccess, 'canRequest').mockReturnValue(true);
  return { account, request: vi.spyOn(marketProxyAccess, 'fetch'), signal: new AbortController().signal };
}

it('asks again after an expired token was renewed within the same session', async () => {
  const { account, request, signal } = activeSession(401);
  request.mockRejectedValueOnce(new MarketLoginRequiredError());
  expect(await loadListedFlow('2330.TW', account.epoch, signal)).toBe('denied');
  expect(listedFlowDenied(account.epoch)).toBe(false);
  request.mockResolvedValueOnce(Response.json({ symbol: '2330.TW', status: 'empty' }));
  expect(await loadListedFlow('2330.TW', account.epoch, signal)).toMatchObject({ status: 'empty' });
});

it('reuses a 403 denial, not an account grant or the private rows', async () => {
  const status = 403;
  const { account, request, signal } = activeSession(status);
  request.mockResolvedValueOnce(new Response(null, { status }));
  expect(await loadListedFlow('2330.TW', status, signal)).toBe('denied');
  expect(await loadListedFlow('2317.TW', status, signal)).toBe('denied');
  expect(request).toHaveBeenCalledTimes(1);
  account.epoch++;
  const result = { symbol: '2454.TW', status: 'empty' };
  request.mockResolvedValueOnce(Response.json(result));
  expect(await loadListedFlow(result.symbol, account.epoch, signal)).toEqual(result);
  expect(request).toHaveBeenCalledTimes(2);
  expect(request.mock.lastCall?.[2]).toMatchObject({ cache: 'no-store', credentials: 'omit', redirect: 'error' });
});

it.each([200, 403])('a late %i from the previous account neither leaks rows nor denies the new epoch', async status => {
  const { account, request, signal } = activeSession(1000 + status);
  let resolve!: (value: Response) => void;
  request.mockReturnValueOnce(new Promise<Response>(r => { resolve = r; }));
  const late = loadListedFlow('2330.TW', account.epoch, signal);
  account.epoch++;
  resolve(Response.json({ symbol: '2330.TW', status: 'ok', flow: [{ date: '2026-12-01', net: 777 }], holdings: [] }, { status }));
  expect(await late).toBe(status === 403 ? 'denied' : null);
  expect(listedFlowDenied(account.epoch)).toBe(false);
  request.mockResolvedValueOnce(Response.json({ symbol: '2330.TW', status: 'empty' }));
  expect(await loadListedFlow('2330.TW', account.epoch, signal)).toEqual({ symbol: '2330.TW', status: 'empty' });
});

it('does not remember a 503 as an entitlement decision', async () => {
  const { account, request, signal } = activeSession(503);
  request.mockResolvedValueOnce(new Response(null, { status: 503 }));
  expect(await loadListedFlow('2330.TW', account.epoch, signal)).toBeNull();
  expect(listedFlowDenied(account.epoch)).toBe(false);
  request.mockResolvedValueOnce(Response.json({ symbol: '2330.TW', status: 'empty' }));
  expect(await loadListedFlow('2330.TW', account.epoch, signal)).toMatchObject({ status: 'empty' });
});
