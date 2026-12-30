import { settleLayout } from './layout';
import { readFileSync } from 'node:fs';
import { isCompactConsole, openConsoleSection } from './console-nav';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { buildReport, mockSite } from './mocks';
import { accessEnvelope, accountDatabase, accountPreference, DEVICE_USER_ID, SECOND_USER_ID, installLineAccount, mockDeviceAccount, mockEmptyCloudDrawings } from './account-fixture';

test('filter application is reachable and changes the rows, URL, and reloaded view', async ({ page }) => {
  await mockSite(page, { report: buildReport(20) });
  await page.goto('./?page=screener&group=tw_all');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.getByRole('button', { name: '站上MA20', exact: true }).click();
  const apply = sheet.getByRole('button', { name: /^套用/ });
  await expect(apply).toBeInViewport();
  await apply.click();
  await expect(sheet).not.toBeVisible();
  await expect(page).toHaveURL(/f=tr/);
  const count = await page.locator('.result-count').innerText();
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toContainText('站上MA20');
  expect(await page.locator('.screener-row').count()).toBeGreaterThan(0);
  await page.reload();
  await expect(page.locator('.result-count')).toHaveText(count);
});

test('apply remains clickable after scrolling a long sheet and shrinking the visible viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 420 });
  await mockSite(page, { report: buildReport(20), fundamentals: true });
  await page.goto('./?page=screener&group=tw_all');
  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.getByRole('button', { name: '站上MA20', exact: true }).click();
  await sheet.locator('.fs-body').evaluate((node) => {
    node.scrollTop = node.scrollHeight;
  });
  await page.setViewportSize({ width: 390, height: 280 });
  const apply = sheet.getByRole('button', { name: /^套用/ });
  await expect(apply).toBeInViewport();
  await settleLayout(page);
  const box = await apply.boundingBox();
  expect(box!.height).toBeGreaterThanOrEqual(43.5);
  await apply.click();
  await expect(sheet).not.toBeVisible();
  await expect(page).toHaveURL(/f=tr/);
});

test('Apply stays inside the visual viewport when a keyboard leaves the layout viewport tall', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 700 });
  await mockSite(page, { report: buildReport(20), fundamentals: true });
  await page.goto('./?page=screener&group=tw_all&f=vol:1000000;epsy:5:10;epsy:1:20');
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.locator('.fs-body').evaluate((node) => { node.scrollTop = node.scrollHeight; });
  await page.evaluate(() => {
    // Mobile keyboards can shrink visualViewport without resizing window.innerHeight.
    Object.defineProperty(window.visualViewport!, 'height', { configurable: true, get: () => 280 });
    Object.defineProperty(window.visualViewport!, 'offsetTop', { configurable: true, get: () => 0 });
    window.visualViewport!.dispatchEvent(new Event('resize'));
  });
  const apply = sheet.getByRole('button', { name: /^套用/ });
  await settleLayout(page);
  await expect.poll(async () => {
    const box = await apply.boundingBox();
    return box !== null && box.y >= 0 && box.y + box.height <= 280 && box.height >= 43.5;
  }).toBe(true);
  await apply.click();
  await expect(sheet).not.toBeVisible();
  expect(new URL(page.url()).searchParams.get('f')).toBe('vol:1000000;epsy:5:10;epsy:1:20');
});

test('multiple saved lists preserve independent rules, opening diffs, streaks, and the monitoring choice', async ({ page }) => {
  await mockDeviceAccount(page);
  const records = new Map<string, { id: string; definition: { id: string }; updated_at: string }>();
  let revision = 0;
  await page.route('**/functions/v1/user-settings', route => {
    const body = route.request().postDataJSON();
    let data: unknown = [];
    if (body.action === 'access.get') data = { ...accessEnvelope(undefined, 'cloud').data, breakoutMonitoring: true };
    if (body.action === 'watchlists.list') data = [...records.values()];
    if (body.action === 'watchlists.save') {
      const definition = body.definition as { id: string };
      const row = { id: definition.id, definition, updated_at: new Date(Date.UTC(2026, 9, 8, 0, 0, ++revision)).toISOString() };
      records.set(row.id, row);
      data = row;
    }
    return route.fulfill({ json: { ok: true, data } });
  });
  const report = buildReport(20) as {
    reportDate: string;
    generatedAt: string;
    groups: { key: string; items: { symbol: string; name: string; changePct: number; metrics: { ema20: number }; asOf?: string }[] }[];
  };
  report.reportDate = '2026-10-08';
  report.generatedAt = '2026-10-08T09:00:00Z';
  await mockSite(page, { report });
  await page.goto('./?page=screener&group=tw_all&f=ema20:3:');
  await page.getByRole('button', { name: '存成自選清單', exact: true }).click();
  await page.getByRole('textbox', { name: '自選清單名稱' }).fill('強勢追蹤');
  await page.getByRole('button', { name: '儲存並追蹤清單' }).click();
  await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText('首次開啟');
  const firstUrl = page.url();
  await page.getByRole('switch', { name: '監控此清單的突破提醒' }).check();
  await page.goto('./?page=screener&group=tw_all&f=ema20::-3');
  await page.getByRole('button', { name: '存成自選清單', exact: true }).click();
  await page.getByRole('textbox', { name: '自選清單名稱' }).fill('回檔觀察');
  await page.getByRole('button', { name: '儲存並追蹤清單' }).click();
  await expect(page.getByRole('group', { name: '我的自選清單' }).getByRole('option')).toHaveCount(2);
  await expect(page.getByRole('switch', { name: '監控此清單的突破提醒' })).not.toBeChecked();
  const next = structuredClone(report);
  next.reportDate = '2026-10-09';
  next.generatedAt = '2026-10-09T09:00:00Z';
  const rows = next.groups.find((group) => group.key === 'tw_all')!.items;
  rows.find((row) => row.metrics.ema20 >= 3)!.metrics.ema20 = -4;
  rows.find((row) => row.metrics.ema20 < 3 && row.metrics.ema20 > -4)!.metrics.ema20 = 4;
  rows.forEach((row) => {
    row.asOf = '2026-10-09';
  });
  await page.route('**/my-stock-screener/report/latest.json', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(next) }),
  );
  await page.goto(firstUrl);
  const result = page.getByRole('region', { name: '清單追蹤結果' });
  await expect(result.locator('.watchlist-counts > div').nth(0)).toContainText('1');
  await expect(result.locator('.watchlist-counts > div').nth(1)).toContainText('1');
  await expect(page.getByRole('switch', { name: '監控此清單的突破提醒' })).toBeChecked();
  await expect(result).toContainText('連續入選 2 個已確認交易日');
  if (process.env.SCREENSHOT_DIR) {
    await page.locator('#main').evaluate((node) => node.scrollTo(0, 0));
    await page.screenshot({ path: `${process.env.SCREENSHOT_DIR}/watchlists-${test.info().project.name}.png` });
  }
  await page.reload();
  await expect(result.locator('.watchlist-counts > div').nth(0)).toContainText('0');
  await expect(result).toContainText('連續入選 2 個已確認交易日');
});

test('legacy saved-list route keeps list actions but hides monitoring for an unverified account', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page, { report: buildReport(20) });
  await page.goto('./?page=screener&group=tw_all&f=ema20:3:');
  await page.getByRole('button', { name: '存成自選清單', exact: true }).click();
  await page.getByRole('textbox', { name: '自選清單名稱' }).fill('保留清單功能');
  await page.getByRole('button', { name: '儲存並追蹤清單' }).click();
  const result = page.getByRole('region', { name: '清單追蹤結果' });
  await expect(result.getByRole('heading', { name: '保留清單功能' })).toBeVisible();
  await expect(result.getByRole('button', { name: '重新開啟並比較' })).toBeVisible();
  await expect(result.getByRole('button', { name: '刪除清單', exact: true })).toBeVisible();
  await expect(result.getByRole('switch', { name: '監控此清單的突破提醒' })).toHaveCount(0);
  await expect(result.getByRole('textbox', { name: '清單突破監控均線' })).toHaveCount(0);
});

test('the original parameter API is available inside Atlas and an undeployed cloud-list table never claims sync success', async ({
  page,
}) => {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'userAgent', { get: () => 'Mozilla/5.0 Line/14.0.0' });
    (globalThis as unknown as { liff: unknown }).liff = {
      init: async () => {},
      isLoggedIn: () => true,
      getIDToken: () => 'test-token',
      getDecodedIDToken: () => ({ sub: `U${'0'.repeat(32)}`, exp: Date.now() / 1000 + 3600 }),
    };
  });
  await mockSite(page, { report: buildReport(20) });
  const stocks: { id: number; ticker: string; group_id: string; ma1: number; ma2: number; ma3: number; ma4: number }[] = [];
  await page.route('**/functions/v1/user-settings', async (route) => {
    const payload = route.request().postDataJSON() as { action: string; ticker: string; groupId: string; mas: number[]; idToken: string };
    expect(payload.idToken).toBe('test-token');
    if (payload.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    if (payload.action.startsWith('watchlists.'))
      return route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ ok: false, error: '雲端清單資料表尚未部署' }),
      });
    if (payload.action === 'stocks.save')
      stocks.push({
        id: 1,
        ticker: payload.ticker,
        group_id: payload.groupId,
        ma1: payload.mas[0],
        ma2: payload.mas[1],
        ma3: payload.mas[2],
        ma4: 0,
      });
    return route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({ ok: true, data: payload.action === 'stocks.list' ? stocks : [] }),
    });
  });
  await page.goto('./?page=console');
  await openConsoleSection(page, 'parameters');
  await page.getByRole('textbox', { name: '參數股票代號' }).fill('NVDA');
  await page.getByRole('combobox', { name: '參數股票分組' }).selectOption('us_g1');
  await page.getByRole('textbox', { name: '股票均線參數' }).fill('20, 50, 200');
  await page.getByRole('button', { name: '新增股票參數', exact: true }).click();
  await expect(page.getByRole('table', { name: '個人股票參數' })).toContainText('NVDA');
  await page.goto('./?page=screener&group=tw_all&f=ema20:3:');
  await page.getByRole('button', { name: '存成自選清單', exact: true }).click();
  await page.getByRole('button', { name: '儲存並追蹤清單' }).click();
  await page.getByText('清單設定與 Supabase 同步', { exact: true }).click();
  await page.getByRole('button', { name: '重試同步', exact: true }).click();
  await expect(page.locator('.console-message').last()).toContainText('尚未部署');
  await expect(page.locator('.console-message').last()).toContainText('本機清單仍保留');
  await expect(page.getByRole('group', { name: '我的自選清單' }).getByRole('option')).toHaveCount(1);
});

test('data health is folded at the page bottom and reports source failures explicitly', async ({ page }) => {
  await mockSite(page, { fundamentals: true });
  // Phones and tablets keep data health under 我的 › 資料狀態.
  await page.goto(isCompactConsole(page) ? './?page=console&view=status' : './?page=markets');
  const health = page.locator('.data-health');
  await expect(health).not.toHaveAttribute('open');
  await health.locator('summary').click();
  await expect(health).toContainText('每日報告');
  await expect(health).toContainText('全市場與技術指標');
  await expect(health).toContainText('資料缺少');
  await expect(health.getByRole('button', { name: '重新檢查' })).toBeEnabled();
});

test('data health counts only the requested market in a shared growth report', async ({ page }) => {
  await mockSite(page, { fundamentals: true });
  await page.route('**/report/growth.json', route => route.fulfill({ json: {
    version: 1, generatedAt: '2026-10-09T22:30:00Z', source: 'financials+official',
    fields: ['symbol', 'qEnd', 'epsQ'],
    rows: [['2330.TW', '2026-06-30', [5]], ['6488.TWO', '2026-06-30', [3]],
      ['AAPL', '2026-06-30', [8]], ['BRK.B', '2026-06-30', [1]]],
  } }));
  await page.route('**/atlas/valuation/us-growth.json', route => route.fulfill({ json: {
    version: 1, market: 'US', items: { AAPL: { epsYoY: [8] }, MSFT: { epsYoY: [4] } },
  } }));
  await page.goto(isCompactConsole(page) ? './?page=console&view=status' : './?page=markets');
  const health = page.locator('.data-health');
  await health.locator('summary').click();
  await expect(health.locator('li').filter({ hasText: '台股成長指標' })).toContainText('2 檔；');
  await expect(health.locator('li').filter({ hasText: '美股成長指標' })).toContainText('3 檔；');
});

test('theme rotation uses aligned history and filters the observed quadrants', async ({ page }) => {
  await mockSite(page);
  const body = readFileSync(new URL('../src/report/fixtures/themes.sample.json', import.meta.url), 'utf8');
  await page.route('**/my-stock-screener/report/themes.json', (route) => route.fulfill({ contentType: 'application/json', body }));
  await page.goto('./?page=themes');
  const rotation = page.locator('.theme-rotation');
  await rotation.locator(':scope > summary').click();
  await expect(rotation.getByRole('table', { name: '題材輪動比較' })).toBeVisible();
  expect(await rotation.locator('tbody tr').count()).toBeGreaterThan(0);
  await rotation.getByRole('button', { name: /^領先/ }).click();
  const states = await rotation.locator('tbody .rotation-state').allTextContents();
  expect(states.every((value) => value === '領先')).toBe(true);
});

test('peer comparison loads added companies on demand and shows their actual statement periods', async ({ page }) => {
  await mockSite(page);
  const original = JSON.parse(readFileSync(new URL('../tests/fixtures/financials/us-full.json', import.meta.url), 'utf8'));
  const requests: string[] = [];
  await page.route('**/report/financials/*.json', (route) => {
    const symbol = new URL(route.request().url()).pathname.split('/').pop()!.replace('.json', '');
    requests.push(symbol);
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...original, symbol }) });
  });
  await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=q');
  const peers = page.locator('.fin-peers');
  await expect(peers).not.toHaveAttribute('open');
  expect(requests).not.toContain('NVDA');
  await peers.locator('summary').click();
  await peers.locator('.search-field input').fill('NVDA');
  await peers.locator('.search-results li').filter({ hasText: 'NVDA' }).first().click();
  const table = peers.getByRole('table', { name: '同業財報比較' });
  await expect(table).toContainText('NVDA');
  await expect(table).toContainText('2025-06-28');
  expect(requests).toContain('NVDA');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test('US quarterly statements retain five-year controls and allow annual round trips', async ({ page }) => {
  await mockSite(page);
  const body = readFileSync(new URL('../tests/fixtures/financials/us-full.json', import.meta.url), 'utf8');
  await page.route('**/report/financials/AAPL.json', (route) => route.fulfill({ contentType: 'application/json', body }));
  await page.goto('./?page=financials&symbol=AAPL&p=q');
  await expect(page.getByRole('button', { name: '季度', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('group', { name: '圖表區間' })).toBeVisible();
  await page.getByRole('button', { name: '年度', exact: true }).click();
  await expect(page).toHaveURL(/p=a/);
  await page.getByRole('button', { name: '季度', exact: true }).click();
  await expect(page).toHaveURL(/p=q/);
  await page.getByTestId('financials-part-valuation').click();
  const peers = page.locator('.fin-peers');
  await expect(peers).not.toHaveAttribute('open');
  await peers.locator('summary').click();
  await expect(page.getByRole('table', { name: '同業財報比較' })).toBeVisible();
});

const managerCloudRow = (name: string) => {
  const id = '835d128d-61e0-4b5f-ac89-a6af7179f623';
  return { id, updated_at: '2026-12-29T08:00:00Z',
    definition: { id, name, kind: 'manual', market: 'US', group: 'universe-us', filters: '', symbols: ['NVDA'], updatedAt: 1 } };
};

test('list manager automatically shows this account’s cloud lists without replacing the device copy', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-12-29T18:00:00Z'));
  await mockSite(page);
  await mockDeviceAccount(page, false, 'cloud');
  await mockEmptyCloudDrawings(page);
  let reads = 0, deletions = 0;
  await page.route('**/functions/v1/user-settings', route => {
    const { action, id } = route.request().postDataJSON();
    if (action === 'watchlists.list') {
      if (!id) reads++;
      return route.fulfill({ json: { ok: true, data: [managerCloudRow('長期觀察')] } });
    }
    if (action === 'watchlists.delete') { deletions++; return route.fulfill({ json: { ok: true, data: null } }); }
    return action === 'groups.list' || action === 'stocks.list'
      ? route.fulfill({ json: { ok: true, data: [] } }) : route.fallback();
  });
  await page.goto('./?page=console&view=lists');
  const cloud = page.getByRole('region', { name: '雲端清單', exact: true });
  // The same fixture can capture main before the new-behaviour assertions below fail.
  const oldControl = page.locator('.console-cloud-disclosure > summary').filter({ visible: true });
  await expect(cloud.or(oldControl).first()).toBeVisible();
  if (await cloud.count()) await expect(cloud.getByText('長期觀察', { exact: true })).toBeVisible();
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath('me-layout-b43-cloud-lists-390.png'), scale: 'css' });
  await expect(cloud.getByText('長期觀察', { exact: true })).toBeVisible();
  await expect(cloud.getByRole('button', { name: '重新載入雲端清單' })).toHaveCount(0);
  await expect(oldControl).toHaveCount(0);
  const key = accountPreference('atlas-saved-watchlists-v1', DEVICE_USER_ID, 'cloud');
  expect(await page.evaluate(k => JSON.parse(localStorage.getItem(k) ?? '{"lists":[]}').lists, key)).toEqual([]);
  expect(reads).toBe(1);
  await cloud.getByRole('button', { name: '加入這台裝置' }).click();
  await expect(page.locator('.list-card-name').filter({ hasText: '長期觀察' })).toHaveCount(1);
  await expect(cloud.getByRole('button', { name: '加入這台裝置' })).toHaveCount(0);
  const localCard = page.locator('.list-card').filter({ has: page.getByText('長期觀察', { exact: true }) });
  await localCard.locator('summary').click();
  page.once('dialog', dialog => dialog.accept());
  await localCard.getByRole('button', { name: '刪除清單', exact: true }).click();
  await expect(localCard).toHaveCount(0);
  await expect(cloud.getByRole('button', { name: '加入這台裝置' })).toHaveCount(0);
  expect(deletions).toBe(1);
  expect(reads).toBe(1);
});

test('a cloud list read failure retries only on request', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page, false, 'cloud');
  await mockEmptyCloudDrawings(page);
  let reads = 0;
  await page.route('**/functions/v1/user-settings', route => {
    const { action } = route.request().postDataJSON();
    if (action === 'watchlists.list') return ++reads === 1
      ? route.fulfill({ status: 503, json: { ok: false, error: '暫時無法連線' } })
      : route.fulfill({ json: { ok: true, data: [managerCloudRow('台股觀察')] } });
    return action === 'groups.list' || action === 'stocks.list'
      ? route.fulfill({ json: { ok: true, data: [] } }) : route.fallback();
  });
  await page.goto('./?page=console&view=lists');
  const cloud = page.getByRole('region', { name: '雲端清單', exact: true });
  await expect(cloud.getByRole('alert')).toContainText('暫時無法讀取');
  expect(reads).toBe(1);
  await cloud.getByRole('button', { name: '重新載入雲端清單' }).click();
  await expect(cloud.getByText('台股觀察', { exact: true })).toBeVisible();
  expect(reads).toBe(2);
});

test('device-only account does not request or show a cloud catalog', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page, false, 'device');
  let deniedReads = 0;
  await page.route('**/functions/v1/user-settings', route => {
    if (route.request().postDataJSON().action === 'watchlists.list') deniedReads++;
    return route.fallback();
  });
  await page.goto('./?page=console&view=lists');
  await expect(page.getByRole('region', { name: '清單管理', exact: true }).getByText('台股權值', { exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: '雲端清單', exact: true })).toHaveCount(0);
  expect(deniedReads).toBe(0);
});

test('a slow cloud response cannot put the previous account’s lists into the new manager', async ({ page }) => {
  await mockSite(page);
  await installLineAccount(page);
  await mockEmptyCloudDrawings(page);
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let firstRead = false;
  let finishOld!: () => void;
  const oldFinished = new Promise<void>(resolve => { finishOld = resolve; });
  await page.route('**/functions/v1/user-settings', async route => {
    const { action, idToken } = route.request().postDataJSON();
    const first = idToken === 'test-token';
    if (action === 'access.get')
      return route.fulfill({ json: accessEnvelope(first ? DEVICE_USER_ID : SECOND_USER_ID, 'cloud') });
    if (action === 'watchlists.list') {
      if (first) { firstRead = true; await gate; }
      try {
        await route.fulfill({ json: { ok: true, data: [managerCloudRow(first ? '上一位的私有清單' : '這個帳號的清單')] } });
      } finally { if (first) finishOld(); }
      return;
    }
    return route.fulfill({ json: { ok: true, data: [] } });
  });
  try {
    await page.goto('./?page=console&view=lists');
    await expect.poll(() => firstRead).toBe(true);
    await page.evaluate(id => {
      const state = window as unknown as { __lineAccount: string; __lineToken: string };
      state.__lineAccount = id;
      state.__lineToken = 'second-test-token';
      window.dispatchEvent(new Event('focus'));
    }, SECOND_USER_ID);
    const cloud = page.getByRole('region', { name: '雲端清單', exact: true });
    await expect(cloud.getByText('這個帳號的清單', { exact: true })).toBeVisible();
    release();
    await oldFinished;
    await expect(cloud.getByText('這個帳號的清單', { exact: true })).toBeVisible();
    await expect(cloud).not.toContainText('上一位的私有清單');
  } finally { release(); }
});

test('[b14-b] a non-admin link replaces its URL with 我的 without exposing tools', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page);
  await page.goto('./?page=console&view=admin');
  await expect(page).toHaveURL(/\?page=console$/);
  await expect(page.getByText('此帳號沒有管理員權限，已返回我的。', { exact: true })).toBeVisible();
  await expect(page.getByText('管理員儲存權限', { exact: true })).toHaveCount(0);
});

test('[b14-b] empty backup does not export and the backup disclosure has no native marker', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page, false, 'cloud');
  await page.route('**/functions/v1/user-settings', route => {
    const action = route.request().postDataJSON()?.action;
    return action === 'groups.list' || action === 'stocks.list'
      ? route.fulfill({ json: { ok: true, data: [] } }) : route.fallback();
  });
  await page.route('**/__empty-backup-fixture', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Empty backup fixture</title>' }));
  await page.goto('./__empty-backup-fixture');
  await page.evaluate(database => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open(database, 4);
    request.onupgradeneeded = () => {
      request.result.createObjectStore('symbols', { keyPath: 'symbol' });
      request.result.createObjectStore('app');
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const transaction = db.transaction('app', 'readwrite');
      transaction.objectStore('app').put({ watchlist: [], activeSymbol: '2330.TW', provider: 'market' }, 'settings');
      transaction.oncomplete = () => { db.close(); resolve(); };
      transaction.onabort = () => { db.close(); reject(transaction.error); };
    };
  }), accountDatabase(DEVICE_USER_ID, 'cloud'));
  await page.goto('./?page=console&view=backup');
  const backup = page.getByRole('region', { name: '清單備份', exact: true });
  await expect(backup.getByText('目前沒有可匯出的清單、收藏、分組或均線參數。')).toBeVisible();
  await expect(backup.getByRole('button', { name: '匯出備份', exact: true })).toBeDisabled();
  await expect(backup.getByRole('button', { name: '匯入備份', exact: true })).toBeEnabled();
  const disclosure = page.locator('.console-cloud-disclosure');
  await expect(disclosure.locator('summary')).toHaveCSS('list-style-type', 'none');
  await expect.poll(() => disclosure.locator('summary').evaluate(el => {
    const arrows = ['::before', '::after'].map(pseudo => getComputedStyle(el, pseudo).content);
    return arrows.filter(content => content !== 'none' && content !== 'normal').length;
  })).toBe(1);
  await disclosure.locator('summary').click();
  await expect(disclosure).toHaveAttribute('open', '');
});

test('[b14-b] 我的 notifications heading names the setting only once', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page, false, 'cloud');
  await page.goto('./?page=console&view=notifications');
  await expect(page.getByRole('heading', { name: '通知設定', exact: false })).toHaveCount(1);
  await expect(page.getByRole('heading', { name: '手機通知', exact: true })).toHaveCount(isCompactConsole(page) ? 1 : 0);
});
