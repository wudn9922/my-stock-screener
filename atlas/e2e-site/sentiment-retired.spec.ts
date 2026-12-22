import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { settleLayout } from './layout';
import { mockSite } from './mocks';

const marketNav = (page: Page) => page.getByRole('navigation', { name: '市場分頁' });
const retiredRequest = /sentiment|analyst|taifex-retail-positioning|\baaii\b/i;

test('retired sentiment bookmarks return to the normal Taiwan market without retired data or navigation', async ({ page }, info) => {
  if (info.project.name !== 'desktop-chromium') await page.setViewportSize({ width: 390, height: 844 });
  await mockSite(page);
  await page.route('https://static.line-scdn.net/liff/edge/2/sdk.js', route => route.fulfill({
    contentType: 'application/javascript',
    body: 'window.liff = { init: async () => {}, isInClient: () => false, isLoggedIn: () => false, getIDToken: () => null };',
  }));
  const requests: string[] = [];
  await page.route(url => retiredRequest.test(url.hostname + url.pathname), route => route.fulfill({ status: 410 }));
  page.on('request', request => {
    const { hostname, pathname } = new URL(request.url());
    if (retiredRequest.test(hostname + pathname)) requests.push(hostname + pathname);
  });
  const nav = marketNav(page);
  for (const bookmark of [
    '?page=sentiment&week=2026-12-14',
    `?liff.state=${encodeURIComponent('/my-stock-screener/atlas/sentiment.html')}`,
  ]) {
    await page.goto('./' + bookmark);
    await expect(page).toHaveURL(/\?page=markets&market=tw$/);
    await expect(nav.getByRole('link')).toHaveText(['大盤', '全球', '題材', '權證']);
    await expect(nav.getByRole('link', { name: '大盤', exact: true })).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('tab', { name: /台灣/ })).toHaveAttribute('aria-selected', 'true');
    await expect(page.locator('.markets-layout')).toBeVisible();
    await expect(page.getByRole('heading', { name: /股市情緒|期貨散戶多空比/ })).toHaveCount(0);
    await settleLayout(page);
    expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  }

  // Ordinary market navigation still works; the retired URL does not enter history.
  await page.getByRole('tab', { name: /美國/ }).click();
  await expect(page).toHaveURL(/\?page=markets&market=us$/);
  await expect(page.getByRole('tab', { name: /美國/ })).toHaveAttribute('aria-selected', 'true');
  await page.goBack();
  await expect(page).toHaveURL(/\?page=markets&market=tw$/);
  await expect(page.getByRole('tab', { name: /台灣/ })).toHaveAttribute('aria-selected', 'true');
  await settleLayout(page);
  expect(requests).toEqual([]);
});
