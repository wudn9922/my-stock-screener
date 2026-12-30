import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';
import { accessEnvelope, accountPreference, DEVICE_USER_ID, installLineAccount, mockDeviceAccount, mockEmptyCloudDrawings, SECOND_USER_ID } from './account-fixture';
import { openListActions } from './archive-fixture';
import { isCompactConsole } from './console-nav';
import type { ParameterGroup, ParameterStock } from '../src/cloud/settingsApi';

const SHOTS = process.env.ATLAS_SCREENSHOT_DIR;
const recommendation = {
  ticker: '2303.TW', kind: 'SMA', asof: '2026-10-17',
  ranges: [
    { key: 'short', min: 15, max: 33, final: 24, candidates: [] },
    { key: 'medium', min: 34, max: 45, final: 38, candidates: [] },
    { key: 'long', min: 46, max: 110, final: 89, candidates: [] },
  ],
};

/** Cloud account with server groups/stocks; `fail` makes the next writes answer 503. */
async function cloudLists(page: Page) {
  await mockSite(page);
  await installLineAccount(page);
  const groups: ParameterGroup[] = [{ id: 7, name: '波段', ma1: 5, ma2: 10, ma3: 20, ma4: 60 }];
  const stocks: ParameterStock[] = [];
  const writes: Record<string, unknown>[] = [];
  const state = { fail: false, nextId: 40 };
  await page.route('**/functions/v1/chart-drawings', route => route.fulfill({ json: { ok: true, records: [] } }));
  await page.route('**/my-stock-screener/report/ma-selector/2303.TW.json', route => route.fulfill({ json: recommendation }));
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body.action === 'access.get') return route.fulfill({ json: { ok: true, data: { ...accessEnvelope(undefined, 'cloud').data, breakoutMonitoring: true } } });
    let data: unknown = [];
    if (body.action === 'groups.list') data = groups;
    if (body.action === 'stocks.list') data = stocks;
    if (body.action === 'stocks.save') {
      writes.push(body);
      if (state.fail) return route.fulfill({ status: 503, json: { ok: false, error: '個股固定參數尚未啟用' } });
      const mas = body.mas as number[];
      const id = Number(body.id ?? state.nextId++);
      const row = { id, ticker: String(body.ticker), group_id: String(body.groupId), ma1: mas[0] ?? 0, ma2: mas[1] ?? 0, ma3: mas[2] ?? 0, ma4: mas[3] ?? 0 };
      const index = stocks.findIndex(entry => entry.id === id);
      if (index < 0) stocks.push(row); else stocks[index] = row;
      data = [{ id }];
    }
    return route.fulfill({ json: { ok: true, data } });
  });
  return { stocks, writes, state };
}

test('chart star opens 加入清單: one tap per list, 建議均線 for a new group member, rollback on failure', async ({ page }, testInfo) => {
  const cloud = await cloudLists(page);
  await page.goto('./?page=chart&symbol=2303.TW&tf=1D');
  const star = page.getByTestId('list-star').filter({ visible: true });
  await expect(star).toHaveAttribute('aria-label', '加入清單：2303.TW');
  await expect(star).toBeEnabled();
  await star.click();
  const sheet = page.getByRole('dialog', { name: '加入清單' });
  await expect(sheet).toBeVisible();
  await expect(star).toHaveAttribute('aria-expanded', 'true');
  const option = (name: string) => sheet.getByRole('checkbox', { name: new RegExp(`^${name}`) });
  await expect(option('台股權值')).toBeVisible();
  await expect(sheet.locator('.list-option').filter({ hasText: '台股權值' }).locator('.list-badge')).toHaveText('監控清單');

  await option('圖表收藏').check();
  await expect(option('圖表收藏')).toBeChecked();
  await option('台股權值').check();
  await expect(sheet.getByRole('status')).toContainText('24 / 38 / 89');
  expect(cloud.writes.at(-1)).toMatchObject({ ticker: '2303.TW', groupId: 'tw_g1', mas: [24, 38, 89] });

  // One group per stock: joining 波段 moves the same row (and its MAs) out of 台股權值.
  await option('波段').check();
  await expect(option('台股權值')).not.toBeChecked();
  await expect(option('波段')).toBeChecked();
  await expect.poll(() => cloud.stocks).toEqual([{ id: 40, ticker: '2303.TW', group_id: 'custom_7', ma1: 24, ma2: 38, ma3: 89, ma4: 0 }]);
  if (SHOTS && testInfo.project.name === 'mobile-chromium') await page.screenshot({ path: `${SHOTS}/star-list-picker-390.png` });

  cloud.state.fail = true;
  await option('波段').uncheck();
  await expect(sheet.getByRole('alert')).toContainText('「波段」未更新');
  await expect(option('波段')).toBeChecked();
  expect(cloud.stocks[0]!.group_id).toBe('custom_7');

  await page.keyboard.press('Escape');
  await expect(sheet).toBeHidden();
  await expect(star).toBeFocused();
  await expect(star).toHaveAttribute('aria-label', /^已在清單中/);
});

test('a manual watchlist created on the Taiwan index chart reopens under the Taiwan market', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page);
  await page.goto('./?page=chart&symbol=%5ETWII');
  const star = page.getByTestId('list-star').filter({ visible: true });
  await expect(star).toHaveAttribute('aria-label', /：\^TWII$/);
  await star.click();
  const sheet = page.getByRole('dialog', { name: '加入清單' });
  await sheet.getByRole('textbox', { name: '新清單名稱' }).fill('指數追蹤');
  await sheet.getByRole('button', { name: '新增', exact: true }).click();
  await expect(sheet.getByRole('checkbox', { name: /^指數追蹤/ })).toBeChecked();

  await page.goto('./?page=watchlist');
  const picker = page.getByRole('combobox', { name: '選擇自選清單' });
  await expect(picker.locator('option:checked')).toHaveText('指數追蹤（台股）');
});

test('the manual watchlist form validates Taiwan indices against the selected market', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page);
  await page.goto('./?page=watchlist');
  await openListActions(page);
  await page.getByRole('button', { name: '建立手動清單', exact: true }).click();
  await page.getByRole('textbox', { name: '手動清單名稱' }).fill('台股清單');
  await page.getByRole('combobox', { name: '手動清單市場' }).selectOption('US');
  await page.getByRole('textbox', { name: '手動清單股票' }).fill('^TWOII');
  const save = page.getByRole('button', { name: '儲存手動清單', exact: true });
  await save.click();
  await expect(page.getByRole('alert').filter({ hasText: '請使用所選市場的完整代號' })).toBeVisible();
  await page.getByRole('combobox', { name: '手動清單市場' }).selectOption('TW');
  await save.click();
  await expect(page.getByRole('combobox', { name: '選擇自選清單' }).locator('option:checked')).toHaveText('台股清單（台股）');
  await expect(page.getByRole('list', { name: '自選行情列表' }).getByRole('link')).toHaveAttribute('href', '?page=chart&symbol=%5ETWOII');
});

test('the manual watchlist form accepts bare Taiwan codes and opens at the new list', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page);
  await page.goto('./?page=watchlist');
  await openListActions(page);
  await page.getByRole('button', { name: '建立手動清單', exact: true }).click();
  await page.getByRole('textbox', { name: '手動清單名稱' }).fill('台股清單');
  const symbols = page.getByRole('textbox', { name: '手動清單股票' });
  const save = page.getByRole('button', { name: '儲存手動清單', exact: true });
  await symbols.fill('2330, 9999');
  await save.click();
  await expect(page.getByRole('alert').filter({ hasText: '查無台股代號 9999' })).toBeVisible();
  await expect(symbols).toHaveValue('2330, 9999');
  await symbols.fill('2330、2317.TW 2330.tw 0050');
  await save.click();
  const rows = page.getByRole('list', { name: '自選行情列表' }).getByRole('link');
  await expect(rows).toHaveCount(3);
  await expect(rows.nth(0)).toHaveAttribute('href', '?page=chart&symbol=2330.TW');
  await expect(rows.nth(1)).toHaveAttribute('href', '?page=chart&symbol=2317.TW');
  // Taiwan ETFs are outside the common-share directory.
  await expect(rows.nth(2)).toHaveAttribute('href', '?page=chart&symbol=0050.TW');
  await expect(rows.nth(2)).toContainText('元大台灣50');
  await expect(page.getByText('部分手動自選股缺少行情')).toHaveCount(0);
  await expect(rows.first()).toBeInViewport();
  await expect(page.locator('#main')).toHaveJSProperty('scrollTop', 0);
});

test('我的 › 清單 manages groups, watchlists and favourites in one place; the old 自訂分組 link opens it', async ({ page }, testInfo) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/ma-selector/**', route => route.fulfill({ status: 404, body: 'not found' }));
  await page.goto('./?page=console&view=groups');
  const manager = page.getByRole('region', { name: '清單管理' });
  await expect(manager).toBeVisible();
  if (isCompactConsole(page)) {
    await expect(page.locator('.me-subhead h2')).toHaveText('清單');
    await expect(page).toHaveURL(/view=lists/);
  } else await expect(page.getByRole('button', { name: '清單', exact: true })).toHaveAttribute('aria-pressed', 'true');

  const create = manager.getByRole('form', { name: '新增清單' });
  await create.getByRole('textbox', { name: '清單名稱' }).fill('短線');
  await create.getByRole('combobox', { name: '清單類型' }).selectOption('group');
  await create.getByRole('button', { name: '建立清單' }).click();
  const group = manager.locator('.list-card').filter({ hasText: '短線' });
  await expect(group).toContainText('分組');
  await group.locator('summary').click();
  await group.getByRole('textbox', { name: '加入股票到 短線' }).fill('2330.tw');
  await group.getByRole('button', { name: '加入', exact: true }).click();
  await expect(group.getByRole('list', { name: '短線 的股票' })).toContainText('2330');
  await group.getByRole('textbox', { name: '加入股票到 短線' }).fill('0050');
  await group.getByRole('button', { name: '加入', exact: true }).click();
  await expect(group.getByRole('button', { name: '從 短線 移除 0050.TW' })).toBeVisible();
  await group.getByRole('button', { name: '從 短線 移除 0050.TW' }).click();
  await expect(group.getByRole('button', { name: '從 短線 移除 0050.TW' })).toHaveCount(0);
  await expect(group.locator('.list-card-mas')).toHaveText('20 / 50 / 200');
  await expect(group.getByRole('button', { name: '刪除清單' })).toBeDisabled();

  await create.getByRole('textbox', { name: '清單名稱' }).fill('AI');
  await create.getByRole('combobox', { name: '清單類型' }).selectOption('watchlist');
  await create.getByRole('combobox', { name: '清單市場' }).selectOption('US');
  await create.getByRole('button', { name: '建立清單' }).click();
  const watchlist = manager.locator('.list-card').filter({ hasText: 'AI' });
  await watchlist.locator('summary').click();
  await watchlist.getByRole('textbox', { name: '加入股票到 AI' }).fill('2317.TW');
  await watchlist.getByRole('button', { name: '加入', exact: true }).click();
  await expect(manager.getByRole('alert')).toContainText('僅限美股');
  await watchlist.getByRole('textbox', { name: '加入股票到 AI' }).fill('NVDA');
  await watchlist.getByRole('button', { name: '加入', exact: true }).click();
  await expect(watchlist.getByRole('list', { name: 'AI 的股票' })).toContainText('NVDA');
  await expect(manager.locator('.list-card').filter({ hasText: '圖表收藏' })).toBeVisible();
  if (SHOTS && testInfo.project.name === 'mobile-chromium') {
    await watchlist.locator('summary').click();
    await manager.locator('.list-manager-lists').evaluate(element => element.scrollIntoView({ block: 'start' }));
    await page.screenshot({ path: `${SHOTS}/unified-list-manager-390.png` });
  }
  expect(await page.locator('#main').evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0);

  // Leaving a group keeps the stock's MAs (ungrouped); then the empty group can be deleted.
  await group.getByRole('button', { name: '從 短線 移除 2330.TW' }).click();
  await expect(group).toContainText('還沒有股票');
  page.once('dialog', dialog => void dialog.accept());
  await group.getByRole('button', { name: '刪除清單' }).click();
  await expect(manager.locator('.list-card').filter({ hasText: '短線' })).toHaveCount(0);
});

test('清單 notifications: 所有清單都通知 by default, then MA / drawing per list with rollback on a failed save', async ({ page }, testInfo) => {
  await mockSite(page);
  await installLineAccount(page);
  const saves: unknown[] = [];
  const state = { fail: false, stored: null as unknown };
  await page.route('**/functions/v1/chart-drawings', route => route.fulfill({ json: { ok: true, records: [] } }));
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body.action === 'access.get') return route.fulfill({ json: { ok: true,
      data: { ...accessEnvelope(undefined, 'cloud').data, breakoutMonitoring: true },
    } });
    if (body.action === 'alerts.settings.get') return route.fulfill({ json: { ok: true, data: { settings: state.stored ?? { version: 1, mode: 'all', lists: {} } } } });
    if (body.action === 'alerts.settings.save') {
      saves.push(body.settings);
      if (state.fail) return route.fulfill({ status: 503, json: { ok: false, error: '測試寫入失敗' } });
      state.stored = body.settings;
      return route.fulfill({ json: { ok: true, data: { settings: body.settings } } });
    }
    const data = body.action === 'groups.list' ? [{ id: 7, name: '波段', ma1: 5, ma2: 10, ma3: 20, ma4: 60 }]
      : body.action === 'stocks.list' ? [{ id: 1, ticker: '2330.TW', group_id: 'custom_7', ma1: 20, ma2: 60, ma3: 0, ma4: 0 }] : [];
    return route.fulfill({ json: { ok: true, data } });
  });
  await page.goto('./?page=console&view=lists');
  const notify = page.getByRole('region', { name: '清單通知' });
  const all = notify.getByRole('switch', { name: '所有清單都通知' });
  await expect(all).toBeChecked();
  const card = page.locator('.list-card').filter({ hasText: '波段' });
  await card.locator('summary').click();
  const flags = card.getByRole('group', { name: '波段 的通知' });
  await expect(flags.getByRole('checkbox', { name: '均線突破／跌破' })).toBeDisabled();
  await expect(flags.getByRole('checkbox', { name: '均線突破／跌破' })).toBeChecked();

  await all.uncheck();
  await expect.poll(() => saves.length).toBe(1);
  expect(saves[0]).toMatchObject({ version: 1, mode: 'custom', lists: { 'group:custom_7': { ma: true, drawing: true }, 'group:tw_g1': { ma: true, drawing: true } } });
  await flags.getByRole('checkbox', { name: '均線突破／跌破' }).uncheck();
  await expect.poll(() => saves.length).toBe(2);
  expect((saves[1] as { lists: Record<string, unknown> }).lists['group:custom_7']).toEqual({ ma: false, drawing: true });
  if (SHOTS && testInfo.project.name === 'mobile-chromium') {
    await notify.evaluate(element => element.scrollIntoView({ block: 'start' }));
    await page.screenshot({ path: `${SHOTS}/list-notifications-390.png` });
  }

  state.fail = true;
  await flags.getByRole('checkbox', { name: '畫線突破／跌破' }).uncheck();
  await expect(notify.getByRole('alert')).toContainText('通知設定未儲存');
  await expect(flags.getByRole('checkbox', { name: '畫線突破／跌破' })).toBeChecked();
  await expect(flags.getByRole('checkbox', { name: '均線突破／跌破' })).not.toBeChecked();
});

test('篩選 uses the same manually editable 自選清單, without overwriting market links', async ({ page }, info) => {
  await mockDeviceAccount(page);
  await mockSite(page, { fundamentals: true });
  await page.goto('./?page=screener&group=tw_g1');
  const source = page.getByRole('combobox', { name: '自選清單篩選來源' });
  await expect(source).toHaveCount(0);
  await expect(page.getByText('篩選來源：市場／策略群組', { exact: true })).toBeVisible();
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await page.getByRole('button', { name: '管理自選清單' }).click();
  const manager = page.getByRole('region', { name: '清單管理' });
  const create = manager.getByRole('form', { name: '新增清單' });
  const listName = '我的看圖名單';
  await create.getByRole('textbox', { name: '清單名稱' }).fill(listName);
  await create.getByRole('button', { name: '建立清單' }).click();
  const list = manager.locator('.list-card').filter({ hasText: listName });
  await list.locator('summary').click();
  const ticker = list.getByRole('textbox', { name: `加入股票到 ${listName}` });
  const add = list.getByRole('button', { name: '加入', exact: true });
  for (const id of ['2330.TW', '2317.TW', '9999.TW']) {
    await ticker.fill(id);
    await add.click();
  }
  await expect(list.getByRole('list')).toContainText('9999');

  await page.goto('./?page=screener');
  await expect(source).toHaveValue(/^watchlist:/);
  const rows = page.getByRole('list', { name: `${listName}篩選結果` }).locator('.screener-row');
  await expect(rows.locator('.row-id b')).toHaveText(['2330', '2317']);
  await expect(page.getByRole('group', { name: '選股群組' })).toHaveCount(0);
  const search = page.getByRole('searchbox', { name: '在自選清單內篩選' });
  await search.fill('2303'); // A valid market stock, but not in this manual list.
  await expect(rows).toHaveCount(0);
  await search.fill('');
  await expect(page.getByText('1 檔自選股缺少篩選資料，未納入結果')).toBeVisible();
  await page.getByRole('combobox', { name: '排序' }).selectOption('symbol');
  await expect(rows.locator('.row-id b')).toHaveText(['2317', '2330']);
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: '匯出 CSV', exact: true }).click();
  const csv = await (await import('node:fs/promises')).readFile((await (await download).path())!, 'utf8');
  const [header, ...exported] = csv.trim().split(/\r?\n/);
  expect(header.split(',')[4]).toBe('成交量（股）');
  expect(exported.map(row => row.split(',')[0])).toEqual(['2317.TW', '2330.TW']);
  expect(await page.locator('#main').evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0);
  if (page.viewportSize()!.width < 1100) {
    const list = page.getByRole('list', { name: `${listName}篩選結果` });
    await expect.poll(() => list.evaluate(element =>
      element.getBoundingClientRect().bottom - document.querySelector('.screener-dock')!.getBoundingClientRect().top,
    )).toBeLessThanOrEqual(1);
  }
  if (SHOTS && info.project.name === 'mobile-chromium') {
    await page.screenshot({ path: `${SHOTS}/screener-manual-watchlist-390.png`, scale: 'css' });
  }

  await rows.first().click();
  await expect(page.getByTestId('active-symbol')).toHaveText('2317.TW');
  await page.getByRole('navigation', { name: '清單切換' }).getByRole('button', { name: '下一檔', exact: true }).click();
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');

  await page.goto('./?page=screener&group=tw_g1');
  await expect(source).toHaveValue('');
  const selected = await source.locator('option').filter({ hasText: listName }).getAttribute('value');
  await source.selectOption(selected!);
  const watchlistUrl = page.url();
  await page.getByRole('button', { name: '管理自選清單' }).click();
  await list.locator('summary').click();
  await list.getByRole('button', { name: `從 ${listName} 移除 2317.TW` }).click();
  await page.goto(watchlistUrl);
  await expect(rows.locator('.row-id b')).toHaveText(['2330']);
  await expect(source).toHaveValue(selected!);
});

test('unavailable or deleted self-selected source never displays unrelated market stocks', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page, { fundamentals: true });
  await page.goto('./?page=screener&group=watchlist%3A3687b809-41a0-4e1b-b611-f4289ed4f9f3');
  await expect(page.getByText('這份自選清單無法開啟')).toBeVisible();
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await page.getByRole('button', { name: '改用台股全市場' }).click();
  await expect(page.locator('.screener-row').first()).toBeVisible();
});

test('saved rules open canonical tracking; private manual IDs survive refresh only in their account', async ({ page }) => {
  const a = '3687b809-41a0-4e1b-b611-f4289ed4f9f3';
  const b = '3687b809-41a0-4e1b-b611-f4289ed4f9f4';
  const rule = '3687b809-41a0-4e1b-b611-f4289ed4f9f5';
  let account = DEVICE_USER_ID;
  await mockSite(page, { fundamentals: true });
  await page.route('**/functions/v1/user-settings', route => route.request().postDataJSON()?.action === 'access.get'
    ? route.fulfill({ json: accessEnvelope(account) })
    : route.fulfill({ status: 403, json: { ok: false, error: 'Device account' } }));
  await page.addInitScript(({ initialId, firstKey, secondKey, firstList, secondList, trackedRule }) => {
    const id = sessionStorage.getItem('atlas-fixture-active-account') ?? initialId;
    const state = globalThis as unknown as { liff: unknown };
    Object.defineProperty(navigator, 'userAgent', { get: () => 'Mozilla/5.0 Line/14.0.0' });
    state.liff = {
      init: async () => {},
      isLoggedIn: () => true,
      getIDToken: () => `test-token-${id}`,
      getDecodedIDToken: () => ({ sub: id, exp: Date.now() / 1000 + 3600 }),
    };
    const defaults = { market: 'TW', group: 'universe-tw', filters: '', kind: 'manual', updatedAt: 10000 };
    localStorage.setItem(firstKey, JSON.stringify({ version: 1, lists: [
      { ...defaults, id: firstList, name: '裝置一清單', symbols: ['2330.TW'] },
      { ...defaults, id: trackedRule, name: '條件追蹤', kind: 'rules', group: 'tw_g1', filters: 'vol:1' },
    ] }));
    localStorage.setItem(secondKey, JSON.stringify({ version: 1, lists: [
      { ...defaults, id: secondList, name: '裝置二清單', symbols: ['2317.TW'] },
    ] }));
  }, {
    initialId: DEVICE_USER_ID, firstKey: accountPreference('atlas-saved-watchlists-v1'),
    secondKey: accountPreference('atlas-saved-watchlists-v1', SECOND_USER_ID),
    firstList: a, secondList: b, trackedRule: rule,
  });
  const source = page.getByRole('combobox', { name: '自選清單篩選來源' });
  await page.goto(`./?page=screener&group=watchlist%3A${a}`);
  await expect(source).toHaveValue(`watchlist:${a}`);
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
  await page.reload();
  await expect(source).toHaveValue(`watchlist:${a}`);
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);

  await source.selectOption(`watchlist:${rule}`);
  await expect(page).toHaveURL(new RegExp(`page=watchlist&list=${rule}`));
  await page.goto(`./?page=screener&group=watchlist%3A${a}`);

  // The previous account's records are still stored in this very browser.
  // A new verified identity must not use them, even for the old explicit URL.
  account = SECOND_USER_ID;
  await page.evaluate(id => sessionStorage.setItem('atlas-fixture-active-account', id), account);
  await page.reload();
  await expect(page.getByText('這份自選清單無法開啟')).toBeVisible();
  await expect(page.getByText('裝置一清單')).toHaveCount(0);
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await page.goto('./?page=screener');
  await expect(source).toHaveValue(`watchlist:${b}`);
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2317']);
});


for (const administrator of [false, true]) {
  test(`unmonitored ${administrator ? 'administrator' : 'cloud member'} keeps lists without alert-setting access`, async ({ page }) => {
    const calls: string[] = [];
    await mockSite(page);
    await installLineAccount(page, SECOND_USER_ID);
    await mockEmptyCloudDrawings(page);
    await page.route('**/functions/v1/user-settings', route => {
      const { action } = route.request().postDataJSON() as { action: string };
      calls.push(action);
      return route.fulfill({ json: action === 'access.get' ? {
        ok: true, data: { ...accessEnvelope(SECOND_USER_ID, 'cloud', administrator).data, breakoutMonitoring: false },
      } : { ok: true, data: action === 'groups.list' ? [{ id: 7, name: '波段', ma1: 5, ma2: 10, ma3: 20, ma4: 60 }] : [] } });
    });
    await page.goto('./?page=console&view=lists');
    await expect(page.getByRole('form', { name: '新增清單' })).toBeVisible();
    const notice = page.getByRole('region', { name: '清單通知' });
    await expect(notice).toContainText('尚未確認此帳號有伺服器監控');
    await expect(notice.getByRole('switch')).toHaveCount(0);
    await expect(page.getByText('波段', { exact: true })).toBeVisible();
    await expect(page.getByText('監控清單', { exact: true })).toHaveCount(0);
    expect(calls.filter(action => action.startsWith('alerts.settings.'))).toEqual([]);
  });
}
