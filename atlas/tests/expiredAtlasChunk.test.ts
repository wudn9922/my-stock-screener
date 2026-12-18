import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { reloadExpiredAtlasChunk } from '../src/app/expiredAtlasChunk';

vi.mock('../src/app/HostingMode', () => ({
  SCREENER_HOSTING: true, PUBLIC_BASE: '/my-stock-screener/atlas/',
}));

const base = 'https://example.test/my-stock-screener/atlas/';
const entry = 'index-OLDTEST1.js';
const newerEntry = 'index-NEWTEST1.js';
const newestEntry = 'index-NEWTEST2.js';
const legacyKey = 'atlas:screener:expired-build-reload';
const expired = new TypeError(`Failed to fetch dynamically imported module: ${base}assets/ChartPage-DELETED1.js`);

let where: { origin: string; href: string; reload: ReturnType<typeof vi.fn> };
let network: { onLine: boolean };
let visibility: { visibilityState: string; querySelector: ReturnType<typeof vi.fn> };
let store: Map<string, string>;
let probe: ReturnType<typeof vi.fn>;

function manifest(generations: string[][], version = 1) {
  return new Response(JSON.stringify({ version, generations }), { headers: { 'content-type': 'application/json' } });
}

beforeEach(() => {
  store = new Map();
  where = { origin: new URL(base).origin, href: base + '?page=chart&symbol=ANT#mock-opaque', reload: vi.fn() };
  network = { onLine: true };
  visibility = {
    visibilityState: 'visible',
    querySelector: vi.fn(() => ({ src: base + 'assets/' + entry })),
  };
  probe = vi.fn(() => Promise.resolve(manifest([[newerEntry, 'ChartPage-CURRENT1.js']])));
  vi.stubEnv('PROD', true);
  vi.stubGlobal('location', where);
  vi.stubGlobal('navigator', network);
  vi.stubGlobal('document', visibility);
  vi.stubGlobal('fetch', probe);
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => store.set(key, value),
    removeItem: (key: string) => store.delete(key),
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe('expired Atlas lazy module', () => {
  it.each([
    expired,
    new TypeError('Importing a module script failed.'),
    new TypeError(`error loading dynamically imported module: ${base}assets/ChartPage-DELETED1.js`),
  ])('retries exactly once without touching the incoming URL: %s', async error => {
    const original = where.href;
    await Promise.all([reloadExpiredAtlasChunk(error, () => true), reloadExpiredAtlasChunk(error, () => true)]);
    await reloadExpiredAtlasChunk(error, () => true);
    expect(where.reload).toHaveBeenCalledTimes(1);
    expect(where.href).toBe(original);
    expect([...store.entries()]).toEqual([
      [legacyKey + ':source:' + entry, '1'],
      [expect.stringMatching(/^atlas:screener:expired-build-reload:release:[0-9a-f]{64}$/), '1'],
    ]);
    expect(probe).toHaveBeenCalledExactlyOnceWith(new URL('asset-generations.json', base), {
      cache: 'no-store', credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer',
      signal: expect.any(AbortSignal),
    });
  });

  it('recovers after a second deployment in the same tab but never reuses a source entry', async () => {
    const original = where.href;
    await reloadExpiredAtlasChunk(expired, () => true);
    visibility.querySelector.mockReturnValue({ src: base + 'assets/' + newerEntry });
    probe.mockResolvedValueOnce(manifest([[newestEntry, 'ChartPage-NEWEST01.js']]));
    await reloadExpiredAtlasChunk(expired, () => true);
    await reloadExpiredAtlasChunk(expired, () => true);
    visibility.querySelector.mockReturnValue({ src: base + 'assets/' + entry });
    await reloadExpiredAtlasChunk(expired, () => true);
    expect(probe).toHaveBeenCalledTimes(2);
    expect(where.reload).toHaveBeenCalledTimes(2);
    expect(where.href).toBe(original);
    expect(store.size).toBe(4);
  });

  it('does not chain reloads through different retired entries for the same release', async () => {
    await reloadExpiredAtlasChunk(expired, () => true);
    visibility.querySelector.mockReturnValue({ src: base + 'assets/index-OLDER001.js' });
    // File order or a change in which prior generations are retained isn't a new release.
    probe.mockResolvedValueOnce(manifest([['ChartPage-CURRENT1.js', newerEntry], ['index-RETAINED.js']]));
    await reloadExpiredAtlasChunk(expired, () => true);
    expect(probe).toHaveBeenCalledTimes(2);
    expect(where.reload).toHaveBeenCalledOnce();
    expect(store.size).toBe(2);
  });

  it('migrates the unknown legacy retry to the current entry without disabling future releases', async () => {
    store.set(legacyKey, '1');
    await reloadExpiredAtlasChunk(expired, () => true);
    await reloadExpiredAtlasChunk(expired, () => true);
    expect(probe).not.toHaveBeenCalled();
    expect(where.reload).not.toHaveBeenCalled();
    expect([...store.entries()]).toEqual([[legacyKey + ':source:' + entry, '1']]);
    visibility.querySelector.mockReturnValue({ src: base + 'assets/' + newerEntry });
    probe.mockResolvedValueOnce(manifest([[newestEntry]]));
    await reloadExpiredAtlasChunk(expired, () => true);
    expect(where.reload).toHaveBeenCalledOnce();
  });

  it.each([
    new TypeError('Failed to fetch'), new TypeError('Load failed'),
    new Error(expired.message),
    new TypeError('Failed to fetch dynamically imported module: https://other.test/assets/ChartPage-DELETED1.js'),
    new TypeError(`Failed to fetch dynamically imported module: ${base}api/data.json`),
  ])('does not probe or reload for non-Atlas/API errors: %s', async error => {
    await reloadExpiredAtlasChunk(error, () => true);
    expect(probe).not.toHaveBeenCalled();
    expect(where.reload).not.toHaveBeenCalled();
  });

  it.each([
    () => manifest([[entry]]), () => manifest([[newerEntry], [entry]]),
    () => manifest([[newerEntry], ['../index-OLDEST01.js']]), () => manifest([[newerEntry]], 2),
    () => manifest([['ChartPage-DELETED1.js']]),
    () => new Response('Temporary outage', { status: 503 }),
    () => new Response('{"version":', { headers: { 'content-type': 'application/json' } }),
  ])('requires a valid new graph and proof that the old one is gone', async makeResponse => {
    probe.mockResolvedValueOnce(makeResponse());
    await reloadExpiredAtlasChunk(expired, () => true);
    expect(probe).toHaveBeenCalledOnce();
    expect(where.reload).not.toHaveBeenCalled();
    expect(store.size).toBe(0);
  });

  it('does not reload for offline, hidden or unmounted tabs, even during a delayed probe', async () => {
    network.onLine = false;
    await reloadExpiredAtlasChunk(expired, () => true);
    network.onLine = true;
    visibility.visibilityState = 'hidden';
    await reloadExpiredAtlasChunk(expired, () => true);
    visibility.visibilityState = 'visible';
    await reloadExpiredAtlasChunk(expired, () => false);
    expect(probe).not.toHaveBeenCalled();
    let active = true;
    const attempted = reloadExpiredAtlasChunk(expired, () => active);
    active = false;
    await attempted;
    expect(probe).toHaveBeenCalledOnce();
    expect(where.reload).not.toHaveBeenCalled();
  });

  it('does not reload after the user or a notification changes the route during the probe', async () => {
    const attempted = reloadExpiredAtlasChunk(expired, () => true);
    where.href = base + '?page=chart&symbol=2330.TW#other-handoff';
    await attempted;
    expect(where.reload).not.toHaveBeenCalled();
    expect(store.size).toBe(0);
  });

  it('does not reload if the source marker writes but the replacement marker cannot', async () => {
    vi.stubGlobal('sessionStorage', {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => {
        if (key.includes(':release:')) throw new DOMException('Storage full', 'QuotaExceededError');
        store.set(key, value);
      },
    });
    await reloadExpiredAtlasChunk(expired, () => true);
    await reloadExpiredAtlasChunk(expired, () => true);
    expect(probe).toHaveBeenCalledOnce();
    expect(where.reload).not.toHaveBeenCalled();
  });

  it('fails closed when the per-tab loop guard cannot be persisted', async () => {
    vi.stubGlobal('sessionStorage', {
      getItem: () => null,
      setItem: () => { throw new DOMException('Storage denied', 'SecurityError'); },
    });
    await reloadExpiredAtlasChunk(expired, () => true);
    expect(probe).toHaveBeenCalledOnce();
    expect(where.reload).not.toHaveBeenCalled();
  });
});
