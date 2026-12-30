import { manageFugleSelfGrant } from '../../supabase/functions/_shared/fugleSelfGrant';
import { createOwnerVolume } from '../../supabase/functions/user-settings/ownerVolume';
import * as accountIdentity from '../../supabase/functions/_shared/accountIdentity';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { transformSync } from 'esbuild';
import { describe, expect, it } from 'vitest';
import { watchlistId, watchlistVersion } from '../../supabase/functions/user-settings/watchlists';
import * as storageAccess from '../../supabase/functions/_shared/storageAccess';
import * as lineHandoff from '../../supabase/functions/_shared/lineLoginHandoff';
import * as deviceSession from '../../supabase/functions/_shared/deviceSession';
import * as lineIdToken from '../../supabase/functions/_shared/lineIdToken';
import * as breakoutLine from '../../supabase/functions/user-settings/breakoutLine';
import { WebPushError } from '../../supabase/functions/user-settings/webPush';
import { handleTradeReview } from '../../supabase/functions/user-settings/tradeReview';
import * as alertSettings from '../../supabase/functions/user-settings/alertSettings';

type Row = Record<string, unknown>;
/** Exercise the deployed handler's validation and ownership predicates with an offline database. */
function handlerFixture(seed: Row[] = [], count = seed.length, enabled = true, tableName = 'stocks', email = false,
  options: { missingTimeframeColumn?: boolean; lineSub?: string; stockResetEnabled?: boolean } = {}) {
  const rows = structuredClone(seed);
  const fetches: string[] = [];
  let handler!: (request: Request) => Promise<Response>;
  const from = (table: string) => {
    const filters: ((row: Row) => boolean)[] = [];
    let mode = 'read',
      value: Row = {},
      head = false,
      single = false,
      columns = '';
    const query = {
      select: (selected: string, options?: { head?: boolean }) => {
        columns = selected;
        head = options?.head ?? false;
        return query;
      },
      eq: (key: string, expected: unknown) => {
        filters.push((row) => row[key] === expected);
        return query;
      },
      neq: (key: string, expected: unknown) => {
        filters.push((row) => row[key] !== expected);
        return query;
      },
      order: () => query,
      maybeSingle: () => {
        single = true;
        return query;
      },
      update: (next: Row) => {
        mode = 'update';
        value = next;
        return query;
      },
      insert: (next: Row) => { mode = 'insert'; value = next; return query; },
      upsert: (next: Row) => {
        mode = 'upsert';
        value = next;
        return query;
      },
      delete: () => {
        mode = 'delete';
        return query;
      },
      then: (resolve: (result: { data: Row[] | Row | null; error: { code: string; message: string } | null; count?: number }) => unknown) => {
        // A database before supabase/manual/{stocks,index_configs}_timeframe_mas.sql has no timeframe_mas column.
        if (options.missingTimeframeColumn && table === tableName && (mode === 'read' ? columns.includes('timeframe_mas') : 'timeframe_mas' in value))
          return Promise.resolve(resolve({ data: null, error: { code: '42703', message: `column ${table}.timeframe_mas does not exist` } }));
        if (table === 'atlas_account_links' && email) return Promise.resolve(resolve({ data: null, error: null }));
        if (table === 'atlas_storage_access') return Promise.resolve(resolve({ data: null, error: null }));
        if (table !== tableName) throw new Error(`Unexpected table ${table}`);
        let matched = rows.filter((row) => filters.every((filter) => filter(row)));
        if (mode === 'upsert') {
          let record = rows.find((row) => ['line_user_id', 'ticker', 'group_id'].every((key) => row[key] === value[key]));
          if (!record) {
            record = { id: rows.length + 1 };
            rows.push(record);
          }
          Object.assign(record, value);
          matched = [record];
        }
        if (mode === 'insert') {
          const row = { ...value, updated_at: 'inserted-fixture' };
          rows.push(row);
          matched = [row];
        }
        if (mode === 'update') matched.forEach((row) => Object.assign(row, value));
        if (mode === 'delete') matched.forEach((row) => rows.splice(rows.indexOf(row), 1));
        if (tableName === 'atlas_alert_settings' && columns) matched = matched.map(row =>
          Object.fromEntries(columns.split(',').map(key => [key, row[key]])),
        );
        return Promise.resolve(
          resolve({
            data: head ? null : single ? (matched[0] ?? null) : structuredClone(matched),
            error: null,
            count: head ? count : undefined,
          }),
        );
      },
    };
    return query;
  };
  const source = readFileSync(new URL('../../supabase/functions/user-settings/index.ts', import.meta.url), 'utf8').replace(
    /^import .*;\r?\n/gm,
    '',
  );
  const code = transformSync(source, {
    loader: 'ts',
    target: 'es2022',
    format: 'cjs',
  }).code;
  runInNewContext(code, {
      manageFugleSelfGrant, createOwnerVolume, handleTradeReview,
    Deno: {
      env: {
        get: (name: string) => name === 'ADMIN_LINE_USER_ID' ? storageAccess.DEFAULT_ADMIN_LINE_ID : (name === 'ATLAS_FIXED_PARAMETERS_ENABLED' ? (enabled ? '1' : '0') : name === 'ATLAS_STOCK_MA_RESET_ENABLED' ? (options.stockResetEnabled ? '1' : '0') : 'configured-test-value'),
      },
      serve: (callback: typeof handler) => {
        handler = callback;
      },
    },
    createClient: () => ({
      from,
      auth: { getUser: async () => ({ data: { user: email ? {
        id: 'a3dc82ec-d1fd-4cb0-8cf0-e1fe1faad7aa', email: 'fixture@example.invalid', email_confirmed_at: 'fixture',
      } : null }, error: null }) },
    }),
    watchlistId,
    watchlistVersion,
    ...alertSettings, ...breakoutLine, WebPushError,
    ...storageAccess,
    ...lineHandoff,
    ...accountIdentity, ...deviceSession,
    ...lineIdToken,
    Request,
    Response,
    URLSearchParams,
    console,
    fetch: async (url: string) => {
      fetches.push(String(url));
      return new Response(JSON.stringify({ sub: options.lineSub ?? storageAccess.DEFAULT_ADMIN_LINE_ID }), { status: 200 });
    },
  });
  const request = async (body: Row) => {
    const response = await handler(
      new Request('https://test.invalid', {
        method: 'POST',
        headers: email ? { Authorization: 'Bearer offline-test-email-token' } : {},
        body: JSON.stringify({ idToken: 'offline-test-token', ...body }),
      }),
    );
    return { status: response.status, body: await response.json() };
  };
  /** A signed-out visitor: no idToken, no Authorization header. */
  const publicRequest = async (body: Row) => {
    const response = await handler(new Request('https://test.invalid', { method: 'POST', body: JSON.stringify(body) }));
    return { status: response.status, headers: response.headers, body: await response.json() };
  };
  return { rows, request, publicRequest, fetches };
}

it('returns needsLink for verified email and forbids personal reads before onboarding', async () => {
  const fixture = handlerFixture([], 0, true, 'stocks', true);
  expect(await fixture.request({ action: 'account.status' })).toMatchObject({ status: 200, body: { data: { needsLink: true } } });
  expect(await fixture.request({ action: 'stocks.list' })).toMatchObject({ status: 403, body: { code: 'ACCOUNT_LINK_REQUIRED' } });
});

describe('user-settings per-list notification settings', () => {
  const owner = storageAccess.DEFAULT_ADMIN_LINE_ID;
  const other = { line_user_id: 'U11111111111111111111111111111111', settings: { version: 1, mode: 'custom', lists: {} } };
  it('keeps the server-owned LINE consent out of lists reads and protects it from older list saves', async () => {
    const verified = `v2:${'a'.repeat(64)}`;
    const fixture = handlerFixture([{ line_user_id: owner, updated_at: 'existing-fixture',
      settings: { version: 1, mode: 'all', lists: {}, breakoutLine: verified } }], 1, true, 'atlas_alert_settings');
    const result = await fixture.request({ action: 'alerts.settings.save',
      settings: { version: 1, mode: 'custom', lists: {}, breakoutLine: 'b'.repeat(64) } });
    expect(result.status).toBe(200);
    expect(result.body.data.settings).toEqual({ version: 1, mode: 'custom', lists: {} });
    const read = await fixture.request({ action: 'alerts.settings.get' });
    expect(read.body.data.settings).not.toHaveProperty('breakoutLine');
    expect(fixture.rows[0]?.settings).toMatchObject({ breakoutLine: verified });
  });

  it('defaults to every list notifying and stores only the verified account row', async () => {
    const fixture = handlerFixture([other], 1, true, 'atlas_alert_settings');
    const initial = await fixture.request({ action: 'alerts.settings.get' });
    expect(initial.body.data.settings).toEqual({ version: 1, mode: 'all', lists: {} });
    const settings = { version: 1, mode: 'custom', lists: {
      'group:tw_g1': { ma: true, drawing: false },
      'watchlist:D93F0AA6-C873-4F97-8CF9-45A7B55B6439': { drawing: true },
    } };
    const saved = await fixture.request({ action: 'alerts.settings.save', settings, line_user_id: other.line_user_id });
    expect(saved.status).toBe(200);
    expect(fixture.rows.find((row) => row.line_user_id === owner)?.settings).toEqual({ version: 1, mode: 'custom', lists: {
      'group:tw_g1': { ma: true, drawing: false },
      'watchlist:d93f0aa6-c873-4f97-8cf9-45a7b55b6439': { ma: false, drawing: true },
    } });
    expect(fixture.rows.find((row) => row.line_user_id === other.line_user_id)).toEqual(other);
    expect((await fixture.request({ action: 'alerts.settings.get' })).body.data.settings.mode).toBe('custom');
  });
  it('keeps old clients on V1 and does not overwrite or expose a staged sibling column', async () => {
    const staged = { version: 2, ready: true, legacyUpdatedAt: 'fixture', lists: {} };
    const original = { version: 1, mode: 'all', lists: {} };
    const fixture = handlerFixture([{ line_user_id: owner, settings: original, settings_v2: staged }], 1, true, 'atlas_alert_settings');
    const read = await fixture.request({ action: 'alerts.settings.get' });
    expect(read.body.data).toEqual({ settings: original, updated_at: null });
    expect((await fixture.request({ action: 'alerts.settings.save', settings: staged })).status).toBe(400);
    const saved = await fixture.request({ action: 'alerts.settings.save', settings: { version: 1, mode: 'custom', lists: {} } });
    expect(saved.status).toBe(200);
    expect(saved.body.data).not.toHaveProperty('settings_v2');
    expect(fixture.rows[0]?.settings_v2).toEqual(staged);
  });

  it('validates V2 separately and canonicalizes mute symbols without merging TW and TPEx', () => {
    const key = 'watchlist:D93F0AA6-C873-4F97-8CF9-45A7B55B6439';
    const root = { version: 2, ready: false, legacyUpdatedAt: 'fixture' };
    expect(alertSettings.validateAlertSettingsV2({ ...root, lists: {
      [key]: { ma: true, drawing: false, muted: ['2330', '2330.tw', '2330.TWO', 'Brk.B', 'brk-b'] },
    } })).toEqual({ ...root, lists: {
      [key.toLowerCase()]: { ma: true, drawing: false, muted: ['2330.TW', '2330.TWO', 'BRK-B'] },
    } });
    for (const lists of [
      { [key]: { ma: 1, drawing: false, muted: [] } },
      { [key]: { ma: true, drawing: false, muted: ['^TWII'] } },
      { [key]: { ma: true, drawing: false, muted: Array(501).fill('AAPL') } },
      { [key]: { ma: true, drawing: false, muted: [] }, [key.toLowerCase()]: { ma: false, drawing: true, muted: [] } },
    ]) expect(() => alertSettings.validateAlertSettingsV2({ ...root, lists })).toThrow();
  });

  it('rejects malformed settings and reads a corrupt stored row as every list notifying', async () => {
    const fixture = handlerFixture([{ line_user_id: owner, settings: { version: 9 } }], 1, true, 'atlas_alert_settings');
    for (const settings of [null, { version: 1, mode: 'some' }, { version: 1, mode: 'custom', lists: { 'group:ungrouped': { ma: true } } },
      { version: 1, mode: 'custom', lists: { 'group:tw_g1': { ma: 'yes' } } }]) {
      expect((await fixture.request({ action: 'alerts.settings.save', settings })).status).toBe(400);
    }
    expect((await fixture.request({ action: 'alerts.settings.get' })).body.data.settings).toEqual({ version: 1, mode: 'all', lists: {} });
  });
});

describe('user-settings stock parameters', () => {
  it('treats an already deleted watchlist as absent while retaining version-conflict protection', async () => {
    const id = 'd93f0aa6-c873-4f97-8cf9-45a7b55b6439';
    const body = { action: 'watchlists.delete', id, expectedUpdatedAt: '2026-10-20T10:00:00Z' };
    const empty = handlerFixture([], 0, true, 'atlas_watchlists');
    expect((await empty.request(body)).status).toBe(200);
    const changed = handlerFixture([{ id, line_user_id: storageAccess.DEFAULT_ADMIN_LINE_ID, updated_at: '2026-10-20T10:01:00Z' }], 1, true, 'atlas_watchlists');
    expect((await changed.request(body)).status).toBe(409);
    expect(changed.rows).toHaveLength(1);
  });
  it('requires the dormant-row consumers to be enabled before creating fixed parameters', async () => {
    const fixture = handlerFixture([], 0, false);
    expect(
      (
        await fixture.request({
          action: 'stocks.save',
          ticker: 'NVDA',
          groupId: 'ungrouped',
          mas: [13, 34],
        })
      ).status,
    ).toBe(503);
    expect(fixture.rows).toHaveLength(0);
  });
  it('stores a dormant per-ticker preference in the verified user account and updates it at the stock limit', async () => {
    const fixed = {
      id: 1,
      line_user_id: storageAccess.DEFAULT_ADMIN_LINE_ID,
      ticker: 'NVDA',
      group_id: 'ungrouped',
      ma1: 20,
    };
    const other = { ...fixed, id: 2, line_user_id: 'U11111111111111111111111111111111' };
    const fixture = handlerFixture([fixed, other], 500);
    const result = await fixture.request({
      action: 'stocks.save',
      ticker: 'nvda',
      groupId: 'ungrouped',
      mas: [13, 34],
      line_user_id: 'U11111111111111111111111111111111',
    });
    expect(result.status).toBe(200);
    expect(fixture.rows.find((row) => row.id === 1)).toMatchObject({
      ma1: 13,
      ma2: 34,
      ma3: 0,
      ma4: 0,
    });
    expect(fixture.rows.find((row) => row.id === 2)).toEqual(other);
    expect(
      (
        await fixture.request({
          action: 'stocks.save',
          ticker: 'AAPL',
          groupId: 'ungrouped',
          mas: [20],
        })
      ).status,
    ).toBe(400);
  });
  it('does not edit or delete a parameter row owned by another user', async () => {
    const other = {
      id: 1,
      line_user_id: 'U11111111111111111111111111111111',
      ticker: 'NVDA',
      group_id: 'ungrouped',
      ma1: 20,
    };
    const fixture = handlerFixture([other]);
    expect(
      (
        await fixture.request({
          action: 'stocks.save',
          id: 1,
          ticker: 'NVDA',
          groupId: 'ungrouped',
          mas: [13],
        })
      ).status,
    ).toBe(404);
    expect((await fixture.request({ action: 'stocks.delete', id: 1 })).status).toBe(404);
    expect(fixture.rows).toEqual([other]);
  });
  it('keeps grouped and fixed rows independent and never accepts invalid periods or privileged groups', async () => {
    const fixture = handlerFixture();
    expect(
      (
        await fixture.request({
          action: 'stocks.save',
          ticker: 'NVDA',
          groupId: 'ungrouped',
          mas: [13, 34],
        })
      ).status,
    ).toBe(200);
    expect(
      (
        await fixture.request({
          action: 'stocks.save',
          ticker: 'NVDA',
          groupId: 'us_g1',
          mas: [20, 50],
        })
      ).status,
    ).toBe(200);
    expect(fixture.rows).toHaveLength(2);
    for (const body of [
      { groupId: 'ungrouped', mas: [20, 20] },
      { groupId: 'ungrouped', mas: [1001] },
      { groupId: 'admin_index', mas: [20] },
      { groupId: 'someone_else', mas: [20] },
    ])
      expect(
        (
          await fixture.request({
            action: 'stocks.save',
            ticker: 'NVDA',
            ...body,
          })
        ).status,
      ).toBe(400);
    expect((await fixture.request({ action: 'stocks.delete', id: 2 })).status).toBe(200);
    expect(fixture.rows).toHaveLength(1);
    expect(fixture.rows[0].group_id).toBe('ungrouped');
  });
  it('requires explicit deployment enablement for a stock MA reset and does not remove its row', async () => {
    const owner = storageAccess.DEFAULT_ADMIN_LINE_ID;
    const saved = [{ id: 1, line_user_id: owner, ticker: 'NVDA', group_id: 'ungrouped', ma1: 20 }];
    const payload = { action: 'stocks.save', id: 1, ticker: 'NVDA', groupId: 'ungrouped',
      mas: [], timeframeMas: { resetDaily: true } };
    const closed = handlerFixture(saved);
    expect((await closed.request(payload)).status).toBe(503);
    expect(closed.rows).toEqual(saved);
    const ready = handlerFixture(saved, 1, true, 'stocks', false, { stockResetEnabled: true });
    expect((await ready.request(payload)).status).toBe(200);
    expect(ready.rows).toEqual([expect.objectContaining({ id: 1, ma1: 0, ma4: 0,
      timeframe_mas: { resetDaily: true } })]);
    expect((await ready.request({ ...payload, mas: [20] })).status).toBe(400);
  });

  it('stores weekly/monthly MAs and explicit empties in timeframe_mas, keeps them when omitted and rejects invalid shapes', async () => {
    const owner = storageAccess.DEFAULT_ADMIN_LINE_ID;
    const fixture = handlerFixture();
    const save = (body: Row) => fixture.request({ action: 'stocks.save', ticker: 'NVDA', groupId: 'ungrouped', ...body });
    expect((await save({ mas: [20, 60], timeframeMas: { '1W': [10, 30], '1M': [12] } })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ line_user_id: owner, ma1: 20, ma2: 60, timeframe_mas: { '1W': [10, 30], '1M': [12] } });
    // Older clients omit the field: the weekly/monthly sets stay.
    expect((await save({ id: 1, mas: [13] })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ ma1: 13, ma2: 0, timeframe_mas: { '1W': [10, 30], '1M': [12] } });
    // An explicit empty daily choice may store no daily MA; null clears the column.
    expect((await save({ id: 1, mas: [], timeframeMas: { empty: ['1D'], '1W': [10] } })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ ma1: 0, ma2: 0, ma3: 0, ma4: 0, timeframe_mas: { empty: ['1D'], '1W': [10] } });
    expect((await save({ id: 1, mas: [20], timeframeMas: null })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ ma1: 20, timeframe_mas: null });
    const listed = await fixture.request({ action: 'stocks.list' });
    expect(listed.body.data[0]).toMatchObject({ ticker: 'NVDA', timeframe_mas: null });
    for (const timeframeMas of [
      { '1W': [10, 10] }, { '1W': [1, 2, 3, 4, 5] }, { '1M': [0] }, { '1M': [1001] }, { '2W': [10] },
      { empty: ['5m'] }, { empty: ['1D', '1D'] }, { empty: '1D' }, [10], 'weekly',
    ]) expect((await save({ id: 1, mas: [20], timeframeMas })).status, JSON.stringify(timeframeMas)).toBe(400);
    // No daily MA is accepted only together with weekly/monthly data or an explicit empty choice.
    for (const body of [{ mas: [] }, { mas: [], timeframeMas: null }, { mas: [], timeframeMas: { empty: [] } }])
      expect((await save({ id: 1, ...body })).status).toBe(400);
    expect(fixture.rows[0]).toMatchObject({ ma1: 20, timeframe_mas: null });
  });
  it('keeps serving and saving daily MAs before the timeframe_mas column exists, without dropping weekly data silently', async () => {
    const owner = storageAccess.DEFAULT_ADMIN_LINE_ID;
    const fixture = handlerFixture([{ id: 1, line_user_id: owner, ticker: 'NVDA', group_id: 'ungrouped', ma1: 20, ma2: 0, ma3: 0, ma4: 0 }],
      1, true, 'stocks', false, { missingTimeframeColumn: true });
    expect(await fixture.request({ action: 'stocks.list' })).toMatchObject({ status: 200, body: { data: [{ id: 1, ma1: 20 }] } });
    const save = (body: Row) => fixture.request({ action: 'stocks.save', id: 1, ticker: 'NVDA', groupId: 'ungrouped', ...body });
    expect((await save({ mas: [13, 34] })).status).toBe(200);
    expect((await save({ mas: [21], timeframeMas: null })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ ma1: 21, ma2: 0 });
    expect(fixture.rows[0]).not.toHaveProperty('timeframe_mas');
    const weekly = await save({ mas: [21], timeframeMas: { '1W': [10] } });
    expect(weekly.status).toBe(503);
    expect(weekly.body.error).toContain('週／月均線欄位尚未建立');
    expect(fixture.rows[0]).not.toHaveProperty('timeframe_mas');
  });
});

describe('user-settings index MA parameters', () => {
  const twii = { ticker: '^TWII', name: '台灣加權指數', ma1: 20, ma2: 60, ma3: 0, ma4: 0, timeframe_mas: { '1W': [10] }, sort_order: 1, internal_note: 'not public' };
  it('index.list is public: no credential, no LINE verification, only ticker/ma1–ma4/timeframe_mas, cacheable', async () => {
    const fixture = handlerFixture([twii], 1, true, 'index_configs');
    const listed = await fixture.publicRequest({ action: 'index.list' });
    expect(listed.status).toBe(200);
    expect(listed.body).toEqual({ ok: true, data: [{ ticker: '^TWII', ma1: 20, ma2: 60, ma3: 0, ma4: 0, timeframe_mas: { '1W': [10] } }] });
    expect(listed.headers.get('Cache-Control')).toBe('public, max-age=60');
    expect(listed.headers.get('Access-Control-Allow-Origin')).toBe('*');
    expect(fixture.fetches).toEqual([]);
    // Other actions still require a credential.
    expect((await fixture.publicRequest({ action: 'admin.index.list' })).status).toBe(401);
  });
  it('index.list and admin.index.list keep working before the timeframe_mas column exists', async () => {
    const legacy: Row = { ...twii };
    delete legacy.timeframe_mas;
    const fixture = handlerFixture([legacy], 1, true, 'index_configs', false, { missingTimeframeColumn: true });
    expect((await fixture.publicRequest({ action: 'index.list' })).body.data).toEqual([{ ticker: '^TWII', ma1: 20, ma2: 60, ma3: 0, ma4: 0, timeframe_mas: null }]);
    expect((await fixture.request({ action: 'admin.index.list' })).body.data).toEqual([
      { ticker: '^TWII', name: '台灣加權指數', ma1: 20, ma2: 60, ma3: 0, ma4: 0, timeframe_mas: null }]);
  });
  it('admin.index.save stores timeframeMas, keeps it when omitted, and keeps the daily validation', async () => {
    const fixture = handlerFixture([twii], 1, true, 'index_configs');
    const save = (body: Row) => fixture.request({ action: 'admin.index.save', ticker: '^TWII', name: '台灣加權指數', ...body });
    expect((await save({ mas: [13, 34], timeframeMas: { '1W': [10, 30], '1M': [12] } })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ ma1: 13, ma2: 34, ma3: 0, timeframe_mas: { '1W': [10, 30], '1M': [12] } });
    // ParameterConsole omits it: the weekly/monthly sets stay.
    expect((await save({ mas: [21] })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ ma1: 21, ma2: 0, timeframe_mas: { '1W': [10, 30], '1M': [12] } });
    expect((await save({ mas: [21], timeframeMas: { empty: ['1W'] } })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ ma1: 21, timeframe_mas: { empty: ['1W'] } });
    expect((await save({ mas: [21], timeframeMas: null })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ timeframe_mas: null });
    for (const body of [{ mas: [] }, { mas: [], timeframeMas: { '1W': [10] } }, { mas: [20], timeframeMas: { empty: ['1D'] } },
      { mas: [20], timeframeMas: { '1W': [1, 2, 3, 4, 5] } }, { mas: [20], timeframeMas: { '2W': [5] } }, { mas: [1001] }, { mas: [20, 20] }])
      expect((await save(body)).status, JSON.stringify(body)).toBe(400);
    expect((await fixture.request({ action: 'admin.index.save', ticker: '^VIX', name: 'VIX', mas: [20] })).status).toBe(400);
    expect((await fixture.request({ action: 'admin.index.save', ticker: '^TWII', name: '', mas: [20] })).status).toBe(400);
    expect(fixture.rows).toHaveLength(1);
    expect(fixture.rows[0]).toMatchObject({ ma1: 21, timeframe_mas: null });
  });
  it('rejects index writes and the admin list from anyone but the administrator', async () => {
    const fixture = handlerFixture([twii], 1, true, 'index_configs', false, { lineSub: 'U11111111111111111111111111111111' });
    expect((await fixture.request({ action: 'admin.index.save', ticker: '^TWII', name: '台灣加權指數', mas: [5], timeframeMas: { '1W': [5] } })).status).toBe(403);
    expect((await fixture.request({ action: 'admin.index.list' })).status).toBe(403);
    expect(fixture.rows[0]).toMatchObject({ ma1: 20, timeframe_mas: { '1W': [10] } });
    // …while the public read still answers them.
    expect((await fixture.publicRequest({ action: 'index.list' })).status).toBe(200);
  });
  it('saves daily MAs before the column exists and answers 503 instead of dropping weekly/monthly data', async () => {
    const legacy: Row = { ...twii };
    delete legacy.timeframe_mas;
    const fixture = handlerFixture([legacy], 1, true, 'index_configs', false, { missingTimeframeColumn: true });
    const save = (body: Row) => fixture.request({ action: 'admin.index.save', ticker: '^TWII', name: '台灣加權指數', ...body });
    expect((await save({ mas: [13] })).status).toBe(200);
    expect((await save({ mas: [14], timeframeMas: null })).status).toBe(200);
    expect(fixture.rows[0]).toMatchObject({ ma1: 14 });
    expect(fixture.rows[0]).not.toHaveProperty('timeframe_mas');
    const weekly = await save({ mas: [14], timeframeMas: { '1W': [10] } });
    expect(weekly.status).toBe(503);
    expect(weekly.body.error).toContain('週／月均線欄位尚未建立');
    expect(fixture.rows[0]).not.toHaveProperty('timeframe_mas');
  });
});
