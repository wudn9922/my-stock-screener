import { settleLayout } from './layout';
import { archives, openListActions } from './archive-fixture';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { buildReport, dailyBars, mockSite, yahooChart } from './mocks';
import { accessEnvelope, accountDatabase, accountPreference, installLineAccount, OWNER_USER_ID, mockMarketLogin } from './account-fixture';
import { createWatchlist } from '../src/watchlists/model';

const board = (page: Page) => page.getByRole('region', { name: '自選行情' });
const rows = (page: Page) => board(page).getByRole('list', { name: '自選行情列表' }).getByRole('link');
const source = (page: Page, name: string) => board(page).getByRole('group', { name: '行情來源' }).getByRole('button', { name, exact: true });

async function trending(page: Page, symbols: string[] | 'missing') {
  await page.route('**/my-stock-screener/report/trending-stocks.json', (route) => symbols === 'missing'
    ? route.fulfill({ status: 404, body: 'not found' })
    : route.fulfill({ json: { version: 1, source: 'line', fetchedAt: '2026-10-27T01:00:00+08:00', sentAt: '2026-10-27T01:05:00+08:00', symbols } }));
}

async function cloudOwner(page: Page) {
  await installLineAccount(page, OWNER_USER_ID);
  await page.route('**/functions/v1/chart-drawings', (route) => route.fulfill({ json: { ok: true, records: [] } }));
  await page.route('**/functions/v1/user-settings', (route) => {
    const body = route.request().postDataJSON();
    const data = body.action === 'access.get' ? accessEnvelope(OWNER_USER_ID, 'cloud', true).data
      : body.action === 'watchlists.save' ? { id: body.definition.id, definition: body.definition, updated_at: '2026-10-27T00:00:01.000Z' }
        : [];
    return route.fulfill({ json: { ok: true, data } });
  });
}

test('without lists the board opens on LINE 熱門 with quotes, and explains the empty sources', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  const requested = await mockSite(page);
  await trending(page, ['NVDA', 'AAPL', 'MSFT']);
  await page.goto('./?page=watchlist');
  await expect(board(page)).toBeVisible();
  await expect(source(page, 'LINE 熱門')).toHaveAttribute('aria-pressed', 'true');
  await expect(rows(page)).toHaveCount(3);
  await expect(rows(page).first()).toHaveAccessibleName('NVDA 行情，開啟個股');
  await expect(rows(page).first().locator('.wb-change')).toHaveText(/^▲ \d+\.\d{2}%$/);
  await expect(rows(page).nth(2).locator('.wb-change')).toHaveText(/^▼ \d+\.\d{2}%$/);
  await expect(rows(page).first().locator('polyline')).toHaveAttribute('points', /^0\.0,/);
  await expect(rows(page).first().locator('.wb-spark-cell small')).toHaveText(/^(分時走勢|近半年日線)$/);
  expect(requested).toEqual(expect.arrayContaining(['NVDA', 'AAPL']));
  await expect(board(page).getByRole('group', { name: '主要指數' })).toHaveCount(0);

  await source(page, '我的清單').click();
  await expect(board(page).getByRole('status')).toContainText('還沒有自選清單');
  await board(page).getByRole('button', { name: '到選股建立清單', exact: true }).click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'screener');
  await page.goBack();
  await expect(source(page, '最近搜尋')).toHaveCount(0);
  // On phones the list actions live in the header sheet; desktop keeps inline controls.
  await openListActions(page);
  await expect(page.getByRole('button', { name: '以篩選條件建立清單', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '建立手動清單', exact: true })).toBeVisible();
});

test('each daily quote shows its own trading date separately from the newer after-hours print', async ({ page }) => {
  const now = '2026-10-09T22:30:00Z';
  await page.clock.install({ time: new Date(now) });
  await mockMarketLogin(page);
  await mockSite(page);
  await trending(page, ['NVDA']);
  await page.route('**/report/extended-quotes/NVDA.json', route => route.fulfill({ json: {
    version: 1, symbol: 'NVDA', checkedAt: now, source: 'Nasdaq 公開快照（非即時）',
    pre: { status: 'unavailable' },
    post: { status: 'ok', price: 102, asOf: '2026-10-09T21:45:00Z' },
  } }));
  await page.goto('./?page=watchlist');
  const row = rows(page).first();
  await expect(row.getByText('日線 10/08 紐約交易日', { exact: true })).toBeVisible();
  await expect(row.locator('.wb-quote-date')).toHaveAttribute('datetime', '2026-10-08');
  await expect(row).toHaveAccessibleDescription('日線 10/08 紐約交易日');
  await expect(row.getByText('盤後 102.00', { exact: true })).toBeVisible();
  await expect(row.locator('.wb-extended-time')).toHaveText('10/10 05:45 台北');
  expect(await row.getByTestId('board-extended-quote').evaluate(el => Number.parseFloat(getComputedStyle(el).fontSize))).toBeGreaterThanOrEqual(12);
});

test('a missing LINE 熱門 file offers a retry instead of rows', async ({ page }) => {
  await mockSite(page);
  await trending(page, 'missing');
  await page.goto('./?page=watchlist');
  await expect(board(page).getByRole('status')).toContainText('LINE 熱門美股清單尚未產生');
  await expect(board(page).getByRole('button', { name: '重試', exact: true })).toBeVisible();
});

test('a saved list shows its rows read-only; a row opens 個股 and a failed quote stays labelled', async ({ page }) => {
  await mockSite(page, { fundamentals: true, failingSymbols: ['AAPL'] });
  await trending(page, ['NVDA']);
  await cloudOwner(page);
  await page.goto('./?page=watchlist');
  await openListActions(page);
  await page.getByRole('button', { name: '建立手動清單', exact: true }).click();
  await page.getByRole('textbox', { name: '手動清單名稱' }).fill('看板測試');
  await page.getByRole('combobox', { name: '手動清單市場' }).selectOption('US');
  await page.getByRole('textbox', { name: '手動清單股票' }).fill('NVDA, AAPL');
  await page.getByRole('button', { name: '儲存手動清單', exact: true }).click();
  await expect(source(page, '我的清單')).toHaveAttribute('aria-pressed', 'true');
  await expect(board(page).locator('.wb-caption')).toContainText('清單：看板測試');
  await expect(page.locator('.site-data-footer')).not.toContainText('清單：看板測試');
  await expect(rows(page)).toHaveCount(2);
  // Rows load lazily near the viewport; saving the list leaves the page scrolled to the form on phones.
  await rows(page).nth(1).scrollIntoViewIfNeeded();
  await expect(rows(page).nth(1).locator('.wb-change')).toHaveText('載入失敗');
  await source(page, 'LINE 熱門').click();
  await expect(rows(page)).toHaveCount(1);
  await source(page, '我的清單').click();
  await expect(rows(page)).toHaveCount(2);

  await rows(page).first().click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'chart');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
});

test('board rows keep 44px targets and no horizontal overflow at 320px', async ({ page }) => {
  await mockSite(page);
  await trending(page, ['NVDA', 'AAPL', 'MSFT']);
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto('./?page=watchlist');
  await expect(rows(page)).toHaveCount(3);
  await settleLayout(page);
  for (const box of await rows(page).evaluateAll((links) => links.map((link) => link.getBoundingClientRect().height)))
    expect(box).toBeGreaterThanOrEqual(43.5);
  for (const name of ['我的清單', 'LINE 熱門', '突破訊號'])
    expect((await source(page, name).boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
  expect(await page.evaluate(() => document.querySelector('#main')!.scrollWidth - document.querySelector('#main')!.clientWidth)).toBeLessThanOrEqual(0);
});

test('guest upcoming events use only in-memory list symbols and group dates on both pages', async ({ page }, testInfo) => {
  await page.addInitScript(() => {
    const state = globalThis as unknown as { __eventWrites: string[] };
    state.__eventWrites = [];
    const setItem = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) { state.__eventWrites.push(key); return setItem.call(this, key, value); };
    const open = IDBFactory.prototype.open;
    IDBFactory.prototype.open = function (...args) { state.__eventWrites.push(args[0]); return open.apply(this, args); };
    if (globalThis.CacheStorage) {
      const cacheOpen = CacheStorage.prototype.open;
      CacheStorage.prototype.open = function (name) { state.__eventWrites.push(name); return cacheOpen.call(this, name); };
    }
  });
  await mockSite(page);
  await trending(page, ['MSFT']);
  const now = Date.parse('2026-12-09T08:00:00Z');
  await page.clock.setFixedTime(now);
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' }).format(now);
  const late = new Date(Date.parse(today) + 15 * 86400000).toISOString().slice(0, 10);
  const event = (symbol: string | null, date: string, kind = 'earnings') => ({ symbol, market: 'US', date, kind, detail: '測試資料', source: 'fixture' });
  const requests: string[] = [];
  await page.route('**/report/upcoming-events.json', route => {
    requests.push(route.request().url());
    return route.fulfill({ json: {
      version: 1, generatedAt: new Date(now).toISOString(),
      coverage: { earnings: 3, alerts: 1, dividends: 1, cashDividends: 0 },
      events: [event('NVDA', today), event('MSFT', today), event('NVDA', late), { ...event(null, today, 'fomc'), startsAt: '2026-12-09T14:00:00-05:00', source: 'https://www.federalreserve.gov/newsevents/2026-December.htm' }],
      moves: { NVDA: { samples: 2, gapPct: 4.2, dayPct: 5.1, first: '2025-01-01', last: '2025-04-01' } },
    } });
  });
  await page.goto('./?page=watchlist');
  await openListActions(page);
  await page.getByRole('button', { name: '建立手動清單', exact: true }).click();
  await page.getByRole('textbox', { name: '手動清單名稱' }).fill('事件測試');
  await page.getByRole('combobox', { name: '手動清單市場' }).selectOption('US');
  await page.getByRole('textbox', { name: '手動清單股票' }).fill('NVDA');
  await page.getByRole('button', { name: '套用手動清單', exact: true }).click();
  const card = page.locator('.upcoming-events');
  await card.getByText('未來 14 天事件', { exact: true }).click();
  await expect(card).toContainText('NVDA · 財報公布');
  await expect(card).toContainText('過去 2 次：開盤平均 ±4.2%');
  await expect(card).toContainText('FOMC 利率決議');
  await expect(card).not.toContainText('MSFT');
  const fomc = card.getByRole('region', { name: '2026-12-10' });
  await expect(fomc).toContainText('台北 2026-12-10 03:00 · 美東 2026-12-09 14:00');
  await expect(fomc.getByRole('link', { name: '聯準會官方日程' })).toHaveAttribute('href', 'https://www.federalreserve.gov/newsevents/2026-December.htm');
  await expect(card.locator('.upcoming-event-day')).toHaveCount(2);
  await expect(card.locator('li')).toHaveCount(2);
  if (testInfo.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    await card.scrollIntoViewIfNeeded();
    await page.screenshot({ path: testInfo.outputPath('upcoming-events-390.png') });
  }
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  // Navigation via the app, not a reload (RAM-only list remains in this session).
  await page.locator('nav:visible').getByRole('button', { name: '我的', exact: true }).click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'console');
  await expect(page.locator('[data-storage-mode]')).toHaveAttribute('data-storage-mode', 'none');
  const myCard = page.locator('.upcoming-events');
  await myCard.getByText('未來 14 天事件', { exact: true }).click();
  await expect(myCard).toContainText('NVDA · 財報公布');
  expect(requests.every(url => new URL(url).search === '' && !url.includes('NVDA'))).toBe(true);
  expect(await page.evaluate(() => ({
    local: localStorage.length, session: sessionStorage.length,
    writes: (globalThis as unknown as { __eventWrites: string[] }).__eventWrites,
  }))).toEqual({ local: 0, session: 0, writes: [] });
});

test('restore missing cloud lists from an empty device', async ({ page }, testInfo) => {
  await installLineAccount(page);
  await mockSite(page, { report: buildReport(20) });
  const rows = Array.from({ length: 5 }, (_, i) => {
    const definition = createWatchlist({ name: `雲端策略 ${i + 1}`, market: 'TW', group: 'tw_all', filters: '' });
    return { id: definition.id, definition, updated_at: '2026-11-29T00:00:00Z' };
  });
  let discoveries = 0;
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON();
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    if (body.action === 'watchlists.list') discoveries++;
    const data = body.action === 'watchlists.list' ? rows
      : body.action === 'watchlists.save' ? { updated_at: rows[0].updated_at } : [];
    return route.fulfill({ json: { ok: true, data } });
  });
  await page.goto('./?page=screener&group=tw_all');
  const notice = page.getByRole('region', { name: '雲端清單還原' });
  await expect(notice).toContainText('雲端有 5 份清單尚未在此裝置');
  await expect(notice).toContainText('雲端策略 5');
  expect(discoveries).toBe(1);
  // Navigate without a reload: discovery must be shared between the two kept pages.
  await page.locator('nav:visible').getByRole('button', { name: '自選', exact: true }).click();
  await expect(notice).toContainText('雲端有 5 份清單尚未在此裝置');
  expect(discoveries).toBe(1);
  if (testInfo.project.name === 'iphone-webkit')
    await page.screenshot({ path: testInfo.outputPath('cloud-restore-390.png'), scale: 'css' });
  await notice.getByRole('button', { name: '全部還原' }).click();
  await expect(notice.getByRole('status')).toContainText('已還原 5 份清單');
  const picker = page.getByRole('group', { name: '我的自選清單' });
  await expect(picker.getByRole('option')).toHaveCount(5);
  await expect(picker.getByRole('option', { name: /雲端策略 5/ })).toHaveCount(1);
  const persisted = await page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), accountPreference('atlas-saved-watchlists-v1', undefined, 'cloud'));
  expect(persisted.lists).toHaveLength(5);
  expect(persisted.lists.map((list: { id: string }) => list.id)).toEqual(rows.map(row => row.id));
});

test('upcoming events retain the last successful report on 503 after reopening and returning to the kept watchlist', async ({ page }) => {
  await mockSite(page);
  await trending(page, ['MSFT']);
  let holdingsReads = 0;
  await page.route('**/functions/v1/user-settings', route => {
    if (route.request().method() === 'POST' && String(route.request().postDataJSON()?.action).startsWith('holdings.')) {
      holdingsReads++;
      return route.fulfill({ status: 503, body: 'fixture: no holdings' });
    }
    return route.fallback();
  });
  const now = Date.now();
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' }).format(now);
  const oldTime = new Date(now - 86400000).toISOString(), newTime = new Date(now).toISOString();
  const events = (detail: string) => [{ symbol: null, market: 'US', kind: 'fomc', date: today, detail, source: 'fixture' }];
  let response: 'old' | 'fail' | 'new' = 'old', requests = 0;
  await page.route('**/report/upcoming-events.json', route => {
    requests++;
    expect(new URL(route.request().url()).search).toBe('');
    return response === 'fail' ? route.fulfill({ status: 503, body: 'unavailable' }) : route.fulfill({ json: {
      version: 1, generatedAt: response === 'old' ? oldTime : newTime,
      coverage: { earnings: 0, alerts: 0, dividends: 0, cashDividends: 0, retainedAlertHistories: response === 'old' ? 1 : 0 },
      ...(response === 'old' ? { retainedAlertHistoryThrough: '2026-12-07' } : {}),
      events: events(response === 'old' ? '上次有效測試事件' : '重新取得測試事件'), moves: {},
    } });
  });
  await page.goto('./?page=watchlist');
  const card = page.locator('.upcoming-events');
  const toggle = card.locator('summary');
  const timestamp = (value: string) => card.locator(`time[datetime="${value}"]`);
  const failure = card.getByRole('status').filter({ hasText: '事件更新失敗' });
  // The guest trending board inserts its login prompt above this card as the
  // quote resolves. Wait for that visible state so WebKit cannot tap old coordinates.
  await expect(page.getByRole('region', { name: '自選行情' }).getByRole('group', { name: '登入 LINE 後可查看' })).toBeVisible();
  await toggle.click();
  await expect(card).toHaveJSProperty('open', true);
  await expect(card).toContainText('上次有效測試事件');
  await expect(timestamp(oldTime)).toBeVisible();
  await expect(card.getByText('櫃買處置歷史暫時無法更新，')).toContainText('已沿用截至 2026/12/07 的已驗證資料');
  expect(requests).toBe(1);

  response = 'fail';
  await toggle.click();
  await expect(card).toHaveJSProperty('open', false);
  await toggle.click();
  await expect(failure).toBeVisible();
  await expect(card).toContainText('上次有效測試事件');
  await expect(timestamp(oldTime)).toBeVisible();
  await expect(card).not.toContainText('未來 14 天沒有符合的項目');
  expect(requests).toBe(2);

  await page.locator('nav:visible').getByRole('button', { name: '我的', exact: true }).click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'console');
  expect(requests).toBe(2);
  await page.locator('nav:visible').getByRole('button', { name: '自選', exact: true }).click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
  await expect.poll(() => requests).toBe(3);
  await expect(failure).toBeVisible();
  await expect(card).toContainText('上次有效測試事件');
  await expect(timestamp(oldTime)).toBeVisible();

  response = 'new';
  await card.getByRole('button', { name: '重試更新事件' }).click();
  await expect(card).toContainText('重新取得測試事件');
  await expect(timestamp(newTime)).toBeVisible();
  await expect(timestamp(oldTime)).toHaveCount(0);
  await expect(card.getByText('櫃買處置歷史暫時無法更新，')).toHaveCount(0);
  await expect(failure).toHaveCount(0);
  await expect(card.getByRole('button', { name: '重試更新事件' })).toHaveCount(0);
  expect(requests).toBe(4);
  expect(holdingsReads).toBe(0);
});

test('upcoming events on 我的 distinguish first failure, valid zero and stale zero', async ({ page }) => {
  await mockSite(page);
  const generatedAt = new Date().toISOString();
  let fail = true, requests = 0;
  await page.route('**/functions/v1/user-settings', route => {
    if (route.request().method() === 'POST' && String(route.request().postDataJSON()?.action).startsWith('holdings.')) {
      return route.fulfill({ status: 503, body: 'fixture: no holdings' });
    }
    return route.fallback();
  });
  await page.route('**/report/upcoming-events.json', route => {
    requests++;
    return fail ? route.fulfill({ status: 503, body: 'unavailable' }) : route.fulfill({ json: {
      version: 1, generatedAt, coverage: { earnings: 0, alerts: 0, dividends: 0, cashDividends: 0 }, events: [], moves: {},
    } });
  });
  await page.goto('./?page=console');
  const card = page.locator('.upcoming-events'), toggle = card.locator('summary');
  await toggle.click();
  await expect(card.getByRole('status')).toContainText('尚無上次成功資料');
  await expect(card.locator('time')).toHaveCount(0);
  await expect(card).not.toContainText('未來 14 天沒有符合的項目');
  fail = false;
  await card.getByRole('button', { name: '重試更新事件' }).click();
  await expect(card.getByRole('status')).toHaveText('已收錄的事件中，未來 14 天沒有符合的項目。');
  await expect(card.locator(`time[datetime="${generatedAt}"]`)).toBeVisible();
  fail = true;
  await toggle.click();
  await expect(card).toHaveJSProperty('open', false);
  await toggle.click();
  await expect(card.getByRole('status').filter({ hasText: '事件更新失敗' })).toBeVisible();
  await expect(card.getByRole('status').filter({ hasText: '上次成功資料收錄' })).toContainText('未來 14 天沒有符合的項目');
  await expect(card.locator(`time[datetime="${generatedAt}"]`)).toBeVisible();
  expect(requests).toBe(3);
});

test('empty 我的清單 ignores another board’s quote and exposes manual cloud restore; only the restored list fills the star', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-09T01:53:00Z'));
  await installLineAccount(page, OWNER_USER_ID);
  await mockSite(page);
  await trending(page, ['AAPL']);
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const symbols = new URL(route.request().url()).searchParams.get('quotes')?.split(',');
    return symbols ? route.fulfill({ json: { results: Object.fromEntries(symbols.map(symbol => [symbol, yahooChart(symbol, '1d')])), errors: {} } })
      : route.fallback();
  });
  const definition = createWatchlist({
    name: '我的台股策略', market: 'TW', group: 'tw_all', filters: '', kind: 'manual', symbols: ['2330.TW'],
  });
  const cloudRow = { id: definition.id, definition, updated_at: '2026-10-08T00:00:01Z' };
  let maReads = 0;
  await page.route('**/functions/v1/chart-drawings', route => route.fulfill({ json: { ok: true, records: [] } }));
  await page.route('**/functions/v1/user-settings', route => {
    const { action } = route.request().postDataJSON();
    if (action === 'access.get') return route.fulfill({ json: accessEnvelope(OWNER_USER_ID, 'cloud', true) });
    if (action === 'stocks.list') maReads++;
    const data = action === 'watchlists.list' ? [cloudRow]
      : action === 'stocks.list' ? [{ id: 7, ticker: '2330.TW', group_id: 'tw_g1', ma1: 20, ma2: 50, ma3: 200, ma4: 0 }]
        : [];
    return route.fulfill({ json: { ok: true, data } });
  });

  // A newly created Atlas database seeds default favourites (including 2330).
  // Model an existing signed-in device whose favourites and saved lists are empty.
  await page.route('**/__empty-watchlist-fixture', route => route.fulfill({
    contentType: 'text/html', body: '<!doctype html><title>Empty watchlist fixture</title>',
  }));
  await page.goto('./__empty-watchlist-fixture');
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
  }), accountDatabase(OWNER_USER_ID, 'cloud'));
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const star = page.getByTestId('list-star').filter({ visible: true });
  await expect(star).toBeEnabled();
  await expect.poll(() => maReads).toBeGreaterThan(0);
  await star.click();
  const membership = page.getByRole('dialog', { name: '加入清單' });
  // The MA group really did load. It is editable but it does not fill the chart star.
  await expect(membership.getByRole('checkbox', { name: /^台股權值/ })).toBeChecked();
  await expect(star).toHaveAttribute('aria-label', '加入清單：2330.TW');
  await page.keyboard.press('Escape');
  await expect(membership).toBeHidden();
  await page.locator('nav:visible').getByRole('button', { name: '自選', exact: true }).click();
  const timeRow = board(page).getByTestId('board-live-time');
  await expect(timeRow).toContainText('已收盤');
  const originalViewport = page.viewportSize()!;
  await page.setViewportSize({ width: 600, height: originalViewport.height });
  await expect(timeRow).toBeVisible();
  expect(await timeRow.evaluate(el => el.clientWidth)).toBeGreaterThan(100);
  expect(await timeRow.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await page.setViewportSize(originalViewport);
  await page.getByRole('region', { name: '雲端清單還原' }).getByRole('button', { name: '稍後' }).click();
  await source(page, '我的清單').click();
  const restore = board(page).getByRole('region', { name: '雲端清單還原' });
  await expect(restore).toContainText('雲端有 1 份清單，載入？');
  await expect(board(page).getByText('這台裝置還沒有自選清單。', { exact: true })).toHaveCount(0);
  await expect(board(page).getByTestId('board-live-time')).toHaveCount(0);
  await expect(page.getByRole('group', { name: '我的自選清單' })).toHaveCount(0);
  const key = accountPreference('atlas-saved-watchlists-v1', OWNER_USER_ID, 'cloud');
  expect(await page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{"lists":[]}').lists, key)).toEqual([]);

  await restore.getByRole('button', { name: '載入雲端清單', exact: true }).click();
  await expect(page.getByRole('option', { name: '我的台股策略（台股）' })).toHaveCount(1);
  await expect(board(page).getByTestId('board-live-time')).toHaveText(/延遲報價 · 更新於 09:53:\d{2} 台北/);
  await rows(page).first().click();
  await expect(star).toHaveAttribute('aria-label', /^已在清單中/);
});

test('[b14-b] watchlist backup links to 我的 and desktop data health aligns to the board', async ({ page }) => {
  await mockSite(page);
  await trending(page, ['SPCX', 'NVDA']);
  await page.goto('./?page=watchlist');
  await expect(rows(page)).toHaveCount(2);
  await expect(page.locator('.site-data-footer')).not.toContainText('LINE 熱門美股');
  if (page.viewportSize()!.width >= 1100) {
    const boardBox = await board(page).boundingBox();
    const health = await page.locator('.site-data-footer .data-health').boundingBox();
    expect(Math.abs(health!.x - boardBox!.x)).toBeLessThanOrEqual(2);
    expect(Math.abs(health!.width - boardBox!.width)).toBeLessThanOrEqual(2);
  }
  await openListActions(page);
  await expect(page.getByRole('button', { name: '匯出清單備份', exact: true })).toHaveCount(0);
  await page.getByRole('link', { name: '備份與還原', exact: true }).click();
  await expect(page).toHaveURL(/page=console&view=backup/);
  await expect(page.getByRole('region', { name: '清單備份', exact: true })).toBeVisible();
});

test('LINE daily sparklines match daily change at 600px and 1440px (Batch 13D #88,91)', async ({ page }, testInfo) => {
  await page.clock.setFixedTime(new Date('2026-10-10T06:00:00Z'));
  await mockSite(page);
  await trending(page, ['META', 'ORCL']);
  // Pin the public archive so the two rows must use their six-month paths, not a live print.
  await archives(page, ['META', 'ORCL'], symbol => {
    const history = dailyBars(symbol).slice(-125);
    const last = history.at(-1)!;
    const sequence = [...history, { ...last, time: Date.parse('2026-10-09T13:30:00Z') / 1000 }];
    return sequence.map((bar, i) => {
      const fraction = i / (sequence.length - 2);
      const close = i === sequence.length - 1
        ? symbol === 'META' ? 96 : 104
        : symbol === 'META' ? 60 + fraction * 40 : 140 - fraction * 40;
      return { ...bar, open: close, high: close + 1, low: close - 1, close };
    });
  });
  for (const width of [600, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('./?page=watchlist');
    const meta = rows(page).filter({ hasText: 'META' });
    const orcl = rows(page).filter({ hasText: 'ORCL' });
    await expect(meta.locator('.wb-change')).toHaveText('▼ 4.00%');
    await expect(orcl.locator('.wb-change')).toHaveText('▲ 4.00%');
    await expect(meta.locator('.wb-spark.down polyline')).toHaveCount(1);
    await expect(orcl.locator('.wb-spark.up polyline')).toHaveCount(1);
    await expect(meta.getByText('近半年日線')).toBeVisible();
    await expect(orcl.getByText('近半年日線')).toBeVisible();
    if (testInfo.project.name.startsWith('desktop-')) {
      const screenshot = 'pwa-atlas-b13-d-088-' + width + '.png';
      await page.screenshot({ path: testInfo.outputPath(screenshot) });
    }
  }
});

test('empty saved lists leave a gap before the collapsed events card and no stray screener footer', async ({ page }) => {
  await mockSite(page);
  await trending(page, []);
  await page.setViewportSize({ width: 600, height: 900 });
  await page.goto('./?page=watchlist');
  await source(page, '我的清單').click();
  const empty = board(page).locator('.wb-empty');
  await expect(empty).toBeVisible();
  const events = page.locator('.watchlist-page > .upcoming-events');
  await expect(events).toBeVisible();
  expect((await events.boundingBox())!.y - ((await empty.boundingBox())!.y + (await empty.boundingBox())!.height)).toBeGreaterThanOrEqual(8);
  expect((await events.boundingBox())!.height).toBeLessThanOrEqual(58);
  await expect(page.locator('#site-page-notes')).not.toContainText('設定選股條件、追蹤名單變化');
  await page.goto('./?page=console');
  await expect(page.locator('#site-page-notes')).not.toContainText('設定選股條件、追蹤名單變化');
  await page.goto('./?page=screener&group=tw_all');
  await expect(page.locator('#site-page-notes')).toContainText('設定選股條件、追蹤名單變化');
  await expect(page.getByLabel('自選清單篩選來源')).toHaveCount(0);
  await expect(page.getByText('篩選來源：市場／策略群組', { exact: true })).toBeVisible();
});

test('zero cloud lists stay in their disclosure; empty holdings cannot reload (Batch 13D #94,96)', async ({ page }) => {
  await mockSite(page);
  await trending(page, ['AAPL']);
  await cloudOwner(page);
  await page.route('**/functions/v1/monitor-signals', r => r.fulfill({ json: {
    ok: true, data: { version: 1, generatedAt: '2026-12-15T06:08:00Z', windowStart: '2026-12-13T06:08:00Z', signals: [], truncated: false },
  } }));
  await page.route('**/functions/v1/user-settings', r => r.request().postDataJSON().action === 'holdings.list'
    ? r.fulfill({ json: { ok: true, data: { version: 1, accounts: [] } } })
    : r.fallback());
  await page.goto('./?page=watchlist');
  await source(page, '我的清單').click();
  const summary = page.getByText('載入與管理雲端清單', { exact: true }).filter({ visible: true });
  await summary.click();
  const disclosure = summary.locator('..');
  await disclosure.getByRole('button', { name: '載入雲端清單', exact: true }).click();
  await expect(disclosure.getByText('雲端沒有清單', { exact: true })).toBeVisible();
  await source(page, '突破訊號').click();
  await expect(page.getByText('雲端沒有清單', { exact: true })).toBeHidden();
  await page.getByRole('button', { name: '持股', exact: true }).click();
  await expect(page.getByText('雲端沒有清單', { exact: true })).toBeHidden();
  await expect(page.getByRole('button', { name: '重新載入持股', exact: true })).toBeDisabled();
});

for (const missingFinalBar of [false, true]) test(`LINE watchlist handles regular close timestamps without adding a trade (${missingFinalBar ? 'last candle missing' : 'all five source shapes'})`, async ({ page }) => {
  const stamp = (value: string) => Date.parse(value) / 1000;
  const open = stamp('2026-12-14T14:30:00Z'), close = stamp('2026-12-14T21:00:00Z');
  const rowsAtClose = {
    META: { seconds: 1, close: 659.14, candle: 659.06 },
    ORCL: { seconds: 286, close: 98.60, candle: 98.625 },
    MU: { seconds: 1, close: 739.65, candle: 738.38 },
    SPCX: { seconds: 0, close: 146.95, candle: 146.86 },
    AVGO: { seconds: 1, close: 348.12, candle: 348.11 },
  };
  type Symbol = keyof typeof rowsAtClose;
  const symbols = Object.keys(rowsAtClose) as Symbol[];
  await page.clock.setFixedTime(new Date('2026-12-15T08:38:00Z'));
  await page.setViewportSize({ width: 600, height: 900 });
  await mockMarketLogin(page);
  await mockSite(page);
  await trending(page, symbols);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: {
    version: 1, generatedAt: '2026-12-14T00:00:00Z', validFrom: '2026-12-14', validTo: '2026-12-15',
    markets: {
      US: { timezone: 'America/New_York', sessions: {
        '2026-12-14': { open, close, earlyClose: false },
        '2026-12-15': { open: open + 86400, close: close + 86400, earlyClose: false },
      } },
      TW: { timezone: 'Asia/Taipei', sessions: {
        '2026-12-14': { open: stamp('2026-12-14T01:00:00Z'), close: stamp('2026-12-14T05:30:00Z'), earlyClose: false },
      } },
    },
  } }));
  function packet(symbol: Symbol, interval: '1d' | '5m') {
    const shape = rowsAtClose[symbol], raw = yahooChart(symbol, interval);
    const result = raw.chart.result[0]!;
    Object.assign(result.meta, {
      regularMarketTime: close + shape.seconds, regularMarketPrice: shape.close, chartPreviousClose: shape.close + 1,
      gmtoffset: -18000, timezone: 'EST', exchangeName: symbol === 'ORCL' ? 'NYQ' : 'NMS',
    });
    const ticks = interval === '1d'
      ? [{ time: open - 3 * 86400, price: shape.close + 1, volume: 1000 }, { time: open, price: shape.close, volume: 1000 }]
      : [
        { time: close - 900, price: shape.candle + 0.05, volume: 100 },
        { time: close - 600, price: shape.candle + 0.02, volume: 150 },
        ...(missingFinalBar && symbol === 'ORCL' ? [] : [{ time: close - 300, price: shape.candle, volume: 200 }]),
        // Mirrors Yahoo's real quote-shaped tail, not a traded interval.
        { time: close, price: shape.close, volume: 0 },
      ];
    result.timestamp = ticks.map(tick => tick.time);
    result.indicators.quote = [{
      open: ticks.map(tick => tick.price), high: ticks.map(tick => tick.price),
      low: ticks.map(tick => tick.price), close: ticks.map(tick => tick.price), volume: ticks.map(tick => tick.volume),
    }];
    return raw;
  }
  const seedReads = new Set<Symbol>();
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams;
    const batch = query.get('quotes');
    if (batch) return route.fulfill({ json: { results: Object.fromEntries(batch.split(',').filter(name => symbols.includes(name as Symbol))
      .map(name => [name, packet(name as Symbol, '1d')])), errors: {} } });
    const symbol = query.get('symbol') as Symbol;
    if (!symbols.includes(symbol)) return route.fallback();
    if (query.get('interval') === '5m') {
      seedReads.add(symbol);
      return route.fulfill({ json: packet(symbol, '5m') });
    }
    return route.fulfill({ json: packet(symbol, '1d') });
  });
  await page.goto('./?page=watchlist');
  await expect(board(page).getByTestId('board-live-time')).toHaveText('已收盤 · 12/14 收盤（紐約）');
  await expect(board(page).getByTestId('board-live-time')).not.toContainText('05:04');
  await expect.poll(() => seedReads.size).toBe(5);
  for (const symbol of symbols) {
    const row = rows(page).filter({ hasText: symbol });
    await expect(row.locator('.wb-quote b')).toHaveText(rowsAtClose[symbol].close.toFixed(2));
    const spark = row.locator('svg.wb-spark');
    if (missingFinalBar && symbol === 'ORCL') {
      await expect(spark).toHaveAccessibleName(/沒有可驗證的分時成交；近半年日線/);
      await expect(row.locator('.wb-spark-time')).toHaveCount(0);
    } else {
      await expect(row.getByText('分時走勢', { exact: true })).toBeVisible();
      await expect(spark.locator('polyline')).toBeAttached();
      if (symbol === 'SPCX') {
        await expect(spark).toHaveAccessibleName(/最後成交/);
      } else {
        const rawTime = symbol === 'ORCL' ? '05:04:46' : '05:00:01';
        await expect(spark).toHaveAccessibleName(new RegExp(`末根分 K 截至 .*05:00 台北 · 來源收盤時間戳 .* ${rawTime} 台北（非成交時刻）`));
        await expect(row.locator('.wb-spark-time')).toHaveText('分 K 至 12/15 05:00 台北');
        // The observed native bars have three different prices. The quote-shaped tail
        // or daily auction price must not supply an additional chart point.
        await expect(spark.locator('polyline')).toHaveAttribute('points', /^\S+ \S+ \S+$/);
      }
    }
  }
});

test('old daily and extended caches do not flash on the first watchlist screen', async ({ page }) => {
  const now = '2026-12-15T08:38:00Z';
  const unix = (value: string) => Date.parse(value) / 1000;
  const us = (day: string) => ({ open: unix(day + 'T14:30:00Z'), close: unix(day + 'T21:00:00Z'), earlyClose: false });
  const tw = (day: string) => ({ open: unix(day + 'T01:00:00Z'), close: unix(day + 'T05:30:00Z'), earlyClose: false });
  await page.clock.setFixedTime(new Date(now));
  await mockMarketLogin(page);
  await mockSite(page);
  await trending(page, ['MSTR']);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: {
    version: 1, generatedAt: now, validFrom: '2026-12-01', validTo: '2026-12-16',
    markets: {
      US: { timezone: 'America/New_York', sessions: Object.fromEntries(['2026-12-09', '2026-12-10', '2026-12-11', '2026-12-14', '2026-12-15'].map(day => [day, us(day)])) },
      TW: { timezone: 'Asia/Taipei', sessions: { '2026-12-15': tw('2026-12-15') } },
    },
  } }));
  let servedPostCache = false;
  await page.route('**/report/extended-quotes/MSTR.json', route => {
    servedPostCache = true;
    return route.fulfill({ json: { version: 1, symbol: 'MSTR', checkedAt: now, source: 'Yahoo',
      pre: { status: 'unavailable' }, post: { status: 'stale', price: 83.24, asOf: '2026-12-02T23:30:00Z' } } });
  });
  let servedOldDaily = false;
  const packet = (days: string[], prices: number[]) => {
    const raw = yahooChart('MSTR', '1d');
    const row = raw.chart.result[0]!;
    Object.assign(row.meta, { regularMarketTime: us(days.at(-1)!).close, regularMarketPrice: prices.at(-1) });
    row.timestamp = days.map(day => us(day).open);
    row.indicators.quote = [{ open: prices, high: prices, low: prices, close: prices, volume: prices.map(() => 1000) }];
    return raw;
  };
  let hasLive = false;
  let release = () => {};
  const waitForCheck = new Promise<void>(resolve => { release = resolve; });
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams;
    if (query.has('quotes')) {
      hasLive = true;
      await waitForCheck;
      return route.fulfill({ json: { results: { MSTR: packet(['2026-12-11', '2026-12-14'], [87.50, 92.87]) }, errors: {} } });
    }
    if (query.get('symbol') === 'MSTR') {
      servedOldDaily = true;
      return route.fulfill({ json: packet(['2026-12-09', '2026-12-10'], [78.63, 79.36]) });
    }
    return route.fallback();
  });
  try {
    await page.goto('./?page=watchlist');
    await expect.poll(() => servedPostCache && servedOldDaily && hasLive).toBe(true);
    const row = rows(page).filter({ hasText: 'MSTR' });
    await expect(row.locator('.wb-quote-skeleton')).toBeVisible();
    await expect(row).not.toContainText('83.24');
    await expect(row).not.toContainText('79.36');
    await expect(row.getByTestId('board-extended-quote')).toHaveCount(0);
    release();
    await expect(row.locator('.wb-quote b')).toHaveText('92.87');
    await expect(row.getByTestId('board-extended-quote')).toHaveCount(0);
  } finally { release(); }
});

test('[B17 W1–W4] a New York intraday price reports Taipei time and uses the same TTM basis as the stock page', async ({ page }) => {
  const symbol = 'ORCL', now = '2026-12-15T18:00:00Z', printTime = '2026-12-15T17:45:00Z';
  const ts = (value: string) => Date.parse(value) / 1000;
  await page.clock.setFixedTime(new Date(now));
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockMarketLogin(page);
  await mockSite(page, { universe: {
    version: 1, fields: ['symbol', 'name', 'close', 'changePct', 'volume', 'ma20', 'volVsPrev', 'asOf'],
    markets: { US: { asOf: '2026-12-14', benchmark: '^GSPC', scope: 'full',
      rows: [[symbol, 'Oracle Corp', 101, -1.5, 9700000, -6.5, 1.3, '2026-12-14']] } },
  } });
  await trending(page, [symbol]);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: {
    version: 1, generatedAt: now, validFrom: '2026-12-14', validTo: '2026-12-16',
    markets: { US: { timezone: 'America/New_York', sessions: Object.fromEntries(['2026-12-14', '2026-12-15'].map(day => [
      day, { open: ts(day + 'T14:30:00Z'), close: ts(day + 'T21:00:00Z'), earlyClose: false },
    ])) }, TW: { timezone: 'Asia/Taipei', sessions: { '2026-12-15': {
      open: ts('2026-12-15T01:00:00Z'), close: ts('2026-12-15T05:30:00Z'), earlyClose: false,
    } } } },
  } }));
  await page.route('**/atlas/valuation/us.json', route => route.fulfill({ json: {
    version: 1, market: 'US', asOf: '2026-12-14', items: {
      ORCL: { epsTtm: 6, epsAnnual: 5.5, fiscalYear: 2026, source: 'Yahoo Finance' },
    },
  } }));
  await page.route('**/report/financials/ORCL.json', route => route.fulfill({ status: 404 }));
  const payload = () => {
    const raw = yahooChart(symbol, '1d'), row = raw.chart.result[0]!;
    Object.assign(row.meta, { regularMarketTime: ts(printTime), regularMarketPrice: 111.6, chartPreviousClose: 101,
      gmtoffset: -18000, timezone: 'EST', exchangeName: 'NYQ' });
    row.timestamp = ['2026-12-14T14:30:00Z', '2026-12-15T14:30:00Z'].map(ts);
    // The validated Yahoo print requires the same-session snapshot to corroborate the raw quote.
    row.indicators.quote = [{ open: [100, 101], high: [102, 114], low: [99, 100], close: [101, 111.6], volume: [9700000, 1] }];
    return raw;
  };
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const search = new URL(route.request().url()).searchParams;
    if (search.has('quotes')) return route.fulfill({ json: { results: { ORCL: payload() }, errors: {} } });
    if (search.get('symbol') !== symbol) return route.fallback();
    if (search.get('interval') === '5m') return route.fulfill({ json: { chart: { result: [], error: null } } });
    return route.fulfill({ json: payload() });
  });
  await page.goto('./?page=watchlist');
  const row = rows(page).first();
  await expect(board(page).getByRole('button', { name: '價格／漲跌', exact: true })).toBeVisible();
  await expect(row.locator('.wb-quote > b')).toHaveText('111.60');
  await expect(row.locator('.wb-quote-date')).toHaveText('盤中（延遲）12/16 01:45 台北');
  await expect(row.locator('.wb-spark-time')).toHaveText('12/16 01:45 台北');
  await expect(row.locator('.wb-report-metric').filter({ hasText: '日報 12/14 紐約交易日' })).toHaveCount(3);
  await expect(row.locator('.wb-report-metric').last()).toHaveText(/18\.60.*TTM・依盤中價/);
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await row.click();
  await expect(page.getByTestId('active-symbol')).toHaveText(symbol);
  await expect(page.getByTestId('header-quote').filter({ visible: true })).toContainText('111.60');
  await expect(page.locator('dt:visible').filter({ hasText: /^TTM$/ }).locator('..').locator('dd')).toHaveText(/18\.6/);
});
