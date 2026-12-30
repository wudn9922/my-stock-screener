import { readBoundedPages } from '../../supabase/functions/_shared/readBoundedPages';
import 'fake-indexeddb/auto';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { transformSync } from 'esbuild';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as accountIdentity from '../../supabase/functions/_shared/accountIdentity';
import * as deviceSession from '../../supabase/functions/_shared/deviceSession';
import * as lineIdToken from '../../supabase/functions/_shared/lineIdToken';
import * as storageAccess from '../../supabase/functions/_shared/storageAccess';
import { AppStore } from '../src/app/AppStore';
import { DrawingSync, digest, type DrawingSyncStatus, type SyncMeta } from '../src/cloud/DrawingSync';
import { createDrawingCloudApi } from '../src/cloud/drawingCloudApi';
import { drawingDigests, mergeDrawings } from '../src/cloud/drawingMerge';
import type { Drawing } from '../src/drawing/DrawingModel';
import { IndexedDBStore } from '../src/storage/IndexedDBStore';

const USER = 'U11111111111111111111111111111111';
const HOUR = 3_600_000;
const line = (id: string, price = 100): Drawing => ({
  id, symbol: 'AAPL', type: 'horizontal',
  points: [{ time: 1700000000, logical: 10, price, timeframe: '1D' }],
  locked: false, visible: true, style: { color: '#5ca9ff', lineWidth: 2 }, scope: { timeframes: ['1D'] },
});

type Row = Record<string, unknown>;
type SaveBody = { ok: boolean; updatedAt?: number; error?: string; conflict?: { symbol: string; drawings: Drawing[]; updatedAt: number } };

/** jsonb returns object keys ordered by length, then alphabetically. */
function jsonb<T>(value: T): T {
  if (Array.isArray(value)) return value.map(jsonb) as T;
  if (!value || typeof value !== 'object') return value;
  return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.length - b.length || (a < b ? -1 : 1))
    .map(([key, item]) => [key, jsonb(item)])) as T;
}

/** Runs the deployed handler on an in-memory chart_drawings table with its (user, ticker, timeframe) key. */
function cloud() {
  const rows: Row[] = [];
  /** Awaited after each single-row read, to interleave two requests. */
  const hooks: { afterRead?: () => Promise<void> } = {};
  const from = (table: string) => {
    const filters: [string, unknown][] = [];
    let operation: 'read' | 'update' | 'upsert' = 'read', values: Row = {}, single = false;
    const run = async () => {
      if (table === storageAccess.STORAGE_ACCESS_TABLE)
        return { data: { line_user_id: USER, storage_mode: 'cloud', label: '', updated_at: '2026-10-23T08:00:00.000Z' }, error: null };
      expect(table).toBe('chart_drawings');
      const matched = rows.filter((row) => filters.every(([key, value]) => row[key] === value));
      if (operation === 'read') {
        const data = structuredClone(single ? matched[0] ?? null : matched);
        if (single) await hooks.afterRead?.();
        return { data, error: null };
      }
      // PostgREST prints timestamptz with an offset, not "Z"
      const stored = { ...jsonb(structuredClone(values)), updated_at: String(values.updated_at).replace('Z', '+00:00') };
      if (operation === 'update') {
        matched.forEach((row) => Object.assign(row, stored));
        return { data: matched.map((row) => ({ updated_at: row.updated_at })), error: null };
      }
      if (rows.some((row) => row.ticker === values.ticker && row.timeframe === values.timeframe)) return { data: [], error: null };
      rows.push(stored);
      return { data: [{ updated_at: stored.updated_at }], error: null };
    };
    const query = {
      select: () => query,
      eq: (key: string, value: unknown) => { filters.push([key, value]); return query; },
      gt: (key: string, value: string) => { expect(key).toBe('ticker'); expect(value).not.toBe(''); return query; },
      order: () => query,
      limit: () => query,
      maybeSingle: () => { single = true; return query; },
      update: (next: Row) => { operation = 'update'; values = next; return query; },
      upsert: (next: Row, options: { ignoreDuplicates?: boolean }) => {
        expect(options.ignoreDuplicates).toBe(true);
        operation = 'upsert'; values = next; return query;
      },
      then: (resolve: (value: unknown) => unknown, reject: (error: unknown) => unknown) => run().then(resolve, reject),
    };
    return query;
  };
  let serve!: (request: Request) => Promise<Response>;
  const source = readFileSync(new URL('../../supabase/functions/chart-drawings/index.ts', import.meta.url), 'utf8').replace(/^import .*;\r?\n/gm, '');
  runInNewContext(transformSync(source, { loader: 'ts', target: 'es2022', format: 'cjs' }).code, {
    ...accountIdentity, ...deviceSession, ...lineIdToken, ...storageAccess, readBoundedPages,
    Deno: { env: { get: (name: string) => name === 'ADMIN_LINE_USER_ID' ? USER : 'offline-test-only' }, serve: (callback: typeof serve) => { serve = callback; } },
    createClient: () => ({ from }),
    fetch: async () => Response.json({ sub: USER }),
    Request, Response, console: { error: () => undefined },
  });
  const requests: Row[] = [];
  const fetcher = (async (_url, init) => {
    requests.push(JSON.parse(String(init?.body)) as Row);
    return serve(new Request('https://offline.invalid/', init));
  }) as typeof fetch;
  const save = async (body: Row) => {
    const response = await fetcher('', { method: 'POST', body: JSON.stringify({ action: 'atlas.save', idToken: 'token', symbol: 'AAPL', ...body }) });
    return { status: response.status, body: await response.json() as SaveBody };
  };
  return {
    rows, hooks, requests, fetcher, save,
    ids: () => ((rows[0]?.drawings ?? []) as Drawing[]).map((drawing) => drawing.id).sort(),
    version: () => Date.parse(String(rows[0]?.updated_at)),
  };
}

/** The rule of the function deployed before baseUpdatedAt: the newer updatedAt wins, the base is ignored. */
function oldCloud() {
  let record: { symbol: string; drawings: Drawing[]; updatedAt: number } | null = null;
  const fetcher = (async (_url, init) => {
    const body = JSON.parse(String(init?.body)) as { action: string; symbol: string; drawings: Drawing[]; updatedAt: number };
    if (body.action === 'atlas.list') return Response.json({ ok: true, records: record ? [record] : [] });
    const updatedAt = Math.min(body.updatedAt, Date.now());
    if (record && record.updatedAt > updatedAt) return Response.json({ ok: false, conflict: record });
    record = { symbol: body.symbol, drawings: jsonb(body.drawings), updatedAt };
    return Response.json({ ok: true, updatedAt });
  }) as typeof fetch;
  return { fetcher, ids: () => (record?.drawings ?? []).map((drawing) => drawing.id).sort() };
}

const devices: { sync: DrawingSync; storage: IndexedDBStore; store: AppStore }[] = [];
afterEach(async () => {
  for (const { sync, store, storage } of devices.splice(0)) { sync.stop(); await store.flush(); await storage.close(); }
});

async function device(fetcher: typeof fetch, options: { clock?: number; local?: Drawing[]; meta?: SyncMeta } = {}) {
  const storage = new IndexedDBStore('sync-merge-' + crypto.randomUUID()), store = new AppStore(storage);
  await store.initialize();
  if (options.local) store.updateSymbol('AAPL', (state) => ({ ...state, drawings: options.local! }));
  const meta: Record<string, SyncMeta> = options.meta ? { AAPL: options.meta } : {};
  let status: DrawingSyncStatus = 'syncing';
  const sync = new DrawingSync(
    store,
    createDrawingCloudApi(() => 'token', 'https://offline.invalid/', fetcher),
    { get: (symbol) => meta[symbol] ?? {}, set: (symbol, value) => { meta[symbol] = structuredClone(value); } },
    { debounceMs: 1, retryMs: 60_000, now: () => Date.now() + (options.clock ?? 0), onStatus: (next) => { status = next; } },
  );
  devices.push({ sync, store, storage });
  const settled = (expected: DrawingSyncStatus = 'synced') => vi.waitFor(() => expect(status).toBe(expected));
  const drawings = () => store.symbol('AAPL').drawings;
  return {
    store, sync, meta, settled, drawings,
    ids: () => drawings().map((drawing) => drawing.id).sort(),
    price: (id: string) => drawings().find((drawing) => drawing.id === id)?.points[0].price,
    /** Local edit without waiting for its upload. */
    edit: (change: (drawings: Drawing[]) => Drawing[]) => store.commitDrawings('AAPL', change(drawings()), 'edit', '1D'),
    pull: async () => { await sync.pull(); await settled(); },
    start: async () => { await sync.start(); await settled(); },
  };
}
const add = (id: string, price?: number) => (drawings: Drawing[]) => [...drawings, line(id, price)];
const remove = (id: string) => (drawings: Drawing[]) => drawings.filter((drawing) => drawing.id !== id);
const move = (id: string, price: number) => (drawings: Drawing[]) => drawings.map((drawing) => drawing.id === id ? line(id, price) : drawing);

/** Two devices that both hold `shared` as the synced state. */
async function pair(fetcher: typeof fetch, clocks: [number, number] = [0, 0], shared = ['shared']) {
  const a = await device(fetcher, { clock: clocks[0] }), b = await device(fetcher, { clock: clocks[1] });
  await a.start();
  a.edit((drawings) => [...drawings, ...shared.map((id) => line(id))]);
  await a.settled();
  await b.start();
  expect(b.ids()).toEqual([...shared].sort());
  return { a, b };
}

describe('two devices editing the same symbol', () => {
  it.each([['equal clocks', 0, 0], ['a slow second writer', 0, -HOUR], ['a slow first writer', -HOUR, 0], ['a fast second writer', 0, HOUR]])(
    'keeps both lines when the second device never saw the first edit (%s)', async (_name, clockB, clockA) => {
      const server = cloud(), { a, b } = await pair(server.fetcher, [clockA, clockB]);
      b.edit(add('from-b'));
      await b.settled();
      a.edit(add('from-a'));
      await a.settled();
      expect(server.ids()).toEqual(['from-a', 'from-b', 'shared']);
      expect(a.ids()).toEqual(['from-a', 'from-b', 'shared']);
      await b.pull();
      expect(b.ids()).toEqual(['from-a', 'from-b', 'shared']);
    });

  it('merges unsent local edits on pull, also on a slow clock', async () => {
    const server = cloud(), { a, b } = await pair(server.fetcher, [-HOUR, 0]);
    b.edit(add('from-b'));
    await b.settled();
    a.edit(add('from-a'));
    await a.sync.pull();
    await a.settled();
    expect(a.ids()).toEqual(['from-a', 'from-b', 'shared']);
    expect(server.ids()).toEqual(['from-a', 'from-b', 'shared']);
  });

  it('keeps a deletion of a line the other device did not touch, whichever side deleted it', async () => {
    const server = cloud(), { a, b } = await pair(server.fetcher, [0, 0], ['one', 'two', 'three']);
    b.edit(remove('one'));
    await b.settled();
    a.edit((drawings) => add('new')(remove('two')(drawings)));
    await a.settled();
    expect(server.ids()).toEqual(['new', 'three']);
    expect(a.ids()).toEqual(['new', 'three']);
    await b.pull();
    expect(b.ids()).toEqual(['new', 'three']);
  });

  it('keeps an edit over a deletion in either direction', async () => {
    const server = cloud(), { a, b } = await pair(server.fetcher, [0, 0], ['one', 'two']);
    b.edit((drawings) => move('two', 222)(remove('one')(drawings)));
    await b.settled();
    a.edit((drawings) => move('one', 111)(remove('two')(drawings)));
    await a.settled();
    await b.pull();
    for (const side of [a, b]) {
      expect(side.ids()).toEqual(['one', 'two']);
      expect([side.price('one'), side.price('two')]).toEqual([111, 222]);
    }
  });

  it('gives a line edited on both sides to the newer edit', async () => {
    const server = cloud(), { a, b } = await pair(server.fetcher);
    b.edit(move('shared', 200));
    await b.settled();
    await new Promise((resolve) => setTimeout(resolve, 5));
    a.edit(move('shared', 300));
    await a.settled();
    await b.pull();
    expect([a.price('shared'), b.price('shared')]).toEqual([300, 300]);

    const slow = cloud(), other = await pair(slow.fetcher, [-HOUR, 0]);
    other.b.edit(move('shared', 200));
    await other.b.settled();
    other.a.edit(move('shared', 300));
    await other.a.settled();
    expect([other.a.price('shared'), other.b.price('shared')]).toEqual([200, 200]);
  });

  it('merges simultaneous saves, including the first save of a symbol', async () => {
    for (const shared of [[], ['shared']]) {
      const server = cloud();
      const a = await device(server.fetcher), b = await device(server.fetcher);
      await a.start();
      if (shared.length) { a.edit(add('shared')); await a.settled(); }
      await b.start();
      // Both requests read the same version before either writes
      let waiting = 0, release!: () => void;
      const both = new Promise<void>((resolve) => { release = resolve; });
      server.hooks.afterRead = () => { if (++waiting === 2) release(); return both; };
      a.edit(add('from-a'));
      b.edit(add('from-b'));
      await Promise.all([a.settled(), b.settled()]);
      expect(waiting).toBeGreaterThan(2);
      expect(server.ids()).toEqual(['from-a', 'from-b', ...shared]);
      await Promise.all([a.pull(), b.pull()]);
      expect(a.ids()).toEqual(server.ids());
      expect(b.ids()).toEqual(server.ids());
    }
  });

  it('does not upload, merge or clear undo history on a pull without news', async () => {
    const server = cloud(), { a } = await pair(server.fetcher);
    const before = server.requests.length;
    await a.pull();
    expect(server.requests.slice(before).map((request) => request.action)).toEqual(['atlas.list']);
    expect(a.store.history('AAPL', '1D').canUndo).toBe(true);
  });

  it('serializes saves, so deleting a line whose upload is in flight does not bring it back', async () => {
    const server = cloud(), { a } = await pair(server.fetcher);
    let release!: () => void;
    const held = new Promise<void>((resolve) => { release = resolve; });
    server.hooks.afterRead = () => held;
    const before = server.requests.length;
    a.edit(add('brief'));
    await vi.waitFor(() => expect(server.requests.length).toBe(before + 1));
    a.edit(remove('brief'));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(server.requests.length).toBe(before + 1);
    release();
    await a.settled();
    expect(a.ids()).toEqual(['shared']);
    expect(server.ids()).toEqual(['shared']);
  });

  it('keeps every line on this device and reports an error when the merged symbol exceeds the cloud limit', async () => {
    const server = cloud(), { a, b } = await pair(server.fetcher);
    const many = (prefix: string) => (drawings: Drawing[]) => [...drawings, ...Array.from({ length: 160 }, (_, i) => line(`${prefix}${i}`))];
    b.edit(many('b'));
    await b.settled();
    a.edit(many('a'));
    await a.settled('error');
    expect(a.drawings()).toHaveLength(321);
    expect(server.ids()).toHaveLength(161);
    a.edit((drawings) => drawings.filter((drawing) => !drawing.id.startsWith('b')));
    await a.settled();
    expect(server.ids()).toHaveLength(161);
  });

  it('stops after three conflicts in a row and reports an error without losing the line', async () => {
    let saves = 0;
    const { settled, start, edit, ids } = await device((async (_url, init) => {
      const { action } = JSON.parse(String(init?.body)) as { action: string };
      if (action === 'atlas.list') return Response.json({ ok: true, records: [] });
      saves++;
      return Response.json({ ok: false, conflict: { symbol: 'AAPL', drawings: [line(`other-${saves}`)], updatedAt: Date.now() + saves } });
    }) as typeof fetch);
    await start();
    edit(add('mine'));
    await settled('error');
    expect(saves).toBe(3);
    expect(ids()).toContain('mine');
  });

  it('never overwrites a cloud copy it cannot read', async () => {
    const server = cloud(), { a } = await pair(server.fetcher);
    expect((await server.save({ drawings: [{ id: 'future-tool', symbol: 'AAPL' }], updatedAt: Date.now(), baseUpdatedAt: server.version() })).body.ok).toBe(true);
    a.edit(add('mine'));
    await a.settled('error');
    expect(a.ids()).toEqual(['mine', 'shared']);
    expect(server.ids()).toEqual(['future-tool']);
  });
});

describe('metadata from before per-drawing digests', () => {
  const wire = (drawings: Drawing[]) => digest(JSON.stringify(jsonb(drawings)));
  async function seeded(drawings: Drawing[]) {
    const server = cloud();
    const saved = await server.save({ drawings, updatedAt: Date.now() - HOUR });
    return { server, version: saved.body.updatedAt! };
  }

  it('merges as a union when the last synced state is unknown', async () => {
    for (const meta of [undefined, { editedAt: 5 }, { editedAt: Date.now(), synced: 'something-else' }]) {
      const { server } = await seeded([line('cloud')]);
      const a = await device(server.fetcher, { local: [line('mine')], meta });
      await a.start();
      expect(a.ids()).toEqual(['cloud', 'mine']);
      expect(server.ids()).toEqual(['cloud', 'mine']);
    }
  });

  it('recognises unchanged local drawings, so another device\'s deletion still applies', async () => {
    const { server, version } = await seeded([line('kept')]);
    const local = [line('kept'), line('deleted-elsewhere')];
    const a = await device(server.fetcher, { local, meta: { editedAt: version - 1, synced: wire(local) } });
    await a.start();
    expect(a.ids()).toEqual(['kept']);
  });

  it('recognises an unchanged cloud copy, so an unsent local deletion still applies', async () => {
    const cloudCopy = [line('kept'), line('deleted-here')];
    const { server, version } = await seeded(cloudCopy);
    const a = await device(server.fetcher, { local: [line('kept')], meta: { editedAt: version + 1, synced: wire(cloudCopy) } });
    await a.start();
    expect(a.ids()).toEqual(['kept']);
    expect(server.ids()).toEqual(['kept']);
  });

  it('keeps the synced parts when the first edit comes before the first pull', async () => {
    const local = [line('one'), line('two')];
    const { server, version } = await seeded([...local, line('from-b')]);
    const a = await device(server.fetcher, { local, meta: { editedAt: version - 1, synced: wire(local) } });
    const starting = a.sync.start(); // the list request is still pending
    a.edit(remove('one'));
    await starting;
    await a.settled();
    expect(server.ids()).toEqual(['from-b', 'two']);
  });

  it('does not take drawings missing from local storage for a deletion when no edit was recorded', async () => {
    const both = [line('one'), line('two')];
    const { server, version } = await seeded(both);
    const meta = { editedAt: version, version, synced: wire(both), base: drawingDigests(both) };
    const idle = await device(server.fetcher, { local: [line('one')], meta });
    await idle.start();
    expect(idle.ids()).toEqual(['one', 'two']);
    const extra = await device(server.fetcher, { local: [...both, line('unrecorded')], meta });
    await extra.start();
    expect(server.ids()).toEqual(['one', 'two', 'unrecorded']);
    const editing = await device(server.fetcher, { local: [line('one')], meta });
    const starting = editing.sync.start();
    editing.edit(add('three'));
    await starting;
    await editing.settled();
    expect(server.ids()).toEqual(['one', 'three', 'two', 'unrecorded']);
  });
});

describe('new site with the previously deployed function', () => {
  it('syncs edits and deletions, and keeps lines drawn on a slow clock', async () => {
    const server = oldCloud(), { a, b } = await pair(server.fetcher, [0, -HOUR]);
    b.edit(add('slow'));
    await b.settled();
    expect(server.ids()).toEqual(['shared', 'slow']);
    await a.pull();
    a.edit(remove('shared'));
    await a.settled();
    await b.pull();
    expect(b.ids()).toEqual(['slow']);
  });

  it('merges when that function reports a newer edit', async () => {
    const server = oldCloud(), { a, b } = await pair(server.fetcher, [-HOUR, 0]);
    await new Promise((resolve) => setTimeout(resolve, 5));
    b.edit(add('from-b'));
    await b.settled();
    a.edit(add('from-a'));
    await a.settled();
    expect(server.ids()).toEqual(['from-a', 'from-b', 'shared']);
  });
});

describe('chart-drawings atlas.save', () => {
  it('keeps the newer-edit rule for requests without a base version', async () => {
    const server = cloud(), now = Date.now();
    expect((await server.save({ drawings: [line('one')], updatedAt: now - 1000 })).body).toEqual({ ok: true, updatedAt: now - 1000 });
    expect((await server.save({ drawings: [line('two')], updatedAt: now - 500 })).body).toEqual({ ok: true, updatedAt: now - 500 });
    expect((await server.save({ drawings: [line('late')], updatedAt: now - 800 })).body)
      .toEqual({ ok: false, conflict: { symbol: 'AAPL', drawings: [line('two')], updatedAt: now - 500 } });
    const ahead = (await server.save({ drawings: [line('three')], updatedAt: now + HOUR })).body;
    expect(ahead.ok).toBe(true);
    expect(ahead.updatedAt).toBeLessThanOrEqual(Date.now());
    expect(server.ids()).toEqual(['three']);
    // Same stamp again: still accepted, but it becomes a new version
    expect((await server.save({ drawings: [line('four')], updatedAt: ahead.updatedAt })).body).toEqual({ ok: true, updatedAt: ahead.updatedAt! + 1 });
  });

  it('compares versions instead of clocks when a base is sent, and always advances the version', async () => {
    const server = cloud();
    const first = (await server.save({ drawings: [line('one')], updatedAt: Date.now(), baseUpdatedAt: null })).body;
    const slow = (await server.save({ drawings: [line('one'), line('two')], updatedAt: 1, baseUpdatedAt: first.updatedAt })).body;
    expect(slow).toEqual({ ok: true, updatedAt: first.updatedAt! + 1 });
    for (const baseUpdatedAt of [first.updatedAt, null]) {
      expect((await server.save({ drawings: [], updatedAt: Date.now() + HOUR, baseUpdatedAt })).body)
        .toEqual({ ok: false, conflict: { symbol: 'AAPL', drawings: [line('one'), line('two')], updatedAt: slow.updatedAt } });
    }
    expect(server.ids()).toEqual(['one', 'two']);
    expect((await server.save({ drawings: [], updatedAt: 1, baseUpdatedAt: 'yesterday' })).status).toBe(400);
  });

  it('accepts the millisecond version of a row stored with microseconds', async () => {
    const server = cloud();
    server.rows.push({ line_user_id: USER, ticker: 'AAPL', timeframe: 'atlas', drawings: [], updated_at: '2026-12-01T00:00:00.123456+00:00' });
    const base = Date.parse('2026-12-01T00:00:00.123Z');
    expect((await server.save({ drawings: [line('one')], updatedAt: 1, baseUpdatedAt: base })).body).toEqual({ ok: true, updatedAt: base + 1 });
    expect(server.rows).toHaveLength(1);
  });

  it('lets one of two simultaneous saves win and returns a conflict to the other', async () => {
    for (const existing of [false, true]) {
      const server = cloud();
      const baseUpdatedAt = existing ? (await server.save({ drawings: [], updatedAt: Date.now() })).body.updatedAt! : null;
      let waiting = 0, release!: () => void;
      const both = new Promise<void>((resolve) => { release = resolve; });
      server.hooks.afterRead = () => { if (++waiting === 2) release(); return both; };
      const results = await Promise.all(['one', 'two'].map((id) => server.save({ drawings: [line(id)], updatedAt: Date.now(), baseUpdatedAt })));
      expect(results.map(({ body }) => body.ok).sort()).toEqual([false, true]);
      const winner = results.findIndex(({ body }) => body.ok);
      expect(results[1 - winner].body.conflict).toMatchObject({ drawings: [{ id: ['one', 'two'][winner] }], updatedAt: results[winner].body.updatedAt });
      expect(server.ids()).toEqual([['one', 'two'][winner]]);
    }
  });

  it('re-applies the newer-edit rule when an old request loses the race', async () => {
    const server = cloud(), now = Date.now();
    await server.save({ drawings: [], updatedAt: now - 5000 });
    let waiting = 0, release!: () => void;
    const both = new Promise<void>((resolve) => { release = resolve; });
    server.hooks.afterRead = () => { if (++waiting === 2) release(); return both; };
    await Promise.all([
      server.save({ drawings: [line('older')], updatedAt: now - 2000 }),
      server.save({ drawings: [line('newer')], updatedAt: now - 1000 }),
    ]);
    expect(server.ids()).toEqual(['newer']);
    expect(server.version()).toBe(now - 1000);
  });
});

describe('mergeDrawings', () => {
  it('ignores key order and rejects a cloud copy without unique ids', () => {
    const base = drawingDigests([line('one')]);
    expect(drawingDigests(jsonb([line('one')]))).toEqual(base);
    expect(mergeDrawings(base, [line('one')], jsonb([line('one')]), false)?.changesLocal).toBe(false);
    expect(mergeDrawings(base, [], [line('one'), line('one')], false)).toBeNull();
    expect(mergeDrawings(base, [], [null], false)).toBeNull();
  });
});
