import { settleLayout } from './layout';
import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockSite } from './mocks';
import { researchFixtureBody } from './research-fixtures';
import { openStockMenu } from '../e2e/site-helpers';

test('世界 views stay on one row on narrow phones in every view', async ({ page }) => {
  await mockSite(page);
  await page.route('**/report/research/**', (route) => {
    const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
    try { return route.fulfill({ contentType: 'application/json', body: researchFixtureBody(path).toString() }); } catch { return route.fulfill({ status: 404 }); }
  });
  for (const [file, fixture] of [['rates', 'backend-sample-rates'], ['rates-history', 'backend-sample-rates-history']])
    await page.route(`**/report/${file}.json`, (route) => route.fulfill({ json: JSON.parse(readFileSync(new URL(`../tests/fixtures/rates/${fixture}.json`, import.meta.url), 'utf8')) }));
  for (const width of [320, 375, 390]) {
    await page.setViewportSize({ width, height: 760 });
    for (const view of ['', '&view=indices', '&view=jp-bonds', '&view=commodities', '&view=fx']) {
      await page.goto(`./?page=world${view}`);
      const tabs = page.getByRole('group', { name: '世界頁面' }).getByRole('button');
      await expect(tabs).toHaveText(['美債', '指數', '日債', '原物料', '匯率']);
      await settleLayout(page);
      const boxes = await tabs.evaluateAll((buttons) => buttons.map((button) => button.getBoundingClientRect()));
      expect(new Set(boxes.map((box) => Math.round(box.top))).size, `${width}px ${view || 'rates'}`).toBe(1);
      for (const box of boxes) expect(box.height).toBeGreaterThanOrEqual(43.5);
      expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    }
  }
});

test('the 價量 view opens directly with analysis and recommendations open from the shared header', async ({ page }) => {
  await mockSite(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await page.getByTestId('stock-tab-analysis').click();
  const view = page.getByRole('region', { name: '價量', exact: true });
  await expect(page.getByRole('navigation', { name: '分析項目' }).getByRole('button')).toHaveText(['價量', '相對大盤', '公告']);
  await expect(page.getByTestId('stock-tab-volume')).toHaveAttribute('aria-current', 'page');
  await expect(view.locator('.stock-view-card').first()).toBeVisible();
  await expect(view.getByTestId('ma-recommendation')).toHaveCount(0);
  await openStockMenu(page);
  await page.getByTestId('ma-recommendation-toggle').click();
  await expect(page.getByRole('region', { name: '建議均線', exact: true }).getByTestId('ma-recommendation')).toBeInViewport();
});
