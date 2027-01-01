import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockSite, screenerFixtures } from './mocks';

const near = { pattern: 'w', status: 'forming', note: '兩底等高，前段跌 53%', low: 42, near: true };
const patterns = { version: 1, markets: {
  TW: { asOf: '2026-10-08', rows: [
    { symbol: '1301.TW', ...near, level: 931.9, distPct: 0.8 },
    { symbol: '2303.TW', ...near, pattern: 'box', level: 572.08, distPct: 2 },
    { symbol: '2308.TW', ...near, near: false, level: 900, distPct: 20 },
  ] },
  US: { asOf: '2026-10-08', rows: [{ symbol: 'AAPL', ...near, level: 156, distPct: -0.6 }] },
} };

test('the near-breakout list opens from 選股, sorts, switches market and steps through its charts', async ({ page, isMobile }) => {
  // A long US company name must be cut, never push the prices out of the panel.
  const universe = screenerFixtures.universe();
  universe.markets.US!.rows[0]![1] = 'Apple Computer International Holdings Incorporated Sponsored ADR';
  await mockSite(page, { fundamentals: true, universe });
  let available = false;
  await page.route('**/report/chart-patterns.json', route => available ? route.fulfill({ json: patterns }) : route.fulfill({ status: 503 }));
  await page.goto('./?page=screener');
  const tabs = page.getByRole('navigation', { name: '選股分頁' });
  await expect(tabs.getByRole('link', { name: '篩選' })).toHaveAttribute('aria-current', 'page');
  if (isMobile) {
    // The switch shares the title row, so the condition screener keeps its rows; it still fits the narrowest phone.
    const viewport = page.viewportSize()!;
    await page.setViewportSize({ width: 320, height: viewport.height });
    const topbar = page.locator('.site-topbar');
    await expect(topbar.getByRole('navigation', { name: '選股分頁' })).toBeVisible();
    const right = await tabs.evaluate(element => element.getBoundingClientRect().right);
    expect(right).toBeLessThanOrEqual(await topbar.getByRole('button', { name: '搜尋股票', exact: true }).evaluate(element => element.getBoundingClientRect().left));
    expect(await topbar.evaluate(element => element.scrollWidth - element.clientWidth)).toBeLessThanOrEqual(0);
    await page.setViewportSize(viewport);
  }
  await tabs.getByRole('link', { name: '快突破' }).click();
  await expect(page).toHaveURL(/page=screener&view=near$/);
  const failed = page.getByRole('alert').filter({ hasText: '快突破清單暫時無法取得' });
  await expect(failed).toBeVisible();
  available = true;
  await failed.getByRole('button', { name: '重新載入' }).click();

  const taiwan = page.getByRole('region', { name: '台股快突破' }), us = page.getByRole('region', { name: '美股快突破' });
  await expect(taiwan.getByRole('link')).toHaveCount(2);
  await expect(taiwan.getByRole('link').first()).toContainText('1301台塑W底／ABC · RS 56924.53-2.33%0.8%突破價 932');
  await page.getByRole('group', { name: '排序' }).getByRole('button', { name: '最強勢' }).click();
  await expect(taiwan.getByRole('link').first()).toContainText('2303');
  await page.getByRole('group', { name: '排序' }).getByRole('button', { name: '最接近' }).click();

  const usRowFits = () => us.getByRole('link').evaluate(row =>
    row.scrollWidth <= row.clientWidth && row.getBoundingClientRect().right <= document.documentElement.clientWidth);
  const switcher = page.getByRole('group', { name: '市場' });
  if (await switcher.isVisible()) {
    await expect(us).toHaveCount(0);
    await switcher.getByRole('button', { name: '美股 1' }).click();
    await expect(page).toHaveURL(/view=near&market=us$/);
    await expect(us.getByRole('link')).toContainText('已突破 +0.6%');
    expect(await usRowFits()).toBe(true);
    await switcher.getByRole('button', { name: '台股 2' }).click();
  } else {
    expect(isMobile).toBeFalsy();
    await expect(us.getByRole('link')).toContainText('已突破 +0.6%');
    expect(await usRowFits()).toBe(true);
  }
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);

  await taiwan.getByRole('link').first().click();
  await expect(page).toHaveURL(/symbol=1301\.TW/);
  await page.goBack();
  await expect(taiwan.getByRole('link')).toHaveCount(2);
  await tabs.getByRole('link', { name: '篩選' }).click();
  await expect(page).toHaveURL(/page=screener$/);
});
