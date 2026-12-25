import { test } from '../e2e-support/test';
import { expect, type Page, type Route } from '@playwright/test';
import { accessEnvelope } from './account-fixture';
import { isCompactConsole, openConsoleSection } from './console-nav';
import { buildReport, mockSite } from './mocks';

import { ANDROID_CHROME, browser, cloudAccount, ENDPOINT, IPHONE_SAFARI, seedTapInbox, simulatePushBackground, simulatePushResume, tapNotification, TOKEN } from './web-push-fixture';

const SCREENSHOT_DIR = process.env.ATLAS_PUSH_SCREENSHOT_DIR;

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
        // The authorized handoff already updated the URL; React's subscription
        // must reconcile even though it did not receive this first popstate.
        history.pushState(null, '', url);
        dispatchEvent(new PopStateEvent('popstate'));
        html.dataset.startupTap = 'accepted';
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
  await simulatePushBackground(page);
  await seedTapInbox(page, { pushes: [{ id: 'already-tapped-notification', symbol: '2330.TW' }] });
  await simulatePushResume(page);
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
  });
  await simulatePushBackground(page);
  await seedTapInbox(page, { pushes: [{ id: 'still-visible', symbol: '2330.TW' }, { id: 'tapped-first', symbol: 'NVDA' }] });
  await simulatePushResume(page);
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'chart');
});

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
const unreadNotice = { title: '未讀測試提醒', body: '現價 1,050.00（距 MA20 +5.00%）｜估量較昨 +35.2%', eventId: '00000000-0000-4000-8000-000000000041',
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
  await expect(unread.getByText(unreadNotice.body)).toBeVisible();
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


test('verified monitor account can explicitly opt its own LINE in and back out', { tag: '@inbox-all-widths' }, async ({ page }) => {
  await browser(page, { ua: IPHONE_SAFARI, push: false, remembered: true });
  await mockSite(page, { report: buildReport(20) });
  await cloudAccount(page, false);
  let enabled = false;
  const writes: boolean[] = [];
  await page.route('**/functions/v1/user-settings', route => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body.action === 'access.get') return route.fulfill({ json: { ok: true, data: {
      ...accessEnvelope(undefined, 'cloud').data, breakoutMonitoring: true,
    } } });
    if (body.action !== 'push.breakoutLine.status' && body.action !== 'push.breakoutLine.save') return route.fallback();
    if (body.action === 'push.breakoutLine.save') {
      expect(body.accountKey).toBeUndefined();
      expect(body.line_user_id).toBeUndefined();
      enabled = body.enabled === true;
      writes.push(enabled);
    }
    return route.fulfill({ json: { ok: true, data: { available: true, enabled } } });
  });
  const panel = await openPanel(page);
  const line = panel.getByRole('switch', { name: 'LINE 突破提醒', exact: true });
  await expect(line).toBeEnabled();
  await expect(line).not.toBeChecked();
  expect(writes).toEqual([]);
  await line.click();
  await expect(line).toBeChecked();
  await line.click();
  await expect(line).not.toBeChecked();
  expect(writes).toEqual([true, false]);
});
