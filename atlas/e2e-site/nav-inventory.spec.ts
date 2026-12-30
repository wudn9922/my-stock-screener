import { settleLayout } from './layout';
import { readFileSync } from 'node:fs';
import { openListActions } from './archive-fixture';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { directory, mockSite } from './mocks';
import { isCompactConsole, openConsoleSection } from './console-nav';
import { accessEnvelope, accountPreference, installLineAccount, mockDeviceAccount, OWNER_USER_ID, mockMarketLogin } from './account-fixture';
import { researchFixtureBody } from './research-fixtures';
import { createWatchlist, type SavedWatchlist } from '../src/watchlists/model';

const primary = (page: Page) => page.getByRole('navigation', { name: '主要頁面' }).filter({ visible: true });
const sections = (page: Page) => page.getByRole('navigation', { name: '市場分頁' });
const destinations = ['自選', '市場', '選股', '個股', '我的'];

async function fixtures(page: Page) {
  await mockSite(page, { fundamentals: true });
  for (const suffix of ['', '-tw']) {
    const body = readFileSync(new URL(`../src/report/fixtures/themes${suffix}.sample.json`, import.meta.url), 'utf8');
    await page.route(`**/report/themes${suffix}.json`, route => route.fulfill({ contentType: 'application/json', body }));
  }
  for (const [file, fixture] of [['rates', 'backend-sample-rates'], ['rates-history', 'backend-sample-rates-history']]) {
    await page.route(`**/report/${file}.json`, route => route.fulfill({ json: JSON.parse(readFileSync(new URL(`../tests/fixtures/rates/${fixture}.json`, import.meta.url), 'utf8')) }));
  }
  await page.route('**/report/research/**', route => {
    const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
    return route.fulfill({ contentType: 'application/json', body: researchFixtureBody(path).toString() });
  });
  await page.route('**/report/financials/*.json', route => route.fulfill({ contentType: 'application/json',
    body: readFileSync(new URL('../tests/fixtures/financials/us-full.json', import.meta.url), 'utf8') }));
  await page.route('**/atlas/app-version.json', async route => route.fulfill({ json: {
    app: 'atlas', scope: '/my-stock-screener/atlas/', version: await page.locator('meta[name="atlas-build"]').getAttribute('content'),
  } }));
}

async function owner(page: Page, breakoutMonitoring = false) {
  await installLineAccount(page, OWNER_USER_ID);
  const lists = new Map<string, { id: string; definition: SavedWatchlist; updated_at: string }>();
  let version = 0;
  await page.route('**/functions/v1/chart-drawings', route => route.fulfill({ json: { ok: true, records: [] } }));
  await page.route('**/functions/v1/user-settings', route => {
    const body = route.request().postDataJSON();
    let data: unknown = [];
    if (body.action === 'access.get') data = { ...accessEnvelope(OWNER_USER_ID, 'cloud', true).data, breakoutMonitoring };
    if (body.action === 'watchlists.list') data = [...lists.values()];
    if (body.action === 'watchlists.save') {
      const definition = body.definition as SavedWatchlist;
      data = { id: definition.id, definition, updated_at: new Date(Date.UTC(2026, 9, 27, 0, 0, ++version)).toISOString() };
      lists.set(definition.id, data as { id: string; definition: SavedWatchlist; updated_at: string });
    }
    if (body.action === 'watchlists.delete') lists.delete(body.id);
    return route.fulfill({ json: { ok: true, data } });
  });
  return lists;
}

async function search(page: Page, symbol: string, fromChart = false) {
  const sheetMode = fromChart || await page.locator('.site-tabbar').isVisible();
  if (fromChart) await page.getByRole('button', { name: /^切換股票（目前/ }).click();
  else if (sheetMode) await page.locator('.site-topbar').getByRole('button', { name: '搜尋股票', exact: true }).click();
  else await page.keyboard.press('/');
  const sheet = page.getByRole('dialog', { name: '搜尋股票' });
  if (sheetMode) await expect(sheet).toBeVisible();
  const input = sheetMode ? sheet.getByRole('combobox', { name: '搜尋股票' }) : page.locator('.site-topbar').getByRole('combobox', { name: '搜尋股票' });
  await expect(input).toBeFocused();
  await input.fill(symbol);
  await expect(page.locator('.search-results [role="option"]').first()).toBeVisible();
  await input.press('Enter');
  await expect(page.getByTestId('active-symbol')).toHaveText(symbol);
}

test('five destinations, 320/390px targets, top search, slash shortcut, gear and LINE login remain reachable', async ({ page }, info) => {
  await fixtures(page);
  await page.goto('./');
  await expect(primary(page).getByRole('button')).toHaveText(destinations);
  // The login bar no longer takes space on every page; it lives on 我的.
  await expect(page.getByRole('button', { name: '使用 LINE 登入', exact: true })).toHaveCount(0);
  const original = page.viewportSize()!;
  for (const width of [320, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.evaluate(() => document.documentElement.style.setProperty('--safe-area-inset-bottom', '20px'));
    const bar = page.locator('.site-tabbar');
    await expect(bar.getByRole('button')).toHaveText(destinations);
    await settleLayout(page);
    const measures = await bar.evaluate(node => ({
      padding: parseFloat(getComputedStyle(node).paddingBottom),
      targets: [...node.querySelectorAll('button')].map(button => ({
        width: button.getBoundingClientRect().width, height: button.getBoundingClientRect().height,
        top: button.getBoundingClientRect().top, label: parseFloat(getComputedStyle(button.querySelector('span')!).fontSize),
      })),
    }));
    expect(measures.targets).toHaveLength(5);
    expect(new Set(measures.targets.map(target => target.top)).size).toBe(1);
    expect(Math.max(...measures.targets.map(target => target.width)) - Math.min(...measures.targets.map(target => target.width))).toBeLessThanOrEqual(1);
    for (const target of measures.targets) { expect(target.height).toBeGreaterThanOrEqual(43.5); expect(target.width).toBeGreaterThanOrEqual(44); expect(target.label).toBeGreaterThanOrEqual(12); }
    expect(measures.padding).toBeGreaterThanOrEqual(20);
    const topSearch = page.locator('.site-topbar').getByRole('button', { name: '搜尋股票', exact: true });
    const box = await topSearch.boundingBox();
    expect(box!.width).toBeGreaterThanOrEqual(44); expect(box!.height).toBeGreaterThanOrEqual(43.5);
    await topSearch.click();
    await expect(page.getByRole('dialog', { name: '搜尋股票' })).toBeVisible();
    await page.getByRole('button', { name: '取消', exact: true }).click();
    expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    if (width === 390) await page.screenshot({ path: info.outputPath('navigation-mobile-390.png') });
  }
  await page.setViewportSize(original);
  if (info.project.name === 'desktop-chromium') {
    await expect(page.locator('.site-rail')).toBeVisible();
    await expect(page.locator('.site-topbar').getByRole('combobox', { name: '搜尋股票' })).toBeVisible();
    await page.locator('.site-brand').focus();
    await page.keyboard.press('/');
    await expect(page.locator('.site-topbar').getByRole('combobox', { name: '搜尋股票' })).toBeFocused();
    await page.screenshot({ path: info.outputPath('navigation-desktop.png') });
  }
  await page.getByRole('button', { name: '顯示設定', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '顯示設定', exact: true });
  await expect(dialog.getByRole('region', { name: '安裝 Atlas', exact: true })).toBeVisible();
  await expect(dialog.getByRole('region', { name: '版本更新', exact: true })).toBeVisible();
  await expect(dialog).toContainText('報告日期');
  await expect(dialog).toContainText('產生時間');
  await expect(dialog.locator('summary')).toContainText('行情與儲存說明');
  await dialog.getByRole('button', { name: '關閉', exact: true }).click();
  await search(page, 'NVDA');
  await primary(page).getByRole('button', { name: '我的', exact: true }).click();
  await expect(page.getByRole('button', { name: '使用 LINE 登入', exact: true })).toBeVisible();
});

test('a retired sentiment bookmark uses the default without loading archived assets', async ({ page }) => {
  await mockSite(page);
  const retiredRequests: string[] = [];
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (/\/sentiment\/sentiment-latest\.json$|\/SentimentPage(?:[-.][^/]*)?\.(?:js|css)$/i.test(path)) retiredRequests.push(path);
  });

  await page.goto('./?page=sentiment');
  await expect(page).toHaveURL(/\?page=watchlist$/);
  await expect(page.getByRole('region', { name: '自選行情' })).toBeVisible();
  await settleLayout(page);

  await primary(page).getByRole('button', { name: '市場', exact: true }).click();
  await expect(page).toHaveURL(/\?page=markets&market=tw$/);
  await expect(page.locator('.markets-layout')).toBeVisible();
  await expect(sections(page).getByRole('link')).toHaveText(['大盤', '全球', '題材', '排行', '權證']);
  await settleLayout(page);
  expect(retiredRequests).toEqual([]);
});

test('market section inventory and remembered selectors, screener filters, chart/financial round trip', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  test.setTimeout(180000);
  await fixtures(page);
  await page.goto('./');
  await primary(page).getByRole('button', { name: '市場', exact: true }).click();
  await expect(sections(page).getByRole('link')).toHaveText(['大盤', '全球', '題材', '排行', '權證']);
  await expect(sections(page).getByRole('link', { name: '大盤', exact: true })).toHaveAttribute('aria-current', 'page');
  for (const [key, label, section] of [['tw', '台灣', '大盤'], ['jp', '日本', '大盤'], ['kr', '韓國', '大盤'], ['eu', '歐洲', '大盤'], ['us', '美國', '大盤']]) {
    const tab = page.getByRole('tab', { name: new RegExp(label!) });
    await tab.click(); await expect(tab).toHaveAttribute('aria-selected', 'true');
    await expect(page).toHaveURL(new RegExp(`page=markets&market=${key}`));
    await expect(page.locator('.markets-layout')).toBeVisible();
    await expect(sections(page).getByRole('link', { name: section, exact: true })).toHaveAttribute('aria-current', 'page');
  }
  await page.getByRole('tab', { name: /台灣/ }).click();
  await expect(page.getByRole('tab', { name: /台灣/ })).toHaveAttribute('aria-selected', 'true');
  await sections(page).getByRole('link', { name: '全球', exact: true }).click();
  await expect(primary(page).getByRole('button', { name: '市場', exact: true })).toHaveAttribute('aria-current', 'page');
  for (const [view, label, content] of [['', '美債', '.rates-view'], ['indices', '指數', '.world-table-card'], ['commodities', '原物料', '.asset-list'], ['fx', '匯率', '.asset-list']]) {
    const button = page.getByRole('group', { name: '世界頁面' }).getByRole('button', { name: label, exact: true });
    await button.click(); await expect(button).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator(content!).first()).toBeVisible();
    expect(new URL(page.url()).searchParams.get('view')).toBe(view || null);
  }
  await sections(page).getByRole('link', { name: '題材', exact: true }).click();
  await expect(sections(page).getByRole('link', { name: '題材', exact: true })).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('.theme-tile')).toHaveCount(30);
  await page.locator('.theme-tile', { hasText: '光通訊' }).click();
  await expect(page.getByRole('dialog', { name: /光通訊/ })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.getByRole('tablist', { name: '市場' }).getByRole('tab', { name: /台股/ }).click();
  await expect(page.locator('.theme-tile')).toHaveCount(8);
  await page.getByRole('group', { name: '檢視' }).getByRole('button', { name: '產業熱力圖', exact: true }).click();
  await expect(page.locator('.themes-map')).toBeVisible();
  await sections(page).getByRole('link', { name: '大盤', exact: true }).click();
  await page.getByRole('tab', { name: /美國/ }).click();
  await expect(page.getByRole('tab', { name: /美國/ })).toHaveAttribute('aria-selected', 'true');
  await page.getByRole('tab', { name: /歐洲/ }).click();
  await expect(page.getByRole('tab', { name: /歐洲/ })).toHaveAttribute('aria-selected', 'true');
  await sections(page).getByRole('link', { name: '全球', exact: true }).click();
  await expect(page).toHaveURL(/view=fx/);
  await sections(page).getByRole('link', { name: '題材', exact: true }).click();
  await expect(page).toHaveURL(/page=themes&market=tw&v=map/);
  await primary(page).getByRole('button', { name: '選股', exact: true }).click();
  await page.getByRole('button', { name: /權值精選/ }).first().click();
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await page.getByRole('button', { name: /篩選條件/ }).click();
  await expect(page.getByRole('dialog', { name: '篩選條件' })).toBeVisible();
  await page.getByRole('dialog', { name: '篩選條件' }).getByRole('button', { name: /^套用/ }).click();
  await primary(page).getByRole('button', { name: '個股', exact: true }).click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await search(page, 'NVDA', true);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await page.getByTestId('chart').evaluate(node => { (window as unknown as { inventoryChart: Element }).inventoryChart = node; });
  await page.getByRole('button', { name: '財務', exact: true }).click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'financials');
  await expect(page.locator('.financials-page')).toBeVisible();
  await expect(primary(page).getByRole('button', { name: '個股', exact: true })).toHaveAttribute('aria-current', 'page');
  await page.getByRole('button', { name: 'K線', exact: true }).click();
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  expect(await page.getByTestId('chart').evaluate(node => (window as unknown as { inventoryChart: Element }).inventoryChart === node)).toBe(true);
});

test('Console backup distinguishes the seven default list cards and eight chart favourites from the saved file', async ({ page }) => {
  if (!isCompactConsole(page)) await page.setViewportSize({ width: 390, height: 844 });
  await mockSite(page);
  await mockDeviceAccount(page);
  await page.goto('./?page=console');
  const row = page.getByRole('link', { name: /^備份與還原/ });
  await expect(row).toContainText('清單 7・收藏 8・條件 0');
  await openConsoleSection(page, 'lists');
  await expect(page.locator('.list-manager-lists .list-card')).toHaveCount(7);
  const favorites = page.locator('.list-card').filter({ hasText: '圖表收藏' });
  await expect(favorites.locator('.list-card-count')).toHaveText('8 檔');
  await favorites.locator('summary').click();
  await favorites.getByRole('button', { name: /^從 圖表收藏 移除/ }).first().click();
  await expect(favorites.locator('.list-card-count')).toHaveText('7 檔');
  await page.getByRole('button', { name: '返回我的', exact: true }).click();
  await expect(row).toContainText('清單 7・收藏 7・條件 0');
  await row.click();
  const card = page.getByRole('region', { name: '清單備份' });
  await expect(card).toContainText('清單頁共 7 份。圖表收藏 7 檔、分組與個股均線都包含在備份中。');
  await expect(card).toContainText('備份清單 0 份');
});

test('Console backup exports favorites with no saved lists, and the home summary makes no group reads', async ({ page }) => {
  if (!isCompactConsole(page)) await page.setViewportSize({ width: 390, height: 844 });
  await mockSite(page);
  await owner(page);
  const requests: string[] = [];
  page.on('request', request => {
    if (request.url().endsWith('/chart-drawings')) requests.push('chart-drawings');
    if (request.url().endsWith('/user-settings') && request.method() === 'POST') requests.push(request.postDataJSON().action);
  });
  await page.goto('./?page=console');
  const row = page.getByRole('link', { name: /^備份與還原/ });
  await expect(row).toContainText('備份清單 0・收藏 8・條件 0');
  expect(requests).not.toContain('groups.list');
  await row.click();
  await expect(page.getByRole('region', { name: '清單備份' })).toContainText('圖表收藏 8 檔、分組與個股均線都包含在備份中。');
  expect(requests).not.toContain('chart-drawings');
  const card = page.getByRole('region', { name: '清單備份' });
  await expect(card.getByRole('list', { name: '匯出備份內容' })).toContainText('個股均線記錄 0 筆');
  await expect(card).toContainText('自訂分組 0 組');
  const downloaded = page.waitForEvent('download');
  await card.getByRole('button', { name: '匯出備份', exact: true }).click();
  const backup = JSON.parse(readFileSync((await (await downloaded).path())!, 'utf8'));
  expect(backup).toMatchObject({ version: 2, lists: [], groups: [], stocks: [] });
  expect(backup.favorites).toHaveLength(8);
  await page.getByRole('button', { name: '返回我的', exact: true }).click();
  await openConsoleSection(page, 'lists');
  await expect(page.locator('.list-manager-lists .list-card')).toHaveCount(7);
  await page.getByRole('button', { name: '返回我的', exact: true }).click();
  await expect(row).toContainText('清單 7・收藏 8・條件 0');
});

test('Console backup and restore show counts for the actual watchlist file', async ({ page }) => {
  if (!isCompactConsole(page)) await page.setViewportSize({ width: 390, height: 844 });
  await mockSite(page);
  await mockDeviceAccount(page);
  const manual = createWatchlist({ name: '手動自選', market: 'TW', group: 'universe-tw', kind: 'manual', filters: '', symbols: ['2330.TW'] });
  const rules = createWatchlist({ name: '條件自選', market: 'TW', group: 'universe-tw', filters: 'pe::20;rs:85' });
  const key = accountPreference('atlas-saved-watchlists-v1');
  const raw = JSON.stringify({ version: 1, lists: [manual, rules] }, null, 2);
  await page.addInitScript(({ key, raw }) => localStorage.setItem(key, raw), { key, raw });
  await page.goto('./?page=console');
  await openConsoleSection(page, 'backup');
  const card = page.getByRole('region', { name: '清單備份' });
  const summary = card.getByRole('list', { name: '匯出備份內容' });
  await expect(card).toContainText('清單頁共 9 份。圖表收藏 8 檔、分組與個股均線都包含在備份中。');
  const expectBackupCounts = (restored: boolean) => expect(summary.getByRole('listitem')).toHaveText([
    restored ? '備份清單 1 份（手動 0 份、條件清單 1 份）' : '備份清單 2 份（手動 1 份、條件清單 1 份）',
    `篩選條件 ${restored ? 1 : 2} 個`,
    '圖表收藏 8 檔',
    '自訂分組 0 組',
    '個股均線記錄 0 筆',
  ]);
  await expectBackupCounts(false);
  const exported = page.waitForEvent('download');
  await card.getByRole('button', { name: '匯出備份' }).click();
  const download = await exported;
  expect(download.suggestedFilename()).toBe('atlas-watchlists.json');
  const backup = JSON.parse(readFileSync((await download.path())!, 'utf8'));
  expect(backup).toMatchObject({version:2,lists:[manual,rules],groups:[],stocks:[]});
  expect(backup.favorites).toHaveLength(8);

  const replacement = { version: 1, lists: [{ ...rules, filters: 'pe::20' }] };
  const restore = { name: 'restore.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(replacement)) };
  const input = card.locator('input[type="file"]');
  for (const accepted of [false, true]) {
    await input.setInputFiles(restore);
    await expect(card.getByRole('checkbox')).toHaveCount(1);
    const saved = accepted ? page.waitForEvent('download') : null;
    await card.getByRole('button',{name:accepted?'確認還原':'取消',exact:true}).click();
    if (saved) {
      const protection = await saved;
      expect(protection.suggestedFilename()).toBe('atlas-before-restore.json');
      expect(JSON.parse(readFileSync((await protection.path())!, 'utf8'))).toEqual(backup);
    }
    await expectBackupCounts(accepted);
    await expect(card).toContainText(`清單頁共 ${accepted ? 8 : 9} 份。圖表收藏 8 檔`);
  }
  expect(await page.evaluate(key => JSON.parse(localStorage.getItem(key)!), key)).toEqual(replacement);
});

test('watchlists retain actions and cloud lists; 我的 retains parameters, admin, display/App and gear', async ({ page }, info) => {
  test.setTimeout(180000);
  await fixtures(page);
  const cloud = await owner(page, true);
  await page.goto('./');
  await primary(page).getByRole('button', { name: '自選', exact: true }).click();
  await expect(page.locator('.page-title')).toHaveText('自選');
  await expect(page.getByRole('complementary', { name: '目前儲存權限' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '重新檢查舊版資料', exact: true })).toHaveCount(0);
  await openListActions(page);
  await expect(page.getByRole('button', { name: '以篩選條件建立清單', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '匯入備份', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '匯出備份', exact: true })).toHaveCount(0);
  await page.getByRole('link', { name: '備份與還原', exact: true }).click();
  await expect(page).toHaveURL(/page=console&view=backup/);
  await expect(page.getByRole('button', { name: '匯入備份', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '匯出備份', exact: true })).toBeEnabled();
  await page.goBack();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
  for (const [name, symbol] of [['導覽 NVDA', 'NVDA'], ['導覽 AAPL', 'AAPL']]) {
    await openListActions(page);
    await page.getByRole('button', { name: '建立手動清單', exact: true }).click();
    await page.getByRole('textbox', { name: '手動清單名稱' }).fill(name!);
    await page.getByRole('combobox', { name: '手動清單市場' }).selectOption('US');
    await page.getByRole('textbox', { name: '手動清單股票' }).fill(symbol!);
    await page.getByRole('button', { name: '儲存手動清單', exact: true }).click();
    await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText(symbol!);
    await expect.poll(() => cloud.size).toBe(symbol === 'NVDA' ? 1 : 2);
  }
  const listPicker = page.getByRole('combobox', { name: '選擇自選清單' });
  await listPicker.selectOption((await listPicker.getByRole('option', { name: /導覽 NVDA/ }).getAttribute('value'))!);
  const result = page.getByRole('region', { name: '清單追蹤結果' });
  await expect(result).toContainText('NVDA');
  await expect(result).toContainText('目前入選');
  await expect(result.getByRole('switch', { name: '監控此清單的突破提醒' })).toBeVisible();
  await expect(result.getByRole('textbox', { name: '清單突破監控均線' })).toBeVisible();
  await result.getByRole('button', { name: '設定 NVDA 個股均線（所有清單共用）' }).click();
  await expect(page.getByRole('dialog', { name: 'NVDA 個股均線（所有清單共用）' })).toBeVisible();
  await page.getByRole('button', { name: '取消編輯', exact: true }).click();
  await expect(page.getByText('SEC 8-K 重大事件雷達', { exact: false }).first()).toBeVisible();
  await openListActions(page);
  await page.getByRole('link', { name: '備份與還原', exact: true }).click();
  const backup = page.getByRole('region', { name: '清單備份' });
  await expect(backup.getByRole('button', { name: '匯出備份', exact: true })).toBeEnabled();
  const exported = page.waitForEvent('download');
  await backup.getByRole('button', { name: '匯出備份', exact: true }).click();
  const download = await exported;
  const payload = readFileSync((await download.path())!);
  await backup.locator('input[type="file"]').setInputFiles({ name: 'atlas-watchlists.json', mimeType: 'application/json', buffer: payload });
  await page.getByRole('checkbox',{name:/圖表收藏/}).uncheck();
  await page.getByRole('button',{name:'確認還原'}).click();
  await expect(page.getByText('還原預覽')).toHaveCount(0);
  await expect(backup).toContainText('備份清單 2 份');
  await page.goBack();
  await expect(page.getByRole('group', { name: '我的自選清單' }).getByRole('option')).toHaveCount(2);
  await page.getByText('載入與管理雲端清單', { exact: true }).click();
  await page.getByRole('button', { name: '載入雲端清單', exact: true }).click();
  await expect(page.getByRole('button', { name: '匯入本機', exact: true })).toHaveCount(2);
  await expect(page.getByRole('button', { name: '刪除雲端清單', exact: true })).toHaveCount(2);
  await primary(page).getByRole('button', { name: '我的', exact: true }).click();
  const compact = isCompactConsole(page);
  await expect(page).toHaveURL(/page=console&view=backup/);
  if (compact) {
    // The tab restores the backup sub-view visited above. Use its visible Back control.
    await page.getByRole('button', { name: '返回我的', exact: true }).click();
    await expect(page).toHaveURL(/\?page=console$/);
  }
  await expect(page.locator('.page-title')).toHaveText('我的');
  // Phones and tablets: the 清單 row (自選清單, 分組 and 圖表收藏 together) replaces the link, and the storage notice lives under 資料狀態.
  const watchlistLink = compact ? page.getByRole('link', { name: /^清單/ }) : page.getByRole('link', { name: '自選清單 →', exact: true });
  await expect(watchlistLink).toBeVisible();
  if (compact) {
    await openConsoleSection(page, 'status');
    await expect(page.getByRole('complementary', { name: '目前儲存權限' })).toBeVisible();
    await expect(page.getByRole('button', { name: '重新檢查舊版資料', exact: true })).toBeVisible();
    await expect(page.getByText('行情：收盤後顯示收盤價，盤中每分鐘查詢；資料以各市場來源為準。', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: '返回我的', exact: true }).click();
  } else {
    await expect(page.getByRole('complementary', { name: '目前儲存權限' })).toBeVisible();
    await expect(page.getByRole('button', { name: '重新檢查舊版資料', exact: true })).toBeVisible();
  }
  await openConsoleSection(page, 'parameters');
  const parameters = page.getByRole('region', { name: '個股均線參數' });
  await expect(parameters).toBeVisible();
  await expect(parameters.getByRole('textbox', { name: '參數股票代號' })).toBeVisible();
  await expect(parameters.locator('a[href*="liff.line.me"]').first()).toHaveAttribute('href', /page=console$/);
  // Custom groups, saved lists and chart favourites are managed together in 清單 (sub-view on phones, tab on the desktop).
  await openConsoleSection(page, 'lists');
  await expect(page.getByRole('region', { name: '清單管理' }).getByRole('form', { name: '新增清單' })).toBeVisible();
  await openConsoleSection(page, 'admin');
  await expect(page.getByRole('region', { name: '管理員儲存權限' })).toBeVisible();
  await openConsoleSection(page, 'display');
  if (compact) {
    await expect(page.getByRole('region', { name: '安裝 Atlas', exact: true })).toBeVisible();
    await expect(page.getByRole('region', { name: '版本更新', exact: true })).toBeVisible();
    await page.getByRole('button', { name: '返回我的', exact: true }).click();
    const colors = page.getByRole('group', { name: '漲跌顏色' });
    await colors.getByRole('button', { name: /綠漲/ }).click();
    await expect(page.locator('html')).toHaveAttribute('data-colors', 'us');
    await page.reload();
    await expect(colors.getByRole('button', { name: /綠漲/ })).toHaveAttribute('aria-pressed', 'true');
  } else {
    const display = page.getByRole('region', { name: '顯示與App', exact: true });
    await expect(display.getByRole('region', { name: '安裝 Atlas', exact: true })).toBeVisible();
    await expect(display.getByRole('region', { name: '版本更新', exact: true })).toBeVisible();
    await display.getByText('綠漲紅跌', { exact: true }).click();
    await expect(page.locator('html')).toHaveAttribute('data-colors', 'us');
    await page.reload();
    await openConsoleSection(page, 'display');
    await expect(display.getByRole('radio', { name: '綠漲紅跌' })).toBeChecked();
  }
  await page.getByRole('button', { name: '顯示設定', exact: true }).click();
  const gear = page.getByRole('dialog', { name: '顯示設定', exact: true });
  await expect(gear.getByRole('radio', { name: '綠漲紅跌' })).toBeChecked();
  await gear.getByText('紅漲綠跌', { exact: true }).click();
  await gear.getByRole('button', { name: '關閉', exact: true }).click();
  if (compact) await expect(page.getByRole('group', { name: '漲跌顏色' }).getByRole('button', { name: /紅漲/ })).toHaveAttribute('aria-pressed', 'true');
  else await expect(page.getByRole('region', { name: '顯示與App', exact: true }).getByRole('radio', { name: '紅漲綠跌' })).toBeChecked();
  await page.screenshot({ path: info.outputPath(info.project.name === 'desktop-chromium' ? 'my-display-desktop.png' : 'my-display-mobile-390.png') });
  await watchlistLink.click();
  if (compact) {
    // 清單 lists the saved watchlists with groups and favourites; each opens on 自選.
    const manager = page.getByRole('region', { name: '清單管理' });
    const saved = manager.locator('.list-card').filter({ has: page.locator('.list-card-kind', { hasText: /^(自選清單|條件清單)$/ }) });
    await expect(saved).toHaveCount(2);
    const card = saved.filter({ has: page.getByText('導覽 NVDA', { exact: true }) });
    await card.locator('summary').click();
    // The picker appears before the visible row settles. History may already
    // be cached after reload, but the first live quote still needs its fixture.
    await Promise.all([
      page.waitForEvent('requestfinished', request =>
        request.method() === 'GET' && request.url() === 'https://edge.test/functions/v1/market-chart?quotes=NVDA'),
      card.getByRole('button', { name: '在自選查看' }).click(),
    ]);
    await expect(page.getByRole('link', { name: /NVDA 行情，開啟個股/ })).toHaveAttribute('title', /Yahoo／原資料來源/);
  }
  await expect(page.locator('.page-title')).toHaveText('自選');
  await expect(page.getByRole('group', { name: '我的自選清單' }).getByRole('option')).toHaveCount(2);
});

test('stock search keyboard focus closes only the dropdown outside its root, preserving internal controls and sheet selection', async ({ page }) => {
  await mockSite(page);
  // NVDZ exists only in this directory fixture. Seeing it proves the debounced
  // directory search has completed, not just the local NVDA + direct NVD fallback.
  await page.route('**/my-stock-screener/atlas/symbols/directory.json', route => route.fulfill({ json: {
    ...directory, items: [...directory.items, ['NVDZ', 'Keyboard navigation fixture', 'NASDAQ']],
  } }));
  await page.route('**/report/ipo-watch.json', route => route.fulfill({ json: {
    version: 1, generatedAt: '2026-12-04T00:00:00Z', companies: [{
      id: 'fixture-ipo', name: '測試 IPO 公司', symbol: 'QAZIPO', aliases: [],
      status: '申請上市，掛牌日待確認', exchange: 'Nasdaq（申請）',
      filedDate: '2026-11-30', listingDate: null, price: null,
      checkedAt: '2026-12-04T00:00:00Z', sourceUrl: 'https://www.sec.gov/',
    }],
  } }));
  await page.goto('./?page=markets&market=tw');
  await expect(page.locator('.site')).toBeVisible();
  const sheetMode = await page.locator('.site-tabbar').isVisible();
  const dialog = page.getByRole('dialog', { name: '搜尋股票' });
  if (sheetMode) await page.locator('.site-topbar').getByRole('button', { name: '搜尋股票', exact: true }).click();
  const root = sheetMode ? dialog.locator('.symbol-search-box.sheet') : page.locator('.site-topbar .symbol-search-box.dropdown');
  const input = root.getByRole('combobox', { name: '搜尋股票' });
  const results = root.locator('.search-results');
  const clear = root.getByRole('button', { name: '清除搜尋' });
  await input.fill('NVDA');
  await expect(results.getByRole('option').first()).toBeVisible();
  await expect(input).toHaveAttribute('aria-expanded', 'true');

  if (!sheetMode) {
    // The real DOM order is brand → search input → clear → display settings.
    const brand = page.locator('.site-brand');
    const settings = page.locator('.site-topbar').getByRole('button', { name: '顯示設定', exact: true });
    await input.press('Tab');
    await expect(clear).toBeFocused();
    await expect(results).toBeVisible();
    await page.keyboard.press('Shift+Tab');
    await expect(input).toBeFocused();
    await expect(results).toBeVisible();
    await page.keyboard.press('Shift+Tab');
    await expect(brand).toBeFocused();
    await expect(results).toHaveCount(0);
    await expect(input).toHaveAttribute('aria-expanded', 'false');
    await expect(input).not.toHaveAttribute('aria-activedescendant', /.+/);
    await input.focus();
    await expect(results).toBeVisible();
    await input.press('Tab');
    await expect(clear).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(settings).toBeFocused();
    await expect(results).toHaveCount(0);
    await expect(input).toHaveAttribute('aria-expanded', 'false');
    await expect(input).not.toHaveAttribute('aria-activedescendant', /.+/);
    await input.focus();
  } else {
    await dialog.getByRole('button', { name: '取消', exact: true }).focus();
    await expect(dialog).toBeVisible();
    await expect(results).toBeVisible();
    await input.focus();
  }

  await clear.focus();
  await expect(results).toBeVisible();
  await clear.press('Enter');
  await expect(input).toHaveValue('');
  await expect(results).toBeVisible();

  await input.fill('QAZIPO');
  await results.getByRole('option').filter({ hasText: '測試 IPO 公司' }).click();
  const ipo = root.getByRole('region', { name: 'IPO 公司資料' });
  const back = ipo.getByRole('button', { name: '返回搜尋' });
  const filing = ipo.getByRole('link', { name: '查看官方申報／IPO 行事曆' });
  await expect(ipo).toBeVisible();
  if (!sheetMode) {
    await input.focus();
    await input.press('Tab');
    await expect(clear).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(back).toBeFocused();
    await expect(ipo).toBeVisible();
    await page.keyboard.press('Tab');
    await expect(filing).toBeFocused();
    await expect(ipo).toBeVisible();
    await page.keyboard.press('Shift+Tab');
    await expect(back).toBeFocused();
    await expect(ipo).toBeVisible();
    await back.press('Enter');
    await expect(input).toBeFocused();
    await expect(results.getByRole('listbox')).toBeVisible();
    await results.getByRole('option').filter({ hasText: '測試 IPO 公司' }).click();
    await filing.focus();
    await page.keyboard.press('Tab');
    await expect(page.locator('.site-topbar').getByRole('button', { name: '顯示設定', exact: true })).toBeFocused();
    await expect(results).toHaveCount(0);
    await input.focus();
    await input.fill('NVDA');
    await expect(results.getByRole('listbox')).toBeVisible();
    await page.getByRole('heading', { name: '大盤', exact: true }).click();
    await expect(results).toHaveCount(0);
  } else {
    await back.focus();
    await expect(ipo).toBeVisible();
    await filing.focus();
    await expect(ipo).toBeVisible();
    await back.click();
    await expect(results.getByRole('listbox')).toBeVisible();
  }

  // A composing Enter must not select. Normal arrow navigation/Enter and touch
  // selection still go through the existing stock-search route.
  // Keep the emulated pointer outside the changing results; pointerenter is
  // intentionally allowed to change the highlighted option in production.
  await input.focus();
  const box = await input.boundingBox();
  expect(box).not.toBeNull();
  await page.mouse.move(box!.x + box!.width / 2, box!.y + box!.height / 2);
  await input.fill('NVD');
  const options = results.getByRole('option');
  await expect(options.filter({ hasText: 'NVDA' }).first()).toBeVisible();
  await expect.poll(() => options.count()).toBeGreaterThan(1);
  await expect(options).toHaveCount(3);
  await expect(options.locator('.result-text b')).toHaveText(['NVDA', 'NVDZ', 'NVD']);
  await expect(options.nth(1)).toContainText('Keyboard navigation fixture');
  await expect(input).toHaveValue('NVD');
  await expect(input).toBeFocused();
  await expect(input).toHaveAttribute('aria-expanded', 'true');

  const first = await options.nth(0).getAttribute('id');
  const second = await options.nth(1).getAttribute('id');
  expect(first).toBeTruthy();
  expect(second).toBeTruthy();
  expect(second).not.toBe(first);
  await expect(input).toHaveAttribute('aria-activedescendant', first!);
  await expect(options.nth(0)).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('ArrowDown');
  await expect(input).not.toHaveAttribute('aria-activedescendant', first!);
  await expect(input).toHaveAttribute('aria-activedescendant', second!);
  await expect(options.nth(1)).toHaveAttribute('aria-selected', 'true');
  await expect(input).toBeFocused();
  await page.keyboard.press('ArrowUp');
  await expect(input).toHaveAttribute('aria-activedescendant', first!);
  await expect(options.nth(0)).toHaveAttribute('aria-selected', 'true');
  await input.dispatchEvent('keydown', { key: 'Enter', code: 'Enter', isComposing: true, bubbles: true, cancelable: true });
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'markets');
  await expect(results).toBeVisible();
  await input.fill('NVDA');
  const stock = results.getByRole('option').filter({ hasText: 'NVDA' }).first();
  await expect(stock).toBeVisible();
  if (sheetMode) {
    await stock.tap();
    await expect(dialog).toHaveCount(0);
  } else {
    await input.press('Enter');
    await expect(results).toHaveCount(0);
  }
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
});

test('display settings keeps keyboard focus inside and restores it on dismiss', async ({ page, isMobile }) => {
  await mockSite(page);
  // Compact charts hide the site toolbar; open the same dialog from the market page there.
  await page.goto(isMobile ? './?page=markets&market=tw' : './?page=chart&symbol=NVDA&tf=1D');
  const opener = page.getByRole('button', { name: '顯示設定', exact: true });
  const dialog = page.getByRole('dialog', { name: '顯示設定', exact: true });
  const close = dialog.getByRole('button', { name: '關閉', exact: true });
  await opener.press('Enter');
  await expect(close).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(dialog.locator(':focus')).toHaveCount(1);
  await page.keyboard.press('Shift+Tab');
  await expect(close).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(dialog.locator('summary').filter({ hasText: '行情與儲存說明' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(close).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(opener).toBeFocused();

  await opener.click();
  await expect(close).toBeFocused();
  await dialog.getByText('綠漲紅跌', { exact: true }).click();
  await expect(dialog.getByRole('radio', { name: '綠漲紅跌' })).toBeChecked();
  await close.click();
  await expect(dialog).toHaveCount(0);
  await expect(opener).toBeFocused();

  await opener.click();
  await expect(close).toBeFocused();
  // The backdrop fills the viewport; the corner is outside the centered panel on every size.
  await dialog.click({ position: { x: 2, y: 2 } });
  await expect(dialog).toHaveCount(0);
  await expect(opener).toBeFocused();
});
