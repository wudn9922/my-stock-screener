import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { archives, openListActions } from './archive-fixture';
import { buildReport, mockSite } from './mocks';
import { chooseDrawingTool } from '../e2e/drawing-picker-helper';
import { consoleEntry, isCompactConsole, openConsoleSection } from './console-nav';
import { accessEnvelope, DEVICE_USER_ID, installLineAccount, OWNER_USER_ID, SECOND_USER_ID, type TestStorageMode } from './account-fixture';

async function openParameters(page: Page) {
  await openConsoleSection(page, 'parameters');
  await expect(page.getByRole('region', { name: '原有均線參數控制台' })).toBeVisible();
}
async function createParameters(page: Page, name: string) {
  // Groups are created in 我的 › 清單 (the unified list manager); per-stock MAs stay in 個股均線參數.
  await openConsoleSection(page, 'lists');
  const manager = page.getByRole('region', { name: '清單管理' });
  const create = manager.getByRole('form', { name: '新增清單' });
  await create.getByRole('textbox', { name: '清單名稱' }).fill(name);
  await create.getByRole('combobox', { name: '清單類型' }).selectOption('group');
  await create.getByRole('button', { name: '建立清單' }).click();
  await expect(manager.locator('.list-card').filter({ hasText: name })).toContainText('分組');
  await openConsoleSection(page, 'parameters');
  await expect(page.getByRole('combobox', { name: '參數股票分組' })).toContainText(name);
  await page.getByRole('textbox', { name: '參數股票代號' }).fill('NVDA');
  await page.getByRole('combobox', { name: '參數股票分組' }).selectOption({ label: name });
  await page.getByRole('textbox', { name: '股票均線參數' }).fill('13, 34');
  await page.getByRole('button', { name: '新增股票參數', exact: true }).click();
  await expect(page.getByRole('table', { name: '個人股票參數' })).toContainText('NVDA');
}
async function drawHorizontal(page: Page) {
  await expect(page.getByTestId('chart').locator('canvas').first()).toBeVisible();
  await expect(page.getByTestId('ohlc-header')).toContainText('O');
  await chooseDrawingTool(page, '水平線');
  const bounds = (await page.getByTestId('chart').boundingBox())!;
  const x = bounds.x + bounds.width * 0.5, y = bounds.y + bounds.height * 0.4;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 25, y + 10, { steps: 5 });
  await page.mouse.up();
  await expect(page.locator('.chart-status')).toContainText('畫線 1 條');
}
const SEARCH_KEY = 'E' + '5'.repeat(32);
const SEARCH_EMAIL = 'atlas-admin-search@example.invalid';

async function installPolicy(page: Page, initial = DEVICE_USER_ID, admin = false, fugleEnabled = false) {
  await installLineAccount(page, initial, `token-${initial}`);
  const policies = new Map<string, { storageMode: TestStorageMode; revision: string; label: string }>([
    [initial, { storageMode: 'device', revision: 'test-1', label: '本人' }],
    [SECOND_USER_ID, { storageMode: 'device', revision: 'test-1', label: 'B' }],
  ]);
  const privateRequests: string[] = [];
  const adminSaves: Record<string, unknown>[] = [];
  const queries: string[] = [];
  let revision = 1;
  let fugleKey: string | null = null;
  await page.route('**/functions/v1/**', async route => {
    if (route.request().method() === 'GET') return route.fallback();
    const body = route.request().postDataJSON() as Record<string, unknown>;
    const userId = String(body.idToken ?? '').replace(/^token-/, '');
    const action = String(body.action ?? 'chart-drawings');
    const policy = policies.get(userId) ?? { storageMode: 'none' as const, revision: 'none-default', label: '' };
    if (action === 'access.get') return route.fulfill({ json: accessEnvelope(userId, policy.storageMode, admin && userId === OWNER_USER_ID, policy.revision) });
    if (action === 'admin.fugle.get' && admin && userId === OWNER_USER_ID)
      return route.fulfill({ json: { ok: true, data: { enabled: fugleEnabled, secondaryKey: fugleKey } } });
    if (action === 'admin.fugle.save' && admin && userId === OWNER_USER_ID && fugleEnabled) {
      fugleKey = typeof body.secondaryKey === 'string' ? body.secondaryKey : null;
      return route.fulfill({ json: { ok: true, data: { enabled: true, secondaryKey: fugleKey } } });
    }
    if (action === 'admin.access.list' && admin && userId === OWNER_USER_ID)
      return route.fulfill({ json: { ok: true, data: [...policies].map(([id, row]) => ({ userId: id, ...row })) } });
    if (action === 'admin.access.search' && admin && userId === OWNER_USER_ID) {
      queries.push(String(body.query));
      const match = body.query === SEARCH_EMAIL || body.query === SEARCH_KEY;
      return route.fulfill({ json: { ok: true, data: match ? [{ userId: SEARCH_KEY, email: SEARCH_EMAIL }] : [] } });
    }
    if (action === 'admin.access.save' && admin && userId === OWNER_USER_ID) {
      adminSaves.push(body);
      const grant = { storageMode: body.storageMode as TestStorageMode, revision: `test-${++revision}`, label: String(body.label ?? '') };
      policies.set(String(body.userId), grant);
      return route.fulfill({ json: { ok: true, data: { userId: body.userId, ...grant } } });
    }
    privateRequests.push(action);
    return route.fulfill({ status: 403, json: { ok: false, error: 'No cloud persistence granted in this fixture' } });
  });
  const switchAccount = async (userId: string | null) => {
    // The phone layout shows the account card on the 我的 list, not inside a sub-view.
    const back = page.getByRole('button', { name: '返回我的', exact: true });
    if (isCompactConsole(page) && await back.isVisible()) await back.click();
    await page.evaluate(id => {
      const state = globalThis as unknown as { __lineAccount: string | null; __lineToken: string };
      state.__lineAccount = id;
      state.__lineToken = `token-${id}`;
      window.dispatchEvent(new Event('focus'));
    }, userId);
    await expect(page.locator('[data-storage-mode]')).toHaveAttribute('data-storage-mode', userId ? policies.get(userId)?.storageMode ?? 'none' : 'none');
    if (userId) {
      const compact = isCompactConsole(page);
      // The storage notice lives under 資料狀態 on phones and tablets.
      if (compact) await openConsoleSection(page, 'status');
      const notice = page.getByRole('complementary', { name: '目前儲存權限' });
      await expect(notice).toContainText(`••••${userId.slice(-4)}`);
      await expect(notice).not.toContainText(userId);
      if (compact) await back.click();
    }
  };
  return { policies, privateRequests, adminSaves, queries, switchAccount };
}

test('ordinary visitors can group, set MAs and draw, with zero application persistence or personal cloud requests', async ({ page }) => {
  await page.addInitScript(() => {
    const state = globalThis as unknown as { __persistentCalls: string[] };
    state.__persistentCalls = [];
    const setItem = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) { state.__persistentCalls.push(`storage:${key}`); return setItem.call(this, key, value); };
    const open = IDBFactory.prototype.open;
    IDBFactory.prototype.open = function (...args) { state.__persistentCalls.push(`idb:${args[0]}`); return open.apply(this, args); };
    if (globalThis.CacheStorage) {
      const cacheOpen = CacheStorage.prototype.open;
      CacheStorage.prototype.open = function (name) { state.__persistentCalls.push(`cache:${name}`); return cacheOpen.call(this, name); };
    }
  });
  const personalRequests: string[] = [];
  await page.route('**/functions/v1/user-settings', route => { personalRequests.push(route.request().url()); return route.fulfill({ status: 403, json: { ok: false } }); });
  await page.route('**/functions/v1/chart-drawings', route => { personalRequests.push(route.request().url()); return route.fulfill({ status: 403, json: { ok: false } }); });
  page.on('request', request => { if (/github\.com|api\.github\.com/.test(request.url()) && request.method() !== 'GET') personalRequests.push(request.url()); });
  await mockSite(page, { report: buildReport(20) });
  // Signed out, market-chart is never called: the visitor's chart comes from the published static archive.
  await archives(page, ['2330.TW']);
  await page.goto('./?page=console');
  await expect(page.locator('[data-storage-mode]')).toHaveAttribute('data-storage-mode', 'none');
  await expect(consoleEntry(page, 'admin')).toHaveCount(0);
  await openParameters(page);
  await createParameters(page, '訪客測試分組');
  await page.getByRole('button', { name: '個股', exact: true }).click();
  await drawHorizontal(page);
  await expect(page.getByTestId('save-state')).toContainText('僅本次瀏覽暫存');
  expect(await page.evaluate(() => ({ local: localStorage.length, session: sessionStorage.length, calls: (globalThis as unknown as { __persistentCalls: string[] }).__persistentCalls }))).toEqual({ local: 0, session: 0, calls: [] });
  expect(personalRequests).toEqual([]);
  await page.reload();
  await expect(page.locator('.chart-status')).toContainText('畫線 0 條');
  await page.getByRole('button', { name: '我的', exact: true }).click();
  await openParameters(page);
  await expect(page.getByRole('table', { name: '個人股票參數' }).locator('tbody tr')).toHaveCount(0);
  await expect(page.getByRole('combobox', { name: '參數股票分組' })).not.toContainText('訪客測試分組');
  expect(personalRequests).toEqual([]);
});

test('device grants isolate accounts, keep their own parameters after reload, and stop persistence after revocation', async ({ page }) => {
  const policy = await installPolicy(page);
  await mockSite(page, { report: buildReport(20) });
  await page.goto('./?page=console');
  await openParameters(page);
  await createParameters(page, 'A 的私人分組');
  await page.reload();
  await openParameters(page);
  await expect(page.getByRole('table', { name: '個人股票參數' })).toContainText('13 / 34');
  await policy.switchAccount(SECOND_USER_ID);
  await openParameters(page);
  await expect(page.getByRole('table', { name: '個人股票參數' }).locator('tbody tr')).toHaveCount(0);
  await expect(page.getByRole('combobox', { name: '參數股票分組' })).not.toContainText('A 的私人分組');
  await createParameters(page, 'B 的私人分組');
  await policy.switchAccount(DEVICE_USER_ID);
  await openParameters(page);
  await expect(page.getByRole('combobox', { name: '參數股票分組' })).toContainText('A 的私人分組');
  await expect(page.getByRole('combobox', { name: '參數股票分組' })).not.toContainText('B 的私人分組');
  await page.getByRole('button', { name: '個股', exact: true }).click();
  await drawHorizontal(page);
  await page.getByRole('button', { name: '我的', exact: true }).click();
  await policy.switchAccount(SECOND_USER_ID);
  await page.getByRole('button', { name: '個股', exact: true }).click();
  await expect(page.locator('.chart-status')).toContainText('畫線 0 條');
  await page.getByRole('button', { name: '我的', exact: true }).click();
  await policy.switchAccount(DEVICE_USER_ID);
  await page.getByRole('button', { name: '個股', exact: true }).click();
  await expect(page.locator('.chart-status')).toContainText('畫線 1 條');
  await page.getByRole('button', { name: '我的', exact: true }).click();
  const before = await page.evaluate(() => Object.fromEntries(Object.entries(localStorage)));
  policy.policies.set(DEVICE_USER_ID, { storageMode: 'none', revision: 'revoked', label: 'A' });
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(page.locator('[data-storage-mode]')).toHaveAttribute('data-storage-mode', 'none');
  await openParameters(page);
  await expect(page.getByRole('table', { name: '個人股票參數' }).locator('tbody tr')).toHaveCount(0);
  await createParameters(page, '撤權後只在記憶體');
  expect(await page.evaluate(() => Object.fromEntries(Object.entries(localStorage)))).toEqual(before);
  expect(policy.privateRequests).toEqual([]);
  await expect(consoleEntry(page, 'admin')).toHaveCount(0);
});

for (const mode of ['none', 'device'] as const) {
  test(`${mode} users can rename personal lists without enabling cloud storage`, async ({ page }) => {
    const policy = mode === 'device' ? await installPolicy(page) : null;
    await mockSite(page, { report: buildReport(20), fundamentals: true });
    await page.goto('./?page=watchlist');
    await openListActions(page);
    await page.getByRole('button', { name: '建立手動清單', exact: true }).click();
    await page.getByRole('textbox', { name: '手動清單名稱' }).fill('我的研究');
    await page.getByRole('textbox', { name: '手動清單股票' }).fill('2330.TW');
    await page.getByRole('button', { name: mode === 'none' ? '套用手動清單' : '儲存手動清單', exact: true }).click();
    await page.getByText('清單名稱與設定', { exact: true }).click();
    await page.getByRole('textbox', { name: '重新命名清單' }).fill('重新命名研究');
    await page.getByRole('button', { name: mode === 'none' ? '套用名稱' : '儲存名稱', exact: true }).click();
    await expect(page.getByRole('group', { name: '我的自選清單' })).toContainText('重新命名研究');
    await expect(page.getByRole('button', { name: '重試同步', exact: true })).toHaveCount(0);
    await page.reload();
    const tabs = page.getByRole('group', { name: '我的自選清單' });
    if (mode === 'device') await expect(tabs).toContainText('重新命名研究');
    else await expect(tabs).toHaveCount(0);
    expect(policy?.privateRequests ?? []).toEqual([]);
  });
}

test('only the verified owner can manage per-account storage modes even while the owner uses device storage', async ({ page }) => {
  const policy = await installPolicy(page, OWNER_USER_ID, true);
  await mockSite(page);
  await page.goto('./?page=console');
  await openConsoleSection(page, 'admin');
  const panel = page.getByRole('region', { name: '管理員儲存權限' });
  await expect(panel).toBeVisible();
  await panel.getByRole('textbox', { name: '授權帳號 key' }).fill(DEVICE_USER_ID);
  await panel.getByRole('textbox', { name: '授權帳號辨識名稱' }).fill('朋友的裝置');
  await panel.getByRole('combobox', { name: '帳號保存位置' }).selectOption('device');
  await panel.getByRole('button', { name: '設定此帳號權限', exact: true }).click();
  await expect.poll(() => policy.adminSaves.length).toBe(1);
  expect(policy.adminSaves[0]).toMatchObject({ userId: DEVICE_USER_ID, storageMode: 'device', label: '朋友的裝置', idToken: `token-${OWNER_USER_ID}` });
  await expect(panel).toContainText('朋友的裝置');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
  await policy.switchAccount(SECOND_USER_ID);
  await expect(consoleEntry(page, 'admin')).toHaveCount(0);
  await expect(page.getByRole('region', { name: '管理員儲存權限' })).toHaveCount(0);
  expect(policy.privateRequests).toEqual([]);
});

test('only the owner can grant and revoke Fugle for their separate Atlas account', async ({ page }) => {
  const policy = await installPolicy(page, OWNER_USER_ID, true, true);
  await mockSite(page);
  await page.goto('./?page=console');
  await openConsoleSection(page, 'admin');
  const panel = page.getByRole('region', { name: '富果副帳號授權' });
  const field = panel.getByRole('textbox', { name: '副帳號 key' });
  const grant = panel.getByRole('button', { name: '授權副帳號', exact: true });
  await field.fill(SEARCH_KEY);
  await expect(grant).toBeDisabled();
  await panel.getByRole('checkbox', { name: '我確認這是我本人使用的另一個帳號' }).check();
  await grant.click();
  await expect(panel.getByRole('status')).toContainText('已授權副帳號');
  expect(policy.adminSaves).toEqual([]);
  await panel.getByRole('button', { name: '撤銷富果副帳號' }).click();
  await expect(panel.getByRole('status')).toContainText('已撤銷');
  await policy.switchAccount(SECOND_USER_ID);
  await expect(panel).toHaveCount(0);
  expect(policy.privateRequests).toEqual([]);
});

test('an admin can find an email account by address or key and select its storage grant', async ({ page }) => {
  const policy = await installPolicy(page, OWNER_USER_ID, true);
  await mockSite(page);
  await page.goto('./?page=console');
  await openConsoleSection(page, 'admin');
  const panel = page.getByRole('region', { name: '管理員儲存權限' });
  const search = panel.getByRole('form', { name: '搜尋帳號' });
  const results = panel.getByRole('list', { name: '帳號搜尋結果' });
  for (const query of ['missing@example.invalid', SEARCH_EMAIL, SEARCH_KEY]) {
    await search.getByRole('textbox', { name: '信箱或帳號 key' }).fill(query);
    await search.getByRole('button', { name: '搜尋帳號', exact: true }).click();
    if (query.startsWith('missing')) await expect(panel.getByText('找不到符合的帳號。')).toBeVisible();
    else await expect(results).toContainText(SEARCH_EMAIL);
  }
  expect(policy.queries).toEqual(['missing@example.invalid', SEARCH_EMAIL, SEARCH_KEY]);
  await results.getByRole('button', { name: '選用帳號' }).click();
  await expect(panel.getByRole('textbox', { name: '授權帳號 key' })).toHaveValue(SEARCH_KEY);
  await panel.getByRole('combobox', { name: '帳號保存位置' }).selectOption('device');
  await panel.getByRole('button', { name: '設定此帳號權限', exact: true }).click();
  await expect.poll(() => policy.adminSaves.length).toBe(1);
  expect(policy.adminSaves[0]).toMatchObject({ userId: SEARCH_KEY, storageMode: 'device' });
  expect(policy.adminSaves[0]).not.toHaveProperty('email');

  await policy.switchAccount(SECOND_USER_ID);
  await expect(consoleEntry(page, 'admin')).toHaveCount(0);
  await expect(page.getByText(SEARCH_EMAIL, { exact: true })).toHaveCount(0);
});
