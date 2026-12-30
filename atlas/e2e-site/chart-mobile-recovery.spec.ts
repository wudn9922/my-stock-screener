import { inspectCandle } from '../e2e-support/inspect-candle';
import { settleLayout } from './layout';
import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { openPanel, openStockMenu, searchSymbol } from '../e2e/site-helpers';
import { archives } from './archive-fixture';
import { mockSite } from './mocks';

test.use({ screenshot: 'off' });

async function signedOutChart(page: Page, symbols = ['2330.TW']) {
  const requests: string[] = [];
  page.on('request', request => {
    if (request.url().includes('/functions/v1/market-chart')) requests.push(request.url());
  });
  await mockSite(page);
  await archives(page, symbols);
  return requests;
}

const horizontalOverflow = (page: Page) => page.evaluate(() => {
  const main = document.getElementById('main')!;
  return Math.max(document.scrollingElement!.scrollWidth - innerWidth, main.scrollWidth - main.clientWidth);
});

test('340px search opens 台積電 with one selection and reaches the 5m login prompt', async ({ page, isMobile }) => {
  await page.setViewportSize({ width: 340, height: 740 });
  const requests = await signedOutChart(page);
  await page.goto('./?page=watchlist');
  const search = page.locator('.site-topbar').getByRole('button', { name: '搜尋股票', exact: true });
  if (isMobile) await search.tap();
  else await search.click();
  const dialog = page.getByRole('dialog', { name: '搜尋股票' });
  await dialog.getByRole('combobox', { name: '搜尋股票' }).fill('台積電');
  const result = dialog.getByRole('option', { name: /2330.*台積電/ });
  if (isMobile) await result.tap();
  else await result.click();
  await expect(page).toHaveURL(/page=chart&symbol=2330\.TW&tf=1D$/);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  const period = page.getByRole('button', { name: '週期 5m', exact: true });
  if (isMobile) await period.tap();
  else await period.click();
  await expect(page).toHaveURL(/page=chart&symbol=2330\.TW&tf=5m$/);
  await expect(page.locator('.market-login-overlay')).toContainText('此週期需登入');
  expect(requests).toEqual([]);
});

test('guest NVDA intraday legend stops claiming to load and daily prices return', async ({ page }) => {
  const requests = await signedOutChart(page, ['NVDA']);
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  const legend = page.getByRole('group', { name: 'NVDA 圖例', exact: true });
  const prices = legend.getByTestId('ohlc-header');
  await inspectCandle(page);
  await expect(prices).toBeVisible();
  await expect(prices).toContainText('O ');

  const gate = page.locator('.market-login-overlay');
  for (const timeframe of ['5m', '1H']) {
    await page.getByRole('button', { name: `週期 ${timeframe}`, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`tf=${timeframe}$`));
    await expect(gate.getByRole('group', { name: '此週期需登入', exact: true })).toContainText(`${timeframe} 需登入`);
    await expect(gate.getByRole('button', { name: '使用 LINE 登入', exact: true })).toBeVisible();
    await expect(prices).toBeHidden();
    await expect(legend.getByTestId('chart-data-state')).toHaveCount(0);
  }

  await gate.getByRole('button', { name: '改看日 K', exact: true }).click();
  await expect(page).toHaveURL(/tf=1D$/);
  await expect(gate).toHaveCount(0);
  await inspectCandle(page);
  await expect(prices).toBeVisible();
  await expect(prices).toContainText('O ');
  expect(requests).toEqual([]);
});

test('a slow timeframe lookup cannot restore the previous stock after a search', async ({ page }) => {
  await mockSite(page);
  await archives(page, ['AAPL', 'NVDA']);
  const index = '**/report/series/index.json';
  let releaseIndex!: () => void;
  const pendingIndex = new Promise<void>(resolve => { releaseIndex = resolve; });
  await page.route(index, async route => {
    await pendingIndex;
    await route.fulfill({ json: { symbols: [] } });
  });
  const indexRequested = page.waitForRequest(index);
  try {
    await page.goto('./?page=chart&symbol=AAPL&tf=1M');
    await indexRequested;
    await searchSymbol(page, 'NVDA');
    await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
    await expect(page).toHaveURL(/symbol=NVDA&tf=1D$/);
    const indexLoaded = page.waitForResponse(index);
    const reverted = page.waitForURL(/symbol=AAPL&tf=1M$/, { timeout: 1000 }).then(
      () => true,
      (error: Error) => { if (error.name === 'TimeoutError') return false; throw error; },
    );
    releaseIndex();
    await (await indexLoaded).finished();
    expect(await reverted).toBe(false);
    await expect(page).toHaveURL(/symbol=NVDA&tf=1D$/);
    await expect(page.getByTestId('source-label')).toContainText('GitHub 永久封存');
    await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  } finally {
    releaseIndex();
  }
});

for (const height of [740, 400, 234]) test(`signed-out 340x${height} intraday chart recovers to daily with one click`, async ({ page, isMobile }, info) => {
  await page.setViewportSize({ width: 340, height });
  const requests = await signedOutChart(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=5m');
  const overlay = page.locator('.market-login-overlay');
  await expect(overlay).toContainText('此週期需登入');
  await expect(overlay).not.toContainText('公開資料庫未收錄此股票');
  const recovery = overlay.getByRole('button', { name: '改看日 K', exact: true });
  // Short windows may scroll the explanatory panel; its action must remain reachable.
  if (height < 500) await recovery.scrollIntoViewIfNeeded();
  await expect(recovery).toBeInViewport({ ratio: 1 });
  await settleLayout(page);
  expect(await recovery.evaluate(button => {
    const box = button.getBoundingClientRect();
    const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
    return hit === button || button.contains(hit);
  })).toBe(true);
  // No forced event or second activation: one ordinary click/tap must recover.
  if (isMobile) await recovery.tap();
  else await recovery.click();
  await expect(page).toHaveURL(/page=chart&symbol=2330\.TW&tf=1D$/);
  await expect(page.getByRole('button', { name: '週期 1D', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.getByTestId('source-label')).toContainText('GitHub 永久封存');
  await expect(overlay).toHaveCount(0);
  await page.reload();
  await expect(page).toHaveURL(/tf=1D$/);
  await expect(page.getByRole('button', { name: '週期 1D', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  expect(requests).toEqual([]);
  if (height === 740 && info.project.name === 'desktop-chromium') {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('./?page=chart&symbol=2330.TW&tf=5m');
    await expect(overlay).toContainText('此週期需登入');
    await expect(page.getByRole('button', { name: '週期 1M', exact: true })).toBeInViewport({ ratio: 1 });
    await page.screenshot({ path: info.outputPath('chart-mobile-recovery-390.png') });
  }
});

test('340px keeps daily weekly and monthly buttons in view without scrolling', async ({ page }) => {
  await page.setViewportSize({ width: 340, height: 740 });
  await signedOutChart(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  const periods = page.getByRole('group', { name: 'K 線週期', exact: true });
  // Visibility alone ignores overflow clipping; assert the whole button is on screen
  // before click() can helpfully scroll it into view.
  for (const timeframe of ['1D', '1W', '1M']) {
    await expect(periods.getByRole('button', { name: `週期 ${timeframe}`, exact: true })).toBeInViewport({ ratio: 1 });
  }
  await expect(page.locator('.timeframe-scroll-hint')).toBeVisible();
  for (const timeframe of ['1W', '1M', '1D']) {
    const button = periods.getByRole('button', { name: `週期 ${timeframe}`, exact: true });
    await button.click();
    await expect(page).toHaveURL(new RegExp(`tf=${timeframe}$`));
    await expect(button).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    await expect(page.locator('.market-login-overlay, .chart-loading.error')).toHaveCount(0);
    for (const publicTimeframe of ['1D', '1W', '1M']) {
      await expect(periods.getByRole('button', { name: `週期 ${publicTimeframe}`, exact: true })).toBeInViewport({ ratio: 1 });
    }
  }
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0);
});

test('tablet widths expose one-click chart fullscreen and a working exit', async ({ page, isMobile }) => {
  await signedOutChart(page);
  const widths = isMobile ? [779, 1090] : [779, 909, 1090, 1239];
  for (const width of widths) {
    await page.setViewportSize({ width, height: width < 1000 ? 1100 : 820 });
    await page.goto('./?page=chart&symbol=2330.TW&tf=1W');
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    const toolbar = page.locator('.chart-toolbar');
    const enter = toolbar.getByRole('button', { name: '全螢幕圖表', exact: true });
    await expect(enter).toBeInViewport({ ratio: 1 });
    const chart = page.getByTestId('chart');
    await settleLayout(page);
    const initial = (await chart.boundingBox())!;
    const host = await chart.elementHandle();
    if (isMobile) await enter.tap();
    else await enter.click();
    await expect(page.locator('.app-shell')).toHaveClass(/chart-focus/);
    const exit = toolbar.getByRole('button', { name: '離開全螢幕', exact: true });
    await expect(exit).toBeInViewport({ ratio: 1 });
    await settleLayout(page);
    await expect.poll(async () => (await chart.boundingBox())!.height).toBeGreaterThan(initial.height);
    if (isMobile) await exit.tap();
    else await exit.click();
    await expect(page.locator('.app-shell')).not.toHaveClass(/chart-focus/);
    await expect(enter).toBeInViewport({ ratio: 1 });
    await settleLayout(page);
    await expect.poll(async () => Math.abs((await chart.boundingBox())!.height - initial.height)).toBeLessThanOrEqual(2);
    expect(await host!.evaluate(element => element === document.querySelector('[data-testid="chart"]'))).toBe(true);
    await expect(page).toHaveURL(/symbol=2330\.TW&tf=1W$/);
    expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0);
  }
});

for (const width of [375, 390]) {
  test(`${width}px: full screen is one tap from the chart and its exit is never covered`, async ({ page, isMobile }, info) => {
    test.skip(!isMobile, 'touch layout only');
    // iPhone Safari has no element full screen: the chart covers the page instead.
    await page.addInitScript(() => Object.defineProperty(document, 'fullscreenEnabled', { get: () => false }));
    await page.setViewportSize({ width, height: 812 });
    await signedOutChart(page);
    await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    await settleLayout(page);
    const toolbar = page.locator('.chart-toolbar');
    // Each control is whole and is what a finger at its centre would actually press.
    const reachable = async (names: string[]) => {
      for (const name of names) {
        const button = toolbar.getByRole('button', { name, exact: true });
        await expect(button, name).toBeInViewport({ ratio: 1 });
        await expect.poll(() => button.evaluate(node => {
          const box = node.getBoundingClientRect();
          return node.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2));
        }), name).toBe(true);
      }
    };
    await reachable(['週期 1D', '週期 1W', '週期 1M', '週期 5m', '跳到日期', '管理指標', '繪圖工具', '全螢幕圖表']);
    await toolbar.getByRole('button', { name: '全螢幕圖表', exact: true }).tap();
    await expect(page.locator('.app-shell')).toHaveClass(/chart-focus/);
    await settleLayout(page);
    await reachable(['管理指標', '繪圖工具', '離開全螢幕']);
    await page.screenshot({ path: info.outputPath(`pwa-fullscreen-${width}.png`) });
    await toolbar.getByRole('button', { name: '離開全螢幕', exact: true }).tap();
    await expect(page.locator('.app-shell')).not.toHaveClass(/chart-focus/);
    await expect(page.locator('.site-tabbar')).toBeInViewport();
    // Away from the latest candle the return button joins them without pushing any off.
    await toolbar.getByRole('button', { name: '跳到日期', exact: true }).tap();
    const dialog = page.getByRole('dialog', { name: '跳到日期' });
    await dialog.getByLabel('圖表日期').fill('2025-08-12');
    await dialog.getByRole('button', { name: '前往日期' }).tap();
    await expect(dialog).toHaveCount(0);
    await settleLayout(page);
    await reachable(['回到最新 K 棒', '管理指標', '繪圖工具', '全螢幕圖表']);
    await toolbar.getByRole('button', { name: '回到最新 K 棒', exact: true }).tap();
    await expect(toolbar.getByRole('button', { name: '回到最新 K 棒', exact: true })).toBeHidden();
    expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0);
  });
}

test('340px quarterly statements and cash flow explain horizontal scrolling and keep row labels fixed', async ({ page }) => {
  await page.setViewportSize({ width: 340, height: 740 });
  await mockSite(page);
  const body = readFileSync(new URL('../tests/fixtures/financials/tsmc-twd.json', import.meta.url), 'utf8');
  await page.route('**/my-stock-screener/report/financials/2330.TW.json', route =>
    route.fulfill({ contentType: 'application/json', body }));
  await page.goto('./?page=financials&symbol=2330.TW&p=q');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格', exact: true }).click();
  const table = page.locator('.fin-table');
  const scroller = page.locator('.fin-table-scroll');
  const hint = page.locator('.fin-table-scroll-hint');
  for (const statement of ['損益表', '資產負債', '現金流']) {
    await page.getByRole('group', { name: '報表', exact: true }).getByRole('button', { name: statement, exact: true }).click();
    await expect(hint).toContainText('左右滑動查看其他季度');
    // Scrolling "if needed" stops at a whole pixel: a hint 0.33 px below the edge would stay there and measure 0.990.
    await hint.evaluate(element => element.scrollIntoView({ block: 'center' }));
    await expect(hint).toBeInViewport({ ratio: 1 });
    await expect(scroller).toHaveAttribute('aria-describedby', (await hint.getAttribute('id'))!);
    await expect(table.locator('thead th').nth(1)).toContainText('Q');
    if (statement === '現金流') await expect(table.getByRole('rowheader', { name: /營業現金流/ })).toBeVisible();
    const firstLabel = table.locator('tbody th').first();
    await settleLayout(page);
    const before = (await firstLabel.boundingBox())!;
    const firstQuarter = table.locator('thead th').nth(1);
    const quarterBefore = (await firstQuarter.boundingBox())!.x;
    const widths = await scroller.evaluate(element => ({ content: element.scrollWidth, viewport: element.clientWidth }));
    expect(widths.content).toBeGreaterThan(widths.viewport);
    // Tests container scrolling and sticky labels, not physical touch gestures.
    await scroller.evaluate(element => { element.scrollLeft = 240; });
    await expect.poll(() => scroller.evaluate(element => element.scrollLeft)).toBeGreaterThan(100);
    await settleLayout(page);
    expect((await firstLabel.boundingBox())!.x).toBeCloseTo(before.x, 0);
    expect((await firstQuarter.boundingBox())!.x).toBeLessThan(quarterBefore - 100);
    expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0);
    await scroller.evaluate(element => { element.scrollLeft = 0; });
  }
  await page.getByRole('group', { name: '期間', exact: true }).getByRole('button', { name: '年度', exact: true }).click();
  await expect(hint).toContainText('左右滑動查看其他年度');
  await expect(table.locator('thead th').nth(1)).not.toContainText('Q');
});

test('chart drawing space has no candle prices or indicator values; leaving restores the latest bar', async ({ page }) => {
  await signedOutChart(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const legend = page.locator('.chart-overlay[aria-label="2330.TW 圖例"]');
  const prices = legend.getByTestId('ohlc-header');
  const ma = legend.locator('[data-default-indicator-id] [data-indicator-value]');
  const volume = legend.locator('[data-legacy-volume] [data-volume-value]');
  await expect(prices).toContainText('O ');
  await expect(ma).toHaveText(/\d/);
  await expect(volume).toHaveText(/\d/);
  const latest = await Promise.all([prices, ma, volume].map(item => item.textContent()));
  const plot = page.getByTestId('chart').locator('tr').first().locator('td').nth(1);
  await plot.scrollIntoViewIfNeeded();
  const box = (await plot.boundingBox())!;
  // The plot, excluding its price scale, ends in the workspace's future drawing area.
  const y = box.y + box.height * 0.7;
  await page.mouse.move(box.x + box.width * 0.45, y);
  await expect(prices).not.toHaveText(latest[0]!);
  await expect(prices).toContainText('O ');
  await expect(ma).toHaveText(/\d/);
  await expect(volume).toHaveText(/\d/);
  await page.mouse.move(box.x + box.width - 4, y);
  await expect(prices).toHaveText('此處無 K 棒');
  await expect(ma).toHaveText('N/A');
  await expect(volume).toHaveText('N/A');
  await expect(volume).not.toHaveAttribute('title', /./);
  await page.mouse.move(0, 0);
  await expect(prices).toHaveText(latest[0]!);
  await expect(ma).toHaveText(latest[1]!);
  await expect(volume).toHaveText(latest[2]!);
});

test('source details do not reuse the previous chart while the new instrument is loading', async ({ page }) => {
  await signedOutChart(page, ['AAPL', 'NVDA']);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('source-label')).toContainText('GitHub 永久封存');
  const index = '**/index/us/NVDA.json';
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route(index, async route => { await gate; await route.fallback(); });
  try {
    const requested = page.waitForRequest(index);
    await searchSymbol(page, 'NVDA');
    await requested;
    await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
    await openStockMenu(page);
    await page.getByTestId('source-info-toggle').click();
    await expect(page.getByText('載入此圖表的行情資料…')).toBeVisible();
    await expect(page.getByTestId('source-label')).toHaveCount(0);
    await expect(page.locator('.source-details [title*="GitHub 永久封存"]')).toHaveCount(0);
  } finally { release(); }
  await expect(page.getByTestId('source-label')).toContainText('GitHub 永久封存');
  await expect(page.getByText('載入此圖表的行情資料…')).toHaveCount(0);
});

test('[chart-resume] B17 IP1 an open tablet chart panel becomes the same desktop dock on rotation', async ({ page }, info) => {
  await page.setViewportSize({ width: 834, height: 1194 });
  await signedOutChart(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'alerts');
  const sheet = page.getByRole('dialog', { name: '價格提醒面板' });
  await expect(sheet).toBeVisible();
  const chart = await page.getByTestId('chart').elementHandle();
  await page.setViewportSize({ width: 1194, height: 834 });
  await settleLayout(page);
  await info.attach('landscape diagnosis', { body: JSON.stringify(await page.evaluate(() => ({
    sheet: !!document.querySelector('.sheet-backdrop'),
    panel: document.querySelector('.details-panel')?.getAttribute('aria-label') ?? null,
    inert: document.querySelector('.workspace')?.hasAttribute('inert') ?? null,
    chart: document.querySelector('[data-testid="chart"]')?.getBoundingClientRect().toJSON() ?? null,
  }))), contentType: 'application/json' });
  await expect(page.locator('.sheet-backdrop')).toHaveCount(0);
  await expect(page.getByRole('complementary', { name: '價格提醒', exact: true })).toBeVisible();
  await expect(page.getByTestId('chart')).toBeVisible();
  expect(await page.getByTestId('chart').evaluate(node => node.closest('[inert]'))).toBeNull();
  expect(await chart!.evaluate(node => node === document.querySelector('[data-testid="chart"]'))).toBe(true);
});

test('[chart-resume] B17 IP3 portrait tablet panel tabs never block the chart toolbar', async ({ page }, info) => {
  await page.setViewportSize({ width: 834, height: 1194 });
  await signedOutChart(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'watchlist');
  const sheet = page.getByRole('dialog', { name: /面板/ });
  await expect(sheet).toBeVisible();
  await settleLayout(page);
  const geometry = await sheet.evaluate(dialog => {
    const box = (node: Element) => node.getBoundingClientRect().toJSON();
    return { sheet: box(dialog), toolbar: box(document.querySelector('.chart-toolbar')!),
      tabs: [...dialog.querySelectorAll('[role=tab]')].map(box) };
  });
  await info.attach('portrait toolbar and tabs', { body: JSON.stringify(geometry), contentType: 'application/json' });
  expect(geometry.sheet.bottom).toBeLessThanOrEqual(geometry.toolbar.top + 1);
  for (const tab of geometry.tabs) {
    expect(tab.left).toBeGreaterThanOrEqual(geometry.sheet.left);
    expect(tab.right).toBeLessThanOrEqual(geometry.sheet.right + 1);
  }
  await sheet.getByRole('tab', { name: '價格提醒', exact: true }).click();
  await expect(sheet.getByRole('tab', { name: '價格提醒', exact: true })).toHaveAttribute('aria-selected', 'true');
});

test('[chart-resume] B17 IP4 the narrow desktop dock leaves all indicator values visible', async ({ page }, info) => {
  await page.setViewportSize({ width: 1194, height: 834 });
  await signedOutChart(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const legend = page.getByTestId('ohlc-header');
  await expect(legend).toContainText('O ');
  await openPanel(page, 'indicators');
  const panel = page.getByRole('complementary', { name: '指標', exact: true });
  for (const period of [11, 22, 44, 89]) {
    const row = panel.getByRole('spinbutton', { name: 'SMA 週期' });
    await row.fill(String(period));
    await panel.getByRole('button', { name: '新增 SMA', exact: true }).click();
  }
  const chips = page.locator('.chart-overlay .indicator-chips');
  await expect(chips).toContainText('SMA 89');
  await settleLayout(page);
  const overflow = await chips.evaluate(node => node.scrollWidth - node.clientWidth);
  await info.attach('landscape legend overflow', { body: String(overflow), contentType: 'text/plain' });
  expect(overflow).toBeLessThanOrEqual(1);
  await inspectCandle(page);
  await expect(legend).toBeVisible();
});
