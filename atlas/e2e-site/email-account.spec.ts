import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { accessEnvelope, accountDatabase, accountPreference, DEVICE_USER_ID } from './account-fixture';
import { archives } from './archive-fixture';
import { openConsoleSection } from './console-nav';
import { mockSite } from './mocks';
import { chooseDrawingTool } from '../e2e/drawing-picker-helper';
import { createWatchlist } from '../src/watchlists/model';

const AUTH_USER = 'a3dc82ec-d1fd-4cb0-8cf0-e1fe1faad7aa';
const E_KEY = 'E' + AUTH_USER.replaceAll('-', '');
const EMAIL = 'atlas-fixture@example.invalid';
const LINE = DEVICE_USER_ID;
const LINE_TOKEN = 'verified-line-fixture';
const AUTH_TOKEN = 'email-access-fixture';
const DEVICE = 'atlasdev.' + 'a'.repeat(43);
const SESSION_STORAGE_KEY = 'sb-bxhqpfeberqbtxymghyt-auth-token';
const OTP = '453291';

async function setup(page: Page, { legacy = false, conflict = false, cloud = false } = {}) {
  let accountKey: string | null = null;
  let lineUserId: string | null = null;
  let attempts = 0;
  let digestEnabled = false;
  const actions: string[] = [];
  const sends: boolean[] = [];
  const refreshes: string[] = [];
  const session = () => ({
    access_token: AUTH_TOKEN, refresh_token: 'refresh-fixture', token_type: 'bearer', expires_in: 3600,
    user: { id: AUTH_USER, email: EMAIL, aud: 'authenticated', created_at: '2026-11-30T00:00:00Z' },
  });
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await page.addInitScript(({ legacy, line, lineToken, device }) => {
    // Use the external-browser OAuth path at both sizes. LINE's mobile handoff
    // has its own E2E suite and feeds the same verified token to the link action.
    Object.defineProperty(navigator, 'userAgent', { get: () => 'Atlas Test Browser' });
    Object.defineProperty(navigator, 'platform', { get: () => 'Test' });
    Object.defineProperty(navigator, 'standalone', { get: () => sessionStorage.getItem('test-standalone') === '1' });
    if (legacy && !sessionStorage.getItem('legacy-seeded')) {
      localStorage.setItem('atlas-device-session-v1', JSON.stringify({ token: device, userId: line }));
      sessionStorage.setItem('legacy-seeded', '1');
    }
    let loggedIn = new URL(location.href).searchParams.get('atlasLinkLine') === '1';
    Object.assign(window, {
      atlasOpenedDatabases: [] as string[],
      atlasStorageWrites: [] as string[],
      liff: {
        init: async () => {},
        isLoggedIn: () => loggedIn,
        isInClient: () => false,
        getIDToken: () => loggedIn ? lineToken : null,
        getDecodedIDToken: () => loggedIn ? { sub: line, exp: Date.now() / 1000 + 3600 } : null,
        login: ({ redirectUri }: { redirectUri: string }) => {
          const url = new URL(redirectUri);
          url.searchParams.set('code', 'fake-line-oauth-code');
          location.assign(url.href);
        },
        logout: () => { loggedIn = false; },
      },
    });
    const write = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      (window as unknown as { atlasStorageWrites: string[] }).atlasStorageWrites.push(key);
      return write.call(this, key, value);
    };
    const open = IDBFactory.prototype.open;
    IDBFactory.prototype.open = function (...args) {
      (window as unknown as { atlasOpenedDatabases: string[] }).atlasOpenedDatabases.push(args[0]);
      return open.apply(this, args);
    };
  }, { legacy, line: LINE, lineToken: LINE_TOKEN, device: DEVICE });
  await page.route('**/auth/v1/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204 });
    if (path.endsWith('/otp')) {
      const body = route.request().postDataJSON();
      expect(body.email).toBe(EMAIL);
      sends.push(body.create_user);
      return route.fulfill({ json: {} });
    }
    if (path.endsWith('/verify')) {
      const body = route.request().postDataJSON();
      expect(body).toMatchObject({ email: EMAIL, type: 'email' });
      if (body.token !== OTP) return route.fulfill({ status: 403, json: { code: 'otp_expired', msg: 'Invalid code' } });
      return route.fulfill({ json: session() });
    }
    if (path.endsWith('/token') && new URL(route.request().url()).searchParams.get('grant_type') === 'refresh_token') {
      const refreshToken: string = route.request().postDataJSON().refresh_token;
      refreshes.push(refreshToken);
      expect(refreshToken).toBe('refresh-fixture');
      return route.fulfill({ json: session() });
    }
    if (path.endsWith('/logout')) return route.fulfill({ status: 204 });
    return route.fulfill({ status: 400, json: { msg: 'Unexpected auth request' } });
  });
  await page.route('**/functions/v1/user-settings', async route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204 });
    const body = route.request().postDataJSON();
    const bearer = route.request().headers().authorization;
    actions.push(body.action);
    if (body.action === 'device.session.revoke') return route.fulfill({ json: { ok: true } });
    if (body.action === 'access.get' && body.idToken === DEVICE)
      return route.fulfill({ json: accessEnvelope(LINE, 'device') });
    expect(bearer).toBe(`Bearer ${AUTH_TOKEN}`);
    expect(body).not.toHaveProperty('idToken');
    if (body.action === 'access.get' && accountKey) return route.fulfill({ json: accessEnvelope(accountKey, cloud ? 'cloud' : 'device') });
    if (cloud && body.action === 'push.status') return route.fulfill({ json: { ok: true, data: { devices: [], configured: true, limit: 10 } } });
    if (cloud && ['push.eventDigest.status', 'push.eventDigest.save'].includes(body.action)) {
      if (body.action === 'push.eventDigest.save') digestEnabled = body.enabled;
      return route.fulfill({ json: { ok: true, data: { available: true, enabled: digestEnabled } } });
    }
    if (body.action === 'account.createEmailAccount') accountKey = E_KEY;
    if (body.action === 'account.linkLine') {
      expect(body.lineIdToken).toBe(LINE_TOKEN);
      if (++attempts === 1 && conflict) return route.fulfill({ status: 409, json: { ok: false, error: '此 LINE 帳號已連結其他信箱。' } });
      accountKey ??= LINE;
      lineUserId = LINE;
    }
    if (body.action === 'account.unlinkLine') lineUserId = null;
    if (body.action.startsWith('account.')) return route.fulfill({ json: {
      ok: true,
      data: accountKey ? { needsLink: false, accountKey, lineUserId } : { needsLink: true },
    } });
    return route.fulfill({ status: 403, json: { ok: false } });
  });
  return { actions, sends, refreshes };
}

async function enterEmail(page: Page, code = OTP) {
  await page.getByRole('textbox', { name: '信箱', exact: true }).fill(EMAIL);
  await page.getByRole('button', { name: '寄送驗證碼', exact: true }).click();
  const input = page.getByRole('textbox', { name: '六位數驗證碼', exact: true });
  await expect(input).toBeFocused();
  await expect(page.getByRole('button', { name: /秒後可重寄/ })).toBeDisabled();
  await input.fill(code);
  await page.getByRole('button', { name: '驗證並繼續' }).click();
}

async function drawLine(page: Page) {
  await page.getByRole('button', { name: '個股', exact: true }).click();
  await expect(page.getByTestId('chart').locator('canvas').first()).toBeVisible();
  await expect(page.getByTestId('ohlc-header')).toContainText('O');
  await chooseDrawingTool(page, '水平線');
  const bounds = (await page.getByTestId('chart').boundingBox())!;
  const x = bounds.x + bounds.width / 2, y = bounds.y + bounds.height * 0.4;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 20, y + 10, { steps: 5 });
  await page.mouse.up();
  await expect(page.locator('.chart-status')).toContainText('畫線 1 條');
}

async function readLegacyWorkspace(page: Page) {
  await page.goto('./?page=console');
  await openConsoleSection(page, 'lists');
  await expect(page.getByRole('region', { name: '清單管理' })).toContainText('既有 LINE 清單');
  await page.goto('./?page=watchlist');
  const toolbar = page.locator('.watchlist-board .wb-toolbar');
  if (await page.locator('.site-tabbar').isVisible()) await toolbar.getByRole('button', { name: '持股', exact: true }).click();
  else await page.getByRole('group', { name: '自選檢視' }).getByRole('button', { name: '持股', exact: true }).click();
  await expect(page.getByRole('region', { name: '持股', exact: true })).toContainText('既有 LINE 持股');
  await page.getByRole('button', { name: '個股', exact: true }).click();
  await expect(page.locator('.chart-status')).toContainText('畫線 1 條');
}

test('email and LINE resolve the same legacy storage, with onboarding blocked until linking', async ({ page }) => {
  test.setTimeout(120_000);
  const fx = await setup(page, { legacy: true, conflict: true });
  const listKey = accountPreference('atlas-saved-watchlists-v1');
  const holdingsKey = accountPreference('holdings:v1');
  const accountId = '10000000-0000-4000-8000-000000000001';
  const list = createWatchlist({ name: '既有 LINE 清單', market: 'TW', group: 'tw_all', filters: '' });
  await page.goto('./?page=console');
  await expect(page.locator('[data-storage-mode]')).toHaveAttribute('data-storage-mode', 'device');
  await page.evaluate(({ listKey, holdingsKey, list, accountId }) => {
    localStorage.setItem(listKey, JSON.stringify({ version: 1, lists: [list] }));
    localStorage.setItem(holdingsKey, JSON.stringify({ version: 1, accounts: [{
      account: { id: accountId, name: '既有 LINE 持股', kind: 'tw-broker', broker: 'other', currency: 'TWD' }, revision: 1,
      holdings: [{ id: '10000000-0000-4000-8000-000000000002', accountId, symbol: '2330.TW', quantity: '2000',
        averageCost: '100', market: 'TW', costCurrency: 'TWD', source: 'manual', updatedAt: '2026-11-26T09:00:00Z' }],
    }] }));
  }, { listKey, holdingsKey, list, accountId });
  await drawLine(page);
  await readLegacyWorkspace(page);

  await page.getByRole('button', { name: '我的', exact: true }).click();
  await page.getByRole('button', { name: '登出 LINE', exact: true }).click();
  const prior = fx.actions.filter(action => action === 'access.get').length;
  await enterEmail(page, '000000');
  await expect(page.getByRole('alert').filter({ hasText: '驗證碼錯誤' })).toBeVisible();
  await page.getByRole('textbox', { name: '六位數驗證碼' }).fill(OTP);
  await page.getByRole('button', { name: '驗證並繼續' }).click();
  await expect(page.getByRole('heading', { name: '是否已有 LINE 帳號？' })).toBeVisible();
  expect(fx.actions.filter(action => action === 'access.get')).toHaveLength(prior);
  await page.getByRole('button', { name: '連結 LINE', exact: true }).click();
  await expect(page.getByText('此 LINE 帳號已連結其他信箱。', { exact: true })).toBeVisible();
  expect(fx.actions.filter(action => action === 'access.get')).toHaveLength(prior);
  await page.getByRole('button', { name: '連結 LINE', exact: true }).click();
  await expect(page.getByText('LINE 已連結', { exact: true })).toBeVisible();
  await expect(page.getByText(EMAIL, { exact: true })).toBeVisible();

  await readLegacyWorkspace(page);
  await expect.poll(() => page.evaluate(() => (window as unknown as { atlasOpenedDatabases: string[] }).atlasOpenedDatabases))
    .toContain(accountDatabase());
  const ownerKeys = await page.evaluate(() => Object.keys(localStorage).filter(key => key.startsWith('atlas-account-screener:')));
  expect(ownerKeys).toContain(listKey);
  expect(ownerKeys).toContain(holdingsKey);
  expect(ownerKeys.every(key => key.startsWith(`atlas-account-screener:${LINE}:device:`))).toBe(true);

  await page.evaluate(key => {
    sessionStorage.setItem('test-standalone', '1');
    const session = JSON.parse(localStorage.getItem(key)!);
    localStorage.setItem(key, JSON.stringify({ ...session, expires_at: Math.floor(Date.now() / 1000) - 1 }));
  }, SESSION_STORAGE_KEY);
  await page.reload();
  await expect(page.locator('.chart-status')).toContainText('畫線 1 條');
  await expect(page.getByRole('form', { name: '信箱登入' })).toHaveCount(0);
  expect(fx.sends).toEqual([true]);
  expect(fx.refreshes).toContain('refresh-fixture');
});

test('the guest account card keeps each box beside its button on desktop', async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 1440) <= 1099, 'desktop layout');
  await setup(page);
  await page.goto('./?page=console');
  const bottoms = async (box: string, button: string) => {
    const [left, right] = [(await page.getByRole('textbox', { name: box, exact: true }).boundingBox())!, (await page.getByRole('button', { name: button, exact: true }).boundingBox())!];
    expect(right.x).toBeGreaterThanOrEqual(left.x + left.width);
    expect(Math.abs(left.y + left.height - right.y - right.height)).toBeLessThanOrEqual(1);
  };
  await bottoms('信箱', '寄送驗證碼');
  expect((await page.locator('.storage-policy-account').boundingBox())!.height).toBeLessThanOrEqual(150);
  await page.getByRole('textbox', { name: '信箱', exact: true }).fill(EMAIL);
  await page.getByRole('button', { name: '寄送驗證碼', exact: true }).click();
  await expect(page.getByRole('textbox', { name: '六位數驗證碼', exact: true })).toBeVisible();
  await bottoms('六位數驗證碼', '驗證並繼續');
});

test('new email account keeps its storage when LINE is added and removed after a new OTP', async ({ page }) => {
  const fx = await setup(page);
  await page.goto('./?page=console');
  expect(await page.evaluate(() => (window as unknown as { atlasStorageWrites: string[] }).atlasStorageWrites)).toEqual([]);
  await enterEmail(page);
  await page.getByRole('button', { name: '建立新帳號' }).click();
  const lineStatus = page.getByText('LINE 尚未連結', { exact: true });
  await expect(lineStatus).toBeVisible();
  if ((page.viewportSize()?.width ?? 1440) <= 1099) {
    const email = await page.locator('.email-account-address').boundingBox();
    const line = await lineStatus.boundingBox();
    expect(line!.y - (email!.y + email!.height)).toBeLessThanOrEqual(8);
  }
  await page.getByRole('button', { name: '連結 LINE', exact: true }).click();
  await expect(page.getByText('LINE 已連結', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '解除 LINE 連結' }).click();
  expect(fx.actions).not.toContain('account.unlinkLine');
  await page.getByRole('button', { name: '寄送驗證碼', exact: true }).click();
  await page.getByRole('textbox', { name: '六位數驗證碼' }).fill(OTP);
  await page.getByRole('button', { name: '驗證並繼續' }).click();
  await expect(page.getByText('LINE 尚未連結', { exact: true })).toBeVisible();
  expect(fx.sends).toEqual([true, false]);
  expect(fx.actions).toContain('account.unlinkLine');
  await page.getByRole('button', { name: '登出', exact: true }).click();
  await expect(page.getByRole('form', { name: '信箱登入' })).toBeVisible();
});

test('email without LINE or Web Push receives a warning after enabling event reminders', async ({ page }) => {
  const fx = await setup(page, { cloud: true });
  await page.goto('./?page=console');
  await enterEmail(page);
  await page.getByRole('button', { name: '建立新帳號' }).click();
  await expect(page.getByText('LINE 尚未連結', { exact: true })).toBeVisible();
  await page.goto('./?page=console&view=notifications');
  const toggle = page.getByRole('switch', { name: /持股／觀察清單事件提醒/ });
  await expect(toggle).toBeEnabled();
  await expect(page.getByText(/目前沒有可送達的通知管道/)).toHaveCount(0);
  await toggle.click();
  await expect(toggle).toBeChecked();
  await expect(page.getByText(/目前沒有可送達的通知管道/)).toBeVisible();
  expect(fx.actions.filter(action => action === 'push.eventDigest.save')).toHaveLength(1);
});
