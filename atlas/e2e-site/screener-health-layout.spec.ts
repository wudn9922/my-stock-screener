import './screener-cards.scenario';
import { resultScroller, settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { isCompactConsole } from './console-nav';
import { mockSite } from './mocks';

for (const short of [false, true]) test(`screener data health follows the virtual list without overlap${short ? ' on a short 390px phone' : ''}`, async ({ page }) => {
  await mockSite(page);
  if (short) await page.setViewportSize({ width: 390, height: 520 });
  await page.goto('./?page=screener&group=tw_all');
  const list = resultScroller(page); await expect(list).toBeVisible();
  await expect(page.locator('.screener-row').first()).toBeVisible();
  if (page.viewportSize()!.width <= 600) {
    expect(await page.locator('.screener-list').evaluate(el => el.scrollHeight - el.clientHeight)).toBe(0);
  }
  // The virtualized rows must remain reachable via their actual scroll owner.
  expect(await list.evaluate(el => el.scrollHeight)).toBeGreaterThan(await list.evaluate(el => el.clientHeight));
  await list.evaluate(el => { el.scrollTop = 2000; });
  await expect.poll(() => list.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
  if (isCompactConsole(page)) {
    // Phones and tablets show data health under 我的 › 資料狀態, so nothing follows the list here any more.
    await expect(page.locator('.data-health')).toHaveCount(0);
    expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
    return;
  }
  const health = page.locator('.data-health'); const summary = health.locator(':scope > summary');
  await summary.scrollIntoViewIfNeeded(); await expect(summary).toBeVisible();
  await settleLayout(page);
  const separation = await page.evaluate(() => ({
    health: document.querySelector('.data-health')!.getBoundingClientRect().top,
    list: document.querySelector('.screener-list')!.getBoundingClientRect().bottom,
  }));
  expect(separation.health).toBeGreaterThanOrEqual(separation.list);
  await summary.click(); await expect(health).toHaveAttribute('open', '');
  const retry = health.getByRole('button', { name: /重新檢查|檢查中/ }); await retry.scrollIntoViewIfNeeded();
  await expect(retry).toBeVisible();
  const last = health.locator('.health-entries > li').last(); await last.scrollIntoViewIfNeeded(); await expect(last).toBeVisible();
  await settleLayout(page);
  const main = await page.locator('#main').boundingBox(); const lastBox = await last.boundingBox();
  expect(lastBox!.y + lastBox!.height).toBeLessThanOrEqual(main!.y + main!.height + 1);
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: `test-results/site/screener-health-${short ? 'short' : 'normal'}.png` });
});
