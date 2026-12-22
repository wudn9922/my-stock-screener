import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { expectNoSideScroll, picturePage } from './layout';
import { mockSite } from './mocks';

const sizes = [['desktop', 1440, 900], ['ipad-landscape', 1194, 834], ['ipad-portrait', 834, 1194], ['phone', 390, 844]] as const;

for (const [device, width, height] of sizes) {
  test(`watchlist page on ${device}`, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await mockSite(page);
    await page.route('**/my-stock-screener/report/trending-stocks.json', route => route.fulfill({ json: {
      version: 1, source: 'line', fetchedAt: '2026-10-27T01:00:00+08:00', sentAt: '2026-10-27T01:05:00+08:00', symbols: ['NVDA', 'AAPL', 'MSFT'],
    } }));
    await page.goto('./?page=watchlist');
    const board = page.getByRole('region', { name: '自選行情' });
    await expect(board.locator('.wb-row')).toHaveCount(3);
    await expectNoSideScroll(page);
    if (width >= 1100) {
      // The source buttons keep the width of their words; the list caption ends the same row.
      const sources = (await board.getByRole('group', { name: '行情來源' }).boundingBox())!;
      const last = (await board.getByRole('button', { name: '突破訊號', exact: true }).boundingBox())!;
      const caption = (await board.locator('.wb-caption').boundingBox())!, box = (await board.boundingBox())!;
      expect(last.x + last.width - sources.x).toBeLessThanOrEqual(400);
      expect(caption.y + caption.height).toBeLessThanOrEqual(last.y + last.height + 1);
      expect(Math.abs(caption.x + caption.width - (box.x + box.width))).toBeLessThanOrEqual(2);
    }
    await picturePage(page, info.outputPath(`watchlist-layout-${device}.png`));
  });

  test(`my page on ${device}`, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await mockSite(page);
    await page.goto('./?page=console');
    const events = page.locator('.upcoming-events');
    await expect(events).toBeVisible();
    await expectNoSideScroll(page);
    if (width >= 1100) {
      const link = page.getByRole('link', { name: '自選清單 →', exact: true });
      const [left, right] = [(await events.boundingBox())!, (await link.boundingBox())!];
      expect(Math.abs(left.y - right.y)).toBeLessThanOrEqual(1);
      expect(Math.abs(left.height - right.height)).toBeLessThanOrEqual(1);
      expect(right.x).toBeGreaterThanOrEqual(left.x + left.width + 8);
      // The cards at the page bottom keep the same edges as the cards above them.
      for (const card of [page.getByRole('complementary', { name: '目前儲存權限' }), page.locator('.data-health')]) {
        const box = (await card.boundingBox())!;
        expect(Math.abs(box.x - left.x)).toBeLessThanOrEqual(1);
        expect(Math.abs(box.x + box.width - (right.x + right.width))).toBeLessThanOrEqual(1);
      }
      await picturePage(page, info.outputPath(`me-layout-${device}.png`));
      await page.setViewportSize({ width, height });
      // The opened events take the full width and push the link down.
      await events.locator('summary').click();
      await expect(events).toHaveAttribute('open', '');
      await expectNoSideScroll(page);
      const [open, below] = [(await events.boundingBox())!, (await link.boundingBox())!];
      expect(open.width).toBeGreaterThan(left.width * 1.8);
      expect(below.y).toBeGreaterThanOrEqual(open.y + open.height);
    } else await picturePage(page, info.outputPath(`me-layout-${device}.png`));
  });
}
