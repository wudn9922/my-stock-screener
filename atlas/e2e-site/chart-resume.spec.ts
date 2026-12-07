import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { chooseDrawingTool, clickDrawingUtility } from '../e2e/drawing-picker-helper';
import { closePanel, openPanel, openStockMenu, searchSymbol } from '../e2e/site-helpers';
import { accountDatabase, mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { archives } from './archive-fixture';
import { buildReport, mockSite } from './mocks';

test.use({ screenshot: 'off' });

test('[chart-resume] guests have one main landmark even after leaving the mounted chart', async ({ page }) => {
  await mockSite(page);
  const expectSingleMain = async () => {
    await expect(page.locator('main')).toHaveCount(1);
    await expect(page.getByRole('main')).toHaveAttribute('id', 'main');
  };

  await page.goto('./?page=world&view=indices');
  await expect(page.getByRole('group', { name: '世界頁面' })).toBeVisible();
  await expectSingleMain();

  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
  const workspace = page.locator('.main-workspace');
  await expect(workspace).toBeVisible();
  await expectSingleMain();

  await page.getByRole('navigation', { name: '主要頁面' }).getByRole('button', { name: '市場', exact: true }).click();
  const sections = page.getByRole('navigation', { name: '市場分頁' });
  await sections.getByRole('link', { name: '全球', exact: true }).click();
  await page.getByRole('group', { name: '世界頁面' }).getByRole('button', { name: '指數', exact: true }).click();
  await expect(page).toHaveURL(/page=world&view=indices/);
  await expect(workspace).toHaveCount(1);
  await expect(workspace).toBeHidden();
  await expectSingleMain();

  await sections.getByRole('link', { name: '權證', exact: true }).click();
  await expect(page.getByRole('heading', { name: '權證查詢', exact: true })).toBeVisible();
  await expectSingleMain();
});

async function returnToPage(page: Page) {
  await page.evaluate(() => {
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('online'));
  });
}

test('[chart-resume] interrupted archive read recovers the same open weekly chart', async ({ page }) => {
  await mockSite(page);
  await archives(page, ['NVDA']);
  const index = '**/kline-archive/index/us/NVDA.json';
  let requests = 0;
  await page.route(index, async route => {
    if (++requests > 1) return route.fallback();
    // The application cancels its real archive fetch on pagehide.
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true })));
    await route.abort();
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1W');
  const retry = page.locator('.chart-loading').getByRole('button', { name: '重試', exact: true });
  await expect(retry).toBeVisible();
  const documentBefore = await page.evaluateHandle(() => document);
  await returnToPage(page);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(retry).toHaveCount(0);
  await expect(page).toHaveURL(/symbol=NVDA&tf=1W$/);
  expect(await documentBefore.evaluate(original => original === document)).toBe(true);
  expect(requests).toBe(2);
});

test('[chart-resume] persistent history failure remains manually retryable', async ({ page, context }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  let requests = 0;
  let fail = true;
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === 'NVDA' &&
    url.searchParams.get('interval') === '15m', route => {
    requests++;
    return fail ? route.fulfill({ status: 503, body: 'temporarily unavailable' }) : route.fallback();
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await chooseDrawingTool(page, '水平線');
  const chart = page.getByTestId('chart');
  await chart.scrollIntoViewIfNeeded();
  const box = (await chart.boundingBox())!;
  await page.mouse.move(box.x + box.width * .45, box.y + box.height * .4);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * .5, box.y + box.height * .42, { steps: 5 });
  await page.mouse.up();
  await expect(page.getByRole('toolbar', { name: '所選畫線操作' })).toBeVisible();
  await page.getByRole('button', { name: '取消選取', exact: true }).click();
  await page.getByRole('button', { name: '週期 15m', exact: true }).click();
  const retry = page.locator('.chart-loading').getByRole('button', { name: '重試', exact: true });
  await expect(retry).toBeVisible();
  const initial = requests;
  await context.setOffline(true);
  await context.setOffline(false);
  await expect.poll(() => requests).toBe(initial + 1);
  await expect(retry).toBeVisible();
  await returnToPage(page);
  fail = false;
  await retry.click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  expect(requests).toBe(initial + 2);
  await expect(page).toHaveURL(/symbol=NVDA&tf=15m$/);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openStockMenu(page);
  await expect(page.locator('.chart-status').filter({ visible: true })).toContainText('畫線 1 條');
});

test('[chart-resume] returning recovers a failed market card and keeps the healthy chart zoom', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page, { report: buildReport(3) });
  let endOutage!: () => void;
  const outage = new Promise<void>(resolve => { endOutage = resolve; });
  let requests = 0;
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === '^TWOII',
    async route => {
      if (++requests > 1) return route.fallback();
      await outage;
      await route.fulfill({ status: 503 });
    });
  await page.goto('./?page=markets&market=tw');
  const healthy = page.getByRole('article', { name: '台灣加權指數', exact: true });
  const failed = page.getByRole('article', { name: '台灣櫃買指數(OTC)', exact: true }).locator('.mini-chart');
  await healthy.getByRole('button', { name: '放大圖表' }).click();
  await expect(healthy.getByLabel('顯示 K 線根數')).toHaveText('87');
  const canvas = await healthy.locator('canvas').first().elementHandle();
  await failed.scrollIntoViewIfNeeded();
  await expect.poll(() => requests).toBe(1);
  // Some browsers deliver the old fetch rejection after the foreground event.
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  endOutage();
  await expect(failed).toHaveAttribute('data-status', 'ready');
  expect(await canvas!.evaluate(original => original.isConnected)).toBe(true);
  await expect(healthy.getByLabel('顯示 K 線根數')).toHaveText('87');
  expect(requests).toBe(2);
});

test('[chart-resume] a long market page recovers only visible cards with bounded parallel reads', async ({ page }) => {
  await mockMarketLogin(page);
  const report = buildReport(3);
  const market = (report.markets as { key: string; indices: { name: string; symbol: string }[] }[]).find(m => m.key === 'us')!;
  market.indices = Array.from({ length: 12 }, (_, i) => ({ ...market.indices[0]!, symbol: `TEST${i}`, name: `Index ${i}` }));
  await mockSite(page, { report });
  let recovering = false;
  let inFlight = 0;
  let peak = 0;
  const recovered: string[] = [];
  await page.route(url => url.pathname.endsWith('/market-chart') && !!url.searchParams.get('symbol')?.startsWith('TEST'),
    async route => {
      if (!recovering) return route.fulfill({ status: 503 });
      recovered.push(new URL(route.request().url()).searchParams.get('symbol')!);
      peak = Math.max(peak, ++inFlight);
      try {
        // Keep the reads overlapping so bursts of simultaneous retries are observable.
        await new Promise(resolve => setTimeout(resolve, 100));
        await route.fallback();
      } finally { inFlight--; }
    });
  await page.goto('./?page=markets&market=us');
  const cards = page.locator('.index-card .mini-chart');
  await expect(cards).toHaveCount(12);
  for (let i = 0; i < 12; i++) {
    await cards.nth(i).scrollIntoViewIfNeeded();
    await expect(cards.nth(i)).toHaveAttribute('data-status', 'error');
  }
  await expect(cards.first()).not.toBeInViewport();
  recovering = true;
  await returnToPage(page);
  await expect(cards.last()).toHaveAttribute('data-status', 'ready');
  expect(recovered).not.toContain('TEST0');
  await cards.first().scrollIntoViewIfNeeded();
  await expect(cards.first()).toHaveAttribute('data-status', 'ready');
  expect(recovered.filter(symbol => symbol === 'TEST0')).toHaveLength(1);
  expect(peak).toBeLessThanOrEqual(2);
});

test('[chart-resume] MA return overlay is off by default, inspectable and scoped to stock and interval', async ({ page, isMobile }) => {
  await mockSite(page);
  await archives(page, ['AAPL', 'NVDA']);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  const ohlc = page.getByTestId('ohlc-header');
  await expect(ohlc).toContainText('O ');
  const toggle = page.getByTestId('ma-return-toggle');
  const readout = page.getByTestId('ma-return-readout');
  await expect(readout).toBeHidden();
  await settleLayout(page);
  await expect.poll(() => readout.evaluate(el => el.getBoundingClientRect().height)).toBe(0);
  await openPanel(page, 'indicators');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(toggle).toHaveAccessibleName('穿越後收回距離');
  await expect(toggle).toHaveAccessibleDescription('已收盤 K 棒回原側才標記；非交易訊號。');
  const add = page.getByRole('button', { name: '新增 SMA', exact: true });
  for (const period of ['2', '3']) {
    await page.getByLabel('SMA 週期', { exact: true }).fill(period);
    await add.click();
  }
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 2', 'SMA 3']);
  const activate = async () => {
    await toggle.scrollIntoViewIfNeeded();
    await expect(toggle).toBeInViewport({ ratio: 1 });
    if (isMobile) await toggle.tap(); else await toggle.click();
  };
  await activate();
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await closePanel(page);
  await expect(readout).toContainText(/已完成 [1-9]\d* 次穿越後收回/);

  // Inspect real price-pane bars, not an injected readout or a simulated application callback.
  const plot = await page.getByTestId('chart').evaluate(el => {
    const canvas = Array.from(el.querySelectorAll('canvas')).find(c => c.clientWidth > 150 && c.clientHeight > 100);
    if (!canvas) throw new Error('Price plot missing');
    const { x, y, width, height } = canvas.getBoundingClientRect();
    return { x, y, width, height };
  });
  const detail = /SMA [23] CLOSE.*[+-]\d+\.\d{2}%/;
  for (let x = plot.x + 15; x < plot.x + plot.width * 0.68; x += Math.max(4, plot.width / 70)) {
    const y = plot.y + plot.height * 0.5;
    if (isMobile) await page.touchscreen.tap(x, y); else await page.mouse.move(x, y);
    await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    if (detail.test(await readout.textContent() ?? '')) break;
  }
  await expect(readout).toContainText(detail);
  await expect(readout).toContainText(/\d{4}\/\d{2}\/\d{2}/);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);

  await page.getByRole('button', { name: '週期 1W', exact: true }).click();
  await expect(readout).toBeHidden();
  await expect(ohlc).toContainText('O ');
  await openPanel(page, 'indicators');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await activate();
  await closePanel(page);
  await expect(readout).toContainText('已完成 0 次');
  await searchSymbol(page, 'NVDA');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(readout).toBeHidden();
  await expect(ohlc).toContainText('O ');
  await openPanel(page, 'indicators');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await activate();
  await closePanel(page);
  await expect(readout).toContainText('已完成 0 次');
  await openPanel(page, 'indicators');
  await activate();
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await closePanel(page);
  await expect(readout).toBeHidden();
  await settleLayout(page);
  await expect.poll(() => readout.evaluate(el => el.getBoundingClientRect().height)).toBe(0);
});

test('[chart-resume] browser Back leaves fullscreen and Forward restores the inline chart', async ({ page }) => {
  await page.route(url => url.hostname !== '127.0.0.1' && url.hostname !== 'localhost', route => route.abort());
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await page.goto('./?page=watchlist');
  await searchSymbol(page, '2330');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  const chartUrl = page.url();
  const toolbar = page.locator('.chart-toolbar');
  const enter = toolbar.getByRole('button', { name: '全螢幕圖表', exact: true });
  if (await enter.isVisible()) await enter.click();
  else {
    await openStockMenu(page);
    await page.getByRole('button', { name: '全螢幕圖表', exact: true }).click();
  }
  await expect(toolbar.getByRole('button', { name: '離開全螢幕', exact: true })).toBeVisible();

  await page.goBack();
  await expect(page).toHaveURL(/page=watchlist/);
  await expect.poll(() => page.evaluate(() => document.fullscreenElement == null)).toBe(true);
  await expect(page.getByRole('region', { name: '自選行情' })).toBeVisible();
  await page.goForward();
  await expect(page).toHaveURL(chartUrl);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.locator('.app-shell')).not.toHaveClass(/chart-focus/);
});

test('[chart-resume] inspecting history keeps the latest price line and can return without resetting zoom', async ({ page }, info) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  // Observe the real chart canvas rather than a second DOM copy of the line price.
  await page.addInitScript(() => {
    const original = CanvasRenderingContext2D.prototype.fillText;
    const labels = new Set<string>();
    Object.defineProperty(window, 'readChartLabels', { value: () => Array.from(labels) });
    CanvasRenderingContext2D.prototype.fillText = function(text, ...args: [number, number, number?]) {
      if (this.canvas.closest('.chart-host')) labels.add(text.trim());
      return original.call(this, text, ...args);
    };
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  const latest = page.getByRole('button', { name: '回到最新 K 棒' });
  await expect(latest).toBeHidden();
  // Read only this mock account's saved view. Deliberately choose a non-default zoom so resetView cannot pass.
  const savedView = () => page.evaluate(async database => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const open = indexedDB.open(database);
      open.onsuccess = () => resolve(open.result); open.onerror = () => reject(open.error);
    });
    try {
      return await new Promise<{ from: number; to: number; anchor?: unknown } | null>((resolve, reject) => {
        const read = db.transaction('symbols').objectStore('symbols').get('AAPL');
        read.onsuccess = () => resolve(read.result?.preferences.views['1D'] ?? null);
        read.onerror = () => reject(read.error);
      });
    } finally { db.close(); }
  }, accountDatabase());
  await clickDrawingUtility(page, '放大圖表');
  const chart = page.getByTestId('chart');
  await chart.scrollIntoViewIfNeeded();
  await settleLayout(page);
  const box = (await chart.boundingBox())!;
  const y = box.y + box.height * .45;
  await page.mouse.move(box.x + box.width * .12, y);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * .75, y, { steps: 10 });
  await page.mouse.up();
  await expect(latest).toBeVisible();
  await expect.poll(async () => !!(await savedView())?.anchor).toBe(true);
  const before = (await savedView())!;
  if (info.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    await info.attach('historical-view-390', { body: await page.screenshot(), contentType: 'image/png' });
  }
  await latest.click();
  await expect(latest).toBeHidden();
  await expect(chart).toBeFocused();
  await expect.poll(async () => (await savedView())?.to ?? 0).toBeGreaterThan(before.to);
  const after = (await savedView())!;
  expect(after.to - after.from).toBeCloseTo(before.to - before.from, 3);
  await expect.poll(() => page.evaluate(() =>
    (window as Window & { readChartLabels?: () => string[] }).readChartLabels?.().some(s => s.includes('最新 K 棒')))).toBe(true);
});
