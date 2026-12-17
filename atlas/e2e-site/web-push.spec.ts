import { test } from '../e2e-support/test';
import { expect, type Page, type Route } from '@playwright/test';
import { accessEnvelope, DEVICE_USER_ID, mockEmptyCloudDrawings } from './account-fixture';
import { isCompactConsole, openConsoleSection } from './console-nav';
import { buildReport, mockSite } from './mocks';

const IPHONE_SAFARI = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1';
const ANDROID_CHROME = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36';
const TOKEN = `atlasdev.${'p'.repeat(43)}`;
const ENDPOINT = 'https://web.push.apple.com/QAtlasTestDevice';
const SCREENSHOT_DIR = process.env.ATLAS_PUSH_SCREENSHOT_DIR;

interface Browser { ua: string; standalone?: boolean; standaloneDisplay?: boolean; push?: boolean; permission?: NotificationPermission; subscribed?: boolean; remembered?: boolean }

/** Simulated browser capabilities: Web Push, the permission state and the push-only worker are stubs. */
async function browser(page: Page, options: Browser) {
  await page.addInitScript(({ ua, standalone, standaloneDisplay, push, permission, subscribed, remembered, endpoint, token, user }) => {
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
    if (remembered) localStorage.setItem('atlas-device-session-v1', JSON.stringify({ token, userId: user }));
    const state = window as unknown as { pushLog: string[] };
    state.pushLog = [];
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
    const registration = { scope, active: {}, pushManager: { getSubscription: async () => current, subscribe: async () => (current = subscription) },
      getNotifications: async () => [],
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
    subscribed: options.subscribed ?? false, remembered: options.remembered ?? false, endpoint: ENDPOINT, token: TOKEN, user: DEVICE_USER_ID });
}

const devices = (subscribed: boolean) => [
  ...(subscribed ? [{ id: '00000000-0000-4000-8000-000000000001', label: 'iPhone · 主畫面 App', service: 'Apple', createdAt: '2026-11-18T01:00:00Z', lastSuccessAt: '2026-11-19T01:32:00Z', failureCount: 0, current: true }] : []),
  { id: '00000000-0000-4000-8000-000000000002', label: 'Android · Chrome', service: 'Google', createdAt: '2026-11-10T08:00:00Z', lastSuccessAt: null, failureCount: 0, current: false },
];

async function cloudAccount(page: Page, subscribed: boolean) {
  await mockEmptyCloudDrawings(page);
  const actions: Record<string, unknown>[] = [];
  let digestEnabled = false;
  await page.route('**/functions/v1/user-settings', route => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    actions.push(body);
    if (body.action === 'push.eventDigest.save') digestEnabled = body.enabled === true;
    const data = body.action === 'access.get' ? accessEnvelope(DEVICE_USER_ID, 'cloud').data
      : body.action === 'push.inbox.status' ? { enabled: false }
      : body.action === 'push.eventDigest.status' || body.action === 'push.eventDigest.save' ? { available: true, enabled: digestEnabled }
        : body.action === 'push.status' ? { devices: devices(subscribed && !actions.some(a => a.action === 'push.unsubscribe')), limit: 10, configured: true }
        : body.action === 'push.test' ? { devices: 2, sent: 2, removed: 0, failed: 0 }
          : body.action === 'push.unsubscribe' ? { removed: 1 } : [];
    return route.fulfill({ json: { ok: true, data } });
  });
  return actions;
}

async function openPanel(page: Page) {
  if (isCompactConsole(page)) {
    await page.goto('./?page=console&view=notifications');
  } else {
    await page.goto('./?page=console');
    await openConsoleSection(page,'display');
  }
  const panel = page.getByRole('region', { name: '手機通知', exact: true });
  await expect(panel).toBeVisible();
  return panel;
}

test.beforeEach(({ page }, info) => {
  test.skip(!isCompactConsole(page) && !info.tags.includes('@inbox-all-widths'), '手機通知 is a 我的 sub-view on phones');
});

test('iPhone Safari shows the Home Screen steps instead of a toggle that cannot work', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, push: false });
  await mockSite(page);
  const panel = await openPanel(page);
  for (const step of ['分享', '加入主畫面', '從主畫面的 Atlas 圖示開啟', '開啟「在這台裝置接收通知」', 'iOS 16.4'])
    await expect(panel).toContainText(step);
  await expect(panel.getByRole('switch')).toHaveCount(0);
});

test('a browser without Web Push explains which browsers work', async ({ page }) => {
  await browser(page, { ua: ANDROID_CHROME, push: false });
  await mockSite(page);
  const panel = await openPanel(page);
  await expect(panel).toContainText('不支援網頁通知');
  await expect(panel.getByRole('switch')).toHaveCount(0);
});

test('signed-out users are asked to log in before a subscription can be saved', async ({ page }) => {
  await browser(page, { ua: ANDROID_CHROME });
  await mockSite(page);
  const panel = await openPanel(page);
  await expect(panel).toContainText('請先使用 LINE 登入');
  await expect(panel.getByRole('switch')).toHaveCount(0);
});

test('denied permission explains how to re-enable it in the system settings', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, standalone: true, permission: 'denied', remembered: true });
  await mockSite(page, { report: buildReport(20) });
  await cloudAccount(page, false);
  const panel = await openPanel(page);
  await expect(panel).toContainText('通知權限已被封鎖');
  await expect(panel).toContainText('「設定」→「通知」');
  await expect(panel.getByRole('switch', { name: /在這台裝置接收通知/ })).toHaveCount(0);
});

test('installed app: device list, test notification and turning this device off', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, standalone: true, permission: 'granted', subscribed: true, remembered: true });
  await mockSite(page, { report: buildReport(20) });
  const actions = await cloudAccount(page, true);
  await page.setViewportSize({ width: 390, height: 844 });
  const panel = await openPanel(page);
  const toggle = panel.getByRole('switch', { name: /在這台裝置接收通知/ });
  await expect(toggle).toBeChecked();
  const list = panel.getByRole('region', { name: '已開啟通知的裝置' });
  await expect(list.getByRole('listitem')).toHaveCount(2);
  await expect(list).toContainText('這台裝置');
  expect(actions.find(action => action.action === 'push.status')).toMatchObject({ endpoint: ENDPOINT, idToken: TOKEN });
  expect(await page.locator('#main').evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0);
  if (SCREENSHOT_DIR) await panel.screenshot({ path: `${SCREENSHOT_DIR}/atlas-push-settings-390.png` });
  await expect(panel).toContainText('僅測試 Web Push，不會產生站內通知。');
  await panel.getByRole('button', { name: '傳送 Web Push 測試通知', exact: true }).click();
  await expect(panel.getByRole('status')).toContainText('已傳送到 2 台裝置');
  expect(actions.filter(action => action.action === 'push.test')).toHaveLength(1);
  expect(actions.some(action => action.action === 'push.inbox.save')).toBe(false);
  await toggle.click();
  await expect(toggle).not.toBeChecked();
  await expect(panel.getByRole('status')).toContainText('已關閉');
  expect(actions.find(action => action.action === 'push.unsubscribe')).toMatchObject({ endpoint: ENDPOINT });
  expect(await page.evaluate(() => (window as unknown as { pushLog: string[] }).pushLog)).toEqual(['unsubscribe', 'unregister']);
});

test('account event digest defaults off and can be enabled without requesting browser permissions', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, push: false, remembered: true });
  await mockSite(page, { report: buildReport(20) });
  const actions = await cloudAccount(page, false);
  const panel = await openPanel(page);
  const digest = panel.getByRole('switch', { name: /持股／觀察清單事件提醒/ });
  await expect(digest).toBeEnabled();
  await expect(digest).not.toBeChecked();
  await digest.click();
  await expect(digest).toBeChecked();
  expect(actions.find(action => action.action === 'push.eventDigest.save')).toMatchObject({ enabled: true, idToken: TOKEN });
  await page.reload();
  await expect(digest).toBeChecked();
  await digest.click();
  await expect(digest).not.toBeChecked();
  expect(actions.filter(action => action.action === 'push.eventDigest.save').map(action => action.enabled)).toEqual([true, false]);
  expect(await page.evaluate(() => (window as unknown as { pushLog: string[] }).pushLog)).toEqual([]);
});

test('tapping a notification moves the signed-in Home Screen app to the requested stock', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, standalone: true, remembered: true });
  await mockSite(page, { report: buildReport(20) });
  const actions = await cloudAccount(page, true);
  await page.goto('./?page=watchlist');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
  expect(await tapNotification(page, 'NVDA')).toBe(true);
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'chart');
  await expect(page.locator('html')).toHaveAttribute('data-original-page', 'yes');
  expect(actions.find(action => action.action === 'access.get')?.idToken).toBe(TOKEN);
});

test('a notification during the initial router subscription opens its chart without reloading', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, standalone: true, remembered: true });
  await mockSite(page, { report: buildReport(20) });
  const actions = await cloudAccount(page, true);
  await page.addInitScript(() => {
    const addListener = window.addEventListener.bind(window);
    window.addEventListener = (...args: Parameters<Window['addEventListener']>) => {
      const [type] = args;
      const html = document.documentElement;
      // Deliver after Site's first commit but immediately before its route listener sees events.
      if (type === 'popstate' && !html.dataset.startupTap && document.querySelector('.site[data-page="watchlist"]')) {
        html.dataset.startupTap = 'sent';
        const url = new URL('?page=chart&symbol=NVDA&tf=1D', location.href).href;
        const scriptURL = new URL('push-sw.js', location.href).href;
        const { port1, port2 } = new MessageChannel();
        port1.onmessage = event => {
          html.dataset.startupTap = event.data === url ? 'accepted' : 'wrong-url';
          port1.close();
          port2.close();
        };
        navigator.serviceWorker.dispatchEvent(Object.assign(new Event('message'), {
          source: { scriptURL }, data: { type: 'atlas-push-open', url }, ports: [port2],
        }));
      }
      addListener(...args);
    };
  });
  await page.goto('./?page=watchlist');
  await expect(page.locator('html')).toHaveAttribute('data-startup-tap', 'accepted');
  await expect(page).toHaveURL(/page=chart&symbol=NVDA&tf=1D/);
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'chart');
  expect(actions.find(action => action.action === 'access.get')?.idToken).toBe(TOKEN);
});

test('iPhone standalone display mode opens a chart when a notification disappears without a click message', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, standaloneDisplay: true, subscribed: true, remembered: true });
  await mockSite(page, { report: buildReport(20) });
  await cloudAccount(page, true);
  await page.goto('./?page=watchlist');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
  await page.evaluate(() => new Promise<void>((resolve, reject) => {
    const req = indexedDB.open('atlas-push-tap', 1);
    req.onupgradeneeded = () => req.result.createObjectStore('tap');
    req.onerror = () => reject(req.error);
    req.onsuccess = () => {
      const db = req.result;
      const tx = db.transaction('tap', 'readwrite');
      tx.objectStore('tap').put({
        id: 'already-tapped-notification',
        url: new URL('?page=chart&symbol=2330.TW&tf=1D', location.href).href,
        at: Date.now(),
        listed: true,
      }, 'push');
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onerror = () => { db.close(); reject(tx.error); };
    };
  }));
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
  await expect(page).toHaveURL(/page=chart&symbol=2330\.TW&tf=1D/);
});

test('iPhone opens the selected older alert while a newer stock is still in Notification Center', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, standalone: true, subscribed: true, remembered: true });
  await mockSite(page, { report: buildReport(20) });
  await cloudAccount(page, true);
  await page.goto('./?page=watchlist');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
  await page.evaluate(async () => {
    const registration = await navigator.serviceWorker.getRegistration(new URL('push/', location.href));
    if (!registration) throw new Error('Missing fake push registration');
    registration.getNotifications = async () => [{ data: { pushId: 'still-visible' } } as Notification];
    const row = (id: string, symbol: string) => ({ id, url: new URL(`?page=chart&symbol=${symbol}&tf=1D`, location.href).href, at: Date.now(), listed: true });
    await new Promise<void>((resolve, reject) => {
      const open = indexedDB.open('atlas-push-tap', 1);
      open.onupgradeneeded = () => open.result.createObjectStore('tap');
      open.onerror = () => reject(open.error);
      open.onsuccess = () => {
        const db = open.result;
        const tx = db.transaction('tap', 'readwrite');
        tx.objectStore('tap').put({ ...row('still-visible', '2330.TW'), previous: [row('tapped-first', 'NVDA')] }, 'push');
        tx.oncomplete = () => { db.close(); resolve(); };
        tx.onerror = () => { db.close(); reject(tx.error); };
      };
    });
  });
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'chart');
});

async function tapNotification(page: Page, symbol: string) {
  return page.evaluate(symbol => {
    document.documentElement.dataset.originalPage = 'yes';
    const scriptURL = new URL('push-sw.js', location.href).href;
    const url = new URL(`?page=chart&symbol=${symbol}&tf=1D`, location.href).href;
    const { port1, port2 } = new MessageChannel();
    return new Promise<boolean>(resolve => {
      port1.onmessage = event => {
        port1.close();
        port2.close();
        resolve(event.data === url);
      };
      navigator.serviceWorker.dispatchEvent(Object.assign(new Event('message'), {
        source: { scriptURL }, data: { type: 'atlas-push-open', url }, ports: [port2],
      }));
    });
  }, symbol);
}

test('reopening the chart by notification keeps the requested stock in the URL for reload', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, standalone: true, remembered: true });
  await mockSite(page, { report: buildReport(20) });
  await cloudAccount(page, true);
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await page.locator('.site-tabbar').getByRole('button', { name: '自選', exact: true }).click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
  const replacedSymbols = await page.evaluateHandle(() => {
    const symbols: string[] = [];
    const replace = history.replaceState.bind(history);
    history.replaceState = (state, unused, url) => {
      if (url) {
        const symbol = new URL(url, location.href).searchParams.get('symbol');
        if (symbol) symbols.push(symbol);
      }
      replace(state, unused, url);
    };
    return symbols;
  });
  expect(await tapNotification(page, '2330.TW')).toBe(true);
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
  expect(await replacedSymbols.jsonValue()).not.toContain('NVDA');
  await page.reload();
  await expect(page).toHaveURL(/page=chart&symbol=2330\.TW&tf=1D/);
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
});

const inboxLabel = '使用 Atlas 時優先顯示站內通知';
const unreadNotice = { title: '未讀測試提醒', body: 'NVDA', eventId: '00000000-0000-4000-8000-000000000041',
  url: 'https://example.test/my-stock-screener/atlas/?page=chart&symbol=NVDA' };

async function mockInbox(page: Page, enabled: boolean) {
  await browser(page, { ua: IPHONE_SAFARI, standalone: true, remembered: true });
  await mockSite(page);
  await cloudAccount(page, false);
  const state = { enabled, failStatus: false, failUnread: false, failSave: false, unreadRequests: 0, reads: [] as string[], notices: [unreadNotice], saves: [] as boolean[] };
  await page.route('**/functions/v1/user-settings', route => {
    const { action, idToken, enabled, eventId } = route.request().postDataJSON();
    if (!action.startsWith('push.inbox.')) return route.fallback();
    expect(idToken).toBe(TOKEN);
    const fail = () => route.fulfill({ status: 503, json: { ok: false, error: '暫時無法使用' } });
    if (action === 'push.inbox.unread') {
      state.unreadRequests++;
      if (state.failUnread) return fail();
      return route.fulfill({ json: { ok: true, data: state.notices } });
    }
    if (action === 'push.inbox.read' || action === 'push.inbox.readAll') {
      state.reads.push(eventId ?? 'all');
      state.notices = eventId ? state.notices.filter(item => item.eventId !== eventId) : [];
      return route.fulfill({ json: { ok: true, data: true } });
    }
    if (action === 'push.inbox.save') {
      state.saves.push(enabled);
      if (state.failSave) return fail();
      state.enabled = enabled;
    } else if (action === 'push.inbox.status') {
      if (state.failStatus) return fail();
    } else return route.fallback();
    return route.fulfill({ json: { ok: true, data: { enabled: state.enabled } } });
  });
  return state;
}

test('inbox unread failure leaves the saved preference usable and retries independently', async ({ page }) => {
  const state = await mockInbox(page, true);
  state.failUnread = true;
  const panel = await openPanel(page);
  const toggle = panel.getByRole('checkbox', { name: inboxLabel });
  const unread = panel.getByRole('region', { name: '未讀站內通知' });
  await expect(panel.getByRole('alert')).toBeVisible();
  await expect(toggle).toBeChecked();
  await expect(toggle).toBeEnabled();
  await expect(unread.getByRole('alert')).toContainText('無法載入未讀站內通知');
  await toggle.click();
  await expect(toggle).not.toBeChecked();
  await expect(toggle).toBeEnabled();
  expect(state.saves).toEqual([false]);
  await expect(unread.getByRole('alert')).toBeVisible();
  state.failUnread = false;
  state.failStatus = true;
  await unread.getByRole('button', { name: '重試載入未讀通知' }).click();
  await expect(unread).toContainText(unreadNotice.title);
  await expect(panel.getByRole('alert')).toHaveCount(0);
  await expect(toggle).toBeEnabled();
});

test('inbox status failure leaves unread visible and save errors survive unread retries', async ({ page }) => {
  const state = await mockInbox(page, false);
  state.failStatus = true;
  const panel = await openPanel(page);
  const toggle = panel.getByRole('checkbox', { name: inboxLabel });
  await expect(panel.getByRole('alert')).toContainText('無法載入站內通知設定');
  await expect(toggle).toBeDisabled();
  await expect(panel.getByText(unreadNotice.title)).toBeVisible();
  state.failStatus = false;
  const before = state.unreadRequests;
  await panel.getByRole('button', { name: '重試載入站內通知設定' }).click();
  await expect(toggle).toBeEnabled();
  expect(state.unreadRequests).toBe(before);
  state.failUnread = true;
  await page.evaluate(() => window.dispatchEvent(new Event('atlas-inbox-refresh')));
  await expect(panel.getByText('無法載入未讀站內通知。')).toBeVisible();
  state.failSave = true;
  await toggle.click();
  const failedSave = panel.getByText('無法儲存站內通知設定。');
  await expect(failedSave).toBeVisible();
  await expect(toggle).not.toBeChecked();
  state.failUnread = false;
  await panel.getByRole('button', { name: '重試載入未讀通知' }).click();
  await expect(panel.getByText('無法載入未讀站內通知。')).toHaveCount(0);
  await expect(failedSave).toBeVisible();
});

// Pause exactly one matching mock request. Other reads (including ForegroundInbox) continue.
async function holdInboxRequest(page: Page, action: 'status' | 'unread' | 'save') {
  let capture!: (route: Route) => void;
  const pending = new Promise<Route>(resolve => { capture = resolve; });
  const handler = async (route: Route) => {
    if (route.request().postDataJSON().action !== 'push.inbox.' + action) return route.fallback();
    await page.unroute('**/functions/v1/user-settings', handler);
    capture(route);
  };
  await page.route('**/functions/v1/user-settings', handler);
  return { pending };
}

async function finishInboxRequest(page: Page, route: Route, data: unknown) {
  await route.fulfill({ json: { ok: true, data } });
  const response = await route.request().response();
  await response?.finished();
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  return response;
}

test('inbox status requested before a save cannot overwrite the successful change', async ({ page }) => {
  const state = await mockInbox(page, false);
  const panel = await openPanel(page);
  const toggle = panel.getByRole('checkbox', { name: inboxLabel });
  await expect(toggle).toBeEnabled();
  await expect(panel.getByText(unreadNotice.title)).toBeVisible();
  // Only the settings panel listens for this event.
  const { pending } = await holdInboxRequest(page, 'status');
  await page.evaluate(() => window.dispatchEvent(new Event('atlas-inbox-refresh')));
  const oldStatus = await pending;
  await toggle.click();
  await expect(toggle).toBeChecked();
  await expect(toggle).toBeEnabled();
  expect(state.saves).toEqual([true]);
  expect(await finishInboxRequest(page, oldStatus, { enabled: false })).not.toBeNull();
  await expect(toggle).toBeChecked();
  await expect(panel.getByRole('alert')).toHaveCount(0);
});

test('leaving inbox settings prevents a late save from refreshing the next view', async ({ page }) => {
  await mockInbox(page, false);
  const panel = await openPanel(page);
  const toggle = panel.getByRole('checkbox', { name: inboxLabel });
  await expect(toggle).toBeEnabled();
  await page.evaluate(() => window.addEventListener('atlas-inbox-preference', () => {
    document.documentElement.dataset.stalePreference = 'yes';
  }));
  const { pending } = await holdInboxRequest(page, 'save');
  await toggle.click();
  const save = await pending;
  expect(save.request().postDataJSON()).toMatchObject({ idToken: TOKEN, enabled: true });
  await page.getByRole('button', { name: '返回我的' }).click();
  await expect(panel).toHaveCount(0);
  await page.getByRole('link', { name: '手機通知' }).click();
  await expect(toggle).toBeEnabled();
  await finishInboxRequest(page, save, { enabled: true });
  await expect(page.locator('html')).not.toHaveAttribute('data-stale-preference', 'yes');
  await expect(toggle).not.toBeChecked();
  await expect(panel.getByRole('alert')).toHaveCount(0);
});

test('foreground inbox keeps a painted reminder unread until the user opens its chart', { tag: '@inbox-all-widths' }, async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, standalone: true, remembered: true, subscribed: true });
  await mockSite(page, { report: buildReport(20) });
  await cloudAccount(page, true);
  const notice = { title: '離線測試提醒', body: 'NVDA', eventId: '00000000-0000-4000-8000-000000000011',
    ticket: '00000000-0000-4000-8000-000000000012',
    url: 'https://wudn9922.github.io/my-stock-screener/atlas/?page=chart&symbol=NVDA&tf=1D' };
  let claimed = false;
  let shown = false;
  let read = false;
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON();
    if (!body.action.startsWith('push.inbox.')) return route.fallback();
    let data: unknown = null;
    if (body.action === 'push.inbox.status') data = { enabled: true };
    if (body.action === 'push.inbox.claim' && !claimed) {
      claimed = true;
      data = notice;
    }
    if (body.action === 'push.inbox.shown') {
      expect(body).toMatchObject({ endpoint: ENDPOINT, ticket: notice.ticket, eventId: notice.eventId });
      shown = true;
    }
    if (body.action === 'push.inbox.unread') data = read ? [] : [notice];
    if (body.action === 'push.inbox.read') {
      expect(body).toMatchObject({ eventId: notice.eventId, idToken: TOKEN });
      read = true;
      data = true;
    }
    await route.fulfill({ json: { ok: true, data } });
  });
  await openPanel(page);
  const toast = page.getByRole('status', { name: '站內提醒' });
  await expect(toast).toBeVisible();
  await expect.poll(() => shown).toBe(true);
  await expect(page.getByRole('region', { name: '未讀站內通知' })).toContainText(notice.title);
  expect(read).toBe(false);
  await toast.getByRole('link').click();
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await openPanel(page);
  expect(read).toBe(true);
  await expect(page.getByRole('region', { name: '未讀站內通知' })).toHaveCount(0);
});

test('hiding during a claim cancels confirmation and reconnecting restores unread without a push subscription', async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, standalone: true, remembered: true });
  await mockSite(page);
  await cloudAccount(page, false);
  const notice = { title: '斷線期間提醒', body: 'NVDA', eventId: '00000000-0000-4000-8000-000000000021',
    ticket: '00000000-0000-4000-8000-000000000022',
    url: 'https://wudn9922.github.io/my-stock-screener/atlas/?page=chart&symbol=NVDA&tf=1D' };
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let claimed = 0, shown = 0, restored = false;
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON();
    if (!body.action.startsWith('push.inbox.')) return route.fallback();
    let data: unknown = null;
    if (body.action === 'push.inbox.status') data = { enabled: true };
    if (body.action === 'push.inbox.claim' && ++claimed === 1) {
      expect(body.endpoint).toBeNull();
      await gate;
      data = notice;
    }
    if (body.action === 'push.inbox.shown') shown++;
    if (body.action === 'push.inbox.unread') data = restored ? [notice] : [];
    await route.fulfill({ json: { ok: true, data } });
  });
  await openPanel(page);
  await expect.poll(() => claimed).toBe(1);
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  release();
  await page.context().setOffline(true);
  restored = true;
  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' });
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await page.context().setOffline(false);
  await expect(page.getByRole('region', { name: '未讀站內通知' })).toContainText(notice.title);
  await expect(page.getByRole('status', { name: '站內提醒' })).toHaveCount(0);
  expect(shown).toBe(0);
  expect(await page.evaluate(() => (window as unknown as { pushLog: string[] }).pushLog)).toEqual([]);
});

test('two tabs take one offer and switching accounts removes the displayed reminder', async ({ page, context }) => {
  const otherTab = await context.newPage();
  const secondUser = 'U' + '3'.repeat(32), secondToken = 'atlasdev.' + 's'.repeat(43);
  let claims = 0, shown = 0;
  const notice = { title: '第一個帳號的提醒', body: 'NVDA', eventId: '00000000-0000-4000-8000-000000000031',
    ticket: '00000000-0000-4000-8000-000000000032',
    url: 'https://wudn9922.github.io/my-stock-screener/atlas/?page=chart&symbol=NVDA&tf=1D' };
  for (const tab of [page, otherTab]) {
    await browser(tab, { ua: IPHONE_SAFARI, standalone: true, remembered: true, subscribed: true });
    await mockSite(tab);
    await cloudAccount(tab, true);
    await tab.route('**/functions/v1/user-settings', async route => {
      const body = route.request().postDataJSON();
      if (body.idToken === secondToken && body.action === 'access.get')
        return route.fulfill({ json: accessEnvelope(secondUser, 'cloud') });
      if (!body.action.startsWith('push.inbox.')) return route.fallback();
      let data: unknown = null;
      if (body.action === 'push.inbox.status') data = { enabled: body.idToken === TOKEN };
      if (body.action === 'push.inbox.unread') data = body.idToken === TOKEN ? [notice] : [];
      if (body.action === 'push.inbox.claim' && ++claims === 1) data = notice;
      if (body.action === 'push.inbox.shown') shown++;
      await route.fulfill({ json: { ok: true, data } });
    });
  }
  await openPanel(page);
  await expect.poll(() => shown).toBe(1);
  await openPanel(otherTab);
  await expect.poll(() => claims).toBeGreaterThan(1);
  await expect(otherTab.getByRole('status', { name: '站內提醒' })).toHaveCount(0);
  expect(shown).toBe(1);
  const toggle = page.getByRole('checkbox', { name: inboxLabel });
  await expect(toggle).toBeChecked();
  const { pending } = await holdInboxRequest(page, 'unread');
  await page.evaluate(() => window.dispatchEvent(new Event('atlas-inbox-refresh')));
  const oldUnread = await pending;
  expect(oldUnread.request().postDataJSON().idToken).toBe(TOKEN);
  await page.evaluate(session => {
    localStorage.setItem('atlas-device-session-v1', JSON.stringify(session));
    window.dispatchEvent(new Event('focus'));
  }, { userId: secondUser, token: secondToken });
  await expect(toggle).not.toBeChecked();
  await expect(toggle).toBeEnabled();
  await expect(page.getByText(notice.title)).toHaveCount(0);
  await finishInboxRequest(page, oldUnread, [notice]);
  await expect(toggle).not.toBeChecked();
  await expect(page.getByText(notice.title)).toHaveCount(0);
  await otherTab.close();
});


test('inbox mark read and read-all use the verified owner session', { tag: '@inbox-all-widths' }, async ({ page }) => {
  const state = await mockInbox(page, false);
  state.notices = [unreadNotice, { ...unreadNotice, eventId: '00000000-0000-4000-8000-000000000042', title: '另一則未讀提醒' }];
  await openPanel(page);
  const inbox = page.getByRole('region', { name: '未讀站內通知' });
  const row = inbox.getByRole('listitem').filter({ hasText: unreadNotice.title });
  await row.getByRole('button', { name: '標為已讀', exact: true }).click();
  await expect(row).toHaveCount(0);
  await expect(inbox).toContainText('另一則未讀提醒');
  await inbox.getByRole('button', { name: '全部標為已讀' }).click();
  await expect(inbox).toHaveCount(0);
  expect(state.reads).toEqual([unreadNotice.eventId, 'all']);
});
