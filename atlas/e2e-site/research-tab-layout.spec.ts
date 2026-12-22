import { expect, type Locator } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { expectNoSideScroll, picturePage } from './layout';
import { mockSite } from './mocks';

const sizes = [['desktop', 1440, 900], ['ipad-landscape', 1194, 834], ['ipad-portrait', 834, 1194], ['phone', 390, 844]] as const;
const box = async (target: Locator) => (await target.boundingBox())!;

for (const [device, width, height] of sizes) test(`research tab on ${device}`, async ({ page }, info) => {
  await page.setViewportSize({ width, height });
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D&view=research');
  const view = page.getByRole('region', { name: '研究', exact: true });
  const panel = view.getByRole('region', { name: '個股與大盤強弱比較' });
  const result = panel.getByTestId('relative-strength-result');
  await expect(result).toContainText('大盤');
  await expect(panel.locator('canvas').first()).toBeVisible();
  await expectNoSideScroll(page);

  const [rank, picker, text, chart] = [await box(panel.getByTestId('stock-rs')), await box(panel.getByLabel('比較基準', { exact: true })),
    await box(result), await box(panel.getByRole('img', { name: '個股與大盤累積報酬比較' }))];
  if (width >= 768) {
    // One scrollbar: the view grows with its content and the page scrolls.
    expect(await view.evaluate(node => [getComputedStyle(node).overflowY, node.scrollHeight - node.clientHeight])).toEqual(['visible', 0]);
    // The rank leads on its own line; the pickers and the result share the next one, above the chart.
    expect(rank.height).toBeLessThanOrEqual(90);
    expect(picker.y).toBeGreaterThanOrEqual(rank.y + rank.height);
    expect(text.x).toBeGreaterThanOrEqual(picker.x + picker.width);
    expect(text.y).toBeLessThan(picker.y + picker.height);
    expect(chart.y).toBeGreaterThanOrEqual(picker.y + picker.height);
  } else expect(picker.y).toBeGreaterThanOrEqual(rank.y + rank.height);

  await view.getByText('進場模擬計算器', { exact: true }).click();
  const adjust = view.getByText('調整條件', { exact: true });
  await adjust.click();
  const [plan, entry, heading] = [await box(view.getByRole('region', { name: '進場計畫' })), await box(view.getByLabel('進場價')), await box(adjust)];
  if (width >= 768) {
    expect(entry.x).toBeGreaterThanOrEqual(plan.x + plan.width);
    // The inputs start beside the plan, however short it is.
    expect(heading.y).toBeLessThan(plan.y + plan.height);
    await picturePage(page, info.outputPath(`research-layout-${device}.png`));
  } else {
    expect(entry.y).toBeGreaterThanOrEqual(plan.y + plan.height);
    await page.screenshot({ path: info.outputPath(`research-layout-${device}.png`), scale: 'css' });
  }
  await expectNoSideScroll(page);
});
