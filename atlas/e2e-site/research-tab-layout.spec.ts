import { expect, type Locator } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { expectNoSideScroll, settleLayout } from './layout';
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

  await view.getByRole('button', { name: '進場模擬計算器', exact: true }).click();
  const tool = page.getByRole('dialog', { name: /進場模擬計算器/ });
  const adjust = tool.getByText('調整條件', { exact: true });
  await adjust.click();
  await settleLayout(page);
  const [panelBox, plan, entry, heading] = [await box(tool.locator('.entry-panel')), await box(tool.getByRole('region', { name: '進場計畫' })), await box(tool.getByLabel('進場價')), await box(adjust)];
  // The whole window stays on the screen; only its content scrolls.
  expect(panelBox.y).toBeGreaterThanOrEqual(0);
  expect(panelBox.y + panelBox.height).toBeLessThanOrEqual(height + 1);
  if (width >= 768) {
    expect(entry.x).toBeGreaterThanOrEqual(plan.x + plan.width);
    // The inputs start beside the plan, however short it is.
    expect(heading.y).toBeLessThan(plan.y + plan.height);
  } else {
    expect(entry.y).toBeGreaterThanOrEqual(plan.y + plan.height);
    // A sheet from the bottom that leaves part of the page behind it in view.
    expect(Math.round(panelBox.y + panelBox.height)).toBe(height);
    expect(panelBox.y).toBeGreaterThan(20);
  }
  await page.screenshot({ path: info.outputPath(`research-layout-${device}.png`), scale: 'css' });
  if (width < 768) {
    // What is left above a phone keyboard: the window shrinks into it and the input in use stays in view.
    // As on a phone, the input takes focus first and the keyboard follows.
    const field = tool.getByLabel('單筆風險（%）');
    await field.focus();
    await page.setViewportSize({ width, height: 420 });
    await expect.poll(async () => { const b = await box(tool.locator('.entry-panel')); return b.y >= 0 && b.y + b.height <= 421; }).toBe(true);
    await expect(field).toBeInViewport({ ratio: 1 });
    await page.setViewportSize({ width, height });
  }
  await expectNoSideScroll(page);
});
