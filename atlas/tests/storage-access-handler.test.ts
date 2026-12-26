import * as breakoutLine from '../../supabase/functions/user-settings/breakoutLine';
import { WebPushError } from '../../supabase/functions/user-settings/webPush';
import * as accountSearch from '../../supabase/functions/user-settings/adminAccountSearch';
import * as accountIdentity from '../../supabase/functions/_shared/accountIdentity';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { transformSync } from 'esbuild';
import { describe, expect, it } from 'vitest';
import * as policy from '../../supabase/functions/_shared/storageAccess';
import { readBoundedPages } from '../../supabase/functions/_shared/readBoundedPages';
import * as watchlists from '../../supabase/functions/user-settings/watchlists';
import * as lineHandoff from '../../supabase/functions/_shared/lineLoginHandoff';
import * as deviceSession from '../../supabase/functions/_shared/deviceSession';
import * as lineIdToken from '../../supabase/functions/_shared/lineIdToken';
import * as holdings from '../../supabase/functions/user-settings/holdings';
import { handleTradeReview } from '../../supabase/functions/user-settings/tradeReview';
import { AI_REVIEW, reviewInput } from './fixtures/tradeReview';

const OWNER = policy.DEFAULT_ADMIN_LINE_ID;
const A = 'U11111111111111111111111111111111';
const B = 'U22222222222222222222222222222222';
const AUTH_USER = '33333333-3333-4333-8333-333333333333';
const EMAIL_KEY = 'E' + AUTH_USER.replaceAll('-', '');
const SEARCH_EMAIL = 'storage-search@example.invalid';
const REVISION = '2026-10-23T08:00:00.000Z';
type Row = Record<string, unknown>;
type DbError = { code?: string; message?: string };
type Result = { data: Row | Row[] | null; error: DbError | null; count?: number };
const grant = (user: string, mode: policy.StorageMode) => ({ line_user_id: user, storage_mode: mode, label: '', updated_at: REVISION });
const holdingAccount: holdings.HoldingAccount = { id: '11111111-1111-4111-8111-111111111111', name: 'Private test', kind: 'tw-broker', currency: 'TWD', broker: 'kgi' };
const holdingRow: holdings.Holding = { id: '22222222-2222-4222-8222-222222222222', accountId: holdingAccount.id, symbol: '2330.TW', market: 'TW', quantity: '1357.25', averageCost: '812.5', costCurrency: 'TWD', source: 'import', updatedAt: REVISION };

/** A small relational fake: execute the actual deployed handler, including the shared policy helper. */
function database(seed: Record<string, Row[]> = {}, policyError: DbError | null = null) {
  const rows: Record<string, Row[]> = structuredClone({ atlas_storage_access: [], groups: [], stocks: [], atlas_watchlists: [], chart_drawings: [], index_configs: [], ...seed });
  const calls: { table: string; operation: string; filters: [string, unknown][] }[] = [];
  const selects: { table: string; columns: string }[] = [];
  const pageReads: { table: string; order: string; limit: number; after?: string }[] = [];
  const failedPages = new Set<string>();
  const rpcCalls: { name: string; parameters: Row }[] = [];
  // Hash → owner, as public.atlas_device_session keeps it (no raw tokens).
  const deviceSessions = new Map<string, string>();
  const portfolios = new Map<string, holdings.HoldingsDocument>();
  const db = {
    auth: { getUser: async (token: string) => ({
      data: { user: token === 'verified-email-fixture'
        ? { id: AUTH_USER, email: SEARCH_EMAIL, email_confirmed_at: REVISION }
        : null },
      error: null,
    }) },
    rpc: async (name: string, parameters: Row): Promise<{ data: unknown; error: DbError | null }> => {
      rpcCalls.push({ name, parameters });
      if (name === 'atlas_admin_find_accounts') {
        const term = String(parameters.search_text).toLowerCase();
        const match = term === SEARCH_EMAIL || term === EMAIL_KEY.toLowerCase();
        return { data: match ? [{ account_key: EMAIL_KEY, email: SEARCH_EMAIL }] : [], error: null };
      }
      if (name === 'atlas_holdings_action') {
        const owner = String(parameters.owner_id), operation = parameters.operation;
        const document: holdings.HoldingsDocument = structuredClone(portfolios.get(owner) ?? { version: 1, accounts: [] });
        const payload = parameters.payload as Row;
        const account = operation === 'replaceAccount' ? holdings.validateHoldingAccount(payload.account) : null;
        const accountId = account?.id ?? payload.accountId;
        const current = document.accounts.find(entry => entry.account.id === accountId);
        const result = (status: string) => ({ data: { status, document }, error: null });
        if (operation !== 'list') {
          if ((current?.revision ?? null) !== parameters.expected_revision || (!current && operation !== 'replaceAccount')) return result('conflict');
          if (account) {
            if (!current && document.accounts.length >= holdings.HOLDINGS_LIMITS.accounts) return result('limit');
            if (account.principal === undefined && current?.account.principal !== undefined) account.principal = current.account.principal;
            const next = holdings.validateAccountState({ account, holdings: payload.holdings, revision: (current?.revision ?? 0) + 1 });
            document.accounts = [...document.accounts.filter(entry => entry.account.id !== accountId), next];
          } else if (current) {
            if (operation === 'setPrincipal') {
              if (payload.principal === null) delete current.account.principal;
              else current.account.principal = holdings.holdingDecimal(payload.principal);
            } else if (operation === 'upsert') {
              const next = holdings.validateHolding(payload.holding, current.account);
              current.holdings = [...current.holdings.filter(item => item.id !== next.id), next];
            } else if (operation === 'delete') current.holdings = current.holdings.filter(item => item.id !== payload.holdingId);
            else if (operation === 'deleteAccount') document.accounts = document.accounts.filter(entry => entry.account.id !== accountId);
            current.revision++;
          }
          if (document.accounts.some(entry => entry.holdings.length > holdings.HOLDINGS_LIMITS.perAccount) || document.accounts.reduce((sum, entry) => sum + entry.holdings.length, 0) > holdings.HOLDINGS_LIMITS.total) return result('limit');
          portfolios.set(owner, document);
        }
        return result('ok');
      }
      if (name === 'atlas_device_session') {
        const hash = String(parameters.session_hash);
        if (parameters.operation === 'create') { deviceSessions.set(hash, String(parameters.line_user_id)); return { data: { status: 'created', expiresAt: '2027-01-25T00:00:00Z' }, error: null }; }
        if (parameters.operation === 'revoke') { deviceSessions.delete(hash); return { data: { status: 'revoked' }, error: null }; }
        const owner = deviceSessions.get(hash);
        return { data: owner ? { status: 'active', userId: owner } : { status: 'missing' }, error: null };
      }
      return { data: { status: 'pending', expiresAt: new Date(Date.now() + 120000).toISOString() }, error: null };
    },
    from(table: string) {
      const entry = { table, operation: 'read', filters: [] as [string, unknown][] };
      calls.push(entry);
      const predicates: ((row: Row) => boolean)[] = [];
      let head = false, single = false, limit = Infinity;
      let value: Row = {}, order: string | undefined, after: string | undefined;
      const query = {
        select: (columns: string, options?: { head?: boolean }) => { selects.push({ table, columns }); head = options?.head ?? false; return query; },
        eq: (key: string, expected: unknown) => { entry.filters.push([key, expected]); predicates.push(row => row[key] === expected); return query; },
        neq: (key: string, expected: unknown) => { predicates.push(row => row[key] !== expected); return query; },
        gt: (key: string, expected: string) => {
          after = expected;
          predicates.push(row => String(row[key]) > expected);
          return query;
        },
        order: (key: string) => { order = key; return query; },
        limit: (count: number) => { limit = count; return query; },
        maybeSingle: () => { single = true; return query; },
        single: () => { single = true; return query; },
        insert: (next: Row) => { entry.operation = 'insert'; value = next; return query; },
        upsert: (next: Row) => { entry.operation = 'upsert'; value = next; return query; },
        update: (next: Row) => { entry.operation = 'update'; value = next; return query; },
        delete: () => { entry.operation = 'delete'; return query; },
        then: (resolve: (result: Result) => unknown) => {
          if (table === policy.STORAGE_ACCESS_TABLE && policyError) return Promise.resolve(resolve({ data: null, error: policyError }));
          if (entry.operation === 'read' && order && Number.isFinite(limit)) {
            pageReads.push({ table, order, limit, after });
            if (failedPages.has(table + ':' + after))
              return Promise.resolve(resolve({ data: null, error: { code: '08006' } }));
          }
          const records = rows[table as keyof typeof rows];
          if (!records) throw new Error(`Unexpected table ${table}`);
          let matched = records.filter(row => predicates.every(predicate => predicate(row)));
          if (entry.operation === 'insert' || entry.operation === 'upsert') {
            const record = { id: records.length + 1, updated_at: '2026-10-23T09:00:00.000Z', ...value };
            records.push(record); matched = [record];
          } else if (entry.operation === 'update') {
            matched.forEach(row => Object.assign(row, value, { updated_at: '2026-10-23T09:00:00.000Z' }));
          } else if (entry.operation === 'delete') {
            matched.forEach(row => records.splice(records.indexOf(row), 1));
          }
          if (order && Number.isFinite(limit)) {
            const field = order;
            matched.sort((left, right) => String(left[field]) < String(right[field]) ? -1 : Number(String(left[field]) !== String(right[field])));
          }
          return Promise.resolve(resolve({ data: head ? null : single ? (matched[0] ?? null) : structuredClone(matched.slice(0, Math.min(limit, 1000))), error: null, count: matched.length }));
        },
      };
      return query;
    },
  };
  return { db, rows, calls, selects, pageReads, failedPages, rpcCalls, deviceSessions, portfolios };
}

function handler(kind: 'user-settings' | 'chart-drawings', user = A, seed: Record<string, Row[]> = {}, policyError: DbError | null = null, verified = true, monitorOwner?: string,
  ai?: (url: string, init: RequestInit) => Response) {
  const fixture = database(seed, policyError);
  const lineVerifications: string[] = [];
  const errorLogs: unknown[][] = [];
  let serve!: (request: Request) => Promise<Response>;
  const source = readFileSync(new URL(`../../supabase/functions/${kind}/index.ts`, import.meta.url), 'utf8').replace(/^import .*;\r?\n/gm, '');
  runInNewContext(transformSync(source, { loader: 'ts', target: 'es2022', format: 'cjs' }).code, {
    ...policy, ...watchlists, ...lineHandoff, ...accountIdentity, ...accountSearch, ...deviceSession, ...lineIdToken, ...holdings,
    ...breakoutLine, readBoundedPages, WebPushError, handleTradeReview: (...args: Parameters<typeof handleTradeReview>) => handleTradeReview(args[0], args[1], args[2],
      (name) => ai && args[3](name), async (url, init) => ai!(String(url), init!)),
    Deno: { env: { get: (key: string) => key === 'ADMIN_LINE_USER_ID' ? OWNER : key === 'ATLAS_BREAKOUT_MONITOR_OWNER' ? monitorOwner : key === 'ATLAS_FIXED_PARAMETERS_ENABLED' ? '1' : 'offline-test-only' }, serve: (callback: typeof serve) => { serve = callback; } },
    createClient: () => fixture.db,
    fetch: async (_url: string, init: RequestInit) => {
      lineVerifications.push(new URLSearchParams(String(init.body)).get('id_token') ?? '');
      return new Response(JSON.stringify(verified ? { sub: user } : { error: 'invalid_token' }), { status: verified ? 200 : 401 });
    },
    Request, Response, URLSearchParams, TextEncoder, crypto, btoa, console: { error: (...args: unknown[]) => { errorLogs.push(args); } },
  });
  return {
    ...fixture,
    lineVerifications,
    errorLogs,
    async request(body: Row, headers: HeadersInit = { 'cf-connecting-ip': '203.0.113.21' }) {
      const response = await serve(new Request('https://offline.invalid/', { method: 'POST', headers, body: JSON.stringify({ idToken: 'verified-by-fixture', ...body }) }));
      return { status: response.status, body: await response.json(), cacheControl: response.headers.get('Cache-Control') };
    },
  };
}

describe('holdings.review request handler', () => {
  const body = { action: 'holdings.review', review: reviewInput() };
  it('answers the owner without caching or logging, and enforces the cooldown', async () => {
    const urls: string[] = [];
    const fixture = handler('user-settings', OWNER, {}, null, true, undefined, (url) => {
      urls.push(url);
      return Response.json({ candidates: [{ finishReason: 'STOP', content: { parts: [{ text: JSON.stringify(AI_REVIEW) }] } }] });
    });
    const answer = await fixture.request(body);
    expect(answer).toEqual({ status: 200, cacheControl: 'no-store', body: { ok: true, data: { provider: 'gemini', review: AI_REVIEW } } });
    expect(await fixture.request(body)).toMatchObject({ status: 429, cacheControl: 'no-store' });
    expect(urls).toHaveLength(1);
    expect(fixture.errorLogs).toEqual([]);
    expect(fixture.rpcCalls).toEqual([]);
  });
  it('refuses another cloud account and an ungranted one before any provider call', async () => {
    const never = () => { throw new Error('provider must not be called'); };
    const cloud = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] }, null, true, undefined, never);
    expect(await cloud.request(body)).toMatchObject({ status: 403, body: { ok: false, error: 'AI 檢討僅限管理員使用。' } });
    expect((await handler('user-settings', A, {}, null, true, undefined, never).request(body)).status).toBe(403);
  });
  it('says clearly when no AI key is configured', async () => {
    expect(await handler('user-settings', OWNER).request(body)).toMatchObject({ status: 503, cacheControl: 'no-store',
      body: { ok: false, error: 'AI 尚未設定，統計仍可正常使用。' } });
  });
});

describe('holdings actual request handler', () => {
  const create = { action: 'holdings.replaceAccount', account: holdingAccount, holdings: [holdingRow], expectedRevision: null };
  it('validates, reads, preserves, changes and clears principal through the actual handler', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] });
    for (const principal of [0, null, '0', '-1', '1e3', '0.1234567890123456789']) {
      expect((await fixture.request({ ...create, account: { ...holdingAccount, principal } })).status).toBe(400);
    }
    expect(fixture.rpcCalls).toHaveLength(0);
    expect((await fixture.request({ ...create, account: { ...holdingAccount, principal: '1234.567' } })).status).toBe(200);
    const read = async () => (await fixture.request({ action: 'holdings.list' })).body.data.accounts[0].account;
    expect((await read()).principal).toBe('1234.567');
    expect((await fixture.request({ ...create, expectedRevision: 1 })).status).toBe(200);
    expect((await read()).principal).toBe('1234.567');
    expect((await fixture.request({ action: 'holdings.upsert', holding: { ...holdingRow, quantity: '2' }, expectedRevision: 2 })).status).toBe(200);
    expect((await read()).principal).toBe('1234.567');
    expect((await fixture.request({ action: 'holdings.delete', accountId: holdingAccount.id, holdingId: holdingRow.id, expectedRevision: 3 })).status).toBe(200);
    expect((await read()).principal).toBe('1234.567');
    const set = { action: 'holdings.setPrincipal', accountId: holdingAccount.id, expectedRevision: 4 };
    expect((await fixture.request({ ...set, principal: '0' })).status).toBe(400);
    expect((await fixture.request({ ...set, principal: '9000', expectedRevision: 3 })).status).toBe(409);
    expect((await fixture.request({ ...set, principal: '9000' })).status).toBe(200);
    expect((await read()).principal).toBe('9000');
    expect((await fixture.request({ ...set, expectedRevision: 5, principal: null })).status).toBe(200);
    expect(await read()).not.toHaveProperty('principal');
  });
  it('scopes every action to the verified owner, ignoring forged ownership, and replaces rather than appends', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] });
    fixture.portfolios.set(B, { version: 1, accounts: [{ account: { ...holdingAccount, name: 'B only' }, holdings: [holdingRow], revision: 1 }] });
    expect((await fixture.request({ ...create, owner_id: B, userId: B, line_user_id: B })).status).toBe(200);
    expect(fixture.rpcCalls.at(-1)!.parameters.owner_id).toBe(A);
    expect(fixture.portfolios.get(B)!.accounts[0]!.account.name).toBe('B only');
    const result = await fixture.request({ ...create, expectedRevision: 1, holdings: [{ ...holdingRow, quantity: '2000' }] });
    expect(result.body.data.accounts[0].holdings).toHaveLength(1);
    expect(result.body.data.accounts[0].holdings[0].quantity).toBe('2000');
    expect((await fixture.request({ ...create, expectedRevision: 1 })).status).toBe(409);
    const listing = await fixture.request({ action: 'holdings.list', userId: B });
    expect(listing.body.data.accounts[0].account.name).toBe('Private test');
    expect(fixture.errorLogs).toEqual([]);
  });
  it('does not use another owner account, and covers authorized upsert/delete/clear', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] });
    fixture.portfolios.set(B, { version: 1, accounts: [{ account: holdingAccount, holdings: [holdingRow], revision: 1 }] });
    expect((await fixture.request({ action: 'holdings.deleteAccount', accountId: holdingAccount.id, expectedRevision: 1 })).status).toBe(409);
    await fixture.request(create);
    expect((await fixture.request({ action: 'holdings.upsert', holding: { ...holdingRow, quantity: '2' }, expectedRevision: 1 })).status).toBe(200);
    expect((await fixture.request({ action: 'holdings.delete', accountId: holdingAccount.id, holdingId: holdingRow.id, expectedRevision: 2 })).body.data.accounts[0].holdings).toEqual([]);
    expect((await fixture.request({ ...create, holdings: [], expectedRevision: 3 })).status).toBe(200);
    expect((await fixture.request({ action: 'holdings.deleteAccount', accountId: holdingAccount.id, expectedRevision: 4 })).body.data.accounts).toEqual([]);
    expect(fixture.portfolios.get(B)!.accounts[0]!.holdings).toHaveLength(1);
  });
  it('validates row limits before the RPC, and handles the per-owner transactional limit', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] });
    expect((await fixture.request({ ...create, holdings: Array.from({ length: 1001 }, () => holdingRow) })).status).toBe(400);
    expect(fixture.rpcCalls).toHaveLength(0);
    const accounts = Array.from({ length: 30 }, (_, index) => ({ account: { ...holdingAccount, id: `33333333-3333-4333-8333-${String(index).padStart(12, '0')}` }, holdings: [], revision: 1 }));
    fixture.portfolios.set(A, { version: 1, accounts });
    expect((await fixture.request(create)).status).toBe(400);
    expect(fixture.portfolios.get(A)!.accounts).toHaveLength(30);
  });
  it('suppresses private database error details and never logs request contents', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] });
    fixture.db.rpc = async () => ({ data: null, error: { code: '23505', message: 'private quantity 1357.25 / cost 812.5' } });
    const response = await fixture.request(create);
    expect(response.status).toBe(503);
    expect(JSON.stringify(response.body)).not.toMatch(/1357|812|Private/);
    expect(fixture.errorLogs).toEqual([]);
  });
  it('keeps the total owner limit across accounts and re-checks cloud permission after a successful request', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] });
    const existing = [0, 1].map(index => {
      const account = { ...holdingAccount, id: `33333333-3333-4333-8333-${String(index).padStart(12, '0')}` };
      return { account, revision: 1, holdings: Array.from({ length: 1000 }, (_, i) => ({ ...holdingRow, accountId: account.id, id: `44444444-4444-4444-8444-${String(i).padStart(12, '0')}`, symbol: `${7000 + i}.TW` })) };
    });
    fixture.portfolios.set(A, { version: 1, accounts: existing });
    expect((await fixture.request(create)).status).toBe(400);
    expect(fixture.portfolios.get(A)!.accounts).toHaveLength(2);
    expect((await fixture.request({ action: 'holdings.list' })).status).toBe(200);
    const count = fixture.rpcCalls.length;
    fixture.rows.atlas_storage_access[0].storage_mode = 'device';
    expect((await fixture.request({ action: 'holdings.list' })).status).toBe(403);
    expect(fixture.rpcCalls).toHaveLength(count);
  });
  it('fails safely when schema/RPC is not deployed', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] });
    fixture.db.rpc = async () => ({ data: null, error: { code: 'PGRST202' } });
    expect((await fixture.request({ action: 'holdings.list' })).body.error).toContain('尚未啟用');
  });
});

describe('storage authorization is enforced by deployed private-data handlers', () => {
  it('does not accept caller-supplied forwarding headers as a network binding', async () => {
    const fixture = handler('user-settings');
    const result = await fixture.request({ action: 'line.login.begin', intentId: '12345678-1234-4234-8234-123456789abc',
      readSecret: 'r'.repeat(43), writeSecret: 'w'.repeat(43) }, { 'x-forwarded-for': '203.0.113.21', 'x-real-ip': '203.0.113.21' });
    expect(result.status).toBe(403); expect(result.body.error).toContain('同一個網路');
    expect(fixture.rpcCalls).toEqual([]); expect(fixture.calls).toEqual([]);
  });
  it.each(['begin', 'poll', 'cancel'])('allows only proof-bound login %s without a LINE identity or personal-table access', async operation => {
    const fixture = handler('user-settings', A, {}, null, false);
    const result = await fixture.request({ action: `line.login.${operation}`, idToken: undefined,
      intentId: '12345678-1234-4234-8234-123456789abc', readSecret: 'r'.repeat(43), writeSecret: 'w'.repeat(43) });
    expect(result.status).toBe(200);
    expect(fixture.rpcCalls).toHaveLength(1);
    expect(fixture.calls).toEqual([]);
  });
  it('verifies the completing LINE account and rejects invalid proofs before creating private login data', async () => {
    const fixture = handler('user-settings', A, {}, null, false);
    const invalidToken = await fixture.request({ action: 'line.login.complete', confirmed: true, intentId: '12345678-1234-4234-8234-123456789abc', writeSecret: 'w'.repeat(43) });
    expect(invalidToken.status).toBe(401);
    const invalidProof = await fixture.request({ action: 'line.login.begin', idToken: undefined, intentId: '12345678-1234-4234-8234-123456789abc', readSecret: 'bad', writeSecret: 'w'.repeat(43) });
    expect(invalidProof.status).toBe(400);
    expect(fixture.rpcCalls).toEqual([]);
    expect(fixture.calls).toEqual([]);
  });
  it('loads only the requested cloud watchlist and only version metadata for delete recovery', async () => {
    const id = '11111111-1111-4111-8111-111111111111';
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')],
      atlas_watchlists: [{ id, line_user_id: A, definition: {}, updated_at: REVISION }] });
    const result = await fixture.request({ action: 'watchlists.list', id, metadataOnly: true, line_user_id: B });
    expect(result.status).toBe(200);
    expect(fixture.calls.find(call => call.table === 'atlas_watchlists')?.filters)
      .toEqual([['line_user_id', A], ['id', id]]);
    expect(fixture.selects).toContainEqual({ table: 'atlas_watchlists', columns: 'id,updated_at' });
    const count = fixture.calls.length;
    expect((await fixture.request({ action: 'watchlists.list', id: 'not-a-list' })).status).toBe(400);
    expect(fixture.calls.slice(count).map(call => call.table)).toEqual(['atlas_storage_access']);
  });
  const actions = [
    ['user-settings', 'groups.list'], ['user-settings', 'groups.create'], ['user-settings', 'groups.rename'], ['user-settings', 'groups.delete'],
    ['user-settings', 'stocks.list'], ['user-settings', 'stocks.save'], ['user-settings', 'stocks.delete'],
    ['user-settings', 'watchlists.list'], ['user-settings', 'watchlists.save'], ['user-settings', 'watchlists.delete'],
    ['user-settings', 'holdings.list'], ['user-settings', 'holdings.replaceAccount'], ['user-settings', 'holdings.upsert'], ['user-settings', 'holdings.delete'], ['user-settings', 'holdings.deleteAccount'],
    ['user-settings', 'holdings.mexc.status'], ['user-settings', 'holdings.mexc.connect'], ['user-settings', 'holdings.mexc.sync'], ['user-settings', 'holdings.mexc.apply'], ['user-settings', 'holdings.mexc.disconnect'],
    ['user-settings', 'admin.index.list'], ['user-settings', 'admin.index.save'],
    ['chart-drawings', 'atlas.list'], ['chart-drawings', 'atlas.save'], ['chart-drawings', 'load'], ['chart-drawings', 'save'],
  ] as const;
  it.each(actions)('denies %s %s in both unapproved and device modes before any personal table access', async (kind, action) => {
    for (const mode of ['none', 'device'] as const) {
      const fixture = handler(kind, A, { atlas_storage_access: [grant(A, mode)] });
      const response = await fixture.request({ action, ticker: 'NVDA', timeframe: '1d', symbol: 'NVDA', name: 'private', line_user_id: OWNER, userId: OWNER, storageMode: 'cloud', isAdmin: true });
      expect(response.status).toBe(403);
      expect(response.body.code).toBe('STORAGE_NOT_CLOUD');
      expect(fixture.calls.map(call => call.table)).toEqual(['atlas_storage_access']);
    }
  });

  it.each(['user-settings', 'chart-drawings'] as const)('rejects missing and invalid identity before database access in %s', async kind => {
    const fixture = handler(kind);
    expect((await fixture.request({ action: 'groups.list', idToken: '' })).status).toBe(401);
    expect(fixture.calls).toHaveLength(0);
    const invalid = handler(kind, A, {}, null, false);
    expect((await invalid.request({ action: 'atlas.list' })).status).toBe(401);
    expect(invalid.calls).toHaveLength(0);
  });

  it('discovers access with no automatic enrollment, even with a forged owner or cloud flag', async () => {
    const fixture = handler('user-settings');
    for (let i = 0; i < 2; i++) {
      const response = await fixture.request({ action: 'access.get', userId: OWNER, isAdmin: true, storageMode: 'cloud' });
      expect(response).toMatchObject({ status: 200, body: { data: { userId: A, isAdmin: false, storageMode: 'none' } } });
    }
    expect(fixture.calls.every(call => call.operation === 'read' && call.table === 'atlas_storage_access')).toBe(true);
    expect(fixture.rows.atlas_storage_access).toEqual([]);
  });

  it('retains owner bootstrap only when no explicit grant exists; an explicit device grant blocks owner cloud operations', async () => {
    const owner = handler('user-settings', OWNER);
    expect((await owner.request({ action: 'access.get' })).body.data).toMatchObject({ isAdmin: true, storageMode: 'cloud' });
    expect((await owner.request({ action: 'groups.list' })).status).toBe(200);
    const localOwner = handler('user-settings', OWNER, { atlas_storage_access: [grant(OWNER, 'device')] });
    expect((await localOwner.request({ action: 'groups.create', name: 'x' })).status).toBe(403);
    expect(localOwner.calls.every(call => call.table === 'atlas_storage_access')).toBe(true);
  });

  it('fails closed on an unavailable or malformed policy and allows missing-table bootstrap only for owner', async () => {
    for (const error of [{ code: '42P01' }, { code: 'PGRST205' }]) {
      const visitor = handler('user-settings', A, {}, error);
      expect((await visitor.request({ action: 'access.get' })).body.data).toMatchObject({ storageMode: 'none', policyAvailable: false });
      expect((await visitor.request({ action: 'stocks.list' })).status).toBe(403);
      expect((await handler('user-settings', OWNER, {}, error).request({ action: 'groups.list' })).status).toBe(200);
    }
    const outage = handler('user-settings', A, {}, { code: '08006', message: 'network' });
    expect((await outage.request({ action: 'access.get' })).status).toBe(503);
    const malformed = handler('user-settings', A, { atlas_storage_access: [{ ...grant(A, 'cloud'), updated_at: 'bad-date' }] });
    expect((await malformed.request({ action: 'stocks.list' })).status).toBe(503);
    expect(malformed.calls).toHaveLength(1);
  });

  it('checks revocation on every request, including reads of old cloud data', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')], stocks: [{ id: 1, line_user_id: A, ticker: 'NVDA', group_id: 'us_g1' }] });
    expect((await fixture.request({ action: 'stocks.list' })).body.data).toHaveLength(1);
    fixture.rows.atlas_storage_access[0].storage_mode = 'none';
    const before = fixture.calls.length;
    expect((await fixture.request({ action: 'stocks.list' })).status).toBe(403);
    expect(fixture.calls.slice(before).map(call => call.table)).toEqual(['atlas_storage_access']);
    expect(fixture.rows.stocks).toHaveLength(1); // Revocation preserves old rows; it does not delete them.
  });

  it('scopes cloud reads and inserted group ownership to verified identity rather than body values', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')], groups: [{ id: 1, line_user_id: A, name: 'A' }, { id: 2, line_user_id: B, name: 'B' }] });
    const result = await fixture.request({ action: 'groups.list', line_user_id: B, userId: B });
    expect(result.body.data).toEqual([expect.objectContaining({ name: 'A' })]);
    expect((await fixture.request({ action: 'groups.create', name: 'new', line_user_id: B })).status).toBe(200);
    expect(fixture.rows.groups.at(-1)).toMatchObject({ name: 'new', line_user_id: A });
    const before = fixture.rows.groups[1].name;
    expect((await fixture.request({ action: 'groups.rename', id: 2, name: 'stolen' })).status).toBe(200);
    expect(fixture.rows.groups[1].name).toBe(before);
  });

  it('scopes drawing reads and saves to the verified account in Atlas and legacy routes', async () => {
    for (const action of ['atlas.list', 'load']) {
      const fixture = handler('chart-drawings', A, { atlas_storage_access: [grant(A, 'cloud')], chart_drawings: [
        { line_user_id: A, ticker: 'NVDA', timeframe: action === 'load' ? '1d' : 'atlas', drawings: [{ id: 'own' }], updated_at: REVISION },
        { line_user_id: B, ticker: 'NVDA', timeframe: action === 'load' ? '1d' : 'atlas', drawings: [{ id: 'other' }], updated_at: REVISION },
      ] });
      const response = await fixture.request({ action, ticker: 'NVDA', timeframe: '1d', line_user_id: B });
      expect(response.status).toBe(200);
      expect(JSON.stringify(response.body)).toContain('own');
      expect(JSON.stringify(response.body)).not.toContain('other');
    }
    for (const action of ['atlas.save', 'save']) {
      const fixture = handler('chart-drawings', A, { atlas_storage_access: [grant(A, 'cloud')] });
      const response = await fixture.request({ action, symbol: 'NVDA', ticker: 'NVDA', timeframe: '1d', drawings: [], updatedAt: Date.now(), line_user_id: B });
      expect(response.status).toBe(200);
      expect(fixture.rows.chart_drawings.at(-1)).toMatchObject({ line_user_id: A, ticker: 'NVDA' });
    }
  });

  it.each([
    [999, [1000]], [1000, [1000, 1000]], [1001, [1000, 1000]], [2000, [1000, 1000, 1]], [2001, [1000, 1000, 1]],
  ] as const)('reads %i draw rows or returns an explicit limit error, never a partial list', async (count, limits) => {
    const ticker = (i: number) => 'X' + String(i).padStart(4, '0');
    const own = Array.from({ length: count }, (_, i) =>
      ({ line_user_id: A, ticker: ticker(i), timeframe: 'atlas', drawings: [{ id: 'own' }], updated_at: REVISION }));
    const fixture = handler('chart-drawings', A, { atlas_storage_access: [grant(A, 'cloud')], chart_drawings: [
      { ...own[0]!, line_user_id: B, ticker: 'OTHER' },
      { ...own[0]!, timeframe: '1d', ticker: 'LEGACY' },
      ...own.slice().reverse(),
    ] });
    const result = await fixture.request({ action: 'atlas.list', line_user_id: B });
    if (count <= 2000) {
      expect(result).toMatchObject({ status: 200, body: { ok: true } });
      expect(result.body.records.map((row: { symbol: string }) => row.symbol)).toEqual(own.map(row => row.ticker));
    } else {
      expect(result).toMatchObject({ status: 409, body: { ok: false, code: 'ATLAS_DRAWINGS_LIMIT' } });
      expect(result.body).not.toHaveProperty('records');
    }
    expect(fixture.pageReads.map(({ limit }) => limit)).toEqual(limits);
    expect(fixture.pageReads.map(({ order, after }) => [order, after])).toEqual(
      limits.map((_, i) => ['ticker', i === 0 ? undefined : ticker(1000 * i - 1)]),
    );
    const reads = fixture.calls.filter(call => call.table === 'chart_drawings');
    expect(reads).toHaveLength(limits.length);
    expect(reads.every(call => call.filters.some(([key, value]) => key === 'line_user_id' && value === A)
      && call.filters.some(([key, value]) => key === 'timeframe' && value === 'atlas'))).toBe(true);
  });

  it('rejects the entire draw list when page two fails', async () => {
    const fixture = handler('chart-drawings', A, { atlas_storage_access: [grant(A, 'cloud')], chart_drawings:
      Array.from({ length: 1001 }, (_, i) => ({
        line_user_id: A, ticker: 'X' + String(i).padStart(4, '0'), timeframe: 'atlas', drawings: [], updated_at: REVISION,
      })),
    });
    fixture.failedPages.add('chart_drawings:X0999');
    const result = await fixture.request({ action: 'atlas.list' });
    expect(result).toMatchObject({ status: 500, body: { ok: false } });
    expect(result.body).not.toHaveProperty('records');
    expect(fixture.pageReads).toHaveLength(2);
  });

  it.each([2000, 2001])('lists user storage grants up to 2000 and detects %i rows', async count => {
    const rows = Array.from({ length: count }, (_, i) => grant('U' + i.toString(16).padStart(32, '0'), 'device'));
    const fixture = handler('user-settings', OWNER, { atlas_storage_access: rows });
    const response = await fixture.request({ action: 'admin.access.list' });
    expect(fixture.pageReads.map(row => row.limit)).toEqual([1000, 1000, 1]);
    if (count === 2000) {
      expect(response.status).toBe(200);
      expect(response.body.data.map((row: { userId: string }) => row.userId)).toEqual([OWNER, ...rows.map(row => row.line_user_id)]);
    } else {
      expect(response).toMatchObject({ status: 503, body: { ok: false } });
      expect(response.body).not.toHaveProperty('data');
    }
  });

  it('does not return a partial storage grant list if the second page fails', async () => {
    const rows = Array.from({ length: 1001 }, (_, i) => grant('U' + i.toString(16).padStart(32, '0'), 'device'));
    const fixture = handler('user-settings', OWNER, { atlas_storage_access: rows });
    fixture.failedPages.add('atlas_storage_access:' + rows[999]!.line_user_id);
    const response = await fixture.request({ action: 'admin.access.list' });
    expect(response).toMatchObject({ status: 503, body: { ok: false } });
    expect(response.body).not.toHaveProperty('data');
  });

  it.each(['admin.access.list', 'admin.access.save'])('denies non-owner %s before table access despite forged flags', async action => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] });
    expect((await fixture.request({ action, userId: OWNER, storageMode: 'cloud', isAdmin: true })).status).toBe(403);
    expect(fixture.calls).toHaveLength(0);
  });

  it('rejects non-admin account search before making a database request', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] });
    const response = await fixture.request({ action: 'admin.access.search', query: SEARCH_EMAIL, userId: OWNER, isAdmin: true });
    expect(response).toMatchObject({ status: 403, body: { code: 'ADMIN_REQUIRED' } });
    expect(JSON.stringify(response.body)).not.toContain(SEARCH_EMAIL);
    expect(fixture.rpcCalls).toHaveLength(0);
    expect(fixture.calls).toHaveLength(0);
  });

  it('finds a linked account by email or key for the verified admin even without a cloud grant', async () => {
    const fixture = handler('user-settings', OWNER, { atlas_storage_access: [grant(OWNER, 'device')] });
    for (const query of [SEARCH_EMAIL.toUpperCase(), EMAIL_KEY]) {
      const response = await fixture.request({ action: 'admin.access.search', query, actor_key: A });
      expect(response).toMatchObject({ status: 200, cacheControl: 'private, no-store', body: {
        data: [{ userId: EMAIL_KEY, email: SEARCH_EMAIL }],
      } });
      expect(fixture.rpcCalls.at(-1)).toEqual({ name: 'atlas_admin_find_accounts', parameters: { actor_key: OWNER, search_text: query } });
    }
    expect((await fixture.request({ action: 'admin.access.search', query: '%' })).status).toBe(400);
    expect(fixture.rpcCalls).toHaveLength(2);
    expect(fixture.calls).toHaveLength(0);
  });

  it('uses the linked account key as admin identity for email login', async () => {
    const search = { action: 'admin.access.search', query: SEARCH_EMAIL };
    const headers = { Authorization: 'Bearer verified-email-fixture' };
    for (const accountKey of [OWNER, EMAIL_KEY]) {
      const fixture = handler('user-settings', A, {
        atlas_account_links: [{ auth_user_id: AUTH_USER, account_key: accountKey, line_user_id: OWNER }],
      });
      const result = await fixture.request(search, headers);
      expect(result.status).toBe(accountKey === OWNER ? 200 : 403);
      expect(fixture.rpcCalls).toHaveLength(accountKey === OWNER ? 1 : 0);
      expect(fixture.lineVerifications).toHaveLength(0);
    }
  });

  it('lets the verified owner administer grants while personally using none mode', async () => {
    const fixture = handler('user-settings', OWNER, { atlas_storage_access: [grant(OWNER, 'none')] });
    expect((await fixture.request({ action: 'admin.access.list' })).status).toBe(200);
    const response = await fixture.request({ action: 'admin.access.save', userId: A, storageMode: 'device', expectedRevision: 'none-default', label: '手機' });
    expect(response).toMatchObject({ status: 200, body: { data: { userId: A, storageMode: 'device', label: '手機' } } });
    expect(fixture.rows.atlas_storage_access.find(row => row.line_user_id === A)).toMatchObject({ updated_by: OWNER });
    expect(fixture.calls.every(call => call.table === 'atlas_storage_access')).toBe(true);
  });

  it('rejects stale grant edits without mutation and validates target IDs/modes/labels', async () => {
    const fixture = handler('user-settings', OWNER, { atlas_storage_access: [grant(A, 'device')] });
    expect((await fixture.request({ action: 'admin.access.save', userId: A, storageMode: 'cloud', expectedRevision: 'stale' })).status).toBe(409);
    for (const body of [ { userId: 'not-a-line-id', storageMode: 'cloud' }, { userId: A, storageMode: 'unlimited' }, { userId: A, storageMode: 'cloud', label: 'x'.repeat(81) }, { userId: A, storageMode: 'cloud', label: 'bad\u0000label' } ]) {
      expect((await fixture.request({ action: 'admin.access.save', ...body })).status).toBe(400);
    }
    expect(fixture.rows.atlas_storage_access[0].storage_mode).toBe('device');
    expect(fixture.calls.every(call => call.operation === 'read')).toBe(true);
  });

  it.each([
    { ...grant(A, 'cloud'), storage_mode: 'unknown' },
    { ...grant(A, 'cloud'), label: null },
    { ...grant(A, 'cloud'), label: 'x'.repeat(81) },
    { ...grant(A, 'cloud'), updated_at: '' },
  ])('never grants cloud persistence from a malformed stored policy: %j', async malformed => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [malformed] });
    expect((await fixture.request({ action: 'stocks.list' })).status).toBe(503);
    expect(fixture.calls.every(call => call.table === 'atlas_storage_access' && call.operation === 'read')).toBe(true);
  });

  it('treats a wrong-user or array policy result as unavailable even if the database filter misbehaves', async () => {
    for (const data of [grant(B, 'cloud'), [grant(A, 'cloud')]]) {
      const query = {
        select: () => query, eq: () => query, maybeSingle: () => query,
        then: (resolve: (value: unknown) => unknown) => Promise.resolve(resolve({ data, error: null })),
      };
      await expect(policy.getStorageAccess({ from: () => query }, A, OWNER)).rejects.toMatchObject({ status: 503, code: 'ACCESS_UNAVAILABLE' });
    }
  });

  it('does not expose or change grants before the manual metadata schema exists', async () => {
    const fixture = handler('user-settings', OWNER, {}, { code: '42P01' });
    expect((await fixture.request({ action: 'admin.access.list' })).body).toMatchObject({ ok: false, code: 'ACCESS_SCHEMA_REQUIRED' });
    expect((await fixture.request({ action: 'admin.access.save', userId: A, storageMode: 'cloud' })).body).toMatchObject({ ok: false, code: 'ACCESS_SCHEMA_REQUIRED' });
    expect(fixture.calls.every(call => call.operation === 'read')).toBe(true);
  });

  it('validates server owner configuration and refuses invalid verified LINE subject IDs', async () => {
    expect(() => policy.adminLineId('not-an-owner-id')).toThrow('管理員帳號設定');
    expect(policy.adminLineId(undefined)).toBe(OWNER);
    for (const subject of ['U-owner', 'U' + 'A'.repeat(32), '', A + '-extra']) {
      const fixture = handler('user-settings', subject);
      expect((await fixture.request({ action: 'access.get' })).status).toBe(401);
      expect(fixture.calls).toHaveLength(0);
    }
  });
});

describe('remembered-device sessions', () => {
  const DEVICE = /^atlasdev\.[A-Za-z0-9_-]{43}$/;
  it('issues a device token only for a verified LINE login and stores only its hash', async () => {
    const fixture = handler('user-settings', A);
    const created = await fixture.request({ action: 'device.session.create', idToken: 'line-id-token' });
    expect(created.status).toBe(200);
    expect(created.body.data.userId).toBe(A);
    const token = created.body.data.deviceToken as string;
    expect(token).toMatch(DEVICE);
    expect(fixture.lineVerifications).toEqual(['line-id-token']);
    const [hash] = [...fixture.deviceSessions.keys()];
    expect(hash).toMatch(/^[0-9a-f]{64}$/);
    expect(JSON.stringify(fixture.rpcCalls)).not.toContain(token.slice(9));
    // A device token can never mint another one.
    const chained = await fixture.request({ action: 'device.session.create', idToken: token });
    expect(chained.status).toBe(400);
    expect(fixture.deviceSessions.size).toBe(1);
    // An invalid LINE token creates nothing.
    const invalid = handler('user-settings', A, {}, null, false);
    expect((await invalid.request({ action: 'device.session.create', idToken: 'expired' })).status).toBe(401);
    expect(invalid.deviceSessions.size).toBe(0);
  });

  it('resolves a device token to its account without LINE, while every request still checks the grant', async () => {
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')], stocks: [{ id: 1, line_user_id: A, ticker: 'NVDA', group_id: 'us_g1' }] });
    const token = (await fixture.request({ action: 'device.session.create', idToken: 'line-id-token' })).body.data.deviceToken as string;
    const access = await fixture.request({ action: 'access.get', idToken: token });
    expect(access.status).toBe(200);
    expect(access.body.data).toMatchObject({ userId: A, storageMode: 'cloud' });
    expect((await fixture.request({ action: 'stocks.list', idToken: token })).status).toBe(200);
    expect(fixture.lineVerifications).toEqual(['line-id-token']);
    fixture.rows.atlas_storage_access[0].storage_mode = 'none';
    expect((await fixture.request({ action: 'stocks.list', idToken: token })).status).toBe(403);
  });

  it('signs a device out on revoke, and rejects unknown or malformed device tokens without LINE', async () => {
    const fixture = handler('user-settings', A);
    const token = (await fixture.request({ action: 'device.session.create', idToken: 'line-id-token' })).body.data.deviceToken as string;
    expect((await fixture.request({ action: 'device.session.revoke', idToken: token })).status).toBe(200);
    expect(fixture.deviceSessions.size).toBe(0);
    const revoked = await fixture.request({ action: 'access.get', idToken: token });
    expect(revoked.status).toBe(401);
    expect(revoked.body.code).toBe('device_session');
    const calls = fixture.rpcCalls.length;
    expect((await fixture.request({ action: 'access.get', idToken: 'atlasdev.short' })).status).toBe(401);
    expect(fixture.rpcCalls).toHaveLength(calls);
    expect(fixture.lineVerifications).toEqual(['line-id-token']);
  });

  it('lets chart drawings use a device token under the same grant check', async () => {
    const settings = handler('user-settings', A);
    const token = (await settings.request({ action: 'device.session.create', idToken: 'line-id-token' })).body.data.deviceToken as string;
    for (const [mode, status] of [['cloud', 200], ['device', 403]] as const) {
      const drawings = handler('chart-drawings', A, { atlas_storage_access: [grant(A, mode)] });
      for (const [hash, owner] of settings.deviceSessions) drawings.deviceSessions.set(hash, owner);
      expect((await drawings.request({ action: 'atlas.list', idToken: token })).status).toBe(status);
      expect(drawings.lineVerifications).toEqual([]);
    }
  });
});


describe('verified breakout monitoring capability and LINE consent', () => {
  it('defaults hidden even for a cloud administrator, and does not expose the configured owner', async () => {
    const action = { action: 'access.get' };
    const owner = handler('user-settings', OWNER);
    expect((await owner.request(action)).body.data).toMatchObject({ isAdmin: true, breakoutMonitoring: false });
    for (const override of [A, 'invalid-monitor-setting']) {
      const wrong = handler('user-settings', OWNER, {}, null, true, override);
      const result = await wrong.request({ ...action, breakoutMonitoring: true });
      expect(result.body.data.breakoutMonitoring).toBe(false);
      expect(JSON.stringify(result.body)).not.toContain(override);
    }
    const local = handler('user-settings', OWNER, { atlas_storage_access: [grant(OWNER, 'device')] }, null, true, OWNER);
    expect((await local.request(action)).body.data.breakoutMonitoring).toBe(false);
    const permitted = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')] }, null, true, A);
    expect((await permitted.request(action)).body.data).toMatchObject({ isAdmin: false, breakoutMonitoring: true });
  });

  it('does not allow A to opt in B by any request owner field; only explicit self consent persists', async () => {
    const settings = { version: 1, mode: 'all', lists: {} };
    const other = { line_user_id: B, settings, updated_at: REVISION };
    const fixture = handler('user-settings', A, { atlas_storage_access: [grant(A, 'cloud')], atlas_alert_settings: [other] }, null, true, A);
    const status = await fixture.request({ action: 'push.breakoutLine.status' });
    expect(status.body.data).toEqual({ enabled: false, available: true });
    for (const target of ['line_user_id', 'accountKey', 'owner']) {
      const forged = await fixture.request({ action: 'push.breakoutLine.save', enabled: true, [target]: B });
      expect(forged.status).toBe(400);
    }
    expect(fixture.rows.atlas_alert_settings).toEqual([other]);
    const saved = await fixture.request({ action: 'push.breakoutLine.save', enabled: true });
    expect(saved.body.data).toEqual({ enabled: true, available: true });
    expect(fixture.rows.atlas_alert_settings.find(r => r.line_user_id === A)?.settings)
      .toMatchObject({ ...settings, breakoutLine: expect.stringMatching(/^v2:[a-f0-9]{64}$/) });
    expect(fixture.rows.atlas_alert_settings.find(r => r.line_user_id === B)).toEqual(other);
    expect((await fixture.request({ action: 'push.breakoutLine.save', enabled: false })).body.data.enabled).toBe(false);
    expect((await fixture.request({ action: 'push.breakoutLine.status' })).body.data.enabled).toBe(false);
    const signedOut = await fixture.request({ action: 'push.breakoutLine.save', idToken: '', enabled: true });
    expect(signedOut.status).toBe(401);
  });

  it('refuses enabling when an authenticated cloud account is not configured for monitoring', async () => {
    const user = handler('user-settings', OWNER, { atlas_alert_settings: [] });
    expect((await user.request({ action: 'push.breakoutLine.save', enabled: true })).status).toBe(409);
    expect(user.rows.atlas_alert_settings).toEqual([]);
  });
});
