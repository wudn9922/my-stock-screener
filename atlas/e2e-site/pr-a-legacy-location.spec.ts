import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';
import { mockDeviceAccount } from './account-fixture';
const routes = {
  watchlist: '.watchlist-board', markets: '.markets-page', screener: '.screener-page',
  'chart&symbol=AAPL': '[data-testid="chart"] canvas:first-of-type',
} as const;

async function visit(page: Page, route: string, ready: string) {
  await page.goto(`./?page=${route}`);
  // A missing-card check passes even on the bootstrap screen. Assert the route
  // actually mounted before checking absence or starting the next navigation.
  await expect(page.locator(ready).first()).toBeVisible();
  if (route.startsWith('chart')) await expect(page.getByTestId('ohlc-header')).toContainText('O ');
}

test.beforeEach(async ({ page, networkGuard }) => {
  await mockDeviceAccount(page); await mockSite(page);
  // A rapid navigation may cancel this fallback after it was served, but before
  // requestfinished. All other archive requests retain mockSite's behavior.
  await networkGuard.registerHttpsFixture(page, 'https://raw.githubusercontent.com',
    url => url.pathname === '/wudn9922/my-stock-screener/kline-archive/index/us/AAPL.json',
    () => ({ status: 404 }));
});

test('A4 an empty device has no legacy card or empty notice on any page', async ({ page }) => {
  for (const [route, ready] of Object.entries({ ...routes, console: '.console-page:not(.watchlist-page)' })) {
    await visit(page, route, ready);
    await expect(page.locator('#main')).toBeVisible();
    await expect(page.getByTestId('legacy-import-card')).toHaveCount(0);
    await expect(page.getByText('這台裝置沒有可匯入的舊版資料。', { exact: true })).toHaveCount(0);
  }
});
test('A4 importable legacy data appears only in the My page footer, including after leaving My', async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem('atlas-site-preferences-screener', JSON.stringify({ colors: 'us', recent: [] })));
  for (const [route, ready] of Object.entries(routes)) {
    await visit(page, route, ready);
    await expect(page.getByTestId('legacy-import-card')).toHaveCount(0);
  }
  await page.goto('./?page=console');
  const card = page.locator('.site-data-footer').getByTestId('legacy-import-card');
  await expect(card).toContainText('這台裝置有舊版資料');
  await card.scrollIntoViewIfNeeded();
  await expect(card).toBeVisible();
  expect(await page.getByTestId('legacy-import-card').count()).toBe(1);
  await page.screenshot({ path: info.outputPath('a4-my-footer-import.png') });
  await page.goto('./?page=chart&symbol=AAPL');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.getByTestId('legacy-import-card')).toHaveCount(0);
  await expect(page.getByText('這台裝置沒有可匯入的舊版資料。', { exact: true })).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('a4-clean-chart.png') });
});
