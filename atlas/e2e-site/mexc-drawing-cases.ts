import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import type { Drawing } from '../src/drawing/DrawingModel';
import { accessEnvelope, accountDatabase, DEVICE_USER_ID, installLineAccount, SECOND_USER_ID, type TestStorageMode } from './account-fixture';
import { settleLayout } from './layout';
import { mockSite } from './mocks';

const path = (market = 'spot', base = 'BTC') =>
  `./?page=mexc&market=${market}&pair=${encodeURIComponent(base + (market === 'spot' ? '/' : '_') + 'USDT')}`;
const tools = (page: Page) => page.getByRole('button', { name: '繪圖工具', exact: true });
const chart = (page: Page) => page.locator('.mexc-market-chart .drawable-candles');

async function mockMarket(page: Page, mode: TestStorageMode, user = DEVICE_USER_ID) {
  // Simulated accounts & generated candles only. No requests to a real account or exchange.
  await page.route(/^https:\/\//, route => route.abort());
  await installLineAccount(page, user);
  await mockSite(page);
  await page.route('**/functions/v1/user-settings', route => route.request().postDataJSON().action === 'access.get'
    ? route.fulfill({ json: accessEnvelope(user, mode) })
    : route.fulfill({ status: 403, json: { ok: false } }));
  const saves: { symbol: string; drawings: Drawing[] }[] = [];
  await page.route('**/functions/v1/chart-drawings', route => {
    expect(mode).toBe('cloud');
    const body = route.request().postDataJSON();
    if (body.action === 'atlas.list') return route.fulfill({ json: { ok: true, records: [] } });
    expect(body.action).toBe('atlas.save');
    saves.push({ symbol: body.symbol, drawings: body.drawings });
    return route.fulfill({ json: { ok: true, updatedAt: body.updatedAt } });
  });
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.has('mexcMarket'), route => {
    const params = new URL(route.request().url()).searchParams;
    const time = Array.from({ length: 100 }, (_, i) => 1772323200 + i * 86400);
    const price = params.get('mexcPair')?.startsWith('MICRO') ? 1e-10 : 10;
    const open = time.map((_, i) => price * (10 + (i % 7))), high = open.map(v => v + price * 2);
    const low = open.map(v => v - price), close = open.map(v => v + price), vol = time.map(() => 25);
    return route.fulfill({ json: params.get('mexcMarket') === 'spot'
      ? time.map((t, i) => [t * 1000, open[i], high[i], low[i], close[i], vol[i]])
      : { success: true, code: 0, data: { time, open, high, low, close, vol } } });
  });
  return saves;
}

async function ready(page: Page) {
  await expect(page.getByRole('img', { name: /MEXC .*日 K 線圖/ })).toBeVisible();
  await expect(tools(page)).toBeVisible();
  await expect(chart(page).locator('.candle-ohlc')).toContainText('O ');
  return (await chart(page).getAttribute('data-drawing-symbol'))!;
}

async function records(page: Page, symbol: string, user = DEVICE_USER_ID): Promise<Drawing[]> {
  return page.evaluate(async ({ database, symbol }) => {
    const db = await new Promise<IDBDatabase>((ok, fail) => {
      const req = indexedDB.open(database); req.onsuccess = () => ok(req.result); req.onerror = () => fail(req.error);
    });
    try {
      return await new Promise<Drawing[]>((ok, fail) => {
        const req = db.transaction('symbols').objectStore('symbols').get(symbol);
        req.onsuccess = () => ok(req.result?.drawings ?? []); req.onerror = () => fail(req.error);
      });
    } finally { db.close(); }
  }, { database: accountDatabase(user), symbol });
}

async function point(page: Page, x: number, y: number) {
  const plot = chart(page).getByRole('img', { name: /MEXC .*日 K 線圖/ });
  await plot.scrollIntoViewIfNeeded();
  await settleLayout(page);
  const box = (await plot.boundingBox())!;
  return { x: box.x + box.width * x, y: box.y + box.height * y };
}

async function place(page: Page, type: 'horizontal' | 'trend' | 'rectangle') {
  await tools(page).click();
  await page.getByRole('dialog', { name: '繪圖工具' }).getByRole('button', { name: ({ horizontal: '水平線', trend: '趨勢線', rectangle: '矩形' })[type], exact: true }).click();
  const anchors = type === 'horizontal' ? [[.40, .40]] : [[.25, .35], [.55, .6]];
  for (const [x, y] of anchors) {
    const p = await point(page, x!, y!);
    if (await page.evaluate(() => navigator.maxTouchPoints > 0)) await page.touchscreen.tap(p.x, p.y);
    else await page.mouse.click(p.x, p.y);
  }
  await expect(tools(page)).toHaveAttribute('data-active-tool', 'select');
}

test('[mexc-chart] crypto drawings use ordinary chart gestures, persist only in their market, pair and account', async ({ page, context }) => {
  await mockMarket(page, 'device');
  await page.goto(path());
  const spot = await ready(page);
  await tools(page).click();
  const magnet = chart(page).getByRole('button', { name: '磁吸' });
  if ((await magnet.getAttribute('aria-pressed')) === 'true') await magnet.click();
  else await page.getByRole('button', { name: '關閉繪圖工具' }).click();
  await place(page, 'horizontal');
  await expect.poll(async () => (await records(page, spot)).map(d => d.type)).toEqual(['horizontal']);
  const first = (await records(page, spot))[0]!;
  const start = await point(page, .4, .4), end = await point(page, .4, .48);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(end.x, end.y, { steps: 6 });
  await page.mouse.up();
  await expect.poll(async () => (await records(page, spot))[0]!.points[0]!.price).not.toBe(first.points[0]!.price);
  await place(page, 'trend');
  await place(page, 'rectangle');
  await expect.poll(async () => (await records(page, spot)).map(d => d.type)).toEqual(['horizontal', 'trend', 'rectangle']);
  await chart(page).getByRole('button', { name: '鎖定', exact: true }).click();
  await expect(chart(page).getByRole('button', { name: '刪除畫線' })).toBeDisabled();
  await chart(page).getByRole('button', { name: '解鎖', exact: true }).click();
  await chart(page).getByRole('button', { name: '刪除畫線' }).click();
  await expect.poll(async () => (await records(page, spot)).length).toBe(2);
  await tools(page).click();
  await chart(page).getByRole('button', { name: '復原畫線' }).click();
  await expect.poll(async () => (await records(page, spot)).length).toBe(3);
  await page.reload();
  await ready(page);
  const saved = await records(page, spot);
  expect(saved.map(d => d.type)).toEqual(['horizontal', 'trend', 'rectangle']);
  expect(saved.every(d => d.symbol === spot && d.scope.timeframes[0] === '1D')).toBe(true);
  await page.goto(path('futures'));
  const futures = await ready(page);
  expect(futures).not.toBe(spot);
  await place(page, 'horizontal');
  await expect.poll(async () => (await records(page, futures)).length).toBe(1);
  await page.goto(path('spot', 'MICRO'));
  const micro = await ready(page);
  expect(new Set([micro, spot, futures]).size).toBe(3);
  expect(await records(page, micro)).toEqual([]);
  await expect(chart(page).locator('.candle-ohlc')).toContainText('0.0000000011');
  expect(await records(page, spot)).toEqual(saved);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);

  const next = await context.newPage();
  await mockMarket(next, 'device', SECOND_USER_ID);
  await next.goto(path());
  expect(await ready(next)).toBe(spot);
  expect(await records(next, spot, SECOND_USER_ID)).toEqual([]);
  await next.close();
});

test('[mexc-chart] no-grant drawings stay temporary; cloud saves use an isolated, valid drawing identity', async ({ page, context }) => {
  await mockMarket(page, 'none');
  await page.goto(path());
  await ready(page);
  await place(page, 'horizontal');
  await expect(chart(page)).toContainText('僅本次瀏覽暫存');
  await page.reload();
  await ready(page);
  await tools(page).click();
  await expect(chart(page).getByRole('button', { name: '復原畫線' })).toBeDisabled();
  await page.getByRole('button', { name: '關閉繪圖工具' }).click();
  expect(await page.evaluate(async () => (await indexedDB.databases()).map(db => db.name)))
    .not.toContain(accountDatabase(DEVICE_USER_ID, 'none'));

  const next = await context.newPage();
  const saves = await mockMarket(next, 'cloud');
  await next.goto(path('futures'));
  const symbol = await ready(next);
  await place(next, 'rectangle');
  await expect.poll(() => saves.length).toBe(1);
  expect(symbol).toMatch(/^\^R[A-Z0-9]{1,13}$/);
  expect(saves[0]!.symbol).toBe(symbol);
  expect(saves[0]!.drawings).toMatchObject([{ symbol, type: 'rectangle', scope: { timeframes: ['1D'] } }]);
  await next.close();
});

test('[mexc-chart] signed-out visitors cannot load or draw MEXC candles', async ({ page }) => {
  await page.route(/^https:\/\//, route => route.abort());
  await mockSite(page);
  const requests: string[] = [];
  page.on('request', req => {
    if (new URL(req.url()).searchParams.has('mexcMarket') || req.url().includes('/chart-drawings')) requests.push(req.url());
  });
  await page.goto(path());
  await expect(page.locator('.mexc-market-chart')).toContainText(/登入(?: LINE )?後可查看/);
  await expect(tools(page)).toHaveCount(0);
  expect(requests).toEqual([]);
});

test('[mexc-chart] chart workspace fits the viewport and keeps the UTC pair and drawings when focusing the chart', async ({ page }, info) => {
  await mockMarket(page, 'device');
  await page.goto(path('futures'));
  const symbol = await ready(page), workspace = chart(page), toolbar = workspace.locator('.chart-toolbar');
  const plot = workspace.getByRole('img', { name: 'BTC_USDT MEXC 合約日 K 線圖' });
  await expect(workspace).toHaveAttribute('data-session-calendar', 'continuous-utc');
  await expect(workspace.getByRole('heading', { name: 'BTC_USDT' })).toBeVisible();
  await expect(workspace.locator('.ws-header .mexc-market-source')).toContainText('MEXC 合約公開 API · 日 K（UTC；台北 08:00 換日）');
  await expect(toolbar.getByText('1D', { exact: true })).toBeVisible();
  await expect(workspace.getByRole('button', { name: /本益比|盤前盤後/ })).toHaveCount(0);
  await settleLayout(page);
  const box = (await plot.boundingBox())!;
  const viewport = page.viewportSize()!;
  expect(box.height).toBeGreaterThan(viewport.height * .4);
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width + 1);
  expect(box.y + box.height).toBeLessThanOrEqual(viewport.height + 1);
  const toolRect = (await tools(page).boundingBox())!;
  expect(toolRect.y + toolRect.height).toBeLessThanOrEqual(viewport.height + 1);
  if (info.project.name === 'iphone-webkit' && viewport.width === 390)
    await page.screenshot({ scale: 'css', path: info.outputPath('mexc-chart-workspace-390.png') });
  await toolbar.getByRole('button', { name: '全螢幕圖表' }).click();
  await expect(workspace).toHaveClass(/chart-focus/);
  await expect(plot).toBeVisible();
  expect((await plot.boundingBox())!.height).toBeGreaterThan(box.height);
  await tools(page).click();
  await expect(page.getByRole('dialog', { name: '繪圖工具' })).toBeVisible();
  await page.getByRole('button', { name: '關閉繪圖工具' }).click();
  await workspace.getByRole('button', { name: '離開全螢幕' }).click();
  await expect(workspace).not.toHaveClass(/chart-focus/);
  await expect(workspace).toHaveAttribute('data-drawing-symbol', symbol);
  await expect(page).toHaveURL(/page=mexc&market=futures&pair=BTC_USDT/);
});
