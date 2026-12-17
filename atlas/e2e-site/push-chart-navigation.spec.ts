import { expect, test } from '../e2e-support/test';
import type { Page } from '@playwright/test';
import { SECOND_USER_ID } from './account-fixture';
import { buildReport, mockSite } from './mocks';
import { ANDROID_CHROME, browser, cloudAccount, IPHONE_SAFARI, seedPreviousWorkspace, seedTapInbox, tapNotification } from './web-push-fixture';

test.beforeEach(async ({ page, browserName }) => {
  if (browserName === 'webkit') await page.setViewportSize({ width: 390, height: 844 });
});

async function prepare(page: Page, iphone: boolean, userId?: string, hangFirstTapOpen = false) {
  await browser(page, {
    ua: iphone ? IPHONE_SAFARI : ANDROID_CHROME, standaloneDisplay: iphone,
    subscribed: true, remembered: true, userId, hangFirstTapOpen,
  });
  await mockSite(page, { report: buildReport(20) });
  await cloudAccount(page, true, userId);
}

async function chart(page: Page, symbol: string, timeframe: string) {
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'chart');
  await expect(page.locator('#main').getByTestId('active-symbol')).toHaveText(symbol);
  await expect(page.getByRole('button', { name: `週期 ${timeframe}`, exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page).toHaveURL(url => url.searchParams.get('page') === 'chart'
    && url.searchParams.get('symbol') === symbol && url.searchParams.get('tf') === timeframe);
}

test('public chart cold link is authoritative over a restored local account workspace and page', async ({ page, browserName }) => {
  await prepare(page, browserName === 'webkit');
  await seedPreviousWorkspace(page);
  const chartRequests: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.endsWith('/market-chart') && url.searchParams.has('symbol'))
      chartRequests.push(url.searchParams.get('symbol')!);
  });
  const requested = page.waitForRequest(request => {
    const url = new URL(request.url());
    return url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === 'NVDA';
  });
  await page.goto('./?page=chart&tf=1W&symbol=NVDA');
  await chart(page, 'NVDA', '1W');
  await requested;
  await page.reload();
  await chart(page, 'NVDA', '1W');
  expect(chartRequests).toContain('NVDA');
  expect(chartRequests).not.toContain('MSFT');
  expect(chartRequests).not.toContain('2330.TW');
});

for (const start of ['watchlist', 'markets']) {
  test(`scoped SW message opens symbol and timeframe in place from ${start}`, async ({ page, browserName }) => {
    await prepare(page, browserName === 'webkit');
    await page.goto(`./?page=${start}`);
    await expect(page.locator('.site')).toHaveAttribute('data-page', start);
    expect(await tapNotification(page, 'NVDA', '1W')).toBe(true);
    await chart(page, 'NVDA', '1W');
    await expect(page.locator('html')).toHaveAttribute('data-original-page', 'yes');
  });
}

test('navigation/openWindow fallback cold starts through a verified opaque ID and restores the requested chart', async ({ page, browserName }) => {
  await prepare(page, browserName === 'webkit');
  await seedPreviousWorkspace(page);
  await seedTapInbox(page, { taps: [{ id: 'older', symbol: 'MSFT' }, { id: 'chosen', symbol: 'NVDA', tf: '1W' }] });
  await page.goto('./#atlasPushTap=chosen');
  await chart(page, 'NVDA', '1W');
  await expect(page).toHaveURL(url => url.hash === '');
});

test('an opaque fallback navigation to a fragment can reuse the existing app document', async ({ page, browserName }) => {
  await prepare(page, browserName === 'webkit');
  await page.goto('./?page=watchlist');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
  await seedTapInbox(page, { taps: [{ id: 'fragment', symbol: 'NVDA', tf: '1W' }] });
  await page.evaluate(() => { location.hash = 'atlasPushTap=fragment'; });
  await chart(page, 'NVDA', '1W');
  await expect(page).toHaveURL(url => url.hash === '');
});

test('iPhone cold starts with the scoped two-minute disappearance even without notificationclick', async ({ page, browserName }) => {
  // Explicit taps work in both engines; disappearance inference is iOS Home Screen only.
  await prepare(page, true);
  await seedPreviousWorkspace(page);
  await seedTapInbox(page, { pushes: [{ id: `cold-${browserName}`, symbol: 'NVDA', tf: '1W' }] });
  await page.goto('./?page=watchlist');
  await chart(page, 'NVDA', '1W');
});

test('restored iPhone pageshow consumes its vanished notification once, but no other account record', async ({ page }) => {
  await prepare(page, true, SECOND_USER_ID);
  await seedPreviousWorkspace(page);
  await seedTapInbox(page, { pushes: [{ id: 'other-account', symbol: 'MSFT' }] });
  await page.goto('./?page=markets');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'markets');
  await seedTapInbox(page, { pushes: [{ id: 'me', symbol: 'NVDA', tf: '1W' }] }, SECOND_USER_ID);
  await page.evaluate(() => dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
  await chart(page, 'NVDA', '1W');
  await page.goBack();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'markets');
  // Account A has a physically present record, but no route into its chart and no consumption.
  await page.evaluate(() => dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'markets');
});


test('one hung tap-store open cannot strand the iPhone-style app on the watchlist (#333)', async ({ page }) => {
  await prepare(page, true, undefined, true);
  await page.goto('./?page=watchlist');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
  await expect(page.locator('html')).toHaveAttribute('data-tap-open-held', 'yes');
  await seedTapInbox(page, { taps: [{ id: 'after-hung-open', symbol: 'AAPL', tf: '1D' }] });
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await chart(page, 'AAPL', '1D');
  await page.goBack();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
});
