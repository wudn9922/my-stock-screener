import { createHash } from 'node:crypto';
import type { Page } from '@playwright/test';
import { accessEnvelope, accountDatabase, DEVICE_USER_ID, mockEmptyCloudDrawings } from './account-fixture';

export const IPHONE_SAFARI = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
export const ANDROID_CHROME = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36';
export const TOKEN = `atlasdev.${'p'.repeat(43)}`;
export const ENDPOINT = 'https://web.push.apple.com/QAtlasTestDevice';

type NativeTapFixture = { id: string; symbol: string; tf: string; owner?: string };
interface Browser { ua: string; standalone?: boolean; standaloneDisplay?: boolean; push?: boolean; permission?: NotificationPermission; subscribed?: boolean; remembered?: boolean; userId?: string; hangFirstTapOpen?: boolean; nativeTap?: NativeTapFixture; captureForegroundPoll?: boolean }

/** Simulated browser capabilities: Web Push, the permission state and the push-only worker are stubs. */
export async function browser(page: Page, options: Browser) {
  await page.addInitScript(({ ua, standalone, standaloneDisplay, push, permission, subscribed, remembered, endpoint, token, user, hangFirstTapOpen, nativeTap, captureForegroundPoll }) => {
    Object.defineProperty(navigator, 'userAgent', { configurable: true, get: () => ua });
    Object.defineProperty(navigator, 'standalone', { configurable: true, get: () => standalone });
    if (standalone || standaloneDisplay) {
      const match = window.matchMedia.bind(window);
      window.matchMedia = query => {
        const result = match(query);
        if (query.includes('display-mode: standalone')) Object.defineProperty(result, 'matches', { value: true });
        return result;
      };
    }
    if (hangFirstTapOpen) {
      const open = indexedDB.open.bind(indexedDB);
      Object.assign(window, { __idbOpen: open });
      let held = false;
      indexedDB.open = (name, version) => {
        if (name === 'atlas-push-tap' && !held) {
          held = true;
          document.documentElement.dataset.tapOpenHeld = 'yes';
          // WebKit restore symptom: no success, error, or blocked event.
          return new EventTarget() as IDBOpenDBRequest;
        }
        return open(name, version);
      };
    }
    if (captureForegroundPoll) {
      const browserWindow: Window = window;
      const interval = browserWindow.setInterval.bind(browserWindow);
      browserWindow.setInterval = (handler: TimerHandler, delay?: number, ...args: unknown[]): number => {
        if (delay === 30000 && typeof handler === 'function') Object.assign(window, { __pollNativeNotice: handler });
        return interval(handler, delay, ...args);
      };
    }
    if (remembered) localStorage.setItem('atlas-device-session-v1', JSON.stringify({ token, userId: user }));
    const state = window as unknown as { pushLog: string[]; __pushTray: string[] };
    state.pushLog = [];
    state.__pushTray = [];
    if (!push) {
      Reflect.deleteProperty(window, 'PushManager');
      return;
    }
    const scope = new URL('push/', location.href.replace(/[?#].*$/, '')).href;
    let current: object | null = null;
    const subscription = {
      endpoint, options: { applicationServerKey: null },
      toJSON: () => ({ endpoint, keys: { p256dh: 'test', auth: 'test' } }),
      unsubscribe: async () => { state.pushLog.push('unsubscribe'); current = null; return true; },
    };
    if (subscribed) current = subscription;
    let taken = false;
    const active = {
      scriptURL: new URL('../push-sw.js', scope).href,
      postMessage: (message: { type: string; tapId: string; recipient: string }, [port]: MessagePort[]) => {
        if (message.type !== 'atlas-push-take-native') return;
        document.documentElement.dataset.nativeTapProbed = 'yes';
        if (!taken && nativeTap && nativeTap.id === message.tapId && nativeTap.scope === message.recipient) {
          taken = true;
          const url = new URL(`../?page=chart&symbol=${nativeTap.symbol}&tf=${nativeTap.tf}`, scope).href;
          port.postMessage({ id: nativeTap.id, url });
        } else port.postMessage(null);
      },
    };
    const registration = { scope, active, pushManager: { getSubscription: async () => current, subscribe: async () => (current = subscription) },
      getNotifications: async () => state.__pushTray.map(pushId => ({ data: { pushId } })),
      unregister: async () => { state.pushLog.push('unregister'); return true; } };
    Object.defineProperty(window, 'PushManager', { configurable: true, value: function PushManager() {} });
    Object.defineProperty(window, 'Notification', { configurable: true, value: Object.assign(function Notification() {}, {
      permission, requestPermission: async () => { state.pushLog.push('requestPermission'); return permission; },
    }) });
    Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: Object.assign(new EventTarget(), {
      getRegistration: async () => (current || state.pushLog.includes('register') ? registration : undefined),
      getRegistrations: async () => [],
      register: async () => { state.pushLog.push('register'); return registration; },
      startMessages: () => {},
    }) });
  }, { ua: options.ua, standalone: options.standalone ?? false, standaloneDisplay: options.standaloneDisplay ?? false, push: options.push ?? true, permission: options.permission ?? 'default',
    subscribed: options.subscribed ?? false, remembered: options.remembered ?? false, endpoint: ENDPOINT, token: TOKEN, user: options.userId ?? DEVICE_USER_ID, hangFirstTapOpen: options.hangFirstTapOpen,
    captureForegroundPoll: options.captureForegroundPoll,
    nativeTap: options.nativeTap ? { ...options.nativeTap,
      scope: createHash('sha256').update(`atlas-push-route-v1:${options.nativeTap.owner ?? DEVICE_USER_ID}`).digest('base64url') } : undefined });
}

const devices = (subscribed: boolean) => [
  ...(subscribed ? [{ id: '00000000-0000-4000-8000-000000000001', label: 'iPhone · 主畫面 App', service: 'Apple', createdAt: '2026-11-18T01:00:00Z', lastSuccessAt: '2026-11-19T01:32:00Z', failureCount: 0, current: true }] : []),
  { id: '00000000-0000-4000-8000-000000000002', label: 'Android · Chrome', service: 'Google', createdAt: '2026-11-10T08:00:00Z', lastSuccessAt: null, failureCount: 0, current: false },
];

export async function cloudAccount(page: Page, subscribed: boolean, user = DEVICE_USER_ID) {
  await mockEmptyCloudDrawings(page);
  const actions: Record<string, unknown>[] = [];
  let digestEnabled = false;
  await page.route('**/functions/v1/user-settings', route => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    actions.push(body);
    if (body.action === 'push.eventDigest.save') digestEnabled = body.enabled === true;
    const data = body.action === 'access.get' ? accessEnvelope(user, 'cloud').data
      : body.action === 'push.inbox.status' ? { enabled: false }
      : body.action === 'push.eventDigest.status' || body.action === 'push.eventDigest.save' ? { available: true, enabled: digestEnabled }
        : body.action === 'push.status' ? { devices: devices(subscribed && !actions.some(a => a.action === 'push.unsubscribe')), limit: 10, configured: true }
        : body.action === 'push.test' ? { devices: 2, sent: 2, removed: 0, failed: 0 }
          : body.action === 'push.unsubscribe' ? { removed: 1 } : [];
    return route.fulfill({ json: { ok: true, data } });
  });
  return actions;
}

type FixtureTap = { id: string; symbol: string; tf?: string; listed?: boolean };

const fixtureAccountKey = (user: string) => 'account:' + createHash('sha256')
  .update(`atlas-push-route-v1:${user}`).digest('base64url');

export async function seedTapInbox(page: Page, data: { taps?: FixtureTap[]; pushes?: FixtureTap[] }, user = DEVICE_USER_ID) {
  await page.evaluate(async ({ data, key }) => {
    const rows = (values: typeof data.taps) => (values ?? []).map(({ id, tf, symbol, listed = true }) => ({
      id, url: new URL(`./?page=chart&tf=${tf ?? '1D'}&symbol=${symbol}`, location.href).href,
      at: Date.now(), listed,
    }));
    await new Promise<void>((resolve, reject) => {
      const open = (window as typeof window & { __idbOpen?: IDBFactory['open'] }).__idbOpen ?? indexedDB.open.bind(indexedDB);
      const req = open('atlas-push-tap', 1);
      req.onupgradeneeded = () => req.result.createObjectStore('tap');
      req.onerror = () => reject(req.error);
      req.onsuccess = () => {
        const db = req.result;
        const tx = db.transaction('tap', 'readwrite');
        tx.objectStore('tap').put({ taps: rows(data.taps), pushes: rows(data.pushes) }, key);
        tx.oncomplete = () => { db.close(); resolve(); };
        tx.onerror = () => { db.close(); reject(tx.error); };
      };
    });
  }, { data, key: fixtureAccountKey(user) });
}

export async function setPushTray(page: Page, ids: string[]) {
  await page.evaluate(ids => { (window as Window & { __pushTray?: string[] }).__pushTray = ids; }, ids);
}

export async function hasPushWitness(page: Page, id: string, user = DEVICE_USER_ID) {
  return page.evaluate(({ id, key }) => new Promise<boolean>((resolve, reject) => {
    const open = indexedDB.open('atlas-push-tap', 1);
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const db = open.result;
      const tx = db.transaction('tap', 'readonly');
      const request = tx.objectStore('tap').get(key);
      tx.oncomplete = () => {
        db.close();
        const rows = request.result?.pushes as { id: string; listed: boolean; seenAt?: number }[] | undefined;
        resolve(rows?.some(row => row.id === id && row.listed && Number.isFinite(row.seenAt)) ?? false);
      };
      tx.onerror = () => { db.close(); reject(tx.error); };
    };
  }), { id, key: fixtureAccountKey(user) });
}

export async function tapNotification(page: Page, symbol: string, tf?: string) {
  const id = 'tap-click-' + Date.now();
  await seedTapInbox(page, { taps: [{ id, symbol, tf }] });
  return page.evaluate(tapId => {
    document.documentElement.dataset.originalPage = 'yes';
    const scriptURL = new URL('push-sw.js', location.href).href;
    const { port1, port2 } = new MessageChannel();
    return new Promise<boolean>(resolve => {
      const done = (success: boolean) => {
        clearTimeout(timer);
        port1.close();
        port2.close();
        resolve(success);
      };
      const timer = setTimeout(() => done(false), 2000);
      port1.onmessage = event => done(event.data === tapId);
      navigator.serviceWorker.dispatchEvent(Object.assign(new Event('message'), {
        source: { scriptURL }, data: { type: 'atlas-push-open', tapId }, ports: [port2],
      }));
    });
  }, id);
}

/** Same-origin neutral document, before the actual app makes any reads. No live API. */
export async function seedPreviousWorkspace(page: Page) {
  await page.route('**/__push_fixture', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Offline push fixture</title>' }));
  await page.goto('./__push_fixture');
  await page.evaluate(database => new Promise<void>((resolve, reject) => {
    localStorage.setItem('atlas-site-preferences-screener', JSON.stringify({ recent: [{ symbol: 'MSFT', name: 'MSFT' }] }));
    localStorage.setItem('atlas-last-page', 'watchlist');
    const open = indexedDB.open(database, 4);
    open.onupgradeneeded = () => {
      open.result.createObjectStore('app');
      open.result.createObjectStore('symbols', { keyPath: 'symbol' });
    };
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const db = open.result;
      const tx = db.transaction('app', 'readwrite');
      tx.objectStore('app').put({ activeSymbol: 'MSFT', watchlist: ['MSFT'], provider: 'market', workspace: {} }, 'settings');
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onerror = () => { db.close(); reject(tx.error); };
    };
  }), accountDatabase(DEVICE_USER_ID, 'cloud'));
}


export async function simulatePushForegroundPoll(page: Page) {
  await page.evaluate(async () => {
    const poll = (window as typeof window & { __pollNativeNotice?: () => Promise<void> }).__pollNativeNotice;
    if (!poll) throw new Error('Foreground notification poll is not ready');
    await poll();
  });
}

export async function simulatePushBackground(page: Page) {
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

export async function simulatePushResume(page: Page, withCompetingPoll = false) {
  await page.evaluate(async (competingPoll) => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' });
    document.dispatchEvent(new Event('visibilitychange'));
    if (competingPoll) {
      window.dispatchEvent(new Event('focus'));
      const poll = (window as typeof window & { __pollNativeNotice?: () => Promise<void> }).__pollNativeNotice;
      if (!poll) throw new Error('Concurrent notification poll is not ready');
      await poll();
    }
  }, withCompetingPoll);
}
