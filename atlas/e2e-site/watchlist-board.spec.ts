import { settleLayout } from './layout';
import { archives, openListActions } from './archive-fixture';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { buildReport, dailyBars, directory, mockSite, yahooChart } from './mocks';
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
  // A LINE symbol-only feed resolves its spoken name from the same cleaned directory as the visible row.
  await page.route('**/my-stock-screener/atlas/symbols/directory.json', route => route.fulfill({ json: {
    ...directory, items: directory.items.map(item =>
      item[0] === 'NVDA' ? [item[0], 'NVIDIA Corporation Common Stock (new)', item[2]] : item),
  } }));
  await trending(page, ['NVDA', 'AAPL', 'MSFT']);
  await page.goto('./?page=watchlist');
  await expect(board(page)).toBeVisible();
  await expect(source(page, 'LINE 熱門')).toHaveAttribute('aria-pressed', 'true');
  await expect(rows(page)).toHaveCount(3);
  await expect(rows(page).first()).toHaveAccessibleName('NVIDIA Corporation NVDA 行情，開啟個股');
  await expect(rows(page).first().locator('.wb-name small')).toHaveText('NVIDIA Corporation');
  await expect(rows(page).first().locator('.wb-change')).toHaveText(/^▲ \d+\.\d{2}%$/);
  await expect(rows(page).nth(2).locator('.wb-change')).toHaveText(/^▼ \d+\.\d{2}%$/);
  await expect(rows(page).first().locator('polyline')).toHaveAttribute('points', /^0\.0,/);
  await expect(rows(page).first().getByRole('img')).toHaveAccessibleName(/分時走勢|近半年日線/);
  await expect(rows(page).first().locator('.wb-spark-cell small')).toHaveText(/分時走勢|近半年日線/);
  await expect(rows(page).nth(1).getByText('近半年日線', { exact:true })).toHaveCount(0);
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

for (const mode of ['guest', 'rejected-token', 'signed-in'] as const) {
  test(`batch 26 LINE 熱門: ${mode} during the US session with available archived daily bars`, async ({ page }) => {
    const now = Date.parse('2026-12-22T12:20:00-05:00');
    await page.clock.install({ time: now });
    if (mode !== 'guest') await mockMarketLogin(page);
    await mockSite(page);
    await trending(page, ['NVDA']);
    await archives(page, ['NVDA'], symbol => dailyBars(symbol, 2).map((bar, i) => ({
      ...bar, time: Date.parse(['2026-12-18', '2026-12-21'][i]! + 'T14:30:00Z') / 1000,
    })));
    let quoteBatches = 0;
    await page.route('**/functions/v1/market-chart**', route => {
      const symbols = new URL(route.request().url()).searchParams.get('quotes')?.split(',');
      if (!symbols?.includes('NVDA')) return route.fallback();
      quoteBatches++;
      if (mode !== 'signed-in') return route.fulfill({ status: 401, json: { ok: false, code: 'LOGIN_REQUIRED' } });
      const packet = yahooChart('NVDA', '1d'), value = packet.chart.result[0]!, series = value.indicators.quote[0]!;
      value.timestamp.push(Date.parse('2026-12-22T14:30:00Z') / 1000);
      series.open.push(160); series.low.push(159); series.high.push(165); series.close.push(164); series.volume.push(70000);
      value.meta.regularMarketTime = now / 1000; value.meta.regularMarketPrice = 164;
      return route.fulfill({ json: { results: { NVDA: packet }, errors: {} } });
    });
    await page.goto('./?page=watchlist');
    await expect(source(page, 'LINE 熱門')).toHaveAttribute('aria-pressed', 'true');
    const caption = board(page).locator('.wb-caption span').last(), prompt = board(page).locator('.market-login-prompt');
    if (mode === 'signed-in') {
      await expect(caption).toHaveText('盤中每分鐘更新');
      await expect(rows(page).first().locator('.wb-quote-date')).toHaveAttribute('datetime', new Date(now).toISOString());
      await expect(rows(page).first().locator('.wb-quote-date')).toHaveText('盤中 01:20');
      await expect(prompt).toHaveCount(0);
    } else {
      await expect(caption).toHaveText('登入後盤中每分鐘更新');
      await expect(prompt).toHaveCount(1);
      await expect(prompt).toBeVisible();
      await expect(rows(page).first().locator('.wb-quote-date')).toHaveAttribute('datetime', '2026-12-21');
      await expect(rows(page).first().locator('.wb-quote-date')).toHaveText('日線 12/21');
      await expect(rows(page).first().getByRole('img')).toHaveAccessibleName(/登入後可看盤中走勢/);
      await expect(prompt).toHaveAccessibleName('登入 LINE 後可看盤中走勢');
      await expect(prompt.locator(':scope > b')).toHaveText('登入 LINE 後可看盤中走勢');
      await expect(board(page).locator('.wb-login > small')).toHaveCount(0);
      if (mode === 'guest') {
        const login = prompt.getByRole('button', { name: '使用 LINE 登入', exact: true });
        await expect(login).toBeVisible();
        const labelBox = (await prompt.locator(':scope > b').boundingBox())!;
        const buttonBox = (await login.boundingBox())!;
        expect(buttonBox.y).toBeGreaterThanOrEqual(labelBox.y + labelBox.height);
      }
    }
    expect(quoteBatches).toBe(mode === 'guest' ? 0 : 1);
  });
}

test('LINE 熱門 distinguishes a loading row from a row with no usable trend', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-09T16:00:00Z'));
  await mockMarketLogin(page);
  await mockSite(page);
  await trending(page, ['NVDA', 'AAPL']);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ status: 404 }));
  const requested = new Set<string>();
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  const nvda = yahooChart('NVDA', '1d');
  const aapl = yahooChart('AAPL', '1d');
  const only = aapl.chart.result[0]!;
  const series = only.indicators.quote[0]!;
  only.timestamp = only.timestamp.slice(-1);
  only.indicators.quote = [{
    open: series.open.slice(-1), high: series.high.slice(-1), low: series.low.slice(-1),
    close: series.close.slice(-1), volume: series.volume.slice(-1),
  }];
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams;
    const symbol = query.get('symbol');
    if (query.get('interval') !== '1d' || (symbol !== 'NVDA' && symbol !== 'AAPL')) return route.fallback();
    requested.add(symbol);
    await held;
    return route.fulfill({ json: symbol === 'NVDA' ? nvda : aapl });
  });
  try {
    await page.goto('./?page=watchlist');
    await expect(rows(page)).toHaveCount(2);
    await expect.poll(() => requested.size).toBe(2);
    const [first, second] = await rows(page).all();
    for (const row of [first!, second!]) {
      await expect(row.locator('.wb-quote')).toHaveAttribute('aria-busy', 'true');
      await expect(row.locator('.wb-quote > b')).toHaveText('載入中');
      await expect(row.locator('.wb-spark-cell small')).toHaveText('載入中');
      await expect(row.getByRole('img')).toHaveAccessibleName('走勢載入中');
      await expect(row).not.toContainText('暫無走勢');
    }

    release();
    await expect(first!.locator('.wb-spark-cell small')).toHaveText('近半年日線');
    await expect(first!.locator('.wb-spark polyline')).toHaveCount(1);
    await expect(second!.locator('.wb-spark-cell small')).toHaveText('暫無走勢');
    await expect(second!.locator('.wb-spark polyline')).toHaveCount(0);
    await expect(second!.locator('.wb-quote > b')).toHaveText(only.indicators.quote[0]!.close[0]!.toFixed(2));
  } finally { release(); }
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
  await expect(row.getByText('日線 10/08', { exact: true })).toBeVisible();
  await expect(row.locator('.wb-quote-date')).toHaveAttribute('datetime', '2026-10-08');
  await expect(row).toHaveAccessibleDescription('日線 10/08');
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
  // Even a cached failure receipt cannot mark the next independently generated file as old.
  await page.route('**/report/upcoming-events-status.json', route => route.fulfill({ json: {
    version: 1, status: 'kept', checkedAt: newTime, artifactGeneratedAt: oldTime, reason: 'official-alert',
  } }));
  let response: 'old' | 'fail' | 'new' = 'old', requests = 0;
  await page.route('**/report/upcoming-events.json', route => {
    requests++;
    expect(new URL(route.request().url()).search).toBe('');
    return response === 'fail' ? route.fulfill({ status: 503, body: 'unavailable' }) : route.fulfill({ json: {
      version: 1, generatedAt: response === 'old' ? oldTime : newTime,
      coverage: { earnings: 0, alerts: 0, dividends: 0, cashDividends: 0, retainedAlertHistories: response === 'old' ? 1 : 0 },
      ...(response === 'old' ? { retainedAlertHistoryThrough: '2026-12-07' }
        : { alertSourceUpdates: { 'TWO:notice': { status: 'unavailable' } } }),
      events: events(response === 'old' ? '上次有效測試事件' : '重新取得測試事件'), moves: {},
    } });
  });
  await page.goto('./?page=watchlist');
  const card = page.locator('.upcoming-events');
  const toggle = card.locator(':scope > summary');
  const timestamp = (value: string) => card.locator(`time[datetime="${value}"]`);
  const failure = card.getByRole('status').filter({ hasText: '事件更新失敗' });
  // The guest trending board inserts its login prompt above this card as the
  // quote resolves. Wait for that visible state so WebKit cannot tap old coordinates.
  await expect(page.getByRole('region', { name: '自選行情' }).getByRole('group', { name: '登入 LINE 後可查看' })).toBeVisible();
  await toggle.click();
  await expect(card).toHaveJSProperty('open', true);
  await expect(card).toContainText('上次有效測試事件');
  await expect(timestamp(oldTime)).toBeVisible();
  await expect(card).toContainText('事件來源未通過檢查，沿用上次成功的事件檔');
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
  await expect(card).not.toContainText('事件來源未通過檢查，沿用上次成功的事件檔');
  await expect(card.getByText('櫃買處置歷史暫時無法更新，')).toHaveCount(0);
  await expect(card.getByText('櫃買注意股來源未核實，本次不列；其他事件已更新。')).toBeVisible();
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
  const card = page.locator('.upcoming-events'), toggle = card.locator(':scope > summary');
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

async function seedEmptyDeviceFavorites(page: Page) {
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
}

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
  await seedEmptyDeviceFavorites(page);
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
  await expect(restore).toContainText('雲端有 1 份清單尚未在此裝置');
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
  await expect(page.getByRole('button', { name: '匯出備份', exact: true })).toHaveCount(0);
  await page.getByRole('link', { name: '備份與還原', exact: true }).click();
  await expect(page).toHaveURL(/page=console&view=backup/);
  await expect(page.getByRole('region', { name: '清單備份', exact: true })).toBeVisible();
});

test('LINE six-month fallback colors follow six-month movement, even opposite to the daily quote', async ({ page }, testInfo) => {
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
  for (const [width, height] of [[1440, 900], [1194, 834], [834, 1194], [390, 844]]) {
    await page.setViewportSize({ width: width!, height: height! });
    await page.goto('./?page=watchlist');
    const meta = rows(page).filter({ hasText: 'META' });
    const orcl = rows(page).filter({ hasText: 'ORCL' });
    await expect(meta.locator('.wb-change')).toHaveText('▼ 4.00%');
    await expect(orcl.locator('.wb-change')).toHaveText('▲ 4.00%');
    await expect(meta.locator('.wb-spark.up polyline')).toHaveCount(1);
    await expect(orcl.locator('.wb-spark.down polyline')).toHaveCount(1);
    await expect(board(page).getByText('近半年日線', { exact:true })).toHaveCount(1);
    await expect(rows(page).first().getByText('近半年日線', { exact:true })).toBeVisible();
    for (const row of [meta, orcl]) {
      await expect(row.getByRole('img')).toHaveAccessibleName(/近半年日線/);
    }
    if (width === 390 && testInfo.project.name.startsWith('desktop-')) {
      const screenshot = 'pwa-atlas-b18-wl1-' + width + '.png';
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
  // The shell mounts its empty notes container before the lazy console page.
  await expect(page.locator('.console-me .upcoming-events')).toBeVisible();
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

test('LINE watchlist: every row draws the open session, then the same daily line once it closes', async ({ page }) => {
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
  let trading = true; // 15:58 New York; the close then arrives without another quote.
  await page.clock.install({ time: new Date('2026-12-14T20:58:00Z') });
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
      regularMarketTime: trading ? close - 180 : close + shape.seconds, regularMarketPrice: shape.close, chartPreviousClose: shape.close + 1,
      gmtoffset: -18000, timezone: 'EST', exchangeName: symbol === 'ORCL' ? 'NYQ' : 'NMS',
    });
    const ticks = interval === '1d'
      ? [{ time: open - 3 * 86400, price: shape.close + 1, volume: 1000 }, { time: open, price: shape.close, volume: 1000 }]
      : [
        { time: close - 900, price: shape.candle + 0.05, volume: 100 },
        { time: close - 600, price: shape.candle + 0.02, volume: 150 },
        ...(trading ? [] : [{ time: close - 300, price: shape.candle, volume: 200 }]),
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
  const expectCaption = async (caption: string, time: number) => {
    for (const symbol of symbols) {
      const row = rows(page).filter({ hasText: symbol });
      await expect(row.locator('.wb-quote b')).toHaveText(rowsAtClose[symbol].close.toFixed(2));
      await expect(row.getByRole('img')).toHaveAccessibleName(new RegExp(caption));
      if (caption === '近半年日線' && symbol !== symbols[0]) await expect(row.locator('.wb-spark-cell small')).toHaveCount(0);
      else await expect(row.locator('.wb-spark-cell small')).toHaveText(caption);
      await expect(row.locator('.wb-spark-time')).toHaveCount(time);
      await expect(row.locator('svg.wb-spark polyline')).toBeAttached();
    }
  };
  await page.goto('./?page=watchlist');
  await expect.poll(() => seedReads.size).toBe(5);
  await expectCaption('分時走勢', 1);
  await page.clock.fastForward(121_000);
  await expectCaption('近半年日線', 0);

  // The next morning the sources stamp the same close anywhere from 0 to 286 seconds late.
  trading = false;
  seedReads.clear();
  await page.clock.setFixedTime(new Date('2026-12-15T08:38:00Z'));
  await page.reload();
  await expect(board(page).getByTestId('board-live-time')).toHaveText('已收盤 · 12/14 收盤（紐約）');
  await expect(board(page).getByTestId('board-live-time')).not.toContainText('05:04');
  await expectCaption('近半年日線', 0);
  expect(seedReads.size).toBe(0);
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

test('upcoming events show localised calendar rows before the collapsed methodology', async ({ page }) => {
  await mockSite(page);
  const now = '2026-12-20T15:00:00Z';
  await page.clock.setFixedTime(new Date(now));
  await page.route('**/report/upcoming-events.json', route => route.fulfill({ json: {
    version: 1, generatedAt: now, coverage: { earnings: 0, alerts: 0, dividends: 0, cashDividends: 0 },
    events: [{ symbol: null, market: 'US', date: '2026-12-25', kind: 'holiday', detail: '聖誕節', source: 'exchange_calendars' }], moves: {},
  } }));
  await page.goto('./?page=watchlist');
  const card = page.locator('.upcoming-events');
  await card.locator(':scope > summary').click();
  const row = card.getByText('聖誕節 · 交易所行事曆', { exact: true }), help = card.locator('.upcoming-event-help');
  await expect(row).toBeVisible();
  await expect(card).not.toContainText('exchange_calendars');
  await expect(help).toHaveJSProperty('open', false);
  expect(await row.evaluate(el => Boolean(el.compareDocumentPosition(el.closest('.upcoming-events')!.querySelector('.upcoming-event-help')!) & Node.DOCUMENT_POSITION_FOLLOWING))).toBe(true);
  await help.getByText('資料說明').click();
  await expect(help.getByText(/財報日期涵蓋/)).toBeVisible();
  await expect(row).toBeVisible();
});

test('device chart favourites form a selectable price board without creating a saved watchlist', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.install({ time: new Date('2026-12-22T17:20:00Z') });
  await mockSite(page);
  await cloudOwner(page);
  await trending(page, ['NVDA']);
  await page.goto('./?page=watchlist');
  await source(page, '我的清單').click();
  await expect(board(page).locator('.wb-caption').first()).toContainText('清單：圖表收藏');
  await expect(rows(page)).toHaveCount(8);
  await expect(rows(page).filter({ hasText: '2330' })).toHaveCount(1);
  await expect(board(page).getByText(/還沒有自選清單/)).toHaveCount(0);
  const key = accountPreference('atlas-saved-watchlists-v1', OWNER_USER_ID, 'cloud');
  expect(await page.evaluate(k => JSON.parse(localStorage.getItem(k) ?? '{"lists":[]}').lists, key)).toEqual([]);
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath('b43-watchlist-favorites-390.png'), scale: 'css' });
  await board(page).getByRole('button', {name:'建立手動清單', exact:true}).click();
  await expect(page.getByLabel('手動清單名稱')).toBeVisible();
});

test('six empty device groups guide the user to add stocks without claiming the device is empty', async ({ page }) => {
  await mockSite(page);
  await cloudOwner(page);
  await trending(page, ['NVDA']);
  await seedEmptyDeviceFavorites(page);
  await page.goto('./?page=watchlist');
  await source(page, '我的清單').click();
  await expect(board(page).getByText('你有 6 個群組，但還沒有加入股票。', {exact: true})).toBeVisible();
  await expect(board(page).getByText(/這台裝置還沒有自選清單/)).toHaveCount(0);
  await board(page).getByRole('button', {name:'前往清單加入股票'}).click();
  await expect(page).toHaveURL(/page=console.*view=lists/);
});

test('batch43 guest LINE 熱門 at 390px has a single login prompt above the button', async ({ page }, info) => {
  // Same market clock and deterministic NVDA bars as the batch43 before/after review.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.install({ time: new Date('2026-12-29T12:20:00-05:00') });
  await mockSite(page);
  await trending(page, ['NVDA']);
  await archives(page, ['NVDA'], symbol => dailyBars(symbol, 2).map((bar, i) => ({
    ...bar, time: Date.parse(['2026-12-24', '2026-12-28'][i]! + 'T14:30:00Z') / 1000,
  })));
  await page.goto('./?page=watchlist');
  await expect(source(page, 'LINE 熱門')).toHaveAttribute('aria-pressed', 'true');
  const prompt = board(page).getByRole('group', { name: '登入 LINE 後可看盤中走勢', exact: true });
  const heading = prompt.locator(':scope > b');
  const login = prompt.getByRole('button', { name: '使用 LINE 登入', exact: true });
  await expect(heading).toHaveText('登入 LINE 後可看盤中走勢');
  await expect(heading).toBeVisible();
  await expect(login).toBeVisible();
  await expect(board(page).locator('.wb-login > small')).toHaveCount(0);
  await expect(rows(page)).toHaveCount(1);
  await expect(rows(page).first().locator('.wb-quote > b')).toHaveText('555.54');
  await expect(rows(page).first().locator('.wb-quote-date')).toHaveText('日線 12/28');
  await settleLayout(page);
  const headingBox = (await heading.boundingBox())!, loginBox = (await login.boundingBox())!;
  expect(loginBox.y).toBeGreaterThanOrEqual(headingBox.y + headingBox.height);
  expect(Math.abs(headingBox.x + headingBox.width / 2 - loginBox.x - loginBox.width / 2)).toBeLessThanOrEqual(2);
  await page.screenshot({
    path: info.outputPath('pr1213-quote-guest-after.png'), scale: 'css',
    clip: { x: 0, y: 0, width: 390, height: 420 },
  });
});
