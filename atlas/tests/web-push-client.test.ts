import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { MessageChannel, type MessagePort } from 'node:worker_threads';
import { webcrypto } from 'node:crypto';
import { IDBFactory } from 'fake-indexeddb';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { retireScreenerWorker } from '../src/auth/retireWorker';
import { configuredPublicKey } from '../src/push/pushConfig';
import { deviceLabel, pushSupport } from '../src/push/webPush';

const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const ANDROID = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36';
const KEY = 'BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8';
const pageTimeouts = new Set<ReturnType<typeof setTimeout>>();
const pageIntervals = new Set<ReturnType<typeof setInterval>>();
const realTimeout = globalThis.setTimeout;
const realInterval = globalThis.setInterval;
afterEach(() => {
  for (const timeout of pageTimeouts) clearTimeout(timeout);
  for (const interval of pageIntervals) clearInterval(interval);
  pageTimeouts.clear();
  pageIntervals.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

const host = (userAgent: string, options: { standalone?: boolean; push?: boolean; worker?: boolean; touch?: number } = {}) => ({
  navigator: { userAgent, platform: '', maxTouchPoints: options.touch ?? 5, standalone: options.standalone, ...(options.worker === false ? {} : { serviceWorker: {} }) } as unknown as Navigator,
  matchMedia: () => ({ matches: false }) as unknown as MediaQueryList,
  PushManager: options.push === false ? undefined : function PushManager() {},
  Notification: options.push === false ? undefined : function Notification() {},
});

describe('Web Push client support detection', () => {
  it('hides the feature without a valid public key', () => {
    expect(configuredPublicKey(undefined)).toBe('');
    expect(configuredPublicKey('not-a-key')).toBe('');
    expect(configuredPublicKey(` ${KEY} `)).toBe(KEY);
  });

  it('guides iPhone Safari to the Home Screen and supports the installed app and Android Chrome', () => {
    expect(pushSupport(host(IPHONE))).toBe('ios-install');
    expect(pushSupport(host(IPHONE, { standalone: true }))).toBe('supported');
    expect(pushSupport(host(IPHONE, { standalone: true, push: false }))).toBe('unsupported');
    expect(pushSupport(host(ANDROID))).toBe('supported');
    expect(pushSupport(host(`${ANDROID} Line/14.0.0`))).toBe('line');
    expect(pushSupport(host(ANDROID, { worker: false }))).toBe('unsupported');
    expect(deviceLabel(host(IPHONE, { standalone: true }))).toBe('iPhone · 主畫面 App');
    expect(deviceLabel(host(ANDROID))).toBe('Android · Chrome');
  });

  it('retiring the old screener worker keeps the opt-in push worker', async () => {
    const scope = 'https://example.test/my-stock-screener/atlas/';
    const push = { scope: `${scope}push/`, update: vi.fn(), unregister: vi.fn() };
    vi.stubGlobal('navigator', { serviceWorker: { getRegistrations: async () => [push] } });
    vi.stubGlobal('caches', { keys: async () => [], delete: vi.fn() });
    await retireScreenerWorker(scope);
    expect(push.unregister).not.toHaveBeenCalled();
  });
});

it('asks the browser to update an existing push worker at startup, and tolerates none', async () => {
  vi.stubEnv('VITE_WEB_PUSH_PUBLIC_KEY', KEY);
  vi.resetModules();
  const { startPushNavigation, pushScope } = await import('../src/push/pushConfig');
  vi.stubGlobal('location', new URL('https://atlas.example/'));
  const update = vi.fn(async () => undefined);
  const getRegistration = vi.fn(async () => ({ scope: pushScope(), update }));
  vi.stubGlobal('navigator', { serviceWorker: Object.assign(new EventTarget(), { getRegistration }) });
  startPushNavigation();
  await vi.waitFor(() => expect(update).toHaveBeenCalledTimes(1));
  expect(getRegistration).toHaveBeenCalledWith(pushScope());

  vi.stubGlobal('navigator', { serviceWorker: Object.assign(new EventTarget(), { getRegistration: async () => undefined }) });
  expect(() => startPushNavigation()).not.toThrow();
  const failing = vi.fn(async () => { throw new Error('offline'); });
  vi.stubGlobal('navigator', { serviceWorker: Object.assign(new EventTarget(), { getRegistration: async () => ({ scope: pushScope(), update: failing }) }) });
  startPushNavigation();
  await vi.waitFor(() => expect(failing).toHaveBeenCalled());
});

it('checks the push worker for updates again when a resumed app returns to the foreground, at most every 10 minutes', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.stubEnv('VITE_WEB_PUSH_PUBLIC_KEY', KEY);
  vi.resetModules();
  const { startPushNavigation, pushScope } = await import('../src/push/pushConfig');
  vi.stubGlobal('location', new URL('https://atlas.example/'));
  const update = vi.fn(async () => undefined);
  vi.stubGlobal('navigator', { serviceWorker: Object.assign(new EventTarget(), { getRegistration: async () => ({ scope: pushScope(), update }) }) });
  const doc = Object.assign(new EventTarget(), { visibilityState: 'visible' });
  vi.stubGlobal('document', doc);
  startPushNavigation();
  await vi.waitFor(() => expect(update).toHaveBeenCalledTimes(1));
  doc.dispatchEvent(new Event('visibilitychange'));
  await Promise.resolve();
  expect(update).toHaveBeenCalledTimes(1);
  vi.setSystemTime(Date.now() + 11 * 60 * 1000);
  doc.visibilityState = 'hidden';
  doc.dispatchEvent(new Event('visibilitychange'));
  await Promise.resolve();
  expect(update).toHaveBeenCalledTimes(1);
  doc.visibilityState = 'visible';
  doc.dispatchEvent(new Event('visibilitychange'));
  await vi.waitFor(() => expect(update).toHaveBeenCalledTimes(2));
  vi.useRealTimers();
});

const A = 'U' + '0'.repeat(32);
const B = 'U' + '1'.repeat(32);
const ROOT = 'https://wudn9922.github.io/my-stock-screener/atlas/';
const chart = (symbol = 'NVDA', tf = '1D') => new URL(`?page=chart&symbol=${symbol}&tf=${tf}`, ROOT).href;
const row = (id = 'tap-1', url = chart(), at = Date.now()) => ({ id, url, at, listed: true });

async function ownership(user = A, root = ROOT) {
  const { pushRoutingScope } = await import('../src/push/pushConfig');
  return { recipient: await pushRoutingScope(user), authorized: () => true, root: new URL(root) };
}

async function idb(factory: IDBFactory, key: string, data?: unknown) {
  return new Promise<unknown>((resolve, reject) => {
    const open = factory.open('atlas-push-tap', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('tap');
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const tx = open.result.transaction('tap', data ? 'readwrite' : 'readonly');
      const store = tx.objectStore('tap');
      const request = data ? store.put(data, key) : store.get(key);
      tx.oncomplete = () => { open.result.close(); resolve(request.result ?? null); };
      tx.onerror = () => { open.result.close(); reject(tx.error); };
    };
  });
}
const noShown = { getNotifications: async () => [] as Notification[] };

async function setupPage(options: { ios?: boolean; flag?: boolean; registered?: boolean; user?: string | null; search?: string } = {}) {
  vi.stubEnv('VITE_WEB_PUSH_PUBLIC_KEY', KEY);
  vi.resetModules();
  const push = await import('../src/push/pushConfig');
  // Unit test uses the Node Vite test base; the built site covers its production subpath in Playwright.
  const origin = 'https://atlas.example/';
  const location = new URL(origin + (options.search ?? '?page=watchlist'));
  const factory = new IDBFactory();
  vi.stubGlobal('indexedDB', factory);
  vi.stubGlobal('location', location);
  const record = vi.fn((_state: unknown, _title: string, href: string) => { location.href = href; });
  vi.stubGlobal('history', { pushState: record, replaceState: record });
  vi.stubGlobal('PopStateEvent', Event);
  vi.stubGlobal('dispatchEvent', vi.fn());
  const sw = new EventTarget(), life = new EventTarget();
  const doc = Object.assign(new EventTarget(), { visibilityState: 'visible' });
  const getNotifications = vi.fn(noShown.getNotifications);
  const getRegistration = vi.fn(async () => registration ? { scope: push.pushScope(), getNotifications, update: async () => {} } : undefined);
  let registration = options.registered !== false;
  vi.stubGlobal('navigator', { userAgent: options.ios ? IPHONE : ANDROID, platform: '', maxTouchPoints: 5,
    standalone: options.flag, serviceWorker: Object.assign(sw, {
      getRegistration,
    }),
  });
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: query === '(display-mode: standalone)' }));
  vi.stubGlobal('document', doc);
  vi.stubGlobal('addEventListener', life.addEventListener.bind(life));
  const account = { userId: options.user === undefined ? A : options.user, epoch: 1 };
  const changed = new EventTarget();
  // One test page's delayed visibility pulls must never run against the next
  // test's global navigator, history or IndexedDB double.
  vi.spyOn(globalThis, 'setTimeout').mockImplementation((...args: Parameters<typeof setTimeout>) => {
    const timeout = realTimeout(...args);
    pageTimeouts.add(timeout);
    return timeout;
  });
  if (!vi.isMockFunction(globalThis.setInterval)) {
    vi.spyOn(globalThis, 'setInterval').mockImplementation((...args: Parameters<typeof setInterval>) => {
      const interval = realInterval(...args);
      pageIntervals.add(interval);
      return interval;
    });
  }
  const ready = push.startPushNavigation({
    current: () => account.userId ? { userId: account.userId, epoch: account.epoch } : null,
    subscribe: callback => changed.addEventListener('change', callback),
  });
  const send = (tapId: string, scriptURL = push.pushScript()) => {
    const postMessage = vi.fn();
    sw.dispatchEvent(Object.assign(new Event('message'), {
      data: { type: 'atlas-push-open', tapId }, source: { scriptURL }, ports: [{ postMessage }],
    }));
    return postMessage;
  };
  const fixture = (id: string, symbol = 'NVDA', tf = '1D') => row(id, `${origin}?page=chart&symbol=${symbol}&tf=${tf}`);
  const seed = async (data: unknown, user = A) => idb(factory, 'account:' + await push.pushRoutingScope(user), data);
  const setAccount = (userId: string | null) => {
    Object.assign(account, { userId, epoch: account.epoch + 1 });
    changed.dispatchEvent(new Event('change'));
  };
  return { ready, location, record, factory, doc, life, seed, fixture, send, setAccount, getNotifications, getRegistration,
    unregister: () => { registration = false; } };
}

it('does not acknowledge or replace an OAuth URL until ready, then routes that tap once', async () => {
  const page = await setupPage({ search: '?code=login' });
  const tap = page.fixture('oauth');
  await page.seed({ taps: [tap] });
  const preAuthAck = page.send(tap.id);
  expect(preAuthAck).not.toHaveBeenCalled();
  expect(page.location.search).toBe('?code=login');
  await page.ready();
  expect(page.record).toHaveBeenCalledWith(null, '', tap.url);
  const bad = page.send(tap.id, 'https://atlas.example/elsewhere/push-sw.js');
  expect(bad).not.toHaveBeenCalled();
  const later = page.send(tap.id);
  await vi.waitFor(() => expect(later).toHaveBeenCalledWith(tap.id));
  expect(page.record).toHaveBeenCalledTimes(1);
});

it('preserves a cold-launch tap ID and does not route an older stock in the inbox', async () => {
  const page = await setupPage({ search: '#atlasPushTap=chosen' });
  const tap = page.fixture('chosen', 'AAPL', '1W');
  await page.seed({ taps: [page.fixture('other'), tap] });
  await page.ready();
  expect(page.location.href).toBe(tap.url);
  expect(page.record).toHaveBeenCalledTimes(1);
});

it('uses notification IDs, so two rapid notifications for the same chart are not collapsed', async () => {
  const page = await setupPage();
  await page.ready();
  const one = page.fixture('one'), two = page.fixture('two');
  await page.seed({ taps: [one, two] });
  const ackOne = page.send(one.id);
  await vi.waitFor(() => expect(ackOne).toHaveBeenCalledWith(one.id));
  page.location.search = '?page=markets';
  const ackTwo = page.send(two.id);
  await vi.waitFor(() => expect(ackTwo).toHaveBeenCalledWith(two.id));
  expect(page.record).toHaveBeenCalledTimes(2);
  page.location.search = '?page=watchlist';
  const duplicate = page.send(one.id);
  await vi.waitFor(() => expect(duplicate).toHaveBeenCalledWith(one.id));
  expect(page.record).toHaveBeenCalledTimes(2);
});

it('never opens the tap store as guest or without the exact registration; another account cannot consume the queued row', async () => {
  const page = await setupPage({ user: null });
  const tap = page.fixture('privateA');
  await page.seed({ taps: [tap] });
  await idb(page.factory, 'latest', { url: tap.url, at: Date.now() }); // Old worker wrote no owner proof.
  const openSpy = vi.spyOn(page.factory, 'open');
  await page.ready();
  const ack = page.send(tap.id);
  expect(openSpy).not.toHaveBeenCalled();
  page.setAccount(B);
  await vi.waitFor(() => expect(openSpy).toHaveBeenCalled());
  expect(page.record).not.toHaveBeenCalled();
  expect(ack).not.toHaveBeenCalled();
  const guestRecord = await idb(page.factory, 'latest');
  expect(guestRecord).toMatchObject({ url: tap.url });
  expect(await idb(page.factory, 'account:' + (await ownership()).recipient)).toMatchObject({ taps: [tap] });
  page.unregister();
  openSpy.mockClear();
  await page.ready();
  expect(openSpy).not.toHaveBeenCalled();
});

it('will not consume a pending iOS disappearance after account privilege changes during getNotifications', async () => {
  const factory = new IDBFactory();
  vi.stubGlobal('indexedDB', factory);
  const { takeDismissedPush } = await import('../src/push/pushConfig');
  const read = await ownership();
  const key = 'account:' + read.recipient;
  let authorized = true;
  const tap = row();
  await idb(factory, key, { pushes: [tap] });
  const registration = { getNotifications: async () => { authorized = false; return []; } };
  expect(await takeDismissedPush(registration, { ...read, authorized: () => authorized })).toBeNull();
  expect(await idb(factory, key)).toMatchObject({ pushes: [tap] });
});

it('takes a confirmed disappeared iOS notification after pageshow, then removes the private record', async () => {
  const interval = vi.spyOn(globalThis, 'setInterval').mockReturnValue(1 as unknown as ReturnType<typeof setInterval>);
  try {
    const page = await setupPage({ ios: true });
    await page.ready();
    const tap = page.fixture('resume', 'AAPL', '1W');
    await page.seed({ pushes: [tap] });
    page.life.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
    await vi.waitFor(() => expect(page.record).toHaveBeenCalledWith(null, '', tap.url));
    page.doc.visibilityState = 'hidden';
    page.doc.dispatchEvent(new Event('visibilitychange'));
    page.location.search = '?page=watchlist';
    page.doc.visibilityState = 'visible';
    page.doc.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(page.record).toHaveBeenCalledTimes(1));
  } finally { interval.mockRestore(); }
});

it('Android standalone does not infer taps from cleared notifications', async () => {
  const page = await setupPage();
  await page.seed({ pushes: [page.fixture('android')] });
  await page.ready();
  expect(page.getNotifications).not.toHaveBeenCalled();
  expect(page.record).not.toHaveBeenCalled();
});

it('rejects invalid or noncanonical tap routes and keeps the existing event digest destination', async () => {
  const { notificationUrl } = await import('../src/push/pushConfig');
  const base = new URL(ROOT);
  expect(notificationUrl(chart(), base)?.href).toBe(chart());
  expect(notificationUrl(ROOT + '?page=watchlist', base)?.href).toBe(ROOT + '?page=watchlist');
  for (const invalid of ['https://example.invalid/?page=chart&symbol=NVDA', ROOT + 'subdir/?page=chart&symbol=NVDA',
    ROOT + '?page=console', ROOT + '?page=chart&symbol=NVDA&tf=invalid'])
    expect(notificationUrl(invalid, base)).toBeNull();
});

it('atomically consumes a scoped explicit tap exactly once, rejecting stale, invalid and other-owner rows', async () => {
  const factory = new IDBFactory();
  vi.stubGlobal('indexedDB', factory);
  const { takeRecordedTap } = await import('../src/push/pushConfig');
  const read = await ownership();
  const tap = row();
  await idb(factory, 'account:' + read.recipient, { taps: [tap, row('old', tap.url, Date.now() - 121_000)] });
  expect(await takeRecordedTap(await ownership(B))).toBeNull();
  const results = await Promise.all([takeRecordedTap(read), takeRecordedTap(read)]);
  expect(results.filter(Boolean)).toHaveLength(1);
  expect(results.find(Boolean)).toMatchObject({ id: tap.id, url: new URL(tap.url) });
  expect(await takeRecordedTap(read, 'old')).toBeNull();
  expect(await idb(factory, 'account:' + read.recipient)).toMatchObject({ taps: [], handled: [{ id: tap.id, at: expect.any(Number) }] });
});

type Client = { url: string; visibilityState?: string; focused?: boolean; focus?: () => Promise<unknown>;
  postMessage?: (m: unknown, ports: MessagePort[]) => void; navigate?: (url: string) => Promise<unknown> };

/** The actual service-worker script runs in a fake worker, never against APNs or another endpoint. */
function worker(windows: Client[] = [], indexedDB = new IDBFactory(), timers?: Pick<typeof globalThis, 'setTimeout' | 'clearTimeout'>) {
  const listeners: Record<string, (event: unknown) => void> = {};
  const shown: { title: string; options: { tag: string; data: { url: string; pushId: string; recipient: string | null } } }[] = [];
  const opened: string[] = [];
  const listing = { listed: true };
  const self = {
    registration: {
      scope: ROOT + 'push/',
      showNotification: async (title: string, options: typeof shown[number]['options']) => { shown.push({ title, options }); },
      getNotifications: async () => (listing.listed ? shown.map(({ options }) => ({ data: options.data })) : []),
    },
    clients: { matchAll: async () => windows, openWindow: async (url: string) => { opened.push(url); }, claim: async () => {} },
    skipWaiting: () => {},
    addEventListener: (type: string, listener: (event: unknown) => void) => { listeners[type] = listener; },
  };
  const fastTimeout = (callback: () => void, ms: number) => setTimeout(callback, ms === 15000 ? 300 : Math.min(ms, 30));
  const source = readFileSync(new URL('../public/push-sw.js', import.meta.url), 'utf8');
  runInNewContext(source, { self, URL, crypto: webcrypto, Date, Number, String, MessageChannel, setTimeout: timers?.setTimeout ?? fastTimeout, clearTimeout: timers?.clearTimeout ?? clearTimeout, indexedDB });
  const dispatch = async (type: string, event: Record<string, unknown>) => {
    let pending: Promise<unknown> = Promise.resolve();
    listeners[type]({ ...event, waitUntil: (promise: Promise<unknown>) => { pending = promise; } });
    await pending;
  };
  const tap = async (data: object, isTrusted = true) => {
    const close = vi.fn();
    await dispatch('notificationclick', { isTrusted, notification: { close, data } });
    expect(close).toHaveBeenCalledTimes(1);
  };
  return { listeners, shown, opened, dispatch, listing, tap, source, indexedDB,
    show: async (data: Record<string, unknown>) => dispatch('push', { data: { json: () => data } }),
    notifications: { getNotifications: async () => shown.map(({ options }) => ({ data: options.data }) as Notification) } };
}

describe('push-only worker', () => {
  it('has no fetch handler or cache, displays a safe URL, and does not auto-route legacy ownerless payloads', async () => {
    const sw = worker();
    expect(Object.keys(sw.listeners).sort()).toEqual(['activate', 'install', 'message', 'notificationclick', 'push']);
    expect(sw.source).not.toMatch(/caches\.|addEventListener\('fetch'/);
    await sw.show({ url: 'https://evil.example/', title: 'Test' });
    expect(sw.shown[0]).toMatchObject({ title: 'Test', options: {
      data: { url: ROOT, pushId: expect.any(String), recipient: null }, icon: ROOT + 'icon-192.png', badge: ROOT + 'badge-96.png',
    } });
    await sw.show({ url: chart(), title: 'Legacy' });
    expect(sw.shown[1].options.data.pushId).not.toBe(sw.shown[0].options.data.pushId);
    await sw.tap(sw.shown[1].options.data);
    expect(sw.opened).toEqual([ROOT]);
  });

  it('routes the focused/visible Atlas client rather than the first stale window, and acknowledges the exact ID', async () => {
    const recipient = (await ownership()).recipient;
    const hidden = { url: ROOT, visibilityState: 'hidden', focus: vi.fn(), postMessage: vi.fn() };
    const visible = { url: ROOT + '?page=watchlist', focused: true, focus: vi.fn(async () => visible),
      postMessage: vi.fn((message: unknown, [port]: MessagePort[]) => {
        port.postMessage((message as { tapId: string }).tapId); port.close();
      }), navigate: vi.fn() };
    const sw = worker([{ ...visible, url: 'https://other.example/atlas/' }, hidden, visible]);
    await sw.tap({ url: chart(), recipient, pushId: 'focus' });
    expect(hidden.focus).not.toHaveBeenCalled();
    expect(hidden.postMessage).not.toHaveBeenCalled();
    expect(visible.focus).toHaveBeenCalled();
    expect(visible.postMessage.mock.calls[0][0]).toEqual({ type: 'atlas-push-open', tapId: 'focus' });
    expect(visible.navigate).not.toHaveBeenCalled();
    expect(sw.opened).toEqual([]);
  });

  it('navigates with only an opaque ID if ios refuses focus and routing times out; closed fallback keeps the same proof', async () => {
    const read = await ownership();
    const navigate = vi.fn(async () => ({ focus: async () => undefined }));
    const sw = worker([{ url: ROOT, focus: async () => { throw new Error(); }, navigate,
      postMessage: (_message, [port]) => { port.postMessage('other-id'); port.close(); } }]);
    const input = { url: chart('AAPL', '1W'), recipient: read.recipient, pushId: 'opaque' };
    await sw.tap(input);
    expect(navigate).toHaveBeenCalledWith(ROOT + '#atlasPushTap=opaque');
    const { takeRecordedTap } = await import('../src/push/pushConfig');
    vi.stubGlobal('indexedDB', sw.indexedDB);
    expect(await takeRecordedTap(read, 'opaque')).toMatchObject({ url: new URL(input.url) });
    const closed = worker();
    vi.stubGlobal('indexedDB', closed.indexedDB);
    await closed.tap(input);
    expect(closed.opened).toEqual([ROOT + '#atlasPushTap=opaque']);
    expect(await takeRecordedTap(read, 'opaque')).toMatchObject({ url: new URL(input.url) });
  });

  it('waits the actual 750 ms for acknowledgement while keeping the fallback scoped to the opaque tap ID', async () => {
    const read = await ownership();
    const input = { url: chart('AAPL', '1W'), recipient: read.recipient, pushId: 'ack-deadline' };
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      let posted!: () => void;
      const postedMessage = new Promise<void>(resolve => { posted = resolve; });
      const navigate = vi.fn(async () => ({ focus: async () => undefined }));
      const sw = worker([{ url: ROOT, navigate, postMessage: (_message, [port]) => { port.close(); posted(); } }],
        new IDBFactory(), { setTimeout, clearTimeout });
      const clicking = sw.tap(input);
      await postedMessage;
      await vi.advanceTimersByTimeAsync(749);
      expect(navigate).not.toHaveBeenCalled();
      expect(sw.opened).toEqual([]);
      await vi.advanceTimersByTimeAsync(1);
      await clicking;
      expect(navigate).toHaveBeenCalledExactlyOnceWith(ROOT + '#atlasPushTap=ack-deadline');
      expect(sw.opened).toEqual([]);
    } finally { vi.useRealTimers(); }
  });

  it('never infers a replaced same-tag notice, a group clear, an unlisted notice or a failed listing', async () => {
    const read = await ownership();
    const sw = worker();
    vi.stubGlobal('indexedDB', sw.indexedDB);
    const { takeDismissedPush } = await import('../src/push/pushConfig');
    const show = (symbol: string, tag: string) => sw.show({ routingScope: read.recipient, url: chart(symbol), tag });
    await show('NVDA', 'same');
    sw.shown.length = 0;
    await show('AAPL', 'same');
    expect(await takeDismissedPush(sw.notifications, read)).toBeNull();
    await show('MSFT', 'second');
    expect(await takeDismissedPush({ getNotifications: async () => { throw new Error(); } }, read)).toBeNull();
    sw.shown.length = 0;
    expect(await takeDismissedPush(sw.notifications, read)).toBeNull();
    sw.listing.listed = false;
    await show('META', 'unlisted');
    expect(await takeDismissedPush(noShown, read)).toBeNull();
  });

  it('takes the older of two visible notices and a late explicit click cannot resurrect its ID', async () => {
    const read = await ownership();
    const sw = worker();
    vi.stubGlobal('indexedDB', sw.indexedDB);
    const { takeDismissedPush, takeRecordedTap } = await import('../src/push/pushConfig');
    await sw.show({ routingScope: read.recipient, url: chart('NVDA'), tag: 'a' });
    await sw.show({ routingScope: read.recipient, url: chart('AAPL'), tag: 'b' });
    expect(await takeDismissedPush(sw.notifications, read)).toBeNull();
    const older = sw.shown.shift()!.options.data;
    expect(await takeDismissedPush(sw.notifications, read)).toMatchObject({ id: older.pushId, url: new URL(chart()) });
    await sw.tap(older);
    expect(await takeRecordedTap(read)).toBeNull();
    const other = sw.shown.pop()!.options.data;
    await sw.tap(other);
    expect(await takeRecordedTap(read)).toMatchObject({ id: other.pushId, url: new URL(chart('AAPL')) });
  });
});

it('bounds a stuck IndexedDB.open and closes its late connection without consuming, then accepts the next pull', async () => {
  const interval = vi.spyOn(globalThis, 'setInterval').mockReturnValue(1 as unknown as ReturnType<typeof setInterval>);
  try {
    const page = await setupPage({ ios: true });
    const tap = page.fixture('after-stall', 'AAPL');
    await page.seed({ taps: [tap] });
    const late = {} as IDBOpenDBRequest;
    const calls = vi.spyOn(page.factory, 'open').mockImplementationOnce(() => late);
    const initial = page.ready();
    await vi.waitFor(() => expect(calls).toHaveBeenCalledTimes(1));
    expect(page.record).not.toHaveBeenCalled();
    await initial;
    const close = vi.fn(), transaction = vi.fn();
    Object.defineProperty(late, 'result', { value: { close, transaction } });
    late.onsuccess?.call(late, new Event('success'));
    expect(close).toHaveBeenCalledTimes(1);
    expect(transaction).not.toHaveBeenCalled();
    page.doc.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(page.record).toHaveBeenCalledWith(null, '', tap.url));
    expect(page.record).toHaveBeenCalledTimes(1);
  } finally { interval.mockRestore(); }
});

it('releases an overdue getNotifications pull at five seconds without treating its delayed listing as a tap', async () => {
  const interval = vi.spyOn(globalThis, 'setInterval').mockReturnValue(1 as unknown as ReturnType<typeof setInterval>);
  try {
    const page = await setupPage({ ios: true });
    const old = page.fixture('old-listing', 'MSFT');
    let finish!: (value: Notification[]) => void;
    page.getNotifications.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    await page.seed({ pushes: [old] });
    const stalled = page.ready();
    await vi.waitFor(() => expect(page.getNotifications).toHaveBeenCalledTimes(1));
    const tap = page.fixture('resumed', 'AAPL');
    await page.seed({ pushes: [old], taps: [tap] });
    await stalled;
    expect(page.record).not.toHaveBeenCalled();
    // A timed-out empty result cannot claim the old notification or delete its record.
    finish([]);
    const own = await idb(page.factory, 'account:' + (await ownership()).recipient);
    expect(own).toMatchObject({ pushes: [old] });
    page.doc.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(page.record).toHaveBeenCalledWith(null, '', tap.url));
    expect(page.record).toHaveBeenCalledTimes(1);
  } finally { interval.mockRestore(); }
});

it('retains old notifications with recent listing evidence, but never guesses from an old first observation', async () => {
  const factory = new IDBFactory();
  vi.stubGlobal('indexedDB', factory);
  const { takeDismissedPush } = await import('../src/push/pushConfig');
  const read = await ownership();
  const key = 'account:' + read.recipient;
  const checkpoint = 1_800_000_000_000;
  const old = row('six-hours-old', chart('AAPL'), checkpoint - 6 * 3600_000);
  await idb(factory, key, { pushes: [old] });
  expect(await takeDismissedPush(noShown, { ...read, now: () => checkpoint })).toBeNull();
  await idb(factory, key, { pushes: [old] });
  const visible = { getNotifications: async () => [{ data: { pushId: old.id } } as Notification] };
  expect(await takeDismissedPush(visible, { ...read, now: () => checkpoint })).toBeNull();
  expect(await idb(factory, key)).toMatchObject({ pushes: [{ id: old.id, seenAt: checkpoint }] });
  expect(await takeDismissedPush(noShown, { ...read, now: () => checkpoint + 1000 })).toMatchObject({ id: old.id });
});

it('a missed SW acknowledgement must not replace a live OAuth return', async () => {
  const sw = worker([{ url: ROOT + '?code=offline-oauth-fixture', focus: async () => undefined, navigate: vi.fn(),
    postMessage: (_, [port]) => port.close() }]);
  await sw.tap({ recipient: (await ownership()).recipient, url: chart(), pushId: 'oauth-hold' });
  expect(sw.opened).toEqual([]);
  vi.stubGlobal('indexedDB', sw.indexedDB);
  const { takeRecordedTap } = await import('../src/push/pushConfig');
  expect(await takeRecordedTap(await ownership())).toMatchObject({ id: 'oauth-hold' });
});


it('an unresolved getRegistration is bounded and the next foreground pull may consume its click', async () => {
  const interval = vi.spyOn(globalThis, 'setInterval').mockReturnValue(1 as unknown as ReturnType<typeof setInterval>);
  try {
    const page = await setupPage({ ios: true });
    await page.ready();
    page.getRegistration.mockImplementationOnce(() => new Promise(() => {}));
    const late = page.ready();
    const tap = page.fixture('new-registration-click');
    await page.seed({ taps: [tap] });
    await late;
    expect(page.record).not.toHaveBeenCalled();
    page.doc.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(page.record).toHaveBeenCalledWith(null, '', tap.url));
  } finally { interval.mockRestore(); }
});


it('clears a late fragment from an already-consumed tap without rerouting', async () => {
  const page = await setupPage();
  const tap = page.fixture('late-launch');
  await page.seed({ taps: [tap] });
  await page.ready();
  expect(page.record).toHaveBeenCalledTimes(1);
  page.location.hash = 'atlasPushTap=late-launch';
  page.life.dispatchEvent(new Event('hashchange'));
  expect(page.location.href).toBe(tap.url);
  expect(page.record).toHaveBeenCalledTimes(2); // Initial route and fragment-only replace.
  expect(dispatchEvent).toHaveBeenCalledTimes(1);
});


it('foreground polling refreshes listing evidence but never routes a disappeared alert', async () => {
  const calls = vi.spyOn(globalThis, 'setInterval').mockReturnValue(1 as unknown as ReturnType<typeof setInterval>);
  try {
    const page = await setupPage({ ios: true });
    const tap = page.fixture('foreground-empty', 'MSFT');
    const visible = [{ data: { pushId: tap.id } } as Notification];
    page.getNotifications.mockResolvedValueOnce(visible);
    await page.seed({ pushes: [tap] });
    await page.ready();
    expect(calls).toHaveBeenCalledWith(expect.any(Function), 30000);
    const poll = calls.mock.calls.find(([, delay]) => delay === 30000)![0] as () => Promise<void>;
    await poll();
    expect(page.getNotifications).toHaveBeenCalledTimes(2);
    expect(page.record).not.toHaveBeenCalled();
    const key = 'account:' + (await ownership()).recipient;
    expect(await idb(page.factory, key)).toMatchObject({ pushes: [{ id: tap.id, listed: false }] });

    // A fresh, observed notification disappearing while the app is backgrounded may route,
    // but a plain focus, synthetic visible-only event or cold pageshow is not such a return.
    const later = page.fixture('actual-wake', 'AAPL');
    await page.seed({ pushes: [later] });
    page.doc.visibilityState = 'hidden';
    page.doc.dispatchEvent(new Event('visibilitychange'));
    page.doc.visibilityState = 'visible';
    page.doc.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(page.record).toHaveBeenCalledWith(null, '', later.url));
    expect(page.record).toHaveBeenCalledTimes(1);
  } finally { calls.mockRestore(); }
});

it('does not let a periodic foreground tick spend an unrelated wake grant', async () => {
  const timer = vi.spyOn(globalThis, 'setInterval').mockReturnValue(1 as unknown as ReturnType<typeof setInterval>);
  try {
    const page = await setupPage({ ios: true });
    await page.ready();
    const tap = page.fixture('periodic-while-restoring', 'MSFT');
    await page.seed({ pushes: [tap] });
    const poll = timer.mock.calls.find(([, delay]) => delay === 30000)![0] as () => Promise<void>;
    page.doc.visibilityState = 'hidden';
    page.doc.dispatchEvent(new Event('visibilitychange'));
    page.doc.visibilityState = 'visible';
    page.doc.dispatchEvent(new Event('visibilitychange'));
    // Start the independently scheduled 30-second handler before the wake callback.
    await poll();
    expect(page.getNotifications).not.toHaveBeenCalled();
    expect(page.record).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(page.record).toHaveBeenCalledWith(null, '', tap.url));
    expect(page.record).toHaveBeenCalledOnce();
  } finally { timer.mockRestore(); }
});

it('retries a stalled wake listing within the original grant and a late result cannot route twice', async () => {
  const interval = vi.spyOn(globalThis, 'setInterval').mockReturnValue(1 as unknown as ReturnType<typeof setInterval>);
  try {
    const page = await setupPage({ ios: true });
    await page.ready();
    const tap = page.fixture('real-wake-stalled', 'AAPL');
    await page.seed({ pushes: [tap] });
    let finish!: (value: Notification[]) => void;
    page.getNotifications.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    page.doc.visibilityState = 'hidden';
    page.doc.dispatchEvent(new Event('visibilitychange'));
    page.doc.visibilityState = 'visible';
    page.doc.dispatchEvent(new Event('visibilitychange'));
    await vi.waitFor(() => expect(page.getNotifications).toHaveBeenCalledTimes(1));
    expect(page.record).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(page.record).toHaveBeenCalledWith(null, '', tap.url), { timeout: 7500 });
    finish([]);
    const key = 'account:' + (await ownership()).recipient;
    expect(await idb(page.factory, key)).toMatchObject({ pushes: [], handled: [{ id: tap.id }] });
    expect(page.record).toHaveBeenCalledOnce();
  } finally { interval.mockRestore(); }
}, 9000);

it('only a trusted native click can take the chart fallback after the worker storage deadline', async () => {
  const factory = new IDBFactory();
  const stalled = {} as IDBOpenDBRequest;
  const spy = vi.spyOn(factory, 'open').mockImplementation(() => stalled);
  const sw = worker([], factory);
  const own = (await ownership()).recipient, other = (await ownership(B)).recipient;
  const input = { recipient: own, pushId: 'native-fallback', url: chart('AAPL', '1W') };
  // Explicitly simulate the trusted OS event, but keep the worker entirely inside the VM.
  const native = sw.tap(input);
  await vi.waitFor(() => expect(sw.opened).toEqual([ROOT + '#atlasPushTap=native-fallback']));
  expect(spy).toHaveBeenCalledTimes(1);
  const ask = async (recipient: string, url = ROOT) => {
    const postMessage = vi.fn();
    await sw.dispatch('message', { source: { url }, data: { type: 'atlas-push-take-native', tapId: input.pushId, recipient }, ports: [{ postMessage }] });
    return postMessage;
  };
  expect(await ask(other)).toHaveBeenCalledWith(null);
  expect(await ask(own, 'https://outside.invalid/')).not.toHaveBeenCalled();
  expect(await ask(own)).toHaveBeenCalledWith({ id: input.pushId, url: input.url });
  await native;
  expect(await ask(own)).toHaveBeenCalledWith(null);
  const close = vi.fn(), transaction = vi.fn();
  Object.defineProperty(stalled, 'result', { value: { close, transaction } });
  stalled.onsuccess?.call(stalled, new Event('success'));
  expect(close).toHaveBeenCalledOnce();
  expect(transaction).not.toHaveBeenCalled();

  await sw.tap({ ...input, pushId: 'synthetic' }, false);
  await sw.tap({ ...input, pushId: 'foreign', url: 'https://outside.invalid/?page=chart&symbol=AAPL' });
  expect(sw.opened.slice(-2)).toEqual([ROOT, ROOT]);
});
