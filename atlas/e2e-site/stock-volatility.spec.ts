import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { dailyBars, mockSite, yahooChart, NO_LIVE_QUOTES, isPriceChartRequest } from './mocks';
import { closeStockMenu, openStockMenu } from '../e2e/site-helpers';

// Deliberately simple synthetic prices: 20 TRs of 4, then one overnight gap with TR=12.
function fixture(symbol: string, count = 22) {
  const payload = yahooChart(symbol, '1d');
  const result = payload.chart.result[0];
  const times = dailyBars(symbol, count).map((bar) => bar.time);
  const series = result.indicators.quote[0];
  result.timestamp = times;
  series.open = times.map(() => 100);
  series.high = times.map(() => 102);
  series.low = times.map(() => 98);
  series.close = times.map(() => 100);
  series.volume = times.map(() => 1000);
  if (count === 22) {
    series.open[21] = 110;
    series.high[21] = 112;
    series.low[21] = 108;
    series.close[21] = 110;
  }
  // Current quote intentionally differs from the last complete daily close.
  result.meta.regularMarketPrice = 999;
  return payload;
}

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

test('daily volatility and independent volume analysis stay beside recommendations without following quote or chart timeframe', async ({ page }, testInfo) => {
  await mockSite(page);
  const intervals: string[] = [];
  await page.route(isPriceChartRequest, (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.has('quotes')) return route.fulfill({ json: NO_LIVE_QUOTES });
    const symbol = url.searchParams.get('symbol')!;
    const interval = url.searchParams.get('interval')!;
    intervals.push(interval);
    return route.fulfill({
      json: interval === '1d' ? fixture(symbol) : yahooChart(symbol, interval),
    });
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1W');
  const stats = page.getByTestId('stock-volatility');
  await expect(stats.locator('[data-volatility-value]')).toHaveText(['4.00%', '4.00%']);
  await openStockMenu(page);
  await expect(stats.getByTestId('volatility-toggle')).toHaveAccessibleName('波動率');
  await stats.getByTestId('volatility-toggle').click();
  await expect(stats.getByRole('region', { name: '波動率', exact: true })).toBeVisible();
  await expect(stats).toContainText('2026-10-08');
  expect(intervals).toContain('1d');
  expect(intervals).toContain('1wk');
  await settleLayout(page);
  const geometry = await page.evaluate(() => {
    const tools = document.querySelector('[data-testid="volatility-toggle"]')!.getBoundingClientRect();
    const tabs = document.querySelector('[data-testid="ma-recommendation-toggle"]')!.getBoundingClientRect();
    return {
      analysis: document.querySelector('[data-testid="stock-tab-analysis"]')!.getBoundingClientRect().top,
      volatility: document.querySelector('[data-testid="stock-volatility"]')!.getBoundingClientRect().top,
      tabsOverlap: Math.max(0, Math.min(tools.right, tabs.right) - Math.max(tools.left, tabs.left)) *
        Math.max(0, Math.min(tools.bottom, tabs.bottom) - Math.max(tools.top, tabs.top)),
      overflow: document.scrollingElement!.scrollWidth - innerWidth,
    };
  });
  // Desktop: volatility sits in the tab row beside 建議均線. Phone/tablet: both are rows of the 更多 (⋯) menu.
  if (await page.getByTestId('stock-more-toggle').isVisible()) {
    await expect(page.locator('.ws-more-list').getByTestId('volatility-toggle')).toBeVisible();
    await expect(page.locator('.ws-more-list').getByTestId('ma-recommendation-toggle')).toBeVisible();
  } else expect(Math.abs(geometry.volatility - geometry.analysis)).toBeLessThanOrEqual(12);
  expect(geometry.tabsOverlap).toBe(0);
  expect(geometry.overflow).toBeLessThanOrEqual(0);
  await closeStockMenu(page);
  // 分析 opens 價量 analysis directly; recommendations remain a separate header menu.
  await page.getByTestId('stock-tab-analysis').click();
  await expect(page.getByRole('region', { name: '價量', exact: true })).toBeVisible();
  await expect(page.getByTestId('stock-tab-volume')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('region', { name: '價量', exact: true }).getByTestId('ma-recommendation')).toHaveCount(0);
  await openStockMenu(page);
  await page.getByTestId('ma-recommendation-toggle').click();
  await page.getByRole('region', { name: '建議均線', exact: true }).getByText('日 K 建議與監控參數', { exact: true }).click();
  await expect(page.getByTestId('ma-recommendation')).toBeVisible();
  await page.getByTestId('ma-recommendation-toggle').click();
  await expect(page.getByTestId('chart')).toBeHidden();
  // The volatility controls stay in the header and usable from every view.
  await expect(stats).toBeVisible();
  await closeStockMenu(page);
  const chartTab = page.getByTestId('stock-tab-chart');
  if (testInfo.project.name === 'desktop-chromium') {
    await settleLayout(page);
    const overlap = await chartTab.evaluate(tab => {
      const help = document.querySelector('[data-testid="valuation-help-toggle"]')!.getBoundingClientRect();
      const b = tab.getBoundingClientRect();
      return Math.max(0, Math.min(b.right, help.right) - Math.max(b.left, help.left))
        * Math.max(0, Math.min(b.bottom, help.bottom) - Math.max(b.top, help.top));
    });
    expect(overlap).toBe(0);
  }
  await chartTab.click();
  await expect(page.getByRole('region', { name: '價量', exact: true })).toBeHidden();
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(stats.locator('[data-volatility-value]')).toHaveText(['4.00%', '4.00%']);
  await openStockMenu(page);
  await stats.getByTestId('volatility-toggle').click();
  const popup = stats.getByRole('region', { name: '波動率', exact: true });
  await popup.getByText('ATR（20）% 計算說明', { exact: true }).click();
  await expect(popup).toContainText('ATR 原值 4.40，基準收盤 110.00');
  await popup.getByText('20 日平均日內振幅 計算說明', { exact: true }).click();
  await expect(popup).toContainText('不含隔夜跳空');
  await page.keyboard.press('Escape');
  // Keyboard focus moving to a sibling dismisses the previous popup.
  await openStockMenu(page);
  await stats.getByTestId('volatility-toggle').focus();
  await page.keyboard.press('Enter');
  await expect(stats.getByTestId('volatility-toggle')).toHaveAttribute('aria-expanded', 'true');
  await page.getByTestId('source-info-toggle').focus();
  await page.keyboard.press('Enter');
  await expect(page.getByTestId('source-info-toggle')).toHaveAttribute('aria-expanded', 'true');
  await expect(stats.getByTestId('volatility-toggle')).toHaveAttribute('aria-expanded', 'false');
  await page.keyboard.press('Escape');
  await page.screenshot({ path: testInfo.outputPath('volatility-header.png') });
});

test('switching symbols clears old values; short history shows no invented volatility', async ({ page }) => {
  await mockSite(page);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(isPriceChartRequest, async (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.has('quotes')) return route.fulfill({ json: NO_LIVE_QUOTES });
    const symbol = url.searchParams.get('symbol')!;
    if (symbol === 'NVDA') await gate;
    await route.fulfill({
      json: fixture(symbol, symbol === 'NVDA' ? 20 : 22),
    });
  });
  const [privateFlow] = await Promise.all([
    page.waitForResponse('**/market-chart?listedFlow=2330.TW'), page.goto('./?page=chart&symbol=2330.TW&tf=1D'),
  ]);
  expect(privateFlow.status()).toBe(403); // The Yahoo volatility fixture did not answer this request.
  await expect(page.getByTestId('stock-volatility').locator('[data-volatility-value]')).toHaveText(['4.00%', '4.00%']);
  await page.getByRole('button', { name: /切換股票（目前/ }).click();
  const input = page.getByRole('dialog', { name: '搜尋股票' }).getByRole('combobox', { name: '搜尋股票' });
  await input.fill('NVDA');
  await input.press('Enter');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  const stats = page.getByTestId('stock-volatility');
  await expect(stats.locator('[data-volatility-value]')).toHaveText(['—', '—']);
  await expect(stats).toHaveAttribute('aria-busy', 'true');
  release();
  await expect(stats).toHaveAttribute('aria-busy', 'false');
  await expect(stats).toContainText('至少需 21 根完整日線');
  await expect(stats.locator('[data-volatility-value]')).toHaveText(['—', '—']);
});

test('daily request failure leaves the weekly chart usable and shows unavailable values', async ({ page }) => {
  await mockSite(page);
  await page.route(isPriceChartRequest, (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.has('quotes')) return route.fulfill({ json: NO_LIVE_QUOTES });
    return url.searchParams.get('interval') === '1d'
      ? route.fulfill({ status: 502, json: { error: 'offline' } })
      : route.fulfill({
          json: yahooChart(url.searchParams.get('symbol')!, '1wk'),
        });
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1W');
  const stats = page.getByTestId('stock-volatility');
  await expect(stats).toContainText('日線暫時無法取得');
  await expect(stats.locator('[data-volatility-value]')).toHaveText(['—', '—']);
  await expect(page.getByRole('button', { name: '週期 1W', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.tv-lightweight-charts canvas').first()).toBeVisible();
});
