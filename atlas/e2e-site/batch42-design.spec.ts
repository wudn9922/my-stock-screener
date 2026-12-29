import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { archives } from './archive-fixture';
import { mockSite, dailyBars } from './mocks';
import { settleLayout } from './layout';

async function openSearch(page: Page) {
  const bar = page.locator('.site-topbar');
  const mobile = bar.getByRole('button', { name: '搜尋股票', exact: true });
  const desktop = bar.getByRole('combobox', { name: '搜尋股票', exact: true });
  await expect(mobile.or(desktop)).toBeVisible();
  if (await mobile.isVisible()) {
    await mobile.click();
    return page.getByRole('dialog', { name: '搜尋股票' }).getByRole('combobox');
  }
  await desktop.click();
  return desktop;
}

test('guest opens a bare Taiwan link; the stock and exchange-name survive in one recent result', async ({ page, isMobile }, info) => {
  const width = isMobile ? 500 : 1440;
  await page.setViewportSize({ width, height: isMobile ? 900 : 960 });
  await page.clock.setFixedTime(new Date('2026-12-29T11:04:00Z'));
  await mockSite(page);
  await page.route('**/report/ipo-watch.json', r => r.fulfill({ status: 404 }));
  // Same deterministic OHLC, quote date and device on the comparison commits.
  const december = (symbol: string) => dailyBars(symbol).map(bar => ({ ...bar, time: bar.time + 77 * 86400 }));
  await archives(page, ['2330.TW', '6221.TWO'], december);
  await page.goto('./?page=chart&symbol=2330&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
  await expect(page).toHaveURL(/symbol=2330\.TW/);
  await expect(page.locator('.chart-host[data-has-bars]')).toBeVisible();
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath(`batch21-chart-b42-axis-${width}.png`), scale: 'css' });
  const input = await openSearch(page);
  const option = page.getByRole('option').filter({ hasText: /2330/ });
  await expect(option).toHaveCount(1);
  await expect(option).toContainText('台積電');
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath(`watchlist-layout-b42-search-${width}.png`), scale: 'css' });
  await input.fill('2330.TW');
  await page.getByRole('option').filter({ hasText: /台積電/ }).first().click();
  await openSearch(page);
  await expect(page.getByRole('option').filter({ hasText: /2330/ })).toHaveCount(1);

  await page.goto('./?page=chart&symbol=6221&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('6221.TWO');
  await openSearch(page);
  const otc = page.getByRole('option').filter({ hasText: /6221/ });
  await expect(otc).toHaveCount(1);
  await expect(otc).toContainText('晉泰');
});

test('logged out watchlist reaches the signal gate without calling a private monitor', async ({ page, isMobile }, info) => {
  const width = isMobile ? 500 : 1440;
  await page.setViewportSize({ width, height: isMobile ? 900 : 960 });
  await page.clock.setFixedTime(new Date('2026-12-29T11:04:00Z'));
  await mockSite(page);
  let calls = 0;
  await page.route('**/functions/v1/monitor-signals', r => { calls++; return r.fulfill({ status: 403 }); });
  await page.goto('./?page=watchlist');
  const source = page.getByRole('group', { name: '行情來源' });
  await source.getByRole('button', { name: '突破訊號', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: '個人雲端監控資料' })).toBeVisible();
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath(`watchlist-layout-b42-gate-${width}.png`), scale: 'css' });
  expect(calls).toBe(0);
});
