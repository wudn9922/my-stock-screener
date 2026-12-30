import { adjustedPrincipal } from '../src/holdings/principal';
import { expect, describe, it } from 'vitest';
import {
  createMexcFixture,
  MEXC_ACCOUNT,
  MEXC_USER,
  OTHER_USER,
  TEST_KEY,
  TEST_SECRET,
} from './fixtures/mexcHarness';
import {
  historyFixtures,
  historyRow,
  historyPath,
  fundingPath,
  ordersPath,
  orderId,
  dealPath,
  fillId,
} from './fixtures/mexc/history';
import { documentedFuturesResponses, positionsPath } from './fixtures/mexc/futures';
import { exchangeMetrics, totalForeignRealized } from '../src/holdings/mexcMetrics';
import { validateMexcState } from '../../supabase/functions/user-settings/mexcContract';
import { futuresJson, futuresAuth } from '../../supabase/functions/user-settings/mexcFutures';
import { holdingsObject } from '../../supabase/functions/user-settings/holdings';
import { historyPosition, readHistoryPage } from '../../supabase/functions/user-settings/mexcHistory';
const sync = {
  action: 'holdings.mexc.historySync',
  accountId: MEXC_ACCOUNT.id,
};
const list = {
  action: 'holdings.mexc.closed',
  accountId: MEXC_ACCOUNT.id,
  page: 0,
};
async function setup(extra: Record<string, unknown> = {}) {
  const f = createMexcFixture();
  f.setFutures({
    ...documentedFuturesResponses(),
    ...historyFixtures(),
    ...extra,
  });
  const request = f.handler();
  expect(
    (
      await request({
        action: 'holdings.mexc.connect',
        account: MEXC_ACCOUNT,
        apiKey: TEST_KEY,
        apiSecret: TEST_SECRET,
        readOnlyConfirmed: true,
        expectedRevision: null,
      })
    ).status,
  ).toBe(200);
  return { ...f, request };
}
describe('owner-scoped read-only MEXC history', () => {
  it('preserves the official position PnL (not its gross PnL minus fees again), matches the final closing fill, and de-duplicates two syncs', async () => {
    const f = await setup(),
      start = f.upstream.length;
    expect((await f.request(list)).body.data.realized).toBeNull();
    expect((await f.request(sync)).body.data).toMatchObject({
      realized: '0.2155',
      complete: true,
    });
    expect((await f.request(sync)).status).toBe(429);
    f.advance(300001);
    expect((await f.request(sync)).status).toBe(200);
    const page = (await f.request(list)).body.data;
    expect(page.rows).toHaveLength(1);
    expect(page.rows[0]).toMatchObject({
      id: '1027177055',
      entryPrice: '112449.5',
      exitPrice: '113572.3',
      realized: '0.2155',
      fees: '0.009',
      funding: '0',
      partial: false,
      closedAt: new Date(1757509216000).toISOString(),
    });
    const finish = f.calls.filter(
      (c) => c.name === 'atlas_mexc_history_action' && c.parameters.operation === 'finish',
    )[0]!;
    expect((finish.parameters.payload as { deals: unknown[] }).deals).toMatchObject([
      {
        id: fillId,
        orderId,
        positionId: '1027177055',
        profit: '0.2245',
        fee: '0.009',
      },
    ]);
    for (const c of f.upstream.slice(start)) {
      const url = new URL(c.url);
      expect(url.origin).toBe('https://api.mexc.com');
      expect(c.init?.method).toBe('GET');
      if (url.pathname.startsWith('/api/v1/private/')) {
        const headers = new Headers(c.init?.headers);
        const signed = await futuresAuth(
          { apiKey: TEST_KEY, apiSecret: TEST_SECRET },
          Number(headers.get('request-time')),
          Object.fromEntries(url.searchParams),
        );
        expect(signed.query).toBe(url.search.slice(1));
        expect(headers.get('signature')).toBe(signed.headers.Signature);
      }
    }
    expect(JSON.stringify(page)).not.toMatch(/test-mexc|credential|Signature/);
  });
  it('records positive closed volume from open positions once; its final cumulative result replaces (not adds to) earlier partial realized', async () => {
    const data = { ...documentedFuturesResponses(), ...historyFixtures() };
    const f = await setup({
      [historyPath]: [],
      [positionsPath]: [{ ...historyRow, state: 1, holdVol: 1, closeVol: 1, realised: 0.1 }],
    });
    expect((await f.request(sync)).body.data.realized).toBe('0.1');
    expect((await f.request(list)).body.data.rows).toEqual([]);
    f.setFutures(data);
    f.advance(300001);
    expect((await f.request(sync)).body.data.realized).toBe('0.2155');
    expect((await f.request(list)).body.data.rows).toHaveLength(1);
  });
  it('uses position-filtered funding and never attributes a different position’s order or substitutes updateTime', async () => {
    const f = await setup({
      [historyPath]: [{ ...historyRow, holdFee: null }],
      [ordersPath]: [{ symbol: historyRow.symbol, positionId: '999', side: 4, orderId }],
    });
    expect((await f.request(sync)).status).toBe(200);
    const row = (await f.request(list)).body.data.rows[0];
    expect(row.funding).toBe('-0.2564');
    expect(row.closedAt).toBeNull();
    const request = f.upstream.map((r) => new URL(r.url)).find((u) => u.pathname === fundingPath);
    expect(request?.searchParams.get('position_id')).toBe('1027177055');
    expect(f.upstream.some((r) => new URL(r.url).pathname === dealPath)).toBe(false);
  });
  it('refuses storage grant changes and another owner before committing rows', async () => {
    const f = await setup();
    f.grants.set(OTHER_USER, 'cloud');
    expect((await f.handler(OTHER_USER)(list)).status).toBe(409);
    expect((await f.handler(OTHER_USER)(sync)).status).toBe(409);
    f.onUpstream((p) => {
      if (p === historyPath) f.grants.set(MEXC_USER, 'device');
    });
    expect((await f.request(sync)).status).toBe(403);
    expect(
      f.calls.some((c) => c.name === 'atlas_mexc_history_action' && c.parameters.operation === 'finish'),
    ).toBe(false);
  });
});
it('cash and total use the two exchange wallets, even when spot cost review remains outstanding', () => {
  const c = validateMexcState({
    configured: true,
    retryAt: null,
    connections: [
      {
        accountId: MEXC_ACCOUNT.id,
        keyLast4: 'test',
        connectedAt: '2026-12-01T00:00:00Z',
        syncedAt: '2026-12-18T00:00:00Z',
        snapshotId: MEXC_ACCOUNT.id,
        holdingRevision: 0,
        needsReview: true,
        balances: [
          {
            asset: 'USDT',
            symbol: 'USDT/USDT',
            free: '95',
            locked: '5',
            quantity: '100',
          },
          {
            asset: 'BTC',
            symbol: 'BTC/USDT',
            free: '0.001',
            locked: '0',
            quantity: '0.001',
          },
        ],
        quotes: {
          'BTC/USDT': {
            price: '90000',
            previous: null,
            source: 'fixture',
            asOf: '2026-12-18T00:00:00Z',
          },
        },
      },
    ],
  }).connections[0]!;
  const f = {
    status: 'ok' as const,
    account: {
      available: '65',
      equity: '120',
      positionMargin: '50',
      unrealized: '5',
    },
    skippedPositions: 0,
    positions: [],
  };
  expect(
    exchangeMetrics('200', c, f, {
      history: { realized: '7', complete: true, syncedAt: c.syncedAt },
    }),
  ).toMatchObject({ cash: '165', total: '310', percent: '55', realized: '7' });
  // Money moved in or out after the principal was set is principal, not return.
  const at = (amount: string, day: string) => ({ id: '1', note: '存入', amount, at: `2026-12-${day}T00:00:00.000Z` });
  const account = { id: '1', name: 'MEXC', kind: 'crypto-exchange', broker: 'mexc', currency: 'USDT', principal: '200',
    principalSetAt: '2026-12-10T00:00:00.000Z', cashAdjustments: [at('99', '09'), at('60', '11'), at('-10', '12')] } as const;
  expect(adjustedPrincipal({ ...account, cashAdjustments: [...account.cashAdjustments] })).toBe('250');
  expect(adjustedPrincipal({ ...account, cashAdjustments: undefined, principal: undefined })).toBeUndefined();
  expect(exchangeMetrics(adjustedPrincipal({ ...account, cashAdjustments: [...account.cashAdjustments] }), c, f))
    .toMatchObject({ principal: '250', total: '310', percent: '24' });
  // One asset whose name cannot be stored: counted at its price instead of hiding the total.
  expect(exchangeMetrics('200', c, f, { skippedAssets: 2, skippedValue: { usdt: '10', unpriced: 1 } }))
    .toMatchObject({ total: '320', percent: '60', skipped: { usdt: '10', unpriced: 1 } });
  // A reopened page shows the last synced spot value at once, marked as pending until its own first sync.
  expect(exchangeMetrics('200', c, f, { skippedAssets: null })).toMatchObject({ cash: '165', total: '310', percent: '55', pending: true });
  expect(exchangeMetrics('200', c, f, { skippedAssets: 0 }).pending).toBeUndefined();
  // A server that does not report the value: no total rather than a wrong one.
  expect(exchangeMetrics('200', c, f, { skippedAssets: 1, skippedValue: null })).toMatchObject({ cash: '165', total: null });
  expect(exchangeMetrics('200', c, f, { retained: ['BTC/USDT'] })).toMatchObject({
    cash: '165',
    total: null,
  });
  expect(exchangeMetrics('200', c, { status: 'no-permission' })).toMatchObject({
    cash: null,
    total: null,
  });
});

it('resumes 7-day slices of long-held positions and resets an obsolete cursor when a new close arrives', async () => {
  const day = 86400000,
    end = historyRow.updateTime;
  const official = (qty: number) =>
    holdingsObject(
      futuresJson(
        JSON.stringify({
          ...historyRow,
          closeVol: qty,
          createTime: end - 90 * day,
        }),
      ),
    );
  const original = historyPosition(official(2))!;
  const queries: { path: string; query: Record<string, string> }[] = [];
  let updated = false;
  const read: Parameters<typeof readHistoryPage>[0] = async (path, _step, opts = {}) => {
    queries.push({ path, query: opts.query ?? {} });
    return {
      data: path === historyPath ? [official(updated ? 3 : 2)] : [],
      status: 200,
    };
  };
  const cursor = {
    row: original,
    page: 2,
    offset: 0,
    windowEnd: end - 14 * day,
  };
  let res = await readHistoryPage(read, 2, end, true, cursor);
  expect(res.progress).toMatchObject({
    id: original.id,
    page: 1,
    windowEnd: end - 21 * day,
    again: true,
  });
  expect(queries.find((p) => p.path === ordersPath)?.query).toMatchObject({
    page_num: '2',
    start_time: String(end - 21 * day + 1),
    end_time: String(end - 14 * day),
  });
  // A one-sided range counts as more than 90 days: MEXC answers 6003 and nothing is ever synced.
  expect(queries.filter((p) => p.path === historyPath).map((q) => q.query)).toEqual([
    { page_num: '2', page_size: '20' },
    { page_num: '1', page_size: '20' },
  ]);
  updated = true;
  queries.length = 0;
  res = await readHistoryPage(read, 1, end, true, cursor);
  expect(queries.find((q) => q.path === ordersPath)?.query).toMatchObject({
    page_num: '1',
    end_time: String(end),
  });
  expect(res.rows[0]?.quantity).toBe('3');
  expect(res.progress).toMatchObject({ page: 1, windowEnd: end - 7 * day });
});

it('commits verified positions despite a slow optional source; it does not claim open or close evidence', async () => {
  const aborter = new AbortController(),
    core = holdingsObject(futuresJson(JSON.stringify(historyRow)));
  const requests: string[] = [];
  const reader: Parameters<typeof readHistoryPage>[0] = async (path) => {
    requests.push(path);
    if (path === historyPath) return { data: [core], status: 200 };
    aborter.signal.throwIfAborted();
    if (path === positionsPath)
      await new Promise<void>((_, reject) =>
        setTimeout(() => {
          aborter.abort();
          reject(new Error('source timed out'));
        }, 1),
      );
    return { data: [], status: 200 };
  };
  const result = await readHistoryPage(reader, 1, historyRow.updateTime, true);
  expect(result.openCovered).toBe(false);
  expect(result.rows).toMatchObject([{ realized: '0.2155', closedAt: null }]);
  expect(requests).toContain(ordersPath);
});

it('does not treat a partial funding page as a complete amount', async () => {
  const v = holdingsObject(futuresJson(JSON.stringify({ ...historyRow, holdFee: null })));
  const calls: string[] = [];
  const read: Parameters<typeof readHistoryPage>[0] = async (path, _step, opts = {}) => {
    if (path !== fundingPath) return { data: path === historyPath ? [v] : [], status: 200 };
    const page = opts.query!.page_num!;
    calls.push(page);
    return {
      status: 200,
      data: {
        currentPage: page,
        totalPage: '2',
        resultList: [
          {
            id: page,
            symbol: 'BTC_USDT',
            positionType: '1',
            funding: page === '1' ? '1.25' : '-0.25',
          },
        ],
      },
    };
  };
  const res = await readHistoryPage(read, 1, historyRow.updateTime, false);
  expect(calls).toEqual(['1', '2']);
  expect(res.rows[0]?.funding).toBe('1');
});

it('includes other USD and USDT account ledgers once, converts by observed FX and keeps unknown groups unknown', () => {
  expect(totalForeignRealized('0.995', '10', { realized: '-2' }, { realized: '15' })).toBe('22.96');
  expect(totalForeignRealized('1.001', '10', undefined, { realized: null })).toBeNull();
  expect(totalForeignRealized(null, '10')).toBeNull();
});

it('preserves a signed exchange fee rebate without applying it to realized PnL a second time', () => {
  const row = historyPosition(
    holdingsObject(futuresJson(JSON.stringify({ ...historyRow, totalFee: -0.01 }))),
  );
  expect(row).toMatchObject({ fees: '-0.01', realized: '0.2155' });
});

it('uses View Order Details alone for historical and open position PnL, never asks for extra privileges', async () => {
  const f = await setup({
    [historyPath]: [],
    [positionsPath]: [{ ...historyRow, state: 1, holdVol: 1, closeVol: 1, realised: 0.1 }],
  });
  f.setReadPermissions('SPOT_ACCOUNT_READ,CONTRACT_DEAL_READ');
  expect((await f.request(sync)).body.data).toMatchObject({ realized: '0.1', complete: true });
  f.advance(300001);
  f.setReadPermissions('SPOT_ACCOUNT_READ,CONTRACT_ACCOUNT_READ');
  expect((await f.request(sync)).status).toBe(403);
});
